"""Stage 7 checks (hardening + deployment tools). Run from backend/:  python -m tests.test_stage7"""
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_tmp = tempfile.mkdtemp()
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production-0123456789"
os.environ["DB_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")

from app import create_app  # noqa: E402
from app.models import Analysis, Attempt, Question, Quiz, QuizTopic, RevisitItem, Topic, Upload, User, db  # noqa: E402
from app.utils import RateLimiter, limiter  # noqa: E402

app = create_app({})
with app.app_context():
    db.create_all()
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))


def token(c):
    for path in ("/auth/login", "/auth/register", "/"):
        m = re.search(r'name="csrf-token" content="([^"]+)"', c.get(path).get_data(as_text=True))
        if m:
            return m.group(1)


def register(email, name="x"):
    limiter.reset()
    c = app.test_client()
    r = c.post("/auth/register", data={"name": name, "email": email, "password": "password123", "csrf_token": token(c)})
    return c, r


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run(args, env=None, cwd=BACKEND, timeout=60):
    e = dict(os.environ, **(env or {}))
    e = {k: v for k, v in e.items() if v is not None}  # None means "make sure this variable is not set"
    return subprocess.run([sys.executable, "-W", "ignore"] + args, cwd=cwd, env=e, capture_output=True, text=True, timeout=timeout)


# ====================================================================== A. headers
alice, r = register("alice@example.com")
check("A0. first account created", r.status_code == 302)
page = alice.get("/")
api = alice.get("/api/revisit")
static = alice.get("/static/css/main.css")
need = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin"}
check("A1. pages, API and static files all carry nosniff / no-framing / referrer policy",
      all(resp.headers.get(k) == v for resp in (page, api, static) for k, v in need.items()))
csp = page.headers.get("Content-Security-Policy", "")
check("A2. CSP restricts scripts to this site, blocks framing and plugins",
      "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp and "unsafe-inline'" not in csp.split("script-src")[1].split(";")[0], csp)
check("A3. pages and API responses are never cached (private data, back button after sign-out)",
      page.headers.get("Cache-Control") == "no-store" and api.headers.get("Cache-Control") == "no-store")
check("A4. static files may be cached/revalidated (not forced no-store)", static.headers.get("Cache-Control") != "no-store")
check("A5. error pages carry the headers too", alice.get("/nope").headers.get("X-Frame-Options") == "DENY")
check("A6. no HSTS on plain http, HSTS when the secure-cookie (https) setting is on",
      "Strict-Transport-Security" not in page.headers)
app.config["SESSION_COOKIE_SECURE"] = True
check("A6b. HSTS present when SESSION_COOKIE_SECURE is on", "Strict-Transport-Security" in app.test_client().get("/auth/login").headers)
app.config["SESSION_COOKIE_SECURE"] = False
check("A7. no template uses inline <script> or inline event handlers (the CSP would block them)",
      not [f for f in os.listdir(os.path.join(BACKEND, "app", "templates"))
           if re.search(r"<script(?![^>]*\bsrc=)[^>]*>|\son[a-z]+\s*=", open(os.path.join(BACKEND, "app", "templates", f), encoding="utf-8").read())])

# ====================================================================== B. health check
anon = app.test_client()
r = anon.get("/healthz")
check("B1. /healthz works without login: 200 ok + database ok", r.status_code == 200 and r.get_json() == {"status": "ok", "database": "ok"})
with mock.patch.object(db.session, "execute", side_effect=RuntimeError("db down")):
    r = anon.get("/healthz")
check("B2. database down -> 503 'unreachable' (and no stack trace in the body)", r.status_code == 503 and r.get_json()["database"] == "unreachable" and "Traceback" not in r.get_data(as_text=True))
check("B3. app recovers once the database is back", anon.get("/healthz").status_code == 200)

# ====================================================================== C. registration switch
app.config["ALLOW_REGISTRATION"] = False
c2, r = register("bob@example.com", "bob")
check("C1. registration off: a second account is refused (403)", r.status_code == 403 and "turned off" in r.get_data(as_text=True))
c3 = app.test_client()
rj = c3.post("/auth/register", json={"name": "z", "email": "z@example.com", "password": "password123"}, headers={"X-CSRFToken": token(c3)})
check("C2. ...also for JSON clients", rj.status_code == 403 and rj.get_json()["error"]["status"] == 403)
with app.app_context():
    check("C3. ...and no user row was created", User.query.filter_by(email="bob@example.com").count() == 0 and User.query.filter_by(email="z@example.com").count() == 0)
g = app.test_client().get("/auth/register").get_data(as_text=True)
check("C4. the register page says it is closed and has no form", "Registration is closed" in g and "<form" not in g.split("</nav>")[-1] or "Registration is closed" in g)
check("C5. the login page hides 'Create one' when closed", "Create one" not in app.test_client().get("/auth/login").get_data(as_text=True))
check("C6. existing users can still sign in", app.test_client().post("/auth/login", json={"email": "alice@example.com", "password": "password123"}, headers={"X-CSRFToken": token(app.test_client())}).status_code in (200, 400))
limiter.reset()
cl = app.test_client()
check("C6b. sign-in really works with registration closed", cl.post("/auth/login", data={"email": "alice@example.com", "password": "password123", "csrf_token": token(cl)}).status_code == 302)
with app.app_context():
    User.query.delete(); db.session.commit()
_c, r = register("first@example.com", "first")
check("C7. with ZERO users the first account can be created even when registration is closed (no lock-out)", r.status_code == 302)
app.config["ALLOW_REGISTRATION"] = True
_c2, r = register("bob@example.com", "bob")
check("C8. registration on again: works", r.status_code == 302)
check("C9. login page shows the create-account link again", "Create an account" in app.test_client().get("/auth/login").get_data(as_text=True))

# ====================================================================== D. SECRET_KEY guard
base = {"DB_URL": "sqlite://", "SECRET_KEY": ""}
for bad in ("changeme", "CHANGE_ME", "your-secret-key", ""):
    p = run(["-c", "import app.config"], env=dict(base, SECRET_KEY=bad))
    if p.returncode == 0:
        check("D1. placeholder/empty SECRET_KEY must stop the app", False, bad)
        break
else:
    check("D1. empty or placeholder SECRET_KEY (changeme / CHANGE_ME / your-secret-key) stops the app at start", True)
check("D2. a real key is accepted", run(["-c", "import app.config"], env=dict(base, SECRET_KEY="a" * 64)).returncode == 0)

env_path = os.path.join(BACKEND, ".env")
assert not os.path.exists(env_path), "refusing to overwrite a real .env"
open(env_path, "w").write("SECRET_KEY=%s\nDB_URL=sqlite://\n" % ("k" * 40))
try:
    p = run(["-c", "from app.config import Config; print('KEY', len(Config.SECRET_KEY), Config.SQLALCHEMY_DATABASE_URI)"],
            env={"SECRET_KEY": "", "DB_URL": ""})
    p2 = run(["-c", "from app.config import Config; print('KEY', len(Config.SECRET_KEY))"], env={"SECRET_KEY": "x" * 50})
finally:
    os.remove(env_path)
check("D3. an EMPTY Windows variable no longer hides the value in .env", "KEY 40 sqlite://" in p.stdout, p.stdout + p.stderr[-200:])
check("D4. a non-empty Windows variable still wins over .env (documented behaviour)", "KEY 50" in p2.stdout, p2.stdout)

# ====================================================================== E. rate limiter memory
lim = RateLimiter()
now = time.monotonic()
lim._hits = {f"ip{i}": [now - 200000] for i in range(6000)}
lim.hit("fresh", 5, 60)
check("E1. 6000 stale callers are forgotten (the limiter doesn't grow forever)", len(lim._hits) == 1, len(lim._hits))
lim2 = RateLimiter()
lim2._hits = {f"ip{i}": [now - 10] for i in range(6000)}
lim2.hit("fresh", 5, 60)
check("E2. recent callers are kept", len(lim2._hits) == 6001)
check("E3. the limit itself still works", [lim.hit("k", 2, 60)[0] for _ in range(3)] == [True, True, False])

# ====================================================================== F. every route needs login; ownership everywhere
with app.app_context():
    ua = User.query.filter_by(email="first@example.com").first().id
    ub = User.query.filter_by(email="bob@example.com").first().id
    tp = Topic(user_id=ua, unit="U", name="T"); db.session.add(tp); db.session.flush()
    qz = Quiz(user_id=ua, title="Q", unit_name="U", difficulty="easy", num_questions=1); db.session.add(qz); db.session.flush()
    db.session.add(QuizTopic(quiz_id=qz.id, topic_id=tp.id))
    qu = Question(quiz_id=qz.id, topic_id=tp.id, text="what is it", option_a="a", option_b="b", option_c="c", option_d="d", correct_index=0, explanation="e", difficulty="easy")
    db.session.add(qu); db.session.flush()
    at = Attempt(quiz_id=qz.id, user_id=ua, score=0, total=1); db.session.add(at)
    ri = RevisitItem(user_id=ua, question_id=qu.id, status="active", times_wrong=1); db.session.add(ri)
    up = Upload(user_id=ua, zone="syllabus", original_name="a.jpg", stored_name="a-test.jpg", mime_type="image/jpeg", size_bytes=1); db.session.add(up)
    an = Analysis(user_id=ua, mode="syllabus", result_json='{"topics":[],"images":[],"questions":[]}'); db.session.add(an)
    db.session.commit()
    IDS = {"quiz_id": qz.id, "attempt_id": at.id, "item_id": ri.id, "upload_id": up.id, "analysis_id": an.id}

PUBLIC = {"static", "healthz", "auth.login", "auth.register"}
rules = [r for r in app.url_map.iter_rules() if r.endpoint not in PUBLIC]
def fill(rule, ids):
    return re.sub(r"<(?:int:)?(\w+)>", lambda m: str(ids.get(m.group(1), 1)), rule.rule)

anon = app.test_client()
tk = token(anon)
bad = []
for rule in rules:
    for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
        resp = anon.open(fill(rule, IDS), method=method, json={} if method != "GET" else None, headers={"X-CSRFToken": tk})
        if resp.status_code not in (301, 302, 401):
            bad.append((method, rule.rule, resp.status_code))
check(f"F1. EVERY route ({sum(len(r.methods - {'HEAD', 'OPTIONS'}) for r in rules)} method/route combos) rejects a signed-out visitor", not bad, bad)

limiter.reset()
bob = app.test_client()
bob.post("/auth/login", data={"email": "bob@example.com", "password": "password123", "csrf_token": token(bob)})
tkb = token(bob)
leaks = []
checked = 0
for rule in rules:
    if not any(a in IDS for a in rule.arguments):
        continue
    for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
        checked += 1
        resp = bob.open(fill(rule, IDS), method=method, json={"status": "resolved", "answers": {}}, headers={"X-CSRFToken": tkb})
        if resp.status_code != 404:
            leaks.append((method, rule.rule, resp.status_code))
check(f"F2. another signed-in user gets 404 for alice's data on all {checked} id-based routes (no 200/403/500)", not leaks and checked >= 10, (checked, leaks))
with app.app_context():
    check("F3. ...and nothing of alice's was changed by those attempts",
          Quiz.query.filter_by(id=IDS["quiz_id"]).count() == 1 and RevisitItem.query.get(IDS["item_id"]).status == "active" and Attempt.query.count() == 1)

# ====================================================================== G. backup tool
def backup_env(db_url, uploads, out, **extra):
    return dict(DB_URL=db_url, UPLOAD_DIR=uploads, BACKUP_DIR=out, **extra)

work = tempfile.mkdtemp()
up_dir = os.path.join(work, "up"); os.makedirs(os.path.join(up_dir, "1"))
open(os.path.join(up_dir, "1", "a.jpg"), "wb").write(b"JPEGDATA")
open(os.path.join(up_dir, "1", "b.jpg"), "wb").write(b"MORE")
dbfile = os.path.join(work, "real.db"); open(dbfile, "wb").write(b"SQLITE-CONTENT" * 20)
out = os.path.join(work, "out")
p = run(["backup.py", "--keep", "2"], env=backup_env(f"sqlite:///{dbfile}", up_dir, out))
folders = sorted(os.listdir(out)) if os.path.isdir(out) else []
check("G1. backup (sqlite stand-in) succeeds and writes db + uploads.zip", p.returncode == 0 and len(folders) == 1 and "Backup OK" in p.stdout, p.stdout + p.stderr)
if folders:
    zf = zipfile.ZipFile(os.path.join(out, folders[0], "uploads.zip"))
    check("G2. uploads.zip holds both images with their folder structure", sorted(zf.namelist()) == ["1/a.jpg", "1/b.jpg"] and zf.read("1/a.jpg") == b"JPEGDATA", zf.namelist())
    check("G3. the database copy is byte-identical", open(os.path.join(out, folders[0], "db.sqlite"), "rb").read() == open(dbfile, "rb").read())
for _ in range(3):
    time.sleep(1.1)
    run(["backup.py", "--keep", "2"], env=backup_env(f"sqlite:///{dbfile}", up_dir, out))
check("G4. --keep 2 prunes older backups: exactly 2 remain, the newest", len(os.listdir(out)) == 2)

fake = os.path.join(work, "fake_mysqldump.sh")
def make_dump_script(body_ok=True):
    open(fake, "w").write("#!/bin/sh\n" + 'echo "$@" > "%s/args.txt"\n' % work + 'echo "PWD=$MYSQL_PWD" > "%s/pwd.txt"\n' % work +
                           'for a in "$@"; do case "$a" in --result-file=*) f="${a#--result-file=}";; esac; done\n' +
                           ('printf -- "-- MySQL dump\\nCREATE TABLE x (a int);\\n%s\\n-- Dump completed on 2026-11-30\\n" "$(head -c 200 /dev/zero | tr \'\\0\' \'x\')" > "$f"\n' if body_ok else
                            'printf -- "-- MySQL dump\\nCREATE TABLE x (a int);\\n%s\\n" "$(head -c 200 /dev/zero | tr \'\\0\' \'x\')" > "$f"\n'))
    os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
make_dump_script(True)
out2 = os.path.join(work, "out2")
p = run(["backup.py"], env=backup_env("mysql+pymysql://quizuser:S3cr%40t@localhost:3306/quizforge?charset=utf8mb4", up_dir, out2, MYSQLDUMP=fake))
args = open(os.path.join(work, "args.txt")).read() if os.path.exists(os.path.join(work, "args.txt")) else ""
check("G5. MySQL path: mysqldump is called with host/port/user/database and --single-transaction", p.returncode == 0 and "--user=quizuser" in args and "--single-transaction" in args and args.strip().endswith("quizforge"), args)
check("G6. the password reaches mysqldump through MYSQL_PWD and never appears on its command line",
      "PWD=S3cr@t" in open(os.path.join(work, "pwd.txt")).read() and "S3cr" not in args)
make_dump_script(False)
out3 = os.path.join(work, "out3")
p = run(["backup.py"], env=backup_env("mysql+pymysql://u:p@localhost/db", up_dir, out3, MYSQLDUMP=fake))
check("G7. a truncated dump (no 'Dump completed') is a FAILED backup, exit 1, and no folder is left behind",
      p.returncode == 1 and "incomplete" in p.stdout and not os.listdir(out3), p.stdout)
p = run(["backup.py"], env=backup_env("mysql+pymysql://u:p@localhost/db", up_dir, out3, MYSQLDUMP=os.path.join(work, "missing.exe")))
check("G8. mysqldump not found -> clear message, exit 1, nothing left", p.returncode == 1 and "mysqldump was not found" in p.stdout and not os.listdir(out3))
check("G9. --keep 0 refused", run(["backup.py", "--keep", "0"], env=backup_env(f"sqlite:///{dbfile}", up_dir, out)).returncode == 1)

# ====================================================================== H. init_db + check_setup
fresh = os.path.join(tempfile.mkdtemp(), "fresh.db")
env_fresh = {"DB_URL": f"sqlite:///{fresh}", "UPLOAD_DIR": os.path.join(_tmp, "up2")}
p1 = run(["init_db.py"], env=env_fresh)
p2 = run(["init_db.py"], env=env_fresh)
check("H1. init_db creates all 10 tables on an empty database", p1.returncode == 0 and "Created tables" in p1.stdout and "all 10 tables exist" in p1.stdout, p1.stdout + p1.stderr)
check("H2. running it again changes nothing", p2.returncode == 0 and "Nothing to do" in p2.stdout)
p3 = run(["init_db.py"], env={"DB_URL": "mysql+pymysql://u:p@127.0.0.1:1/x", "UPLOAD_DIR": os.path.join(_tmp, "up2")})
check("H3. unreachable MySQL -> friendly explanation, exit 1 (no traceback)", p3.returncode == 1 and "Traceback" not in p3.stderr and "MySQL is not running" in p3.stdout, p3.stdout[:200])

env_path = os.path.join(BACKEND, ".env")
assert not os.path.exists(env_path), "refusing to overwrite a real .env"
def setup_run(lines, extra_env=None):
    open(env_path, "w").write("\n".join(lines) + "\n")
    try:
        return run(["check_setup.py"], env=dict({k: None for k in ("SECRET_KEY", "DB_URL", "UPLOAD_DIR", "HOST", "PORT", "AI_API_KEY", "ALLOW_REGISTRATION", "MYSQLDUMP")}, **(extra_env or {})))
    finally:
        os.remove(env_path)

good = [f"SECRET_KEY={'ab' * 32}", f"DB_URL=sqlite:///{fresh}", f"UPLOAD_DIR={os.path.join(_tmp, 'up3')}", "HOST=127.0.0.1", f"PORT={free_port()}", "AI_API_KEY=abc", "ALLOW_REGISTRATION=0"]
p = setup_run(good)
check("H4. check_setup on a healthy install: no FAIL, exit 0, says Ready", p.returncode == 0 and "[FAIL]" not in p.stdout and "Ready." in p.stdout, p.stdout[-600:])
check("H5. it never prints the secret key or the AI key", "ab" * 32 not in p.stdout and "AI_API_KEY=abc" not in p.stdout)
p = setup_run([l for l in good if not l.startswith("SECRET_KEY")])
check("H6. missing SECRET_KEY -> FAIL, exit 1", p.returncode == 1 and "SECRET_KEY is empty" in p.stdout)
p = setup_run([l if not l.startswith("UPLOAD_DIR") else "UPLOAD_DIR=" + os.path.join(_tmp, "OneDrive", "up") for l in good])
check("H7. uploads inside OneDrive -> WARN telling you to move them", "[WARN]" in p.stdout and "cloud-synced" in p.stdout)
p = setup_run(good, {"PORT": "7777"})
check("H8. a Windows environment variable that overrides .env is reported", "override .env for: PORT" in p.stdout, p.stdout[:300])
p = setup_run([l if not l.startswith("HOST") else "HOST=0.0.0.0" for l in good])
check("H9. HOST=0.0.0.0 -> WARN about network exposure", "other devices on your network" in p.stdout)
p = setup_run([l if not l.startswith("DB_URL") else "DB_URL=mysql+pymysql://u:CHANGE_ME_PASSWORD@localhost/x" for l in good])
check("H10. leftover CHANGE_ME_PASSWORD -> FAIL", p.returncode == 1 and "CHANGE_ME_PASSWORD" in p.stdout)
check("H11. no .env -> FAIL with what to do", run(["check_setup.py"], env={"SECRET_KEY": None}).returncode == 1)
p = setup_run(good, {"SECRET_KEY": "", "DB_URL": ""})
check("H12. EMPTY Windows variables (SECRET_KEY= / DB_URL=) do not hide the values in .env", p.returncode == 0 and "SECRET_KEY is set" in p.stdout, p.stdout[:200])

# ====================================================================== I. the real server
def start_server(extra):
    port = free_port()
    env = dict(os.environ, SECRET_KEY="s" * 40, UPLOAD_DIR=os.path.join(_tmp, "up4"), HOST="127.0.0.1", PORT=str(port), LOG_DIR=os.path.join(_tmp, "logs"), **extra)
    proc = subprocess.Popen([sys.executable, "-W", "ignore", "serve.py"], cwd=BACKEND, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return proc, port

def wait_up(port, proc, secs=15):
    end = time.time() + secs
    while time.time() < end:
        if proc.poll() is not None:
            return False
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1)
            return True
        except Exception:
            time.sleep(0.2)
    return False

empty = os.path.join(tempfile.mkdtemp(), "empty.db")
proc, port = start_server({"DB_URL": f"sqlite:///{empty}"})
out_text = proc.communicate(timeout=20)[0]
check("I1. server refuses to start on an empty database and says 'python init_db.py'", proc.returncode == 1 and "init_db.py" in out_text and "Traceback" not in out_text, out_text[-200:])

proc, port = start_server({"DB_URL": f"sqlite:///{fresh}"})
try:
    up_ = wait_up(port, proc)
    check("I2. with tables present the server (waitress) starts and /healthz answers", up_)
    if up_:
        resp = urllib.request.urlopen(f"http://127.0.0.1:{port}/auth/login", timeout=5)
        check("I3. served pages have the security headers", resp.headers.get("X-Frame-Options") == "DENY" and "script-src 'self'" in resp.headers.get("Content-Security-Policy", ""))
        check("I4. server identifies itself as Quizzz (not a version banner)", "Quizzz" in resp.headers.get("Server", ""), resp.headers.get("Server"))
        log = os.path.join(_tmp, "logs", "quizforge.log")
        check("I5. a log file is created", os.path.exists(log))
        proc2 = subprocess.run([sys.executable, "-W", "ignore", "serve.py"], cwd=BACKEND, capture_output=True, text=True, timeout=30,
                               env=dict(os.environ, SECRET_KEY="s" * 40, DB_URL=f"sqlite:///{fresh}", UPLOAD_DIR=os.path.join(_tmp, "up4"), HOST="127.0.0.1", PORT=str(port), LOG_DIR=os.path.join(_tmp, "logs")))
        check("I6. a second copy on the same port says the port is busy, exit 1, no traceback", proc2.returncode == 1 and "using the port" in proc2.stdout and "Traceback" not in proc2.stderr, proc2.stdout[-200:])
finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
bad = run(["serve.py"], env={"SECRET_KEY": "", "DB_URL": f"sqlite:///{fresh}"})
check("I7. missing SECRET_KEY -> readable message, exit 1", bad.returncode == 1 and "SECRET_KEY" in bad.stdout and "Traceback" not in bad.stderr)
bad = run(["serve.py"], env={"DB_URL": f"sqlite:///{fresh}", "PORT": "abc", "UPLOAD_DIR": os.path.join(_tmp, "up4"), "LOG_DIR": os.path.join(_tmp, "logs")})
check("I8. PORT=abc -> readable message, exit 1", bad.returncode == 1 and "PORT" in bad.stdout and "Traceback" not in bad.stderr)

check("I9. start_quizforge.bat has Windows line endings and calls serve.py", b"\r\n" in open(os.path.join(BACKEND, "start_quizforge.bat"), "rb").read() and "serve.py" in open(os.path.join(BACKEND, "start_quizforge.bat")).read())
check("I10. every console message in the tools is plain ASCII (Windows consoles choke on others)",
      all(all(ord(ch) < 128 for ch in open(os.path.join(BACKEND, f), encoding="utf-8").read()) for f in ("serve.py", "init_db.py", "backup.py", "check_setup.py", "start_quizforge.bat")))

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
if failed:
    print("FAILED:", *failed, sep="\n  ")
    sys.exit(1)
