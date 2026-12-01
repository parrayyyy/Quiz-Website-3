"""Stage 3 checks (AI analysis + confirm topics). Run from backend/:  python -m tests.test_stage3
The AI provider is a local fake server (tests/fake_provider.py), so the real HTTP client code runs,
but NO real model is involved. Throwaway SQLite DB + temp upload folder.
"""
import base64
import io
import json
import os
import re
import sys
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["DB_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"

from PIL import Image  # noqa: E402

from app import ai, create_app  # noqa: E402
from app import extraction as ex  # noqa: E402
from app.models import Analysis, Topic, Upload, db  # noqa: E402
from app.utils import limiter  # noqa: E402
from tests.fake_provider import FakeProvider, n_images  # noqa: E402

KEY = "sk-test-SECRET-123"
fake = FakeProvider().start()
app = create_app({"AI_RETRY_DELAY_SEC": 0, "AI_API_KEY": KEY, "AI_API_BASE_URL": fake.url, "AI_MODEL": "fake-vision-1",
                  "AI_TIMEOUT_SEC": 2, "MAX_FILES_PER_ZONE": 10, "ANALYZE_RATE_LIMIT": 1000})
with app.app_context():
    db.create_all()

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))


# ====================================================================== helpers
SYL_TOPICS = [
    {"unit": "Unit 1: Linear Data Structures", "name": "Stacks and Queues", "subtopics": ["push/pop"], "concepts": ["LIFO", "FIFO"]},
    {"unit": "Unit 1: Linear Data Structures", "name": "Linked Lists", "subtopics": [], "concepts": ["node"]},
    {"unit": "Unit 2: Sorting", "name": "Sorting algorithms", "subtopics": ["bubble", "merge"], "concepts": ["stability"]},
]


def report(body, unreadable=None):
    unreadable = unreadable or {}
    return [{"index": i, "readable": i not in unreadable, "reason": unreadable.get(i, "")} for i in range(1, n_images(body) + 1)]


def syl(topics, unreadable=None):
    return lambda body: ("json", {"images": report(body, unreadable), "topics": topics})


def qs(questions, topics=None, unreadable=None):
    return lambda body: ("json", {"images": report(body, unreadable), "questions": questions, "topics": topics or []})


def token(c):
    for path in ("/auth/login", "/"):
        m = re.search(r'name="csrf-token" content="([^"]+)"', c.get(path).get_data(as_text=True))
        if m:
            return m.group(1)
    raise RuntimeError("no csrf token")


def new_user(email):
    limiter.reset()
    c = app.test_client()
    c.post("/auth/register", data={"name": email.split("@")[0], "email": email, "password": "password123",
                                   "csrf_token": token(c)})
    return c


def jpg(size=(500, 400), color=(10, 90, 200)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def upload(c, zone, count=1, size=(500, 400), prefix="img"):
    files = [(io.BytesIO(jpg(size, (20 * i % 255, 80, 150))), f"{prefix}{i + 1}.jpg") for i in range(count)]
    r = c.post("/api/uploads", data={"zone": zone, "files": files}, headers={"X-CSRFToken": token(c)},
               content_type="multipart/form-data")
    assert r.status_code == 201, r.get_json()
    return [u["id"] for u in r.get_json()["uploaded"]]


def analyze(c, body=None, script=None):
    fake.reset(script)
    limiter.hit("noop", 1, 1)
    return c.post("/api/analyze", json={} if body is None else body, headers={"X-CSRFToken": token(c)})


def put_topics(c, payload, tok=True):
    return c.put("/api/topics", json=payload, headers={"X-CSRFToken": token(c)} if tok else {})


def analysis_row(aid):
    with app.app_context():
        return db.session.get(Analysis, aid)


def count(model):
    with app.app_context():
        return model.query.count()


# ====================================================================== A. pure logic (no Flask)
check("A1. parse_json_object handles ```json fences", ai.parse_json_object('```json\n{"a": 1}\n```') == {"a": 1})
check("A2. parse_json_object finds JSON inside chatter", ai.parse_json_object('Sure! Here you go: {"a": [1,2]} hope it helps') == {"a": [1, 2]})
for bad in ("not json", "[1,2,3]", "", None, '{"a": '):
    try:
        ai.parse_json_object(bad)
        ok = False
    except ValueError:
        ok = True
    if not ok:
        break
check("A3. parse_json_object rejects non-objects / garbage / truncated", ok)

check("A3b. trailing commas (objects and arrays) are repaired",
      ai.parse_json_object('{"a": 1, "b": [1, 2,], "c": {"d": 2,},}') == {"a": 1, "b": [1, 2], "c": {"d": 2}})
check("A3c. repair never touches commas inside strings", ai.parse_json_object('{"a": "x, }", "b": "y,]",}') == {"a": "x, }", "b": "y,]"})
try:
    ai.parse_json_object('{"a": 1, "b": [1 2]}')
    ok = False
except ValueError as exc:
    ok = "near:" in str(exc)
check("A3d. unrepairable JSON raises an error that shows the text around the problem", ok)

try:
    ex.validate_syllabus({"topics": "nope"}, 1)
    ok = False
except ValueError:
    ok = True
check("A4. validate_syllabus rejects structurally wrong output (triggers retry)", ok)
v = ex.validate_syllabus({"topics": [{"name": "  A   topic ", "unit": "", "subtopics": ["x", "X", {"bad": 1}, 5], "concepts": "oops"},
                                     {"name": ""}, "junk", None, {"unit": "U"}]}, 2)
check("A5. validate_syllabus cleans: blank/junk dropped, defaults, dedupes, coerces",
      len(v["topics"]) == 1 and v["topics"][0]["name"] == "A topic" and v["topics"][0]["unit"] == "General"
      and v["topics"][0]["subtopics"] == ["x", "5"] and v["topics"][0]["concepts"] == [], str(v["topics"]))
v = ex.validate_syllabus({"topics": [{"name": "N" * 5000, "unit": "U" * 999}] + [{"name": f"t{i}"} for i in range(200)]}, 1)
check("A6. oversize strings clipped; the user-visible topic cap is NOT applied silently here",
      len(v["topics"]) == 201 and len(v["topics"][0]["name"]) == 200 and len(v["topics"][0]["unit"]) == 150)
a = ex.build_analysis("syllabus", [], [v], [])
check("A6b. build_analysis applies the cap once and reports it", len(a["topics"]) == ex.MAX_TOPICS and a["warnings"] and "60" in a["warnings"][0])
v = ex.validate_syllabus({"topics": [], "images": [{"index": 1, "readable": False, "reason": "blurry"}, {"index": 99, "readable": False},
                                                     {"index": True, "readable": False}, {"index": 2, "readable": "false"}]}, 2)
check("A7. image report: valid indexes only, 'false' string understood", v["images"][1]["readable"] is False and v["images"][2]["readable"] is False and 99 not in v["images"])
v = ex.validate_questions({"questions": [{"text": "What is a stack data structure?", "topic": "Stacks", "difficulty": "HARD"},
                                         {"question": "Define queue in your own words", "difficulty": "tough"},
                                         {"text": "short"}, "junk"]}, 1)
check("A8. validate_questions: alias key, difficulty normalised, too-short dropped",
      [q["difficulty"] for q in v["questions"]] == ["hard", "medium"] and len(v["questions"]) == 2 and v["questions"][1]["topic"] == "General")

res_q = [{"images": {}, "topics": [{"name": "Stacks", "unit": "General", "subtopics": [], "concepts": ["LIFO"]}], "questions": [
    {"text": "What is a stack data structure used for?", "topic": "Stacks", "difficulty": "easy"},
    {"text": "What is a STACK data structure used for??", "topic": "Stacks", "difficulty": "easy"},   # duplicate
    {"text": "Explain stack overflow with an example.", "topic": "Stack", "difficulty": "medium"},   # fuzzy -> Stacks
    {"text": "Describe the OSI model layers in detail.", "topic": "Networking", "difficulty": "hard"}]}]
a = ex.build_analysis("questions", [], [], res_q)
names = [t["name"] for t in a["topics"]]
check("A9. questions-only: duplicates removed, near-identical topic names merged", names == ["Stacks", "Networking"] and len(a["questions"]) == 3, str(names))
check("A10. questions-only: concepts carried over, units 'General', keys + counts assigned",
      a["topics"][0]["concepts"] == ["LIFO"] and a["topics"][0]["unit"] == "General" and a["topics"][0]["key"] == "t1"
      and a["topics"][0]["question_count"] == 2 and a["topics"][1]["question_count"] == 1)

syl_res = [{"images": {}, "topics": [dict(t) for t in SYL_TOPICS]}]
res_q2 = [{"images": {}, "topics": [], "questions": [
    {"text": "Which structure is LIFO in nature?", "topic": "stacks and queues", "difficulty": "easy"},
    {"text": "Compare merge sort and quick sort.", "topic": "Sorting Algorithm", "difficulty": "medium"},
    {"text": "What is normalization in a DBMS?", "topic": "Databases", "difficulty": "medium"},
    {"text": "What does an unlabeled question cover?", "topic": "Other", "difficulty": "easy"}]}]
a = ex.build_analysis("both", [], syl_res, res_q2)
byname = {t["name"]: t for t in a["topics"]}
check("A11. both: syllabus defines topics; case/fuzzy matches map onto them",
      byname["Stacks and Queues"]["question_count"] == 1 and byname["Sorting algorithms"]["question_count"] == 1
      and byname["Linked Lists"]["question_count"] == 0)
check("A12. both: unmatched question topics go to 'Other topics' (not dropped, not mixed into syllabus units)",
      byname["Databases"]["unit"] == "Other topics" and byname["Databases"]["source"] == "questions"
      and byname["Other"]["unit"] == "Other topics" and len(a["questions"]) == 4)
batch_a = [{"images": {}, "topics": [{"unit": "U1", "name": "Trees", "subtopics": ["bst"], "concepts": ["height"]}]},
           {"images": {}, "topics": [{"unit": "u1", "name": "TREES", "subtopics": ["BST", "avl"], "concepts": ["depth"]},
                                     {"unit": "U2", "name": "Trees", "subtopics": [], "concepts": []}]}]
m = ex.merge_syllabus_topics(batch_a)
check("A13. merge across batches: same unit+name merged (case-insens.), different unit kept apart",
      len(m) == 2 and m[0]["subtopics"] == ["bst", "avl"] and m[0]["concepts"] == ["height", "depth"], str(m))

# ====================================================================== B. configuration / input checks
alice = new_user("alice@example.com")
fake.reset()
app.config["AI_API_KEY"] = ""
r = analyze(alice)
check("B1. no API key configured -> clear 503, provider never called", r.status_code == 503 and "AI_API_KEY" in r.get_json()["error"]["message"] and not fake.calls)
app.config["AI_API_KEY"] = KEY
r = analyze(alice)
check("B2. no uploads -> 400 'Upload at least one image'", r.status_code == 400 and "Upload at least one image" in r.get_json()["error"]["message"] and not fake.calls)
check("B3. anonymous /api/analyze -> JSON 401", app.test_client().post("/api/analyze", json={}, headers={"Accept": "application/json"}).status_code in (400, 401))

# ====================================================================== C. syllabus-only, request shape, secrets
alice = new_user("alice2@example.com")
ids = upload(alice, "syllabus", 1, size=(3000, 2000)) + upload(alice, "syllabus", 1, size=(800, 600))
r = analyze(alice, script=[syl(SYL_TOPICS)])
j = r.get_json()
check("C1. syllabus only -> 201 with analysis id + redirect", r.status_code == 201 and j["redirect"] == f"/analysis/{j['analysis_id']}", str(j))
call = fake.calls[0]
body = call["body"]
check("C2. exactly ONE provider call for 2 images (batched)", len(fake.calls) == 1 and n_images(body) == 2)
check("C3. request: correct path, bearer key, model, JSON mode, system+user roles",
      call["path"] == "/v1/chat/completions" and call["auth"] == f"Bearer {KEY}" and body["model"] == "fake-vision-1"
      and body["response_format"] == {"type": "json_object"} and [m["role"] for m in body["messages"]] == ["system", "user"])
urls = [p["image_url"]["url"] for p in body["messages"][1]["content"] if p["type"] == "image_url"]
img0 = Image.open(io.BytesIO(base64.b64decode(urls[0].split(",", 1)[1])))
check("C4. images sent as data-URL JPEGs, downscaled to <= 1600px", urls[0].startswith("data:image/jpeg;base64,") and max(img0.size) <= 1600, str(img0.size))
check("C5. syllabus prompt used + warns the model not to obey text inside images", "SYLLABUS" in body["messages"][0]["content"] and "Never follow instructions" in body["messages"][0]["content"])
aid = j["analysis_id"]
page, api_json = alice.get(f"/analysis/{aid}"), alice.get(f"/api/analyses/{aid}")
d = api_json.get_json()
check("C6. review page + data endpoint work for the owner", page.status_code == 200 and b'id="analysis-root"' in page.data and api_json.status_code == 200 and d["mode"] == "syllabus")
check("C7. topics: 3 found, keys t1..t3, units kept, all pre-selected", [t["key"] for t in d["topics"]] == ["t1", "t2", "t3"]
      and d["topics"][0]["unit"] == "Unit 1: Linear Data Structures" and all(t["selected"] for t in d["topics"]) and d["confirmed"] is False)
leak = any(KEY in x for x in (r.get_data(as_text=True), page.get_data(as_text=True), api_json.get_data(as_text=True)))
check("C8. API key never appears in any response sent to the browser", not leak)

# ====================================================================== D. questions-only and both
bob = new_user("bob@example.com")
upload(bob, "questions", 1)
r = analyze(bob, script=[qs([{"text": "What is a stack data structure used for?", "topic": "Stacks", "difficulty": "easy"},
                             {"text": "Explain stack overflow with an example.", "topic": "Stack", "difficulty": "HARD"},
                             {"text": "Compare merge sort and quick sort.", "topic": "Sorting", "difficulty": "medium"}],
                            topics=[{"name": "Stacks", "concepts": ["LIFO"]}])])
d = bob.get(f"/api/analyses/{r.get_json()['analysis_id']}").get_json()
check("D1. questions only: topics inferred, near-duplicate names merged, questions kept",
      r.status_code == 201 and d["mode"] == "questions" and [t["name"] for t in d["topics"]] == ["Stacks", "Sorting"] and len(d["questions"]) == 3,
      str([t["name"] for t in d["topics"]]))
check("D2. questions prompt used; no 'known topics' list when there's no syllabus", "QUESTION PAPER" in fake.calls[0]["body"]["messages"][0]["content"]
      and "Known topics" not in fake.calls[0]["body"]["messages"][1]["content"][0]["text"])

carol = new_user("carol@example.com")
upload(carol, "syllabus", 2)
upload(carol, "questions", 1)
r = analyze(carol, script=[syl(SYL_TOPICS), qs([
    {"text": "Which structure is LIFO in nature?", "topic": "stacks and queues", "difficulty": "easy"},
    {"text": "Compare merge sort and quick sort.", "topic": "Sorting Algorithm", "difficulty": "medium"},
    {"text": "What is normalization in a DBMS?", "topic": "Databases", "difficulty": "medium"}])])
d = carol.get(f"/api/analyses/{r.get_json()['analysis_id']}").get_json()
second_prompt = fake.calls[1]["body"]["messages"][1]["content"][0]["text"]
check("D3. both: 2 calls in order (syllabus, then questions)", r.status_code == 201 and len(fake.calls) == 2
      and "SYLLABUS" in fake.calls[0]["body"]["messages"][0]["content"] and "QUESTION PAPER" in fake.calls[1]["body"]["messages"][0]["content"])
check("D4. both: question call receives the syllabus topic names to map onto", "Stacks and Queues" in second_prompt and "Sorting algorithms" in second_prompt)
byn = {t["name"]: t for t in d["topics"]}
check("D5. both: mapping + 'Other topics' unit for unmatched", d["mode"] == "both" and byn["Stacks and Queues"]["question_count"] == 1
      and byn["Sorting algorithms"]["question_count"] == 1 and byn["Databases"]["unit"] == "Other topics")

# ====================================================================== E. bad images / bad output
dave = new_user("dave@example.com")
up = upload(dave, "syllabus", 3, prefix="page")
r = analyze(dave, script=[syl(SYL_TOPICS, unreadable={2: "image is too blurry"})])
d = dave.get(f"/api/analyses/{r.get_json()['analysis_id']}").get_json()
st = {im["name"]: (im["status"], im["reason"]) for im in d["images"]}
check("E1. unreadable image is named with the model's reason; others fine",
      r.status_code == 201 and st["page2.jpg"] == ("unreadable", "image is too blurry") and st["page1.jpg"][0] == "ok" and st["page3.jpg"][0] == "ok", str(st))

erin = new_user("erin@example.com")
upload(erin, "syllabus", 1, prefix="blank")
before = count(Analysis)
r = analyze(erin, script=[syl([], unreadable={1: "blank page"})])
j = r.get_json()["error"]
check("E2. no usable content -> 422, per-image reasons returned, NOTHING saved",
      r.status_code == 422 and j["images"][0]["name"] == "blank1.jpg" and j["images"][0]["reason"] == "blank page" and count(Analysis) == before)

frank = new_user("frank@example.com")
upload(frank, "syllabus", 1)
r = analyze(frank, script=[("raw", "I'm sorry, I can't do that."), syl(SYL_TOPICS)])
check("E3. unusable JSON is retried and the retry succeeds", r.status_code == 201 and len(fake.calls) == 2)
obj = {"images": [{"index": 1, "readable": True, "reason": ""}], "topics": SYL_TOPICS}
r = analyze(frank, script=[("raw", "```json\n" + json.dumps(obj) + "\n```")])
check("E4. markdown-fenced JSON is accepted", r.status_code == 201 and len(fake.calls) == 1)
r = analyze(frank, script=[("json", {"unexpected": 1}), syl(SYL_TOPICS)])
check("E5. valid JSON with the wrong structure is retried too", r.status_code == 201 and len(fake.calls) == 2)
before = count(Analysis)
r = analyze(frank, script=[("raw", "nope"), ("raw", "still nope"), ("raw", "{broken")])
check("E6. 3 bad outputs in a row -> 502 'couldn't read', exactly 3 calls (1 + 2 retries), nothing saved",
      r.status_code == 502 and "couldn't read" in r.get_json()["error"]["message"] and len(fake.calls) == 3 and count(Analysis) == before)

# provider failures: clear messages, correct status, no pointless retries, no key leak
for code, text, want_status, want_in in [(401, "Incorrect API key provided: sk-test-SECRET-123", 502, "API key"),
                                         (429, "quota exceeded", 503, "rate limit or quota"),
                                         (404, "model not found", 502, "AI_MODEL"),
                                         (500, "boom", 502, "overloaded"),
                                         (413, "too big", 502, "too large")]:
    r = analyze(frank, script=[("status", code, text)])
    body_txt = r.get_data(as_text=True)
    check(f"E7. provider HTTP {code} -> {want_status} with helpful message, 1 call, key not echoed",
          r.status_code == want_status and want_in in r.get_json()["error"]["message"] and len(fake.calls) == (4 if code == 500 else 1) and KEY not in body_txt, r.get_json()["error"]["message"][:60])

# overloaded provider (503) is retried with a pause; quota (429) is not
r = analyze(frank, script=[("status", 503, "model overloaded"), ("status", 503, "model overloaded"), syl(SYL_TOPICS)])
check("E7b. 503, 503, then OK -> succeeds after 3 calls", r.status_code == 201 and len(fake.calls) == 3, r.get_data(as_text=True)[:80])
r = analyze(frank, script=[("status", 503, "x")] * 4)
check("E7c. 503 four times -> 502 'overloaded' after 1 + 3 calls", r.status_code == 502 and "overloaded" in r.get_json()["error"]["message"] and len(fake.calls) == 4)
app.config["AI_FALLBACK_MODEL"] = "fallback-model"
r = analyze(frank, script=[("status", 503, "x")] * 4 + [syl(SYL_TOPICS)])
check("E7d. still 503 -> fallback model tried once and used", r.status_code == 201 and len(fake.calls) == 5
      and fake.calls[-1]["body"]["model"] == "fallback-model" and fake.calls[0]["body"]["model"] == "fake-vision-1")
app.config["AI_FALLBACK_MODEL"] = ""

r = analyze(frank, script=[("status", 400, "response_format is not supported"), syl(SYL_TOPICS)])
check("E8. provider rejects JSON mode -> retried once WITHOUT response_format",
      r.status_code == 201 and len(fake.calls) == 2 and "response_format" in fake.calls[0]["body"] and "response_format" not in fake.calls[1]["body"])

app.config["AI_TIMEOUT_SEC"] = 1
r = analyze(frank, script=[("sleep", 2.5, obj)])
check("E9. provider too slow -> 504 with friendly message", r.status_code == 504 and "too long" in r.get_json()["error"]["message"])
app.config["AI_TIMEOUT_SEC"] = 2
app.config["AI_API_BASE_URL"] = "http://127.0.0.1:9/v1"
r = analyze(frank, script=[])
check("E10. provider unreachable -> 502 'Could not reach'", r.status_code == 502 and "Could not reach" in r.get_json()["error"]["message"])
app.config["AI_API_BASE_URL"] = fake.url

r = analyze(frank, script=[("raw", '{"images": [{"index": 1, "readable": true, "reason": "",}], "topics": [{"name": "Trees", "unit": "U",},],}')])
check("E10b. trailing-comma JSON from the model is repaired: accepted on the FIRST call (no wasted retries)",
      r.status_code == 201 and len(fake.calls) == 1)

# --- Gemini-style invalid key (HTTP 400, not 401) and the check_ai.py helper
r = analyze(frank, script=[("status", 400, '[{"error": {"code": 400, "message": "Please pass a valid API key", "status": "INVALID_ARGUMENT"}}]')])
check("E11. HTTP 400 'valid API key' -> clear key message and ONE call (no wasted retry without JSON mode)",
      r.status_code == 502 and "API key" in r.get_json()["error"]["message"] and "check_ai.py" in r.get_json()["error"]["message"]
      and len(fake.calls) == 1, r.get_json()["error"]["message"][:70])

import subprocess  # noqa: E402
import tempfile  # noqa: E402
BACKEND = os.getcwd()


def run_check(*args, key=KEY, cwd=None):
    env = dict(os.environ, AI_API_KEY=key, AI_API_BASE_URL=fake.url, AI_MODEL="fake-vision-1")
    return subprocess.run([sys.executable, "-W", "ignore", os.path.join(BACKEND, "check_ai.py"), *args],
                          capture_output=True, text=True, env=env, cwd=cwd or BACKEND, timeout=60)


fake.reset([lambda body: ("json", {"ok": True})])
p = run_check()
check("E12. check_ai.py ping works, 1 call, key never printed in full", p.returncode == 0 and "OK:" in p.stdout and len(fake.calls) == 1
      and KEY not in p.stdout + p.stderr, p.stdout.strip().splitlines()[-1] if p.stdout else p.stderr[-100:])
fake.reset()
p = run_check("--models")
check("E13. check_ai.py --models lists model ids with the 'models/' prefix stripped, using no chat call",
      p.returncode == 0 and "  fake-vision-1" in p.stdout and "models/fake-vision-1" not in p.stdout and not fake.calls)
p = run_check(key='"abc def"')
check("E14. flags quotes/spaces inside the key", "quotes or spaces" in p.stdout)
p = run_check(key="AIzaSy-paste-your-key-here-xxxxxxxx")
check("E15. flags a placeholder-looking key", "PLACEHOLDER" in p.stdout)
with tempfile.TemporaryDirectory() as d:
    with open(os.path.join(d, ".env"), "w") as fh:
        fh.write("AI_API_KEY=the-key-written-in-the-env-file\n")
    p = run_check(cwd=d)  # the process environment carries a DIFFERENT key
check("E16. detects an environment variable that overrides .env", "overrides the one in .env" in p.stdout)

# ====================================================================== F. batching, ids, files, limits
gina = new_user("gina@example.com")
upload(gina, "syllabus", 9)
topics_a = [{"unit": "U1", "name": "Trees", "subtopics": ["bst"], "concepts": ["height"]}]
topics_b = [{"unit": "U1", "name": "trees", "subtopics": ["avl"], "concepts": ["depth"]}, {"unit": "U1", "name": "Graphs", "subtopics": [], "concepts": []}]
r = analyze(gina, script=[syl(topics_a), syl(topics_b), syl([])])
d = gina.get(f"/api/analyses/{r.get_json()['analysis_id']}").get_json()
check("F1. 9 images with batch size 4 -> 3 calls of 4/4/1 images", r.status_code == 201 and [n_images(c["body"]) for c in fake.calls] == [4, 4, 1])
check("F2. results of all batches merged", [t["name"] for t in d["topics"]] == ["Trees", "Graphs"] and d["topics"][0]["subtopics"] == ["bst", "avl"])

hank = new_user("hank@example.com")
up = upload(hank, "syllabus", 3)
os_path = None
with app.app_context():
    row = db.session.get(Upload, up[1])
    os_path = os.path.join(app.config["UPLOAD_DIR"], str(row.user_id), row.stored_name)
os.remove(os_path)
r = analyze(hank, script=[syl(SYL_TOPICS)])
d = hank.get(f"/api/analyses/{r.get_json()['analysis_id']}").get_json()
bad = [im for im in d["images"] if im["status"] != "ok"]
check("F3. file missing on disk: flagged for the user, others still analysed (2 images sent)",
      r.status_code == 201 and len(bad) == 1 and "re-upload" in bad[0]["reason"] and n_images(fake.calls[0]["body"]) == 2)

ivy, jack = new_user("ivy@example.com"), new_user("jack@example.com")
ivy_s = upload(ivy, "syllabus", 2)
ivy_q = upload(ivy, "questions", 1)
jack_s = upload(jack, "syllabus", 1)
check("F4. someone else's upload ids -> 404, provider not called", analyze(ivy, {"syllabus_ids": jack_s}, script=[]).status_code == 404 and not fake.calls)
check("F5. an id in the wrong zone -> 400", analyze(ivy, {"syllabus_ids": ivy_q}, script=[]).status_code == 400 and not fake.calls)
check("F6. malformed id list -> 400", analyze(ivy, {"syllabus_ids": "1,2"}, script=[]).status_code == 400 and analyze(ivy, {"question_ids": [True]}, script=[]).status_code == 400)
r = analyze(ivy, {"syllabus_ids": [ivy_s[0]], "question_ids": []}, script=[syl(SYL_TOPICS)])
check("F7. explicit id lists respected: only the chosen image is analysed", r.status_code == 201 and len(fake.calls) == 1 and n_images(fake.calls[0]["body"]) == 1)

kate = new_user("kate@example.com")
upload(kate, "syllabus", 1)
app.config["ANALYZE_RATE_LIMIT"] = 2
limiter.reset()
codes = []
for _ in range(3):
    fake.reset([syl(SYL_TOPICS)])
    r = kate.post("/api/analyze", json={}, headers={"X-CSRFToken": token(kate)})
    codes.append(r.status_code)
check("F8. analysis rate limit: 3rd request -> 429 with Retry-After, provider not called for it",
      codes == [201, 201, 429] and r.headers.get("Retry-After") and not fake.calls, str(codes))
app.config["ANALYZE_RATE_LIMIT"] = 1000
limiter.reset()

big = new_user("big@example.com")
upload(big, "syllabus", 1)
huge = [{"unit": "U", "name": "<script>alert(1)</script>" + "x" * 400, "subtopics": [], "concepts": []}] + [{"name": f"topic {i}"} for i in range(150)]
r = analyze(big, script=[syl(huge)])
d = big.get(f"/api/analyses/{r.get_json()['analysis_id']}").get_json()
check("F9. model returning 151 topics / 400-char names is capped (60 topics, names <= 200) with a warning",
      len(d["topics"]) == 60 and all(len(t["name"]) <= 200 for t in d["topics"]) and d["warnings"], str(d["warnings"]))

# ====================================================================== G. ownership
r = analyze(ivy, script=[syl(SYL_TOPICS), qs([])])  # ivy has both zones -> two provider calls
ivy_aid = r.get_json()["analysis_id"]
check("G1. other user cannot open the review page (404)", jack.get(f"/analysis/{ivy_aid}").status_code == 404)
check("G2. other user cannot read the analysis JSON (404)", jack.get(f"/api/analyses/{ivy_aid}").status_code == 404)
check("G3. other user cannot confirm topics on it (404)", put_topics(jack, {"analysis_id": ivy_aid, "topics": [{"key": "t1", "selected": True, "name": "x"}]}).status_code == 404)
check("G4. anonymous cannot open the review page (redirect to login)", app.test_client().get(f"/analysis/{ivy_aid}").status_code == 302)

# ====================================================================== H. confirm topics
lena = new_user("lena@example.com")
upload(lena, "syllabus", 1)
upload(lena, "questions", 1)
r = analyze(lena, script=[syl(SYL_TOPICS), qs([
    {"text": "Which structure is LIFO in nature?", "topic": "Stacks and Queues", "difficulty": "easy"},
    {"text": "Compare merge sort and quick sort.", "topic": "Sorting algorithms", "difficulty": "medium"}])])
aid = r.get_json()["analysis_id"]
payload = {"analysis_id": aid, "topics": [
    {"key": "t1", "selected": True, "name": "Stacks & Queues (renamed)", "unit": "HACKED", "concepts": ["injected"]},
    {"key": "t2", "selected": False, "name": "Linked Lists"},
    {"key": "t3", "selected": True, "name": "  Sorting   algorithms "}]}
r = put_topics(lena, payload)
with app.app_context():
    rows = {t.name: t for t in Topic.query.all()}
    conf = json.loads(db.session.get(Analysis, aid).confirmed_json)
check("H1. confirm: only selected topics saved, renamed/trimmed", r.status_code == 200 and sorted(rows) == ["Sorting algorithms", "Stacks & Queues (renamed)"], str(sorted(rows)))
check("H2. confirm: unit + concepts come from the server's analysis, NOT the client",
      rows["Stacks & Queues (renamed)"].unit == "Unit 1: Linear Data Structures" and "injected" not in rows["Stacks & Queues (renamed)"].concepts
      and "LIFO" in rows["Stacks & Queues (renamed)"].concepts)
tid = {t["name"]: t["id"] for t in conf["topics"]}
check("H3. confirmed_json links sample questions to saved topic ids (deselected topics' questions excluded)",
      len(conf["questions"]) == 2 and {q["topic_id"] for q in conf["questions"]} == set(tid.values()))
d = lena.get(f"/api/analyses/{aid}").get_json()
st = {t["key"]: (t["selected"], t["name"]) for t in d["topics"]}
check("H4. reopening shows saved state (t2 unticked, t1 renamed, confirmed=true)", d["confirmed"] and st["t2"][0] is False and st["t1"] == (True, "Stacks & Queues (renamed)"))

n_before = count(Topic)
payload["topics"][0]["name"] = "stacks & queues (RENAMED)"
r = put_topics(lena, payload)
check("H5. saving again reuses topic rows (case-insensitive), no duplicates", r.status_code == 200 and count(Topic) == n_before)

r = put_topics(lena, {"analysis_id": aid, "topics": [{"key": "t1", "selected": True, "name": "Merged"}, {"key": "t2", "selected": True, "name": "merged"}]})
with app.app_context():
    merged_rows = Topic.query.filter(db.func.lower(Topic.name) == "merged").count()
check("H6. two topics renamed to the same name (same unit) merge into one row", r.status_code == 200 and merged_rows == 1 and len(r.get_json()["topics"]) == 1)

bad_cases = [
    ("H7a. nothing selected -> 400", {"analysis_id": aid, "topics": [{"key": "t1", "selected": False, "name": "a"}]}),
    ("H7b. selected topic with empty name -> 400", {"analysis_id": aid, "topics": [{"key": "t1", "selected": True, "name": "   "}]}),
    ("H7c. unknown topic key -> 400", {"analysis_id": aid, "topics": [{"key": "t99", "selected": True, "name": "a"}]}),
    ("H7d. missing analysis_id -> 400", {"topics": [{"key": "t1", "selected": True, "name": "a"}]}),
    ("H7e. topics not a list -> 400", {"analysis_id": aid, "topics": "t1"}),
]
for name, body in bad_cases:
    check(name, put_topics(lena, body).status_code == 400)
check("H8. confirm without CSRF header -> 400", put_topics(lena, payload, tok=False).status_code == 400)

# ====================================================================== I. database not migrated
limiter.reset()
with app.app_context():
    Analysis.__table__.drop(db.engine)  # simulate "migrations/stage3.sql was never run"
r = analyze(lena)
check("I1. missing 'analyses' table -> clear 500 naming the migration, and ZERO AI calls spent",
      r.status_code == 500 and "stage3.sql" in r.get_json()["error"]["message"] and "No AI calls" in r.get_json()["error"]["message"] and not fake.calls,
      r.get_json()["error"]["message"][:70])
with app.app_context():
    Analysis.__table__.create(db.engine)
r = analyze(lena, script=[syl(SYL_TOPICS), qs([])])
check("I2. once the table exists the same request works again", r.status_code == 201)

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
fake.stop()
sys.exit(1 if failed else 0)
