"""Accessibility audit with axe-core (WCAG 2.0/2.1 A + AA + best practices) over every page.
Run from backend/:  AXE_JS=/path/to/axe.min.js python -m tests.a11y_stage7
The CSP is bypassed ONLY to inject axe's script; the pages themselves are the real ones."""
import io, json, os, re, sys, tempfile, threading

_tmp = tempfile.mkdtemp()
os.environ.update(SECRET_KEY="a11y-test-secret", DB_URL=f"sqlite:///{_tmp}/t.db", UPLOAD_DIR=f"{_tmp}/up", NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
from PIL import Image
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright
from app import create_app
from app.models import Attempt, AttemptAnswer, Question, Quiz, QuizTopic, RevisitItem, Topic, User, db
from tests.fake_provider import FakeProvider, canned

fake = FakeProvider(default=canned).start()
app = create_app({"AI_RETRY_DELAY_SEC": 0, "AI_API_KEY": "k", "AI_API_BASE_URL": fake.url, "AI_MODEL": "m", "AI_TIMEOUT_SEC": 5})
with app.app_context():
    db.create_all()
srv = make_server("127.0.0.1", 5091, app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:5091"
AXE = open(os.environ["AXE_JS"], encoding="utf-8").read()

# ---- seed through the real endpoints
c = app.test_client()
def tok(cl):
    for path in ("/auth/login", "/"):
        m = re.search(r'name="csrf-token" content="([^"]+)"', cl.get(path).get_data(as_text=True))
        if m:
            return m.group(1)
c.post("/auth/register", data={"name": "Audit", "email": "a@example.com", "password": "password123", "csrf_token": tok(c)})
buf = io.BytesIO(); Image.new("RGB", (400, 300), (240, 240, 240)).save(buf, "JPEG"); img = buf.getvalue()
for zone in ("syllabus", "questions"):
    r = c.post("/api/uploads", data={"zone": zone, "files": (io.BytesIO(img), f"{zone}.jpg", "image/jpeg")}, headers={"X-CSRFToken": tok(c)}, content_type="multipart/form-data")
    assert r.status_code in (200, 201), r.get_data(as_text=True)
r = c.post("/api/analyze", json={}, headers={"X-CSRFToken": tok(c)}); assert r.status_code == 201, r.get_data(as_text=True)
AID = r.get_json()["analysis_id"]
data = c.get(f"/api/analyses/{AID}").get_json()
r = c.put("/api/topics", json={"analysis_id": AID, "topics": [{"key": t["key"], "selected": True, "name": t["name"]} for t in data["topics"]]}, headers={"X-CSRFToken": tok(c)}); assert r.status_code == 200
with app.app_context():
    uid = User.query.filter_by(email="a@example.com").first().id
    tops = Topic.query.filter_by(user_id=uid).all()
    qz = Quiz(user_id=uid, title="Audit quiz", unit_name="Mixed units", difficulty="mixed", num_questions=2 * len(tops)); db.session.add(qz); db.session.flush()
    db.session.add_all(QuizTopic(quiz_id=qz.id, topic_id=t.id) for t in tops)
    att = Attempt(quiz_id=qz.id, user_id=uid, score=2, total=2 * len(tops), time_taken=100); db.session.add(att); db.session.flush()
    for k, t in enumerate(tops):
        for j in range(2):
            q = Question(quiz_id=qz.id, topic_id=t.id, text=f"{t.name} question {j}", option_a="right", option_b="b", option_c="c", option_d="d", correct_index=0, explanation="because", difficulty=["easy", "medium", "hard"][(k + j) % 3])
            db.session.add(q); db.session.flush()
            ok = (k + j) % 3 == 0
            db.session.add(AttemptAnswer(attempt_id=att.id, question_id=q.id, selected_index=0 if ok else (None if j else 1), is_correct=ok))
            if not ok:
                db.session.add(RevisitItem(user_id=uid, question_id=q.id, status="active", times_wrong=1 + j))
    db.session.commit()
    QID, ATT = qz.id, att.id

problems = {}
def audit(page, label):
    shots = os.environ.get("SHOTS")
    if shots:
        os.makedirs(shots, exist_ok=True)
        page.screenshot(path=os.path.join(shots, re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") + ".png"), full_page=True)
    page.add_script_tag(content=AXE)
    res = page.evaluate("axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a','wcag2aa','wcag21a','wcag21aa','best-practice']}})")
    v = res["violations"]
    print(f"{'OK  ' if not v else 'ISSUES'} {label}: {len(v)} violation type(s), {len(res['passes'])} rules passed")
    for x in v:
        print(f"   - [{x['impact']}] {x['id']}: {x['help']} ({len(x['nodes'])} element(s))")
        for n in x["nodes"][:2]:
            print("       " + n["html"][:150].replace("\n", " "))
            if n.get("any") and n["any"][0].get("message"):
                print("       why: " + n["any"][0]["message"][:160])
    problems[label] = v

with sync_playwright() as p:
    br = p.chromium.launch()
    ctx = br.new_context(viewport={"width": 1100, "height": 900}, bypass_csp=True)
    page = ctx.new_page()
    page.goto(BASE + "/auth/login"); page.wait_for_load_state(); audit(page, "login")
    page.goto(BASE + "/auth/register"); audit(page, "register")
    page.goto(BASE + "/nope"); audit(page, "error page (404)")
    page.goto(BASE + "/auth/login"); page.fill("#email", "a@example.com"); page.fill("#password", "password123"); page.click("button[type=submit]"); page.wait_for_url(BASE + "/")
    audit(page, "dashboard")
    page.goto(BASE + "/upload"); page.wait_for_load_state(); audit(page, "upload")
    page.goto(f"{BASE}/analysis/{AID}"); page.wait_for_selector("#topic-list, .topic-row, [id*=topic]"); page.wait_for_timeout(500); audit(page, "analysis / confirm topics")
    page.goto(BASE + "/quiz/new"); page.wait_for_selector("#new-form:not([hidden])"); audit(page, "new quiz")
    page.goto(f"{BASE}/quiz/{QID}"); page.wait_for_selector("#start-card:not([hidden])"); audit(page, "quiz start")
    page.click("#start-btn"); page.wait_for_selector("#quiz-ui:not([hidden])"); audit(page, "quiz in progress")
    page.click("#q-options .option >> nth=0"); page.click("#submit-btn"); page.wait_for_selector("#confirm-dialog[open]"); audit(page, "submit dialog")
    page.click("#confirm-cancel")
    page.goto(f"{BASE}/attempts/{ATT}"); page.wait_for_selector("#topics-card:not([hidden])"); page.wait_for_timeout(600); audit(page, "result + chart")
    page.goto(BASE + "/revisit"); page.wait_for_selector(".rv-group"); audit(page, "revisit list")
    page.click("#pr-start"); page.wait_for_selector(".pv-q"); audit(page, "revisit practice")
    page.goto(BASE + "/library"); page.wait_for_selector(".lib-card"); audit(page, "library")
    page.locator(".lib-card >> text=History").first.click(); page.wait_for_selector(".history table"); audit(page, "library + history")
    page.locator(".lib-card >> text=Delete").first.click(); page.wait_for_selector("#del-dialog[open]"); audit(page, "delete dialog")
    page.close()
    # phone width
    m = br.new_context(viewport={"width": 375, "height": 800}, bypass_csp=True).new_page()
    m.goto(BASE + "/auth/login"); m.fill("#email", "a@example.com"); m.fill("#password", "password123"); m.click("button[type=submit]"); m.wait_for_url(BASE + "/")
    m.goto(f"{BASE}/attempts/{ATT}"); m.wait_for_selector("#topics-card:not([hidden])"); m.wait_for_timeout(600); audit(m, "result (375px phone)")
    br.close()

total = sum(len(v) for v in problems.values())
print(f"\n{total} violation type(s) across {len(problems)} screens")
sys.exit(1 if total else 0)
