"""Stage 1 checks. Run from backend/:  python -m tests.test_stage1
Uses a throwaway SQLite file (the app logic is DB-agnostic); MySQL itself is NOT exercised here.
"""
import os
import re
import sys
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["DB_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")

from app import create_app  # noqa: E402
from app.models import Topic, User, db  # noqa: E402
from app.utils import get_owned_or_404, limiter, login_required  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))


def token(client, path="/auth/login"):
    html = client.get(path).get_data(as_text=True)
    m = re.search(r'name="csrf-token" content="([^"]+)"', html)
    return m.group(1)


app = create_app()
with app.app_context():
    db.create_all()

# dummy route proving ownership checks (user B must not read user A's topic)
@app.route("/api/_test/topic/<int:tid>")
@login_required
def _topic(tid):
    t = get_owned_or_404(Topic, tid)
    return {"id": t.id, "name": t.name}


def new_client():
    return app.test_client()


# 1. app starts
check("1. app starts, blueprints registered", {"auth", "dashboard"} <= set(app.blueprints))

# 2. register / logout / login / wrong password
limiter.reset()
c = new_client()
r = c.post("/auth/register", data={"name": "Alice", "email": "alice@example.com",
           "password": "password123", "csrf_token": token(c, "/auth/register")})
check("2a. register redirects to dashboard", r.status_code == 302 and r.headers["Location"] == "/", r.headers.get("Location"))
r = c.get("/")
check("2b. dashboard loads when logged in", r.status_code == 200 and b"Welcome, Alice" in r.data)
r = c.post("/auth/logout", data={"csrf_token": token(c, "/")})
check("2c. logout redirects to login", r.status_code == 302 and "/auth/login" in r.headers["Location"])
r = c.post("/auth/login", data={"email": "alice@example.com", "password": "password123", "csrf_token": token(c)})
check("2d. login with correct password", r.status_code == 302)
c.post("/auth/logout", data={"csrf_token": token(c, "/")})
r = c.post("/auth/login", data={"email": "alice@example.com", "password": "WRONG-pass", "csrf_token": token(c)})
msg_wrong_pw = re.search(r'role="alert">([^<]+)<', r.get_data(as_text=True))
r2 = c.post("/auth/login", data={"email": "nobody@example.com", "password": "WRONG-pass", "csrf_token": token(c)})
msg_wrong_email = re.search(r'role="alert">([^<]+)<', r2.get_data(as_text=True))
check("2e. wrong password -> 401 generic message", r.status_code == 401 and msg_wrong_pw, msg_wrong_pw.group(1) if msg_wrong_pw else "")
check("2f. wrong email gives identical message (no enumeration)",
      r2.status_code == 401 and msg_wrong_email and msg_wrong_pw.group(1) == msg_wrong_email.group(1))

# 3. duplicate email, weak password
limiter.reset()
c = new_client()
r = c.post("/auth/register", data={"name": "Alice2", "email": "ALICE@example.com",
           "password": "password123", "csrf_token": token(c, "/auth/register")})
check("3a. duplicate email (case-insensitive) -> 409", r.status_code == 409 and b"already exists" in r.data)
r = c.post("/auth/register", data={"name": "Bob", "email": "bob@example.com",
           "password": "short", "csrf_token": token(c, "/auth/register")})
check("3b. weak password -> 400 with clear message", r.status_code == 400 and b"at least 8" in r.data)
r = c.post("/auth/register", headers={"X-CSRFToken": token(c, "/auth/register")},
           json={"name": "Bob", "email": "bob@example.com", "password": "short"})
check("3c. JSON error body shape", r.status_code == 400 and r.get_json()["error"]["status"] == 400, str(r.get_json()))

# 4. logged-out redirect
c = new_client()
r = c.get("/")
check("4. GET / logged out -> redirect to login with next", r.status_code == 302 and "/auth/login" in r.headers["Location"], r.headers["Location"])
r = c.get("/api/quizzes")
check("4b. API path logged out -> JSON 404 (route not built yet) not HTML traceback", r.is_json and r.status_code in (401, 404))

# 5. password is hashed
with app.app_context():
    u = User.query.filter_by(email="alice@example.com").first()
    check("5. password column is a hash", u.password_hash.startswith(("scrypt:", "pbkdf2:")) and "password123" not in u.password_hash, u.password_hash[:30] + "...")

# 6. styled 404
r = new_client().get("/does-not-exist")
check("6. unknown URL -> styled 404 page", r.status_code == 404 and b"find that page" in r.data and b"<h1>" in r.data and b"Traceback" not in r.data)

# 7. CSRF
limiter.reset()
strict = create_app({"WTF_CSRF_ENABLED": True})
sc = strict.test_client()
r = sc.post("/auth/login", data={"email": "alice@example.com", "password": "password123"})
check("7a. POST without CSRF token rejected (400)", r.status_code == 400 and b"CSRF token missing or invalid" in r.data)
r = sc.post("/auth/login", headers={"Accept": "application/json"}, json={"email": "a@b.co", "password": "x"})
check("7b. CSRF failure on API returns JSON message", r.status_code == 400 and r.is_json and "CSRF" in r.get_json()["error"]["message"], str(r.get_json()))

# 8. ownership: user B cannot read user A's topic
limiter.reset()
with app.app_context():
    a = User.query.filter_by(email="alice@example.com").first()
    t = Topic(user_id=a.id, unit="U1", name="Trees")
    db.session.add(t)
    from werkzeug.security import generate_password_hash
    db.session.add(User(name="Bob", email="bob@example.com", password_hash=generate_password_hash("password123")))
    db.session.commit()
    tid = t.id
ca, cb = new_client(), new_client()
ca.post("/auth/login", data={"email": "alice@example.com", "password": "password123", "csrf_token": token(ca)})
cb.post("/auth/login", data={"email": "bob@example.com", "password": "password123", "csrf_token": token(cb)})
ra, rb = ca.get(f"/api/_test/topic/{tid}"), cb.get(f"/api/_test/topic/{tid}")
check("8a. owner (Alice) can read her topic", ra.status_code == 200)
check("8b. other user (Bob) gets 404 for Alice's topic", rb.status_code == 404, f"status={rb.status_code}")

# extra hardening checks
limiter.reset()
c = new_client()
r = c.post("/auth/login", data={"email": "alice@example.com", "password": "password123", "next": "https://evil.com", "csrf_token": token(c)})
check("9a. open redirect blocked (external next ignored)", r.headers["Location"] == "/", r.headers["Location"])
c = new_client()
r = c.post("/auth/login", data={"email": "alice@example.com", "password": "password123", "next": "//evil.com", "csrf_token": token(c)})
check("9b. protocol-relative next ignored", r.headers["Location"] == "/", r.headers["Location"])
c = new_client()
r = c.post("/auth/login", data={"email": "alice@example.com", "password": "password123", "next": "/upload", "csrf_token": token(c)})
check("9c. safe relative next honoured", r.headers["Location"] == "/upload")

limiter.reset()
c = new_client()
codes = [c.post("/auth/login", data={"email": "x@y.zz", "password": "bad", "csrf_token": token(c)}).status_code for _ in range(7)]
check("10. login rate limit kicks in (429 after 5)", codes[:5] == [401] * 5 and codes[5] == 429, str(codes))

limiter.reset()
c = new_client()
c.post("/auth/login", data={"email": "alice@example.com", "password": "password123", "csrf_token": token(c)})
with app.app_context():
    User.query.filter_by(email="alice@example.com").delete()
    db.session.commit()
r = c.get("/")
check("11. deleted user with live cookie -> clean redirect, no crash", r.status_code == 302 and "/auth/login" in r.headers["Location"])

# SECRET_KEY must be mandatory
import subprocess  # noqa: E402
env = {k: v for k, v in os.environ.items() if k != "SECRET_KEY"}
env["PYTHONPATH"] = os.getcwd()
p = subprocess.run([sys.executable, "-c", "import os; os.environ.pop('SECRET_KEY', None); from app import create_app; create_app()"],
                   capture_output=True, text=True, env=env, cwd=os.getcwd())
check("12. app refuses to start without SECRET_KEY", p.returncode != 0 and "SECRET_KEY is not set" in p.stderr)

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
sys.exit(1 if failed else 0)
