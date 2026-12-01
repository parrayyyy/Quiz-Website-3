"""Browser test of Stage 4 (Playwright, headless). Run from backend/:  python -m tests.ui_stage4"""
import json, os, random, re, sys, tempfile, threading

_tmp = tempfile.mkdtemp()
os.environ.update(SECRET_KEY="ui-test-secret", DB_URL=f"sqlite:///{_tmp}/t.db", UPLOAD_DIR=f"{_tmp}/up",
                  NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright
from app import create_app
from app.models import Topic, User, Question, db
from tests.fake_provider import FakeProvider

serial = [0]
def gen_all(body):
    text = body["messages"][-1]["content"][0]["text"]
    out = []
    for n, topic, d in re.findall(r'Slot (\d+): topic "(.*?)" \(unit: .*?\), difficulty: (\w+)', text):
        serial[0] += 1
        r = random.Random(serial[0])
        w = lambda k=6, c=3: " ".join("".join(r.choice("abcdefghijklmnop") for _ in range(k)) for _ in range(c))
        out.append({"slot": int(n), "text": f"<b>{topic}</b> Q{serial[0]}: {w(7, 7)}", "options": [w() for _ in range(4)],
                    "correct_index": serial[0] % 4, "explanation": "Because " + w(5, 5)})
    return ("json", {"questions": out})

fake = FakeProvider(default=gen_all).start()
app = create_app({"AI_RETRY_DELAY_SEC": 0, "AI_API_KEY": "k", "AI_API_BASE_URL": fake.url, "AI_MODEL": "m", "AI_TIMEOUT_SEC": 5})
with app.app_context():
    db.create_all()
srv = make_server("127.0.0.1", 5088, app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:5088"

results = []
def shot(n):
    d = os.environ.get("SHOTS")
    if d: page.screenshot(path=f"{d}/{n}.png", full_page=True)
def check(name, cond, detail=""):
    results.append(bool(cond)); print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" -> {detail}" if detail else ""))

with sync_playwright() as p:
    br = p.chromium.launch()
    ctx = br.new_context(viewport={"width": 1100, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))

    page.goto(BASE + "/auth/register")
    page.fill("input[name=name]", "Ui"); page.fill("input[name=email]", "ui@example.com"); page.fill("input[name=password]", "password123")
    page.click("button[type=submit]")
    with app.app_context():
        uid = User.query.filter_by(email="ui@example.com").first().id
        db.session.add_all([Topic(user_id=uid, unit="Unit 1", name="Stacks"), Topic(user_id=uid, unit="Unit 1", name="<img src=x onerror=window.PWNED=1>"),
                            Topic(user_id=uid, unit="Unit 2", name="Sorting")])
        db.session.commit()

    page.goto(BASE + "/quiz/new")
    page.wait_for_selector("#new-form:not([hidden])")
    check("U1. setup page lists 3 topics grouped by unit, all preselected", page.locator("#topic-groups input:checked").count() == 3
          and page.locator(".unit-group h3").count() == 2 and "3 of 3" in page.inner_text("#topic-count"))
    check("U2. malicious topic name shown as text, not executed", page.evaluate("window.PWNED") is None and "onerror" in page.inner_text("#topic-groups"))
    page.fill("#count", "7"); page.dispatch_event("#count", "change")
    check("U3. slider follows the number box", page.input_value("#count-range") == "7")
    page.fill("#count", "500"); page.dispatch_event("#count", "change")
    check("U4. out-of-range count is clamped to 50", page.input_value("#count") == "50")
    page.fill("#count", "2"); page.dispatch_event("#count", "change")
    check("U5. ... and to 5 at the low end", page.input_value("#count") == "5")
    page.click("#sel-none"); page.click("#generate")
    check("U6. generate with no topic -> friendly message, no request", "at least one topic" in page.inner_text("#gen-msg") and not fake.calls)
    page.click("#sel-all"); page.fill("#count", "6"); page.dispatch_event("#count", "change")
    page.check("input[name=difficulty][value=easy]")
    shot("setup")
    page.click("#generate")
    page.wait_for_url(re.compile(r".*/quiz/\d+$"), timeout=15000)
    check("U7. generating redirects to the quiz page", True, page.url)
    page.wait_for_selector("#start-card:not([hidden])")
    check("U8. start screen shows title + 6 questions", "6 questions" in page.inner_text("#quiz-meta"))

    page.check("#use-timer"); page.fill("#timer-min", "1")
    page.clock.install()
    page.click("#start-btn")
    page.wait_for_selector("#quiz-ui:not([hidden])")
    check("U9. 6 navigator buttons, timer visible 01:00", page.locator(".nav-btn").count() == 6 and page.inner_text("#timer").startswith("01:00") or page.inner_text("#timer").startswith("00:5"), page.inner_text("#timer"))
    check("U10. question text is rendered as text (the <b> is literal)", "<b>" in page.inner_text("#q-text"))
    check("U11. Previous disabled on Q1", page.is_disabled("#prev"))
    page.click("#q-options .option >> nth=1")
    check("U12. picking an option marks navigator + counter", page.locator(".nav-btn.answered").count() == 1 and "1 of 6" in page.inner_text("#answered-count"))
    page.click("#next"); page.click("#q-options .option >> nth=2")
    page.click(".nav-btn >> nth=3"); page.click("#q-options .option >> nth=0")
    check("U13. navigator jumps to Q4", "Question 4 of 6" in page.inner_text("#q-pos"))
    page.click("#clear")
    check("U14. Clear answer un-answers it", page.locator(".nav-btn.answered").count() == 2)
    page.reload()
    page.wait_for_selector("#quiz-ui:not([hidden])")
    check("U15. refresh resumes: answers + position kept, no start screen", page.locator(".nav-btn.answered").count() == 2 and "Question 4 of 6" in page.inner_text("#q-pos"))
    page.click("#submit-btn")
    check("U16. submit shows a confirmation naming the 4 unanswered", page.is_visible("#confirm-dialog") and "2 of 6" in page.inner_text("#confirm-text") and "4 unanswered" in page.inner_text("#confirm-text"), page.inner_text("#confirm-text"))
    shot("quiz")
    page.click("#confirm-cancel")
    check("U17. Keep working closes the dialog without submitting", not page.is_visible("#confirm-dialog"))
    page.clock.fast_forward(61000)
    page.wait_for_url(re.compile(r".*/attempts/\d+$"), timeout=15000)
    check("U18. timer expiry auto-submits and lands on the result page", True, page.url)
    page.wait_for_selector("#score-card:not([hidden])")
    check("U19. result shows score X / 6 and a review of 6 questions", re.match(r"\d / 6", page.inner_text("#att-score")) and page.locator(".review-item").count() == 6, page.inner_text("#att-score"))
    shot("result")
    check("U20. unanswered questions are labelled", page.locator(".review-item.skipped").count() == 4)
    check("U21. each review item shows the correct answer + explanation", page.locator(".review-options li.is-correct").count() == 6 and page.locator(".explanation").count() == 6)
    page.click("#retake")
    page.wait_for_selector("#start-card:not([hidden])")
    check("U22. Retake starts fresh (start screen, no stale progress)", True)
    page.set_viewport_size({"width": 390, "height": 800})
    page.click("#start-btn"); page.wait_for_selector("#quiz-ui:not([hidden])")
    check("U23. phone width: no horizontal scroll", page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
    # answer all and submit manually
    for i in range(6):
        page.click("#q-options .option >> nth=0")
        if i < 5: page.click("#next")
    page.click("#submit-btn")
    check("U24. all answered -> confirmation says so", "all 6" in page.inner_text("#confirm-text"))
    page.click("#confirm-ok")
    page.wait_for_url(re.compile(r".*/attempts/\d+$"), timeout=15000)
    page.wait_for_selector("#score-card:not([hidden])")
    check("U25. manual submit works", page.locator(".review-item").count() == 6)
    check("U26. no JS errors in the whole run", not errors, errors)
    br.close()

n = len(results); print(f"\n{sum(results)}/{n} passed"); sys.exit(0 if all(results) else 1)
