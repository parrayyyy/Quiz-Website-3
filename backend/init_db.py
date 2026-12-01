"""Create any missing database tables from the app's models:   python init_db.py

Safe to run any time (it only creates tables that don't exist; it never changes or deletes data).
This replaces running schema.sql / migrations by hand. The database itself and the MySQL user must
already exist; see README step 3.
"""
import sys

from sqlalchemy import inspect

try:
    from app import create_app
    from app.models import db
except RuntimeError as exc:
    sys.exit("Setup problem: %s" % exc)


def main() -> int:
    app = create_app()
    with app.app_context():
        try:
            before = set(inspect(db.engine).get_table_names())
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            print("Could not connect to the database:\n  %s\n" % msg.splitlines()[0][:300])
            if "1045" in msg:
                print("MySQL rejected the user/password in DB_URL. Fix the password in .env, or reset it:\n"
                      "  ALTER USER 'quizuser'@'localhost' IDENTIFIED BY 'your-password';")
            elif "1049" in msg:
                print("That database does not exist. In the MySQL shell run:\n"
                      "  CREATE DATABASE quizforge CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n"
                      "  GRANT ALL PRIVILEGES ON quizforge.* TO 'quizuser'@'localhost';")
            elif "2003" in msg or "refused" in msg.lower():
                print("MySQL is not running. Windows: press Win+R, type services.msc, start 'MySQL80' (or similar).")
            return 1
        db.create_all()
        after = set(inspect(db.engine).get_table_names())
        created = sorted(after - before)
        expected = set(db.metadata.tables)
        missing = sorted(expected - after)
        if created:
            print("Created tables: %s" % ", ".join(created))
        else:
            print("Nothing to do: all tables already exist.")
        if missing:
            print("STILL MISSING: %s" % ", ".join(missing))
            return 1
        print("OK: all %d tables exist." % len(expected))
    return 0


if __name__ == "__main__":
    sys.exit(main())
