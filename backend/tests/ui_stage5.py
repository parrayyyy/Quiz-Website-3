"""Browser test of the Stage 5 results page. Run from backend/:  python -m tests.ui_stage5"""
import json, os, re, sys, tempfile, threading

_tmp = tempfile.mkdtemp()
os.environ.update(SECRET_KEY="ui-test-secret", DB_URL=f"sqlite:///{_tmp}/t.db", UPLOAD_DIR=f"{_tmp}/up")
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright
from app import create_app
from app.models import Attempt, AttemptAnswer, Question, Quiz, QuizTopic, Topic, User, db

app = create_app({})
with app.app_context():
    db.create_all()
srv = make_server("127.0.0.1", 5089, app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:5089"
def wait_for(page, expr, timeout=10):
    """Poll an expression from the test side. (page.wait_for_function evaluates a string inside the page,
    which the site's strict Content-Security-Policy correctly blocks; the CSP stays ON during these tests.)"""
    import time
    end = time.time() + timeout
    while time.time() < end:
        if page.evaluate(expr):
            return True
        time.sleep(0.1)
    raise AssertionError("timed out waiting for: " + expr)

results = []
def check(name, cond, detail=""):
    results.append(bool(cond)); print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" -> {detail}" if detail else ""))

with sync_playwright() as p:
    br = p.chromium.launch()
    page = br.new_context(viewport={"width": 1100, "height": 900}).new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(BASE + "/auth/register")
    page.fill("input[name=name]", "Ui"); page.fill("input[name=email]", "ui@example.com"); page.fill("input[name=password]", "password123")
    page.click("button[type=submit]")
    with app.app_context():
        uid = User.query.filter_by(email="ui@example.com").first().id
        names = [("Unit 1", "Stacks and Queues"), ("Unit 1", "<img src=x onerror=window.PWNED=1>"), ("Unit 2", "Sorting algorithms"), ("Unit 2", "Binary search")]
        tops = [Topic(user_id=uid, unit=u, name=n, concepts=json.dumps({"subtopics": [], "concepts": ["LIFO", "stability"]})) for u, n in names]
        db.session.add_all(tops); db.session.flush()
        quiz = Quiz(user_id=uid, title="Data structures drill", unit_name="Mixed units", difficulty="mixed", num_questions=16)
        db.session.add(quiz); db.session.flush()
        db.session.add_all(QuizTopic(quiz_id=quiz.id, topic_id=t.id) for t in tops)
        att = Attempt(quiz_id=quiz.id, user_id=uid, score=0, total=16, time_taken=421)
        db.session.add(att); db.session.flush()
        # per topic (4 questions each): strong 4/4 | average 2 right 2 wrong | weak 1 right 1 wrong 2 blank | blank-only-ish 0 right 0 wrong 4 blank
        plan = [[True] * 4, [True, True, False, False], [True, False, None, None], [None, None, None, None]]
        score = 0
        for t, pl in zip(tops, plan):
            for k, res in enumerate(pl):
                q = Question(quiz_id=quiz.id, topic_id=t.id, text=f"{t.name[:6]} question {k}", option_a="A1", option_b="B1", option_c="C1",
                             option_d="D1", correct_index=0, explanation="because", difficulty="easy")
                db.session.add(q); db.session.flush()
                sel = None if res is None else (0 if res else 1)
                score += 1 if res else 0
                db.session.add(AttemptAnswer(attempt_id=att.id, question_id=q.id, selected_index=sel, is_correct=bool(res)))
        att.score = score
        db.session.commit()
        AID = att.id

    page.goto(f"{BASE}/attempts/{AID}")
    page.wait_for_selector("#topics-card:not([hidden])")
    check("S1. score card: 7 / 16, time, unanswered count", "7 / 16" in page.inner_text("#att-score") and "6 not answered" in page.inner_text("#att-meta") and "7 min" in page.inner_text("#att-meta"), page.inner_text("#att-meta"))
    check("S2. 4 topic rows; weakest first", page.locator("#topic-rows tr").count() == 4)
    levels = page.locator("#topic-rows .level").all_inner_texts()
    check("S3. default (blanks left out): levels Average, Average, Strong, No data (text labels, not only colour)", levels == ["Average", "Average", "Strong", "No data"], levels)
    check("S4. Chart.js drew a bar chart with 4 bars", page.evaluate("(() => { const c = Chart.getChart('topic-chart'); return c && c.data.labels.length === 4 && c.config.type === 'bar'; })()"))
    check("S5. bar colours follow the levels", page.evaluate("Chart.getChart('topic-chart').data.datasets[0].backgroundColor.join()") == "#b5b36a,#b5b36a,#344945,#b9b4a6")
    check("S6. threshold legend text uses 75 / 50", "75%" in page.inner_text("#legend") and "50%" in page.inner_text("#legend"), page.inner_text("#legend"))
    check("S7. chart has a text alternative (aria-label lists topics and levels)", "Average" in page.get_attribute("#topic-chart", "aria-label") and "No data" in page.get_attribute("#topic-chart", "aria-label"))
    check("S8. hostile topic name shown as text, not run", page.evaluate("window.PWNED") is None and "onerror" in page.inner_text("#topic-rows"))
    check("S9. focus list has the 2 Average topics (strong and no-data ones are not listed), with revise hints", page.locator("#focus-list li").count() == 2 and "Revise: LIFO, stability" in page.inner_text("#focus-list"))
    check("S9b. the table has an 'Attempted' column (correct + wrong): the strong topic shows 4, the all-blank topic 0",
          "attempted" in page.inner_text(".topic-table thead").lower() and "Stacks" in page.inner_text("#topic-rows tr:nth-child(3)") and page.locator("#topic-rows tr:nth-child(3) td").nth(0).inner_text() == "4"
          and page.locator("#topic-rows tr:nth-child(4) td").nth(0).inner_text() == "0")
    check("S10. default: the all-blank topic is 'No data' / n/a; the 1-right-1-wrong-2-blank topic is 50% Average", page.is_checked("#unanswered-wrong") is False
          and "No data" in page.inner_text("#topic-rows tr:nth-child(4)") and "left out" in page.inner_text("#legend"), page.inner_text("#legend"))
    page.screenshot(path=os.environ.get("SHOTS", _tmp) + "/results.png", full_page=True)

    page.check("#unanswered-wrong")
    wait_for(page, "document.querySelector('#legend').innerText.includes('count as wrong')")
    rows = page.locator("#topic-rows tr").all_inner_texts()
    check("S11. the student ticks 'count unanswered as wrong': the all-blank topic becomes 0% Weak", any("Weak" in r and "0%" in r and "Binary" in r for r in rows), rows)
    check("S12. ... the 1-right/1-wrong/2-blank topic drops to 25% Weak", any("25%" in r and "Weak" in r and "Sorting" in r for r in rows), rows)
    check("S13. ... chart updated (no stale instance): weak colour now present, no-data grey gone", page.evaluate("Chart.getChart('topic-chart').data.datasets[0].backgroundColor.includes('#b5473a') && !Chart.getChart('topic-chart').data.datasets[0].backgroundColor.includes('#b9b4a6')"))
    page.reload(); page.wait_for_selector("#topics-card:not([hidden])")
    check("S14. the choice is remembered after reload", page.is_checked("#unanswered-wrong") and "count as wrong" in page.inner_text("#legend"))
    page.uncheck("#unanswered-wrong"); wait_for(page, "document.querySelector('#legend').innerText.includes('left out')")

    chips = page.locator(".chip").all_inner_texts()
    check("S15. filter chips show counts: All 16, Wrong 3, Unanswered 6, Correct 7", [c.replace("\n", " ") for c in chips] == ["All (16)", "Wrong (3)", "Unanswered (6)", "Correct (7)"], chips)
    page.click(".chip[data-filter=wrong]")
    check("S16. Wrong filter shows only the 3 wrong questions", page.locator(".review-item").count() == 3 and page.locator(".review-item.wrong").count() == 3)
    page.click(".chip[data-filter=skipped]")
    check("S17. Unanswered filter shows 6", page.locator(".review-item").count() == 6)
    page.click(".chip[data-filter=all]")
    check("S18. All shows 16, with correct answer + 'your answer' markers", page.locator(".review-item").count() == 16 and page.locator("li.is-wrong").count() == 3)
    page.set_viewport_size({"width": 390, "height": 800}); page.reload(); page.wait_for_selector("#topics-card:not([hidden])")
    check("S19. phone width: no horizontal page scroll", page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
    page.goto(f"{BASE}/attempts/999")
    check("S20. unknown attempt -> 404 page", "couldn't find" in page.inner_text("body").lower() or "404" in page.inner_text("body"))
    check("S21. no JS errors (the deliberate 404 excluded)", not [e for e in errors if "404" not in e], errors)
    br.close()
n = len(results); print(f"\n{sum(results)}/{n} passed"); sys.exit(0 if all(results) else 1)
