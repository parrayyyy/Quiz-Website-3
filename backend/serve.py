"""Run Quizzz for real use:   python serve.py

Uses waitress (works on Windows, Linux and macOS). Do NOT use run.py for daily use: that is Flask's
development server. Settings come from .env:  HOST (default 127.0.0.1 = only this PC),
PORT (default 5001), THREADS (default 8), LOG_DIR (default logs).
"""
import logging
import logging.handlers
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def setup_file_logging() -> str:
    """Keep a log file so problems can be looked at after the window is closed. Rotates at 2 MB, keeps 5."""
    log_dir = os.environ.get("LOG_DIR", "logs")
    if not os.path.isabs(log_dir):
        log_dir = os.path.join(HERE, log_dir)
    os.makedirs(log_dir, exist_ok=True)
    path = os.path.join(log_dir, "quizforge.log")
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    logging.getLogger("waitress").setLevel(logging.INFO)
    return path


def database_problem(app):
    """Return a human message if the database is unreachable or tables are missing, else None."""
    from sqlalchemy import inspect

    from app.models import db
    with app.app_context():
        try:
            tables = set(inspect(db.engine).get_table_names())
        except Exception as exc:  # noqa: BLE001 - we want to show the reason, whatever it is
            return ("Cannot reach the database: %s\n  - Is MySQL running? (Windows: Services -> MySQL80 -> Start)\n"
                    "  - Do DB_URL's user, password and database name in .env match MySQL?\n"
                    "  Run  python check_setup.py  for a full checklist." % str(exc).splitlines()[0][:200])
        missing = sorted(set(db.metadata.tables) - tables)
        if missing:
            return "Database tables are missing: %s\n  Run:  python init_db.py" % ", ".join(missing)
    return None


def main() -> int:
    log_path = setup_file_logging()
    try:
        from app import create_app
        app = create_app()
    except RuntimeError as exc:  # e.g. SECRET_KEY / DB_URL not set
        print("\nCannot start: %s" % exc)
        return 1
    problem = database_problem(app)
    if problem:
        print("\nCannot start. " + problem)
        return 1

    host = os.environ.get("HOST", "127.0.0.1").strip()
    try:
        port, threads = int(os.environ.get("PORT", "5001")), int(os.environ.get("THREADS", "8"))
    except ValueError:
        print("\nCannot start: PORT and THREADS in .env must be numbers.")
        return 1
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    print("\nQuizzz is running.  Open:  http://%s:%d" % (shown, port))
    if host in ("0.0.0.0", "::"):
        print("  (also reachable from other devices on your network at http://<this-PC's-IP>:%d)" % port)
    print("Log file: %s\nPress Ctrl+C to stop.\n" % log_path)

    from waitress import serve
    try:
        serve(app, host=host, port=port, threads=threads, ident="Quizzz",
              channel_timeout=900,  # AI analysis can take minutes; don't drop the connection meanwhile
              max_request_body_size=app.config["MAX_CONTENT_LENGTH"] + 1024 * 1024)
    except OSError as exc:
        print("\nCannot listen on %s:%d - %s\n  Another program (maybe an old Quizzz window) is probably using the port.\n"
              "  Close it, or set a different PORT in .env." % (host, port, exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
