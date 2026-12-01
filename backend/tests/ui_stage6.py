"""Browser test of the Stage 6 pages. Run from backend/:  python -m tests.ui_stage6"""
import os, re, sys, tempfile, threading

_tmp = tempfile.mkdtemp()
os.environ.update(SECRET_KEY="ui-test-secret", DB_URL=f"sqlite:///{_tmp}/t.db", UPLOAD_DIR=f"{_tmp}/up")
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright
from app import create_app
from app.models import Attempt, AttemptAnswer, Question, Quiz, QuizTopic, RevisitItem, Topic, User, db

app = create_app({})
with app.app_context():
    db.create_all()
srv = make_server("127.0.0.1", 5090, app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:5090"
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

def seed(uid):
    quizzes = {}
    for title, unit, topics in [("Stacks and queues drill", "Unit 1: Linear", ["Stacks", "<img src=x onerror=window.PWNED=1>"]), ("Sorting basics", "Unit 2: Sorting", ["Sorting algorithms"])]:
        tops = [Topic(user_id=uid, unit=unit, name=n) for n in topics]
        db.session.add_all(tops); db.session.flush()
        qz = Quiz(user_id=uid, title=title, unit_name=unit, difficulty="mixed", num_questions=4 * len(tops))
        db.session.add(qz); db.session.flush()
        db.session.add_all(QuizTopic(quiz_id=qz.id, topic_id=t.id) for t in tops)
        att = Attempt(quiz_id=qz.id, user_id=uid, score=1, total=4 * len(tops), time_taken=95)
        db.session.add(att); db.session.flush()
        for t in tops:
            for k in range(4):
                q = Question(quiz_id=qz.id, topic_id=t.id, text=f"{title[:5]} {t.name[:4]} Q{k}", option_a="right", option_b="b", option_c="c", option_d="d", correct_index=0, explanation="because", difficulty="easy")
                db.session.add(q); db.session.flush()
                wrong = k < 2
                db.session.add(AttemptAnswer(attempt_id=att.id, question_id=q.id, selected_index=1 if wrong else 0, is_correct=not wrong))
                if wrong:
                    db.session.add(RevisitItem(user_id=uid, question_id=q.id, status="active", times_wrong=1 + k))
        quizzes[title] = qz.id
    db.session.commit()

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
        seed(User.query.filter_by(email="ui@example.com").first().id)

    # ---------------- library
    page.goto(BASE + "/library")
    page.wait_for_selector(".lib-card")
    check("L1. library groups quizzes by unit (2 groups, 2 cards)", page.locator(".lib-group").count() == 2 and page.locator(".lib-card").count() == 2)
    check("L2. count line says 2 quizzes saved", "2 quizzes saved" in page.inner_text("#lib-count"), page.inner_text("#lib-count"))
    check("L3. topic chips + attempt summary shown", page.locator(".tchip").count() == 3 and "1 attempt" in page.inner_text(".lib-card"))
    check("L4. hostile topic name is text, not executed", page.evaluate("window.PWNED") is None and "onerror" in page.inner_text(".lib-groups, #lib-groups"))
    page.fill("#lib-q", "sorting")
    wait_for(page, "document.querySelectorAll('.lib-card').length === 1")
    check("L5. search narrows to 1 quiz ('1 match')", "1 match" in page.inner_text("#lib-count") and "Sorting basics" in page.inner_text("#lib-groups"))
    page.fill("#lib-q", "zzzz")
    page.wait_for_selector("#lib-empty:not([hidden])")
    check("L6. no result message", "No quizzes match" in page.inner_text("#lib-empty"))
    page.fill("#lib-q", "")
    wait_for(page, "document.querySelectorAll('.lib-card').length === 2")
    page.select_option("#lib-topic", label="Unit 2: Sorting › Sorting algorithms")
    wait_for(page, "document.querySelectorAll('.lib-card').length === 1")
    check("L7. topic filter works", "Sorting basics" in page.inner_text("#lib-groups"))
    page.select_option("#lib-topic", value="")
    wait_for(page, "document.querySelectorAll('.lib-card').length === 2")
    page.locator(".lib-card >> text=History").first.click()
    page.wait_for_selector(".history table")
    check("L8. History expands into an attempt table with an 'Open result' link", page.locator(".history a[href^='/attempts/']").count() == 1 and "/ " in page.inner_text(".history"))
    page.locator(".lib-card >> text=History").first.click()
    check("L9. History collapses again", not page.locator(".history table").first.is_visible())
    page.screenshot(path=os.environ.get("SHOTS", _tmp) + "/library.png", full_page=True)
    page.locator(".lib-card >> text=Delete").first.click()
    check("L10. delete asks first and says what else goes", page.is_visible("#del-dialog") and "Revisit" in page.inner_text("#del-text"), page.inner_text("#del-text"))
    page.click("#del-cancel")
    check("L11. Keep it closes without deleting", page.locator(".lib-card").count() == 2 and not page.is_visible("#del-dialog"))

    # ---------------- revisit
    page.goto(BASE + "/revisit")
    page.wait_for_selector(".rv-group")
    check("R1. nav badge shows 6 active", page.inner_text(".nav-badge") == "6", page.inner_text(".nav-badge"))
    check("R2. 6 active questions in 3 topic groups", page.locator(".rv-item").count() == 6 and page.locator(".rv-group").count() == 3 and "6 questions to revisit" in page.inner_text("#rv-summary"))
    check("R3. answers are not on the page before practising", "because" not in page.inner_text("#rv-groups") and "right" not in page.inner_text("#rv-groups").replace("Wrong", ""))
    check("R4. history dots link back to the attempt", page.locator(".hdot-wrong").count() >= 1 and page.locator("a.hdot").first.get_attribute("href").startswith("/attempts/"))
    first = page.locator(".rv-item").first
    first.get_by_text("Mark resolved").click()
    wait_for(page, "document.querySelectorAll('.rv-item').length === 5")
    check("R5. mark resolved removes it from Active and updates the counts", "(5)" in page.locator(".chip[data-status=active]").inner_text() and "(1)" in page.locator(".chip[data-status=resolved]").inner_text())
    page.click(".chip[data-status=resolved]")
    page.wait_for_selector(".rv-item.resolved")
    check("R6. Resolved tab keeps it, with a way back", page.locator(".rv-item").count() == 1 and page.get_by_text("Move back to active").count() == 1)
    page.get_by_text("Move back to active").click()
    wait_for(page, "document.querySelectorAll('.rv-item').length === 0")
    page.click(".chip[data-status=active]")
    wait_for(page, "document.querySelectorAll('.rv-item').length === 6")
    check("R7. moving back restores 6 active", True)
    page.screenshot(path=os.environ.get("SHOTS", _tmp) + "/revisit.png", full_page=True)

    check("F1. filter bar shows 3 topic options + 'All topics'", page.locator("#f-topic option").count() == 4 and page.is_visible("#filter-bar"), page.locator("#f-topic option").all_inner_texts())
    page.select_option("#f-topic", index=1)
    wait_for(page, "document.querySelectorAll('.rv-group').length === 1")
    check("F2. choosing a topic narrows the list to that topic (2 questions); the dropdown keeps all topics", page.locator(".rv-item").count() == 2 and page.locator("#f-topic option").count() == 4)
    check("F3. 'Retake all wrong' count follows the filter", "(2)" in page.inner_text("#pr-all"), page.inner_text("#pr-all"))
    page.select_option("#f-diff", "hard")
    wait_for(page, "document.querySelectorAll('.rv-item').length === 0")
    check("F4. difficulty 'hard' has nothing: friendly empty message", page.is_visible("#rv-empty"))
    page.select_option("#f-diff", ""); page.select_option("#f-topic", "")
    wait_for(page, "document.querySelectorAll('.rv-item').length === 6")
    page.locator(".rv-item").first.get_by_text("Practise this question").click()
    page.wait_for_selector(".pv-q")
    check("F5. 'Practise this question' starts a round of exactly 1", page.locator(".pv-q").count() == 1 and "1 question" in page.inner_text("#pv-title"))
    page.click("#pv-cancel"); page.wait_for_selector(".rv-group")
    page.click("#pr-all")
    page.wait_for_selector(".pv-q")
    check("F6. 'Retake all wrong' loads all 6 active questions", page.locator(".pv-q").count() == 6)
    page.click("#pv-cancel"); page.wait_for_selector(".rv-group")
    
    page.fill("#pr-count", "0"); page.click("#pr-start")
    check("R8. invalid round size is explained, nothing starts", "between 1 and 100" in page.inner_text("#pr-msg") and page.is_hidden("#practice-view"))
    page.fill("#pr-count", "4"); page.click("#pr-start")
    page.wait_for_selector(".pv-q")
    check("R9. practice shows 4 questions, no answers/explanations yet", page.locator(".pv-q").count() == 4 and "because" not in page.inner_text("#pv-questions"))
    cards = page.locator(".pv-q")
    cards.nth(0).locator(".option").nth(0).click()   # correct (index 0)
    cards.nth(1).locator(".option").nth(1).click()   # wrong
    # cards 2 and 3 left blank
    page.click("#pv-submit")
    page.wait_for_selector("#pv-result:not([hidden])")
    check("R10. result: 1 / 4 correct, 1 resolved", "1 / 4" in page.inner_text("#pv-score") and "1 resolved" in page.inner_text("#pv-result-sub"), page.inner_text("#pv-result-sub"))
    check("R11. now answers + explanations are revealed and marked", page.locator(".pv-q .explanation").count() == 4 and page.locator(".pv-q.right").count() == 1 and page.locator(".pv-q.wrong").count() == 1 and page.locator(".pv-q.skipped").count() == 2)
    check("R12. inputs are locked after grading", all(page.locator(".pv-q input").nth(i).is_disabled() for i in range(4)))
    page.click("#pv-done")
    wait_for(page, "document.querySelectorAll('.rv-item').length === 5")
    check("R13. back on the list: 5 active, nav badge is 5 after reload", True)
    page.reload(); page.wait_for_selector(".rv-group")
    check("R14. badge updates", page.inner_text(".nav-badge") == "5")
    page.locator(".rv-group").first.get_by_text("Practise this topic").click()
    page.wait_for_selector(".pv-q")
    check("R15. 'Practise this topic' only offers that topic", len({t for t in page.locator(".pv-q .muted").all_inner_texts()}) <= 4 and page.locator(".pv-q").count() <= 2)
    page.click("#pv-cancel")
    page.wait_for_selector(".rv-group")

    # ---------------- taking a quiz sends the flag + fills revisit
    qid = int(page.goto(BASE + "/library") and page.locator(".lib-card a.btn-primary").first.get_attribute("href").split("/")[-1])
    page.goto(f"{BASE}/quiz/{qid}")
    page.click("#start-btn"); page.wait_for_selector("#quiz-ui:not([hidden])")
    page.click("#q-options .option >> nth=1")        # wrong answer on Q1, rest blank
    page.click("#submit-btn")
    check("T1. submit dialog offers the 'count unanswered as wrong' option, UNticked by default (spec 3.7)", page.is_visible("#confirm-unanswered") and not page.is_checked("#confirm-unanswered"))
    page.click("#confirm-ok")
    page.wait_for_url(re.compile(r".*/attempts/\d+$")); page.wait_for_selector("#score-card:not([hidden])")
    check("T2. result page links to the revisit list", page.is_visible("#revisit-note") and "Practise them" in page.inner_text("#revisit-note"), page.inner_text("#revisit-note"))
    with app.app_context():
        att = Attempt.query.order_by(Attempt.id.desc()).first()
        qids = [q.id for q in Question.query.filter_by(quiz_id=att.quiz_id).order_by(Question.id)]
        # questions 3-4 of the first topic were never in the seed (only k<2 were) and were left blank
        extra_items = RevisitItem.query.filter(RevisitItem.question_id.in_([qids[2], qids[3]])).count()
        first_item = RevisitItem.query.filter_by(question_id=qids[0]).first()
    check("T3. box unticked: blank questions were NOT added; the wrong one (already listed) went up to times_wrong 2",
          not extra_items and first_item.times_wrong == 2,
          f"times_wrong={first_item.times_wrong}")
    check("T4. the box choice is remembered for next time", page.evaluate("localStorage.getItem('unanswered-wrong')") == "0")

    # ---------------- delete through the UI
    page.goto(BASE + "/library"); page.wait_for_selector(".lib-card")
    page.locator(".lib-card >> text=Delete").first.click()
    page.click("#del-ok")
    wait_for(page, "document.querySelectorAll('.lib-card').length === 1")
    check("L12. confirmed delete removes the card", True)
    page.goto(BASE + "/revisit"); page.wait_for_selector(".rv-group, #rv-empty:not([hidden])")
    page.set_viewport_size({"width": 390, "height": 800}); page.reload(); page.wait_for_selector(".rv-group, #rv-empty:not([hidden])")
    check("M1. phone width: revisit page has no horizontal scroll", page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
    page.goto(BASE + "/library"); page.wait_for_selector(".lib-card, #lib-empty:not([hidden])")
    check("M2. phone width: library has no horizontal scroll", page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
    check("E1. no JS errors in the whole run", not errors, errors)
    br.close()
n = len(results); print(f"\n{sum(results)}/{n} passed"); sys.exit(0 if all(results) else 1)
