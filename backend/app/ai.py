"""Client for an OpenAI-compatible vision chat-completions API (OpenAI, Gemini's compatible
endpoint, OpenRouter, ...). Called from the backend only; the API key never reaches the browser.

Failure policy
  * network / HTTP problems  -> AIError with a clear message and a proper status, NOT retried
                                (retrying a quota error just burns more quota)
  * model returns unusable JSON -> retried up to AI_MAX_RETRIES times, then AIError
"""
import base64
import io
import json
import logging
import re
import time

import requests
from flask import current_app
from PIL import Image

log = logging.getLogger("quizforge.ai")


class AIError(Exception):
    """An error whose message is safe to show to the user."""

    def __init__(self, message: str, status: int = 502, retryable: bool = False):
        super().__init__(message)
        self.message = message
        self.status = status
        self.retryable = retryable  # True only for "the model's output was unusable"


def is_configured() -> bool:
    return bool((current_app.config.get("AI_API_KEY") or "").strip())


def encode_image(path: str) -> str:
    """Read a stored upload, downscale it and return a base64 data URL for the API."""
    max_side = current_app.config["AI_IMAGE_MAX_SIDE"]
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=80, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _strip_trailing_commas(s: str) -> str:
    """Remove commas directly before } or ], ignoring anything inside string literals.
    Models often emit `{"a": 1,}`, which strict JSON rejects."""
    out, in_str, esc, n = [], False, False, len(s)
    for i, ch in enumerate(s):
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == ",":
            j = i + 1
            while j < n and s[j] in " \t\r\n":
                j += 1
            if j < n and s[j] in "}]":
                continue
        out.append(ch)
    return "".join(out)


def parse_json_object(text) -> dict:
    """Parse a JSON object from model output, tolerating ```json fences, chatter around it and
    trailing commas. Raises ValueError (with the text around the problem) if it still can't be read."""
    if not isinstance(text, str):
        raise ValueError("model content is not text")
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE).strip()
    candidates = [t]
    start, end = t.find("{"), t.rfind("}")
    if 0 <= start < end and t[start:end + 1] != t:
        candidates.append(t[start:end + 1])
    last = None
    for cand in candidates:
        for attempt in (cand, _strip_trailing_commas(cand)):
            try:
                obj = json.loads(attempt)
            except ValueError as exc:
                last = (exc, attempt)
                continue
            if not isinstance(obj, dict):
                raise ValueError("JSON is not an object")
            return obj
    exc, attempt = last
    pos = getattr(exc, "pos", 0) or 0
    raise ValueError(f"{exc} | near: {attempt[max(0, pos - 60):pos + 40]!r}")


def _content(data: dict) -> str:
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("unexpected response shape")
    if isinstance(content, list):  # some providers return a list of parts
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content


_TRANSIENT = (500, 502, 503, 504)


def _looks_like_key_problem(text: str) -> bool:
    t = (text or "").lower()
    return "api key" in t or "api_key" in t or "apikey" in t


def _raise_for_status(resp: requests.Response) -> None:
    code = resp.status_code
    if code < 400:
        return
    log.error("AI provider returned HTTP %s: %s", code, resp.text[:300])
    if code == 400 and _looks_like_key_problem(resp.text):
        # Gemini answers an invalid key with HTTP 400 (most providers use 401).
        raise AIError("The AI provider says the API key is missing or invalid. Copy the whole key again into "
                      "AI_API_KEY in backend/.env (no quotes or spaces), restart the server, and run "
                      "python check_ai.py to see what's wrong.", 502)
    if code in (401, 403):
        raise AIError("The AI provider rejected the API key (or the key can't use this model). "
                      "Check AI_API_KEY and AI_MODEL in backend/.env.", 502)
    if code == 404:
        raise AIError("The AI provider could not find the model or endpoint. "
                      "Check AI_MODEL and AI_API_BASE_URL in backend/.env.", 502)
    if code == 413:
        raise AIError("The images are too large for the AI provider. Try fewer or smaller images.", 502)
    if code == 429:
        raise AIError("The AI provider's rate limit or quota was reached. Wait a few minutes "
                      "(or check your plan/billing), then try again.", 503)
    if code >= 500:
        raise AIError("The AI provider is overloaded or having a problem right now (it was tried several times). "
                      "Wait a minute and try again, or switch AI_MODEL in backend/.env.", 502)
    raise AIError(f"The AI provider rejected the request (HTTP {code}). See the server log for details.", 502)


def _send(url: str, headers: dict, payload: dict) -> requests.Response:
    timeout = current_app.config["AI_TIMEOUT_SEC"]
    try:
        return requests.post(url, json=payload, headers=headers, timeout=(10, timeout))
    except requests.Timeout:
        raise AIError("The AI service took too long to respond. Try again, or analyze fewer images.", 504)
    except requests.ConnectionError:
        raise AIError("Could not reach the AI service. Check your internet connection and AI_API_BASE_URL.", 502)
    except requests.RequestException:
        log.exception("Unexpected HTTP client error calling the AI provider")
        raise AIError("Could not contact the AI service.", 502)


def _chat(system: str, user_text: str, image_urls: list[str], temperature: float) -> str:
    cfg = current_app.config
    url = cfg["AI_API_BASE_URL"].rstrip("/") + "/chat/completions"
    headers = {"Authorization": "Bearer " + cfg["AI_API_KEY"].strip(), "Content-Type": "application/json"}
    content = [{"type": "text", "text": user_text}]
    content += [{"type": "image_url", "image_url": {"url": u}} for u in image_urls]
    payload = {
        "model": cfg["AI_MODEL"],
        "temperature": temperature,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
    }
    if cfg["AI_JSON_MODE"]:
        payload["response_format"] = {"type": "json_object"}

    def call() -> requests.Response:
        resp = _send(url, headers, payload)
        if (resp.status_code == 400 and "response_format" in payload
                and not _looks_like_key_problem(resp.text)):  # a bad key won't be fixed by dropping JSON mode
            # Some providers/models don't support JSON mode. Retry once without it.
            log.warning("Provider rejected response_format; retrying without it. Body: %s", resp.text[:200])
            payload.pop("response_format")
            resp = _send(url, headers, payload)
        return resp

    # Overloaded / temporary server errors (Gemini's free tier returns 503 often) usually clear in seconds,
    # so wait and try again. Quota (429) and bad-key errors are NOT retried: that would only burn quota.
    resp = call()
    for n in range(1, max(0, cfg["AI_SERVER_RETRIES"]) + 1):
        if resp.status_code not in _TRANSIENT:
            break
        log.warning("AI provider returned HTTP %s (retry %d/%d): %s", resp.status_code, n, cfg["AI_SERVER_RETRIES"], resp.text[:200])
        time.sleep(cfg["AI_RETRY_DELAY_SEC"] * n)
        resp = call()
    fallback = cfg.get("AI_FALLBACK_MODEL")
    if resp.status_code in _TRANSIENT and fallback and fallback != payload["model"]:
        log.warning("Still HTTP %s; trying fallback model %s", resp.status_code, fallback)
        payload["model"] = fallback
        resp = call()
    _raise_for_status(resp)
    try:
        return _content(resp.json())
    except ValueError:
        raise AIError("The AI service returned a response in an unexpected format.", 502)


def chat_json(system: str, user_text: str, image_urls: list[str], validator, retries: int | None = None):
    """Ask the model for JSON and run it through `validator(obj)` (which raises ValueError if the
    structure is wrong and returns the cleaned result otherwise). Retries on unusable output
    (AI_MAX_RETRIES times unless `retries` is given)."""
    attempts = 1 + max(0, current_app.config["AI_MAX_RETRIES"] if retries is None else retries)
    for i in range(attempts):
        text = _chat(system, user_text, image_urls, temperature=0.1 if i == 0 else 0.4)
        try:
            return validator(parse_json_object(text))
        except ValueError as exc:
            log.warning("AI output rejected (attempt %d/%d): %s | start of output: %r",
                        i + 1, attempts, exc, (text or "")[:200])
    raise AIError("The AI returned a response we couldn't read. Please try again.", 502, retryable=True)
