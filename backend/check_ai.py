"""Test your AI provider settings WITHOUT the website. Costs at most 1 API call per run.

  python check_ai.py                      # checks key / URL / model with a tiny text-only request
  python check_ai.py --models             # lists the model names your key can use (free, no quota used)
  python check_ai.py photo.jpg            # runs the real SYLLABUS prompt on one image, prints what it found
  python check_ai.py photo.jpg questions  # same, using the QUESTIONS prompt

Use it after changing a key or provider, and to see how well a model reads YOUR photos.
If a path has spaces, put it in quotes. The API key is never printed in full.
"""
import json
import re
import sys

import requests
from dotenv import dotenv_values, find_dotenv

from app import ai, create_app
from app import extraction as ex


def key_diagnostics(key: str, base_url: str) -> None:
    """Explain the usual reasons a key gets rejected, before spending a call."""
    env_path = find_dotenv(usecwd=True)
    print(".env file    :", env_path or "NOT FOUND (copy .env.example to .env inside backend/)")
    problems = []
    stripped = key.strip()
    if env_path:
        file_key = (dotenv_values(env_path).get("AI_API_KEY") or "").strip()
        if file_key and file_key != stripped:
            problems.append("A DIFFERENT AI_API_KEY is already set in your terminal or Windows environment "
                            "and it overrides the one in .env. In PowerShell run:  Remove-Item Env:AI_API_KEY  "
                            "(also check Windows 'Environment Variables'), then run this again.")
    if not stripped:
        problems.append("AI_API_KEY is empty.")
    else:
        print(f"API key      : {len(stripped)} characters, starts with {stripped[:4]!r}")
        if any(c in stripped for c in " \"'"):
            problems.append("The key contains quotes or spaces INSIDE it. Remove them: AI_API_KEY=AIza... on one line.")
        if re.search(r"your[-_ ]?(api[-_ ]?)?key|changeme|xxxx|paste", stripped, re.IGNORECASE):
            problems.append("The key looks like a PLACEHOLDER, not a real key.")
        if len(stripped) < 20:
            problems.append("The key is very short. Keys are usually 30+ characters, so part may be missing.")
        if "googleapis.com" in base_url and not stripped.startswith("AIza"):
            problems.append("Gemini keys normally start with 'AIza'. Is this a key from another service?")
        if "groq.com" in base_url and not stripped.startswith("gsk_"):
            problems.append("Groq keys normally start with 'gsk_'. Is this a key from another service?")
    for p in problems:
        print("  PROBLEM    :", p)


def list_models(cfg) -> None:
    url = cfg["AI_API_BASE_URL"].rstrip("/") + "/models"
    try:
        resp = requests.get(url, headers={"Authorization": "Bearer " + cfg["AI_API_KEY"].strip()}, timeout=(10, 30))
    except requests.RequestException:
        raise ai.AIError("Could not reach the AI service. Check your internet connection and AI_API_BASE_URL.", 502)
    ai._raise_for_status(resp)
    items = resp.json().get("data") or resp.json().get("models") or []
    ids = sorted({(m.get("id") or m.get("name") or "").replace("models/", "") for m in items if isinstance(m, dict)} - {""})
    print(f"\n{len(ids)} models available to this key. Copy one into AI_MODEL (needs IMAGE input for this site):\n")
    for i in ids[:150]:
        print("  " + i)
    if len(ids) > 150:
        print(f"  ... and {len(ids) - 150} more")


args = [a for a in sys.argv[1:]]
app = create_app()
with app.app_context():
    cfg = app.config
    print("Provider URL :", cfg["AI_API_BASE_URL"])
    print("Model        :", cfg["AI_MODEL"])
    print("JSON mode    :", "on" if cfg["AI_JSON_MODE"] else "off")
    key_diagnostics(cfg["AI_API_KEY"], cfg["AI_API_BASE_URL"])
    if not ai.is_configured():
        print("\nAI_API_KEY is empty. Put it in backend/.env and run this again.")
        sys.exit(1)

    try:
        if args and args[0] == "--models":
            list_models(cfg)
        elif not args:
            print("\nSending a tiny test request ...")
            text = ai._chat("Reply with one JSON object only.", 'Return exactly {"ok": true}.', [], 0.0)
            print("Raw reply    :", text.strip()[:200])
            ai.parse_json_object(text)
            print("\nOK: the key, URL and model work, and the model returned valid JSON.")
        else:
            path = args[0]
            zone = args[1].lower() if len(args) > 1 else "syllabus"
            print(f"\nReading {path} with the {zone.upper()} prompt ...")
            url = ai.encode_image(path)
            if zone.startswith("q"):
                res = ai.chat_json(ex.QUESTIONS_SYSTEM, ex.questions_user_text(1, []), [url],
                                   lambda o: ex.validate_questions(o, 1))
                print("\nImage verdict:", res["images"][1])
                print(f"\nQuestions found: {len(res['questions'])}")
                for q in res["questions"]:
                    print(f"  [{q['difficulty']}] ({q['topic']}) {q['text'][:110]!r}")
            else:
                res = ai.chat_json(ex.SYLLABUS_SYSTEM, ex.syllabus_user_text(1), [url],
                                   lambda o: ex.validate_syllabus(o, 1))
                print("\nImage verdict:", res["images"][1])
                print(f"\nTopics found: {len(res['topics'])}")
                for t in res["topics"]:
                    print(f"  {t['unit']}  >  {t['name']}   ({len(t['subtopics'])} subtopics, {len(t['concepts'])} concepts)")
            print("\nFull cleaned result:\n" + json.dumps(res, indent=2, ensure_ascii=False)[:3000])
    except ai.AIError as exc:
        print(f"\nFAILED (status {exc.status}): {exc.message}")
        sys.exit(1)
    except (OSError, ValueError) as exc:
        print(f"\nFAILED: {exc}")
        sys.exit(1)
