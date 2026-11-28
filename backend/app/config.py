"""Central configuration. Everything comes from environment variables (.env).

Analysis thresholds live here (one place) as required by the spec.
"""
import os

from dotenv import load_dotenv

load_dotenv()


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

    # AI provider (Stage 3+)
    AI_API_KEY = os.environ.get("AI_API_KEY", "")
    AI_API_BASE_URL = os.environ.get("AI_API_BASE_URL", "https://api.openai.com/v1")
    AI_MODEL = os.environ.get("AI_MODEL", "gpt-4o-mini")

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

    # Password policy
    MIN_PASSWORD_LENGTH = 8
