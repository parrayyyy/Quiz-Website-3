"""Diagnose database problems without the browser.  Run from backend/:  python check_db.py"""
import sys

from sqlalchemy import create_engine, inspect, text

from app.config import Config  # also validates SECRET_KEY / DB_URL are set

EXPECTED = {"users", "uploads", "topics", "quizzes", "quiz_topics",
            "questions", "attempts", "attempt_answers", "revisit_items", "analyses"}

url = Config.SQLALCHEMY_DATABASE_URI
safe_url = url.split("@")[-1] if "@" in url else url
print(f"Connecting to: ...@{safe_url}")

try:
    engine = create_engine(url)
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
        print("1. Connection OK (driver:", engine.dialect.name + ")")
    tables = set(inspect(engine).get_table_names())
    missing = EXPECTED - tables
    if missing:
        print("2. PROBLEM - missing tables:", ", ".join(sorted(missing)))
        print("   Fix: for 'analyses' run migrations/stage3.sql; otherwise run schema.sql and read its output for errors.")
        sys.exit(1)
    print(f"2. All {len(EXPECTED)} tables exist.")
    with engine.connect() as conn:
        print("3. users row count:", conn.execute(text("SELECT COUNT(*) FROM users")).scalar())
    print("\nDatabase looks fine. The 500 is coming from somewhere else - run the app and paste the terminal output.")
except Exception as exc:  # show the real reason, plainly
    print("\nPROBLEM:", type(exc).__name__)
    print(str(exc)[:600])
    sys.exit(1)
