"""Back up the database and the uploaded images:   python backup.py [--keep 14] [--out backups]

Creates  <out>/<date-time>/db.sql  and  uploads.zip, then deletes the oldest backups beyond --keep.
Needs MySQL's `mysqldump` (installed with MySQL). If it isn't found, set MYSQLDUMP in .env to its full path.
Your .env (API key, secret key) is deliberately NOT included; keep that somewhere safe yourself.
"""
import argparse
import datetime as dt
import glob
import os
import shutil
import subprocess
import sys
import zipfile

from dotenv import load_dotenv
from sqlalchemy.engine import make_url

HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, ".env"))


def find_mysqldump() -> str | None:
    explicit = os.environ.get("MYSQLDUMP", "").strip().strip('"')
    if explicit:
        return explicit if os.path.exists(explicit) else None
    found = shutil.which("mysqldump")
    if found:
        return found
    for pattern in (r"C:\Program Files\MySQL\MySQL Server *\bin\mysqldump.exe",
                    r"C:\Program Files (x86)\MySQL\MySQL Server *\bin\mysqldump.exe",
                    r"C:\xampp\mysql\bin\mysqldump.exe", r"C:\wamp64\bin\mysql\mysql*\bin\mysqldump.exe"):
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[-1]
    return None


def dump_database(url, target: str) -> None:
    backend = url.get_backend_name()
    if backend == "sqlite":  # only used for testing
        shutil.copyfile(url.database, target)
        return
    tool = find_mysqldump()
    if not tool:
        raise RuntimeError("mysqldump was not found. Add MySQL's bin folder to PATH, or set MYSQLDUMP=C:\\full\\path\\mysqldump.exe in .env")
    cmd = [tool, "--host=%s" % (url.host or "localhost"), "--port=%s" % (url.port or 3306), "--user=%s" % url.username,
           "--single-transaction", "--routines", "--default-character-set=utf8mb4", "--result-file=%s" % target, url.database]
    env = dict(os.environ, MYSQL_PWD=url.password or "")  # password via environment, not visible in the process list
    done = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError("mysqldump failed: %s" % (done.stderr.strip() or done.stdout.strip())[:400])
    if not os.path.exists(target) or os.path.getsize(target) < 100:
        raise RuntimeError("mysqldump produced an empty file.")
    with open(target, "rb") as fh:
        fh.seek(max(0, os.path.getsize(target) - 400))
        if b"Dump completed" not in fh.read():
            raise RuntimeError("The dump looks incomplete (no 'Dump completed' line at the end).")


def zip_uploads(src: str, target: str) -> int:
    count = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as zf:  # JPEGs don't compress further
        for root, _dirs, files in os.walk(src):
            for name in files:
                full = os.path.join(root, name)
                zf.write(full, os.path.relpath(full, src))
                count += 1
    return count


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", type=int, default=int(os.environ.get("BACKUP_KEEP", "14")), help="how many backups to keep (default 14)")
    ap.add_argument("--out", default=os.environ.get("BACKUP_DIR", "backups"), help="where to put backups (default backups/)")
    args = ap.parse_args()
    if args.keep < 1:
        print("--keep must be at least 1")
        return 1

    db_url = os.environ.get("DB_URL", "").strip()
    if not db_url:
        print("DB_URL is not set in .env")
        return 1
    out_root = args.out if os.path.isabs(args.out) else os.path.join(HERE, args.out)
    upload_dir = os.environ.get("UPLOAD_DIR", "uploads")
    upload_dir = upload_dir if os.path.isabs(upload_dir) else os.path.join(HERE, upload_dir)

    folder = os.path.join(out_root, dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(folder)
    try:
        url = make_url(db_url)
        dump_database(url, os.path.join(folder, "db.sql" if url.get_backend_name() != "sqlite" else "db.sqlite"))
        n = zip_uploads(upload_dir, os.path.join(folder, "uploads.zip")) if os.path.isdir(upload_dir) else 0
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(folder, ignore_errors=True)  # never leave a half-written backup that looks real
        print("BACKUP FAILED: %s" % exc)
        return 1

    old = sorted(d for d in os.listdir(out_root) if os.path.isdir(os.path.join(out_root, d)))
    for d in old[:-args.keep]:
        shutil.rmtree(os.path.join(out_root, d), ignore_errors=True)
    print("Backup OK: %s  (database + %d image files). Keeping the newest %d." % (folder, n, args.keep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
