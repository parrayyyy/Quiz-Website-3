"""Shared helpers: current_user, login_required, ownership checks, JSON errors,
rate limiting, safe redirects."""
import threading
import time
from functools import wraps
from urllib.parse import urlparse

from flask import abort, current_app, g, jsonify, redirect, request, session, url_for

from .models import User, db


# ---------------------------------------------------------------- JSON / HTML errors
def wants_json() -> bool:
    """True for API calls (path under /api/, JSON body, or JSON Accept header)."""
    if request.path.startswith("/api/") or request.is_json:
        return True
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return best == "application/json" and request.accept_mimetypes[best] > request.accept_mimetypes["text/html"]


def error(message: str, status: int = 400, **extra):
    """Consistent JSON error body: {"error": {"status": 400, "message": "..."}}"""
    body = {"error": {"status": status, "message": message}}
    body["error"].update(extra)
    return jsonify(body), status


# ---------------------------------------------------------------- current user
def current_user():
    """Return the logged-in User or None. If the session points at a user that no
    longer exists, the session is cleared (no crash, no ghost login)."""
    if "current_user" in g.__dict__:
        return g.current_user
    uid = session.get("user_id")
    user = None
    if uid is not None:
        user = db.session.get(User, uid)
        if user is None:
            session.clear()
    g.current_user = user
    return user


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_user() is None:
            if wants_json():
                return error("Authentication required.", 401)
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


def get_owned_or_404(model, obj_id, user_id_attr="user_id"):
    """Fetch a row and make sure it belongs to the logged-in user.
    Returns 404 (not 403) for other people's rows so IDs cannot be probed."""
    user = current_user()
    obj = db.session.get(model, obj_id)
    if obj is None or user is None or getattr(obj, user_id_attr) != user.id:
        abort(404)
    return obj


# ---------------------------------------------------------------- safe redirect
def safe_next_url(target: str | None) -> str | None:
    """Only allow relative paths on this site (prevents open redirects)."""
    if not target:
        return None
    if "\\" in target or not target.startswith("/") or target.startswith("//"):
        return None
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc:
        return None
    return target


# ---------------------------------------------------------------- rate limiting
class RateLimiter:
    """Sliding-window limiter, in memory. Resets on restart and is per-process.
    For multi-worker deployment replace with Redis (same interface)."""

    def __init__(self):
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_sec: int):
        """Record a hit. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 5000:  # forget callers that have been quiet for a day (no unbounded growth)
                self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] < 86400}
            hits = [t for t in self._hits.get(key, []) if now - t < window_sec]
            if len(hits) >= limit:
                self._hits[key] = hits
                return False, max(1, int(window_sec - (now - hits[0])))
            hits.append(now)
            self._hits[key] = hits
            return True, 0

    def reset(self):
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def client_ip() -> str:
    # NOTE: behind a reverse proxy configure ProxyFix instead of trusting headers here.
    return request.remote_addr or "unknown"


def rate_limit_auth(scope: str):
    """Returns an error response if the caller is over the auth limit, else None."""
    ok, retry = limiter.hit(
        f"{scope}:{client_ip()}",
        current_app.config["AUTH_RATE_LIMIT"],
        current_app.config["AUTH_RATE_WINDOW_SEC"],
    )
    if ok:
        return None
    resp = error("Too many attempts. Please wait a minute and try again.", 429)
    resp[0].headers["Retry-After"] = str(retry)
    return resp
