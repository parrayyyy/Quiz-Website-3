"""One-command checklist of your installation:   python check_setup.py

Prints [OK] / [WARN] / [FAIL] for everything Quizzz needs. It never changes anything and never prints your
secrets. Fix every [FAIL] before starting the site; read the [WARN] lines.
"""
import glob
import importlib
import os
import shutil
import socket
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
results = {"OK": 0, "WARN": 0, "FAIL": 0}


def say(level: str, msg: str, hint: str = "") -> None:
    results[level] += 1
    print("[%s] %s" % (level.ljust(4), msg))
    if hint:
        print("       -> %s" % hint)


def main() -> int:
    print("Quizzz setup check  (folder: %s)\n" % HERE)

    # ---- Python and packages
    if sys.version_info >= (3, 10):
        say("OK", "Python %d.%d" % sys.version_info[:2])
    else:
        say("FAIL", "Python %d.%d is too old" % sys.version_info[:2], "Install Python 3.10 or newer.")
    for mod, pkg in [("flask", "Flask"), ("flask_sqlalchemy", "Flask-SQLAlchemy"), ("flask_wtf", "Flask-WTF"), ("pymysql", "PyMySQL"),
                     ("cryptography", "cryptography"), ("PIL", "Pillow"), ("requests", "requests"), ("dotenv", "python-dotenv"),
                     ("waitress", "waitress")]:
        try:
            importlib.import_module(mod)
        except ImportError:
            say("FAIL", "package %s is not installed" % pkg, "Run:  pip install -r requirements.txt")
    if results["FAIL"]:
        print("\nInstall the missing packages first, then run this again.")
        return 1

    from dotenv import dotenv_values, load_dotenv

    # ---- .env
    env_path = os.path.join(HERE, ".env")
    if not os.path.exists(env_path):
        say("FAIL", ".env file not found in this folder", "Copy .env.example to .env and fill it in.")
        return 1
    say("OK", ".env found")
    file_vals = dotenv_values(env_path)
    shadow = [k for k, v in file_vals.items() if k in os.environ and os.environ[k] != v and v is not None]
    if shadow:
        say("WARN", "Windows environment variables override .env for: %s" % ", ".join(sorted(shadow)),
            "The program uses the Windows value, not the file. Remove the variable (System Properties -> Environment Variables) or make them match.")
    for k in [k for k, v in os.environ.items() if v == "" and k in file_vals]:
        del os.environ[k]  # an EMPTY Windows variable would otherwise hide the real value in .env
    load_dotenv(env_path)
    env = os.environ.get

    # ---- secrets
    key = (env("SECRET_KEY") or "").strip()
    if not key:
        say("FAIL", "SECRET_KEY is empty", 'python -c "import secrets; print(secrets.token_hex(32))"  -> paste into .env')
    elif key.lower() in ("changeme", "change_me", "change-me", "your-secret-key", "secret"):
        say("FAIL", "SECRET_KEY is a placeholder")
    elif len(key) < 32:
        say("WARN", "SECRET_KEY is short (%d characters)" % len(key), "Use 64 random hex characters (command above).")
    else:
        say("OK", "SECRET_KEY is set (%d characters)" % len(key))

    # ---- database
    url = (env("DB_URL") or "").strip()
    if not url:
        say("FAIL", "DB_URL is empty")
    else:
        if not url.startswith("mysql+pymysql://"):
            say("WARN", "DB_URL does not start with mysql+pymysql://", "That is the form this project was built for.")
        if "CHANGE_ME" in url:
            say("FAIL", "DB_URL still contains CHANGE_ME_PASSWORD")
        else:
            try:
                from sqlalchemy import create_engine, inspect
                from app.models import db
                import app.models  # noqa: F401  (registers all tables)
                engine = create_engine(url, pool_pre_ping=True)
                tables = set(inspect(engine).get_table_names())
                say("OK", "connected to the database")
                missing = sorted(set(db.metadata.tables) - tables)
                if missing:
                    say("FAIL", "missing tables: %s" % ", ".join(missing), "Run:  python init_db.py")
                else:
                    say("OK", "all %d tables exist" % len(db.metadata.tables))
            except Exception as exc:  # noqa: BLE001
                msg = str(exc).splitlines()[0][:160]
                hint = "Is MySQL running? Do user, password and database name in DB_URL match?"
                if "1045" in str(exc):
                    hint = "MySQL rejected the user/password. Fix .env or run ALTER USER ... IDENTIFIED BY ... in MySQL."
                if "1049" in str(exc):
                    hint = "Database does not exist: CREATE DATABASE quizforge CHARACTER SET utf8mb4;"
                say("FAIL", "cannot use the database: %s" % msg, hint)

    # ---- uploads
    up = env("UPLOAD_DIR", "uploads")
    up = up if os.path.isabs(up) else os.path.join(HERE, up)
    try:
        os.makedirs(up, exist_ok=True)
        probe = os.path.join(up, ".write-test")
        with open(probe, "w") as fh:
            fh.write("x")
        os.remove(probe)
        say("OK", "uploads folder is writable: %s" % up)
    except OSError as exc:
        say("FAIL", "cannot write to the uploads folder %s: %s" % (up, exc))
    low = up.lower()
    if any(w in low for w in ("onedrive", "dropbox", "google drive", "icloud")):
        say("WARN", "uploads are inside a cloud-synced folder", "Your students' photos would be copied to the cloud and files can be locked while syncing. "
            "Set UPLOAD_DIR=C:\\quizforge-data\\uploads in .env (create the folder) and move the old files there.")
    if any(w in HERE.lower() for w in ("onedrive", "dropbox", "google drive")):
        say("WARN", "the whole project is inside a cloud-synced folder", ".env (with your API key) gets synced too. Consider moving the project to C:\\quizforge.")
    try:
        free_gb = shutil.disk_usage(up if os.path.isdir(up) else HERE).free / 1e9
        say("OK" if free_gb >= 1 else "WARN", "%.1f GB free disk space" % free_gb)
    except OSError:
        pass

    # ---- AI
    if (env("AI_API_KEY") or "").strip():
        say("OK", "AI key is set; model %s at %s" % (env("AI_MODEL", "?"), env("AI_API_BASE_URL", "?")), "Test it for real with:  python check_ai.py")
    else:
        say("WARN", "AI_API_KEY is empty", "The site starts, but Analyze and Generate will say the AI is not configured.")

    # ---- network / exposure
    host, port = (env("HOST") or "127.0.0.1").strip(), int(env("PORT") or 5001)
    if host in ("0.0.0.0", "::"):
        say("WARN", "HOST=%s: other devices on your network can reach the site" % host,
            "That is plain HTTP. Only do this on a network you trust, and set ALLOW_REGISTRATION=0 after creating the accounts you need.")
    else:
        say("OK", "only this PC can reach the site (HOST=%s)" % host)
    if (env("ALLOW_REGISTRATION") or "1").strip().lower() in ("1", "true", "yes", "on"):
        say("OK" if host == "127.0.0.1" else "WARN", "registration is open (ALLOW_REGISTRATION=1)",
            "" if host == "127.0.0.1" else "Anyone who can reach the site can create an account.")
    else:
        say("OK", "registration is closed (ALLOW_REGISTRATION=0); the first account can always be created")
    probe = socket.socket()
    try:
        probe.bind((host if host != "::" else "0.0.0.0", port))
        say("OK", "port %d is free" % port)
    except OSError:
        say("WARN", "port %d is already in use" % port, "Either Quizzz is already running (fine), or pick another PORT in .env.")
    finally:
        probe.close()

    # ---- backup tool
    tool = (env("MYSQLDUMP") or "").strip() or shutil.which("mysqldump") or next(
        iter(sorted(glob.glob(r"C:\Program Files\MySQL\MySQL Server *\bin\mysqldump.exe"))[-1:]), None)
    if tool:
        say("OK", "mysqldump found (backups will work): %s" % tool)
    else:
        say("WARN", "mysqldump not found", "python backup.py needs it. Set MYSQLDUMP=C:\\...\\mysqldump.exe in .env (it is in MySQL's bin folder).")

    print("\nResult: %d ok, %d warning(s), %d failure(s)." % (results["OK"], results["WARN"], results["FAIL"]))
    if results["FAIL"]:
        print("Fix the [FAIL] lines above, then run this again.")
        return 1
    print("Ready. Start the site with:  python serve.py   (or double-click start_quizforge.bat)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
