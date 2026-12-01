"""Central configuration. Everything comes from environment variables (.env).

Analysis thresholds live here (one place) as required by the spec.
"""
import os

from dotenv import dotenv_values, find_dotenv, load_dotenv

# An EMPTY variable in the Windows environment (e.g. SECRET_KEY=) would silently hide the real value in .env,
# because python-dotenv never overrides existing variables. Treat empty as "not set".
_env_file = find_dotenv()
if _env_file:
    for _k in dotenv_values(_env_file):
        if os.environ.get(_k) == "":
            del os.environ[_k]
load_dotenv(_env_file or None)


def _bool(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        raise RuntimeError(f"Environment variable {name} must be an integer.")


# ---- Topic classification thresholds (accuracy as a fraction) ----
STRONG_THRESHOLD = 0.75   # >= 75%  -> Strong
AVERAGE_THRESHOLD = 0.50  # 50-74%  -> Average, below 50% -> Weak


class Config:
    # No fallback on purpose: signed sessions with a known key can be forged.
    SECRET_KEY = os.environ.get("SECRET_KEY", "").strip()
    if SECRET_KEY.lower() in ("changeme", "change_me", "change-me", "your-secret-key", "secret", "your_secret_key_here"):
        raise RuntimeError("SECRET_KEY is still a placeholder. Generate a real one: "
                           "python -c \"import secrets; print(secrets.token_hex(32))\"")
    if not SECRET_KEY:
        raise RuntimeError(
            "SECRET_KEY is not set. Copy .env.example to .env and set SECRET_KEY "
            "(python -c \"import secrets; print(secrets.token_hex(32))\")."
        )

    SQLALCHEMY_DATABASE_URI = os.environ.get("DB_URL", "").strip()
    if not SQLALCHEMY_DATABASE_URI:
        raise RuntimeError("DB_URL is not set. See .env.example.")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280}

    # Session cookie hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", "0")
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 24 * 7  # 7 days

    # CSRF
    WTF_CSRF_TIME_LIMIT = 60 * 60 * 8  # token valid 8h
    WTF_CSRF_HEADERS = ["X-CSRFToken", "X-CSRF-Token"]

    # Topic classification (single source of truth: the constants at the top of this file)
    STRONG_THRESHOLD = STRONG_THRESHOLD
    AVERAGE_THRESHOLD = AVERAGE_THRESHOLD

    # AI provider (Stage 3+)
    AI_API_KEY = os.environ.get("AI_API_KEY", "")
    AI_API_BASE_URL = os.environ.get("AI_API_BASE_URL", "https://api.openai.com/v1")
    AI_MODEL = os.environ.get("AI_MODEL", "gpt-4o-mini")

    AI_TIMEOUT_SEC = _int("AI_TIMEOUT_SEC", 90)        # read timeout per provider call
    AI_MAX_RETRIES = _int("AI_MAX_RETRIES", 2)         # extra tries when the model returns bad JSON
    AI_SERVER_RETRIES = _int("AI_SERVER_RETRIES", 3)   # extra tries when the provider answers 500/502/503/504 (overloaded)
    AI_RETRY_DELAY_SEC = _int("AI_RETRY_DELAY_SEC", 3)  # wait before retry n is n x this (3s, 6s, 9s)
    AI_FALLBACK_MODEL = os.environ.get("AI_FALLBACK_MODEL", "").strip()  # optional second model if the first stays overloaded
    AI_JSON_MODE = _bool("AI_JSON_MODE", "1")          # ask for response_format=json_object
    AI_IMAGE_MAX_SIDE = _int("AI_IMAGE_MAX_SIDE", 1600)  # images are downscaled again before sending
    AI_BATCH_SIZE = _int("AI_BATCH_SIZE", 4)           # images per provider call (fewer calls = cheaper)
    GEN_BATCH_SIZE = _int("GEN_BATCH_SIZE", 10)        # questions written per provider call
    ANALYZE_RATE_LIMIT = _int("ANALYZE_RATE_LIMIT", 10)
    ANALYZE_RATE_WINDOW_SEC = _int("ANALYZE_RATE_WINDOW_SEC", 3600)

    # Uploads (Stage 2+)
    UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "uploads")
    MAX_FILE_MB = _int("MAX_FILE_MB", 8)
    MAX_FILES_PER_ZONE = _int("MAX_FILES_PER_ZONE", 10)
    MAX_CONTENT_LENGTH = MAX_FILE_MB * MAX_FILES_PER_ZONE * 2 * 1024 * 1024

    # Rate limits
    AUTH_RATE_LIMIT = _int("AUTH_RATE_LIMIT", 5)
    AUTH_RATE_WINDOW_SEC = _int("AUTH_RATE_WINDOW_SEC", 60)
    GENERATE_RATE_LIMIT = _int("GENERATE_RATE_LIMIT", 5)
    GENERATE_RATE_WINDOW_SEC = _int("GENERATE_RATE_WINDOW_SEC", 3600)

    # Who may create accounts. The very first account can always be created; after that, set
    # ALLOW_REGISTRATION=0 to stop anyone else on your network from signing up.
    ALLOW_REGISTRATION = _bool("ALLOW_REGISTRATION", "1")

    # Password policy
    MIN_PASSWORD_LENGTH = 8
