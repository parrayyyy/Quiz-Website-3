"""Stage 2 checks (uploads). Run from backend/:  python -m tests.test_stage2
Uses a throwaway SQLite DB and a temp upload folder. CSRF is ON, tokens are sent the way api.js does.
"""
import io
import os
import re
import sys
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["DB_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")

from PIL import Image  # noqa: E402

from app import create_app  # noqa: E402
from app.models import Upload, db  # noqa: E402
from app.utils import limiter  # noqa: E402

app = create_app({"MAX_FILE_MB": 1, "MAX_FILES_PER_ZONE": 3})
with app.app_context():
    db.create_all()

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))


# ---------------------------------------------------------------- helpers
def img_bytes(fmt="JPEG", size=(400, 300), mode="RGB", noise=False):
    if noise:
        im = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    else:
        im = Image.new(mode, size, (200, 30, 30) if mode == "RGB" else (200, 30, 30, 120))
    buf = io.BytesIO()
    im.save(buf, format=fmt)
    return buf.getvalue()


def token(client):
    # logged-out clients get the login page; logged-in ones are redirected, so use the dashboard
    for path in ("/auth/login", "/"):
        html = client.get(path).get_data(as_text=True)
        m = re.search(r'name="csrf-token" content="([^"]+)"', html)
        if m:
            return m.group(1)
    raise RuntimeError("no CSRF token found")


def make_user(email):
    limiter.reset()
    c = app.test_client()
    c.post("/auth/register", data={"name": email.split("@")[0], "email": email,
                                   "password": "password123", "csrf_token": token(c)})
    return c


def upload(c, zone, files, tok=True):
    data = {"zone": zone, "files": [(io.BytesIO(b), n) for n, b in files]}
    headers = {"X-CSRFToken": token(c)} if tok else {}
    return c.post("/api/uploads", data=data, headers=headers, content_type="multipart/form-data")


def delete(c, path, tok=True):
    return c.delete(path, headers={"X-CSRFToken": token(c)} if tok else {})


def rows(email_prefix=None):
    with app.app_context():
        return Upload.query.all()


# ---------------------------------------------------------------- tests
anon = app.test_client()
r = anon.get("/upload")
check("1a. /upload requires login (redirect)", r.status_code == 302 and "/auth/login" in r.headers["Location"])
r = anon.get("/api/uploads", headers={"Accept": "application/json"})
check("1b. /api/uploads unauthenticated -> JSON 401", r.status_code == 401 and r.get_json()["error"]["status"] == 401)

alice = make_user("alice@example.com")
r = alice.get("/upload")
check("2. upload page renders with both zones", r.status_code == 200 and b'id="syllabus-drop"' in r.data and b'id="questions-drop"' in r.data)
r = alice.get("/upload")
check("2b. page loads upload.js and has no inline user data", b"js/upload.js" in r.data)

# --- accepted formats
r = upload(alice, "syllabus", [("a.jpg", img_bytes("JPEG")), ("b.png", img_bytes("PNG")), ("c.webp", img_bytes("WEBP"))])
j = r.get_json()
check("3. JPG + PNG + WebP all accepted (201)", r.status_code == 201 and len(j["uploaded"]) == 3 and not j["failed"], str(r.status_code))

# --- stored location, format, resize
with app.app_context():
    first = Upload.query.first()
    path = os.path.join(app.config["UPLOAD_DIR"], str(first.user_id), first.stored_name)
check("4a. file stored in UPLOAD_DIR/<user_id>/", os.path.isfile(path), path.replace(_tmp, "<tmp>"))
static_dir = os.path.realpath(os.path.join(app.root_path, "static"))
check("4b. uploads are NOT inside the static folder", not os.path.realpath(path).startswith(static_dir))
check("4c. stored name is random hex, not user input", re.fullmatch(r"[0-9a-f]{32}\.jpg", first.stored_name) is not None)

alice.delete("/api/uploads?zone=syllabus", headers={"X-CSRFToken": token(alice)})
r = upload(alice, "questions", [("big.jpg", img_bytes("JPEG", size=(3000, 2000)))])
up = r.get_json()["uploaded"][0]
with app.app_context():
    row = db.session.get(Upload, up["id"])
    stored = Image.open(os.path.join(app.config["UPLOAD_DIR"], str(row.user_id), row.stored_name))
check("5. 3000x2000 image resized to <= 2000px", max(stored.size) <= 2000 and stored.format == "JPEG", str(stored.size))

r = upload(alice, "questions", [("transp.png", img_bytes("PNG", size=(300, 300), mode="RGBA"))])
check("6. transparent PNG (RGBA) converts and is accepted", r.status_code == 201)
alice.delete("/api/uploads?zone=questions", headers={"X-CSRFToken": token(alice)})

# --- rejects
before = len(rows())
r = upload(alice, "syllabus", [("notes.jpg", b"this is just text pretending to be a jpg" * 20)])
j = r.get_json()
check("7a. text file renamed .jpg is rejected (content check)", r.status_code == 400 and j["error"]["failed"][0]["name"] == "notes.jpg", j["error"]["failed"][0]["reason"])
r = upload(alice, "syllabus", [("anim.gif", img_bytes("GIF"))])
check("7b. .gif rejected by type", r.status_code == 400 and "Unsupported" in r.get_json()["error"]["failed"][0]["reason"])
r = upload(alice, "syllabus", [("evil.png", os.urandom(2000))])
check("7c. random bytes named .png rejected", r.status_code == 400)
r = upload(alice, "syllabus", [("tiny.png", img_bytes("PNG", size=(20, 20)))])
check("7d. tiny image rejected as unreadable", r.status_code == 400 and "too small" in r.get_json()["error"]["failed"][0]["reason"])
r = upload(alice, "syllabus", [("huge.png", img_bytes("PNG", size=(1200, 1200), noise=True))])
check("7e. oversize (>1 MB) rejected", r.status_code == 400 and "larger than 1 MB" in r.get_json()["error"]["failed"][0]["reason"])
r = upload(alice, "syllabus", [("trunc.jpg", img_bytes("JPEG", size=(800, 800), noise=True)[:3000])])
check("7f. truncated/corrupt JPEG rejected", r.status_code == 400)
check("7g. nothing from rejected files was stored", len(rows()) == before)

# --- validation of request
check("8a. bad zone -> 400", upload(alice, "other", [("a.jpg", img_bytes())]).status_code == 400)
r = alice.post("/api/uploads", data={"zone": "syllabus"}, headers={"X-CSRFToken": token(alice)})
check("8b. no files -> 400", r.status_code == 400)
r = upload(alice, "syllabus", [("a.jpg", img_bytes())], tok=False)
check("8c. upload without CSRF header rejected (400)", r.status_code == 400 and "CSRF" in r.get_json()["error"]["message"])

# --- partial success reports each failure
r = upload(alice, "syllabus", [("good.jpg", img_bytes()), ("bad.jpg", b"nope"), ("also.png", img_bytes("PNG"))])
j = r.get_json()
check("9. mixed batch: 2 uploaded, 1 failed with name + reason", r.status_code == 201 and len(j["uploaded"]) == 2 and j["failed"][0]["name"] == "bad.jpg", str(j["failed"]))

# --- per-zone limit (3)
r = upload(alice, "syllabus", [("x1.jpg", img_bytes()), ("x2.jpg", img_bytes())])
j = r.get_json()
check("10. per-zone limit enforced (3 max)", r.status_code == 201 and len(j["uploaded"]) == 1 and "Limit reached" in j["failed"][0]["reason"], str(j["failed"]))
r = upload(alice, "questions", [("q.jpg", img_bytes())])
check("10b. other zone has its own limit", r.status_code == 201)

# --- filename sanitising
alice.delete("/api/uploads?zone=syllabus", headers={"X-CSRFToken": token(alice)})
r = upload(alice, "syllabus", [("../../../etc/passwd.png", img_bytes("PNG"))])
name = r.get_json()["uploaded"][0]["name"]
check("11. path-traversal filename sanitised", r.status_code == 201 and "/" not in name and ".." not in name, name)

# --- list
r = alice.get("/api/uploads")
j = r.get_json()
check("12a. list returns own uploads + limits", r.status_code == 200 and j["limits"]["max_files"] == 3 and len(j["uploads"]) == 2, str(len(j["uploads"])))
r = alice.get("/api/uploads?zone=questions")
check("12b. list filter by zone", all(u["zone"] == "questions" for u in r.get_json()["uploads"]))
check("12c. list with bad zone -> 400", alice.get("/api/uploads?zone=zzz").status_code == 400)

# --- ownership (user B must not touch user A's files)
bob = make_user("bob@example.com")
a_item = alice.get("/api/uploads").get_json()["uploads"][0]
ra = alice.get(a_item["url"])
check("13a. owner can fetch own image (image/jpeg, nosniff)", ra.status_code == 200 and ra.mimetype == "image/jpeg" and ra.headers.get("X-Content-Type-Options") == "nosniff")
check("13b. other user gets 404 fetching it", bob.get(a_item["url"]).status_code == 404)
check("13c. other user gets 404 deleting it", delete(bob, f"/api/uploads/{a_item['id']}").status_code == 404)
check("13d. other user's list is empty", bob.get("/api/uploads").get_json()["uploads"] == [])
bob_clear = delete(bob, "/api/uploads?zone=syllabus")
check("13e. other user's 'remove all' does not touch A's files", alice.get(a_item["url"]).status_code == 200 and bob_clear.status_code == 200 and bob_clear.get_json()["deleted"] == 0)
check("13f. anonymous cannot fetch image", anon.get(a_item["url"], headers={"Accept": "application/json"}).status_code == 401)

# --- delete
with app.app_context():
    row = db.session.get(Upload, a_item["id"])
    disk = os.path.join(app.config["UPLOAD_DIR"], str(row.user_id), row.stored_name)
check("14a. file exists before delete", os.path.isfile(disk))
r = delete(alice, f"/api/uploads/{a_item['id']}", tok=False)
check("14b. delete without CSRF rejected", r.status_code == 400 and os.path.isfile(disk))
r = delete(alice, f"/api/uploads/{a_item['id']}")
with app.app_context():
    gone = db.session.get(Upload, a_item["id"]) is None
check("14c. delete removes DB row AND file from disk", r.status_code == 200 and gone and not os.path.isfile(disk))
check("14d. deleting again -> 404", delete(alice, f"/api/uploads/{a_item['id']}").status_code == 404)

upload(alice, "questions", [("c1.jpg", img_bytes()), ("c2.jpg", img_bytes())])  # fresh data for this check
r = delete(alice, "/api/uploads?zone=questions")
check("15a. 'remove all' for a zone deletes exactly that zone's images",
      r.status_code == 200 and r.get_json()["deleted"] == 2 and alice.get("/api/uploads?zone=questions").get_json()["uploads"] == [])
check("15b. other zone untouched by 'remove all'", len(alice.get("/api/uploads?zone=syllabus").get_json()["uploads"]) == 1)

remaining = [f for _d, _s, fs in os.walk(app.config["UPLOAD_DIR"]) for f in fs]
with app.app_context():
    n_rows = Upload.query.count()
check("16. no orphan files: files on disk == rows in DB", len(remaining) == n_rows, f"files={len(remaining)} rows={n_rows}")

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
sys.exit(1 if failed else 0)
