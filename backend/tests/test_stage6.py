"""Stage 6 checks (revisit list + quiz library). Run from backend/:  python -m tests.test_stage6
Quizzes are created straight in the DB; attempts and everything else go through the real endpoints."""
import json
import os
import re
import sys
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["DB_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")

from app import create_app  # noqa: E402
from app.models import Attempt, AttemptAnswer, Question, Quiz, QuizTopic, RevisitItem, Topic, User, db  # noqa: E402
from app.utils import limiter  # noqa: E402

app = create_app({})
with app.app_context():
    db.create_all()
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))


def token(c):
    for path in ("/auth/login", "/"):
        m = re.search(r'name="csrf-token" content="([^"]+)"', c.get(path).get_data(as_text=True))
        if m:
            return m.group(1)


def new_user(email):
    limiter.reset()
    c = app.test_client()
    c.post("/auth/register", data={"name": email.split("@")[0], "email": email, "password": "password123", "csrf_token": token(c)})
    return c


def H(c):
    return {"X-CSRFToken": token(c)}


def make_quiz(email, title, unit, topic_names, per_topic=3):
    """Quiz with per_topic questions per topic; correct answer is always index 0."""
    with app.app_context():
        uid = User.query.filter_by(email=email).first().id
        tops = []
        for n in topic_names:
            t = Topic.query.filter_by(user_id=uid, unit=unit, name=n).first() or Topic(user_id=uid, unit=unit, name=n)
            db.session.add(t)
            tops.append(t)
        db.session.flush()
        qz = Quiz(user_id=uid, title=title, unit_name=unit, difficulty="mixed", num_questions=per_topic * len(tops))
        db.session.add(qz)
        db.session.flush()
        db.session.add_all(QuizTopic(quiz_id=qz.id, topic_id=t.id) for t in tops)
        qids = []
        for t in tops:
            for k in range(per_topic):
                q = Question(quiz_id=qz.id, topic_id=t.id, text=f"{title} / {t.name} / question {k}", option_a="right", option_b="x", option_c="y",
                             option_d="z", correct_index=0, explanation=f"explain {t.name} {k}", difficulty="easy")
                db.session.add(q)
                db.session.flush()
                qids.append(q.id)
        db.session.commit()
        return qz.id, [t.id for t in tops], qids


def submit(c, qid, answers, **extra):
    return c.post(f"/api/quizzes/{qid}/attempts", json=dict(answers={str(k): v for k, v in answers.items()}, **extra), headers=H(c))


def items(email, **filt):
    with app.app_context():
        uid = User.query.filter_by(email=email).first().id
        return {r.question_id: (r.status, r.times_wrong) for r in RevisitItem.query.filter_by(user_id=uid, **filt)}


def n(model, **f):
    with app.app_context():
        return model.query.filter_by(**f).count()


alice, bob = new_user("alice@example.com"), new_user("bob@example.com")
Q1, T1, QS1 = make_quiz("alice@example.com", "Data structures drill", "Unit 1: Linear", ["Stacks", "Queues"], 3)     # 6 questions
Q2, T2, QS2 = make_quiz("alice@example.com", "Sorting basics", "Unit 2: Sorting", ["Sorting algorithms"], 4)          # 4 questions
QB, TB, QSB = make_quiz("bob@example.com", "Bob's secret quiz", "Unit 9", ["Secrets"], 3)

# ====================================================================== A. wrong answers -> revisit
ans = {QS1[0]: 0, QS1[1]: 1, QS1[2]: 2, QS1[3]: 0, QS1[4]: None}            # right, wrong, wrong, right, blank (QS1[5] missing -> blank)
r = submit(alice, Q1, ans, count_unanswered_as_wrong=True)
check("A1. submit with count-unanswered-as-wrong ON: reports how many went to the revisit list", r.status_code == 201 and r.get_json()["revisit_added"] == 4, r.get_json())
it = items("alice@example.com")
check("A2. 2 wrong + 2 blanks (flag on) = 4 active items, times_wrong 1",
      set(it) == {QS1[1], QS1[2], QS1[4], QS1[5]} and all(v == ("active", 1) for v in it.values()), it)
new_user("carol@example.com")
QC, TC, QSC = make_quiz("carol@example.com", "Carol quiz", "Unit C", ["Topic C"], 4)
carol = app.test_client(); carol.post("/auth/login", data={"email": "carol@example.com", "password": "password123", "csrf_token": token(carol)})
r = submit(carol, QC, {QSC[0]: 0, QSC[1]: 3, QSC[2]: None})   # right, wrong, blank, (4th missing = blank); NO flag sent
check("A2b. DEFAULT (spec 3.7): unanswered questions are NOT added to the revisit list; only the wrong one is",
      r.get_json()["revisit_added"] == 1 and set(items("carol@example.com")) == {QSC[1]}, items("carol@example.com"))
r = submit(carol, QC, {QSC[0]: 0, QSC[1]: 0}, count_unanswered_as_wrong=False)
check("A2c. explicit false behaves the same as the default", r.get_json()["revisit_added"] == 0)
r = submit(carol, QC, {QSC[0]: 0}, count_unanswered_as_wrong=True)
check("A2d. the student chooses 'count unanswered as wrong': the 3 blanks are added (one was already listed -> its count rises)",
      r.get_json()["revisit_added"] == 3 and set(items("carol@example.com")) == {QSC[1], QSC[2], QSC[3]} and items("carol@example.com")[QSC[1]] == ("active", 2), items("carol@example.com"))
check("A3. correct answers are not added", QS1[0] not in it and QS1[3] not in it)
r = submit(alice, Q2, {QS2[0]: 1, QS2[1]: None}, count_unanswered_as_wrong=False)
check("A4. flag false: the wrong answer is added, the blanks are not", r.get_json()["revisit_added"] == 1 and set(items("alice@example.com")) - set(it) == {QS2[0]})
before = n(Attempt)
for bad in ("yes", 1, None, "false"):
    rr = submit(alice, Q2, {QS2[0]: 1}, count_unanswered_as_wrong=bad)
    if rr.status_code != 400:
        check("A5. non-boolean flag rejected", False, bad)
check("A5. non-boolean count_unanswered_as_wrong -> 400 and nothing saved", n(Attempt) == before)

r = submit(alice, Q1, {QS1[1]: 1, QS1[0]: 0, QS1[2]: 0, QS1[3]: 0, QS1[4]: 0, QS1[5]: 0})
it2 = items("alice@example.com")
check("A6. wrong again: same row, times_wrong 2 (no duplicate rows); questions now right are untouched",
      it2[QS1[1]] == ("active", 2) and it2[QS1[2]] == ("active", 1) and len([k for k in it2 if k in QS1]) == 4, it2)
check("A7. a correct answer in a normal quiz does not resolve an item by itself", it2[QS1[2]][0] == "active" and it2[QS1[4]][0] == "active")

# ====================================================================== B. list + status
d = alice.get("/api/revisit").get_json()
raw = json.dumps(d)
check("B1. list returns active items with topic, unit, quiz title, times_wrong", d["active"] == 5 and len(d["items"]) == 5
      and all(i["topic"] and i["unit"] and i["quiz_title"] for i in d["items"]))
check("B2. the list never reveals answers or explanations", "correct_index" not in raw and "explain" not in raw and "selected_index" not in raw)
top = d["items"][0]
check("B3. most-missed first (times_wrong 2)", top["question_id"] == QS1[1] and top["times_wrong"] == 2)
hist = {i["question_id"]: i["history"] for i in d["items"]}
check("B4. history shows past outcomes newest first (wrong, wrong for QS1[1])", [h["outcome"] for h in hist[QS1[1]]] == ["wrong", "wrong"], hist[QS1[1]])
check("B5. blank answers show as 'skipped' in history (newest first: right, then skipped)", [h["outcome"] for h in hist[QS1[5]]] == ["right", "skipped"], hist[QS1[5]])
check("B6. bad status filter -> 400", alice.get("/api/revisit?status=banana").status_code == 400)
check("B7. bob sees none of alice's items", bob.get("/api/revisit").get_json()["items"] == [])

item_id = top["id"]
r = alice.post(f"/api/revisit/{item_id}/status", json={"status": "resolved"}, headers=H(alice))
check("B8. mark resolved: item kept, times_wrong kept (history preserved)", r.status_code == 200 and items("alice@example.com")[QS1[1]] == ("resolved", 2) and r.get_json()["active"] == 4)
d = alice.get("/api/revisit?status=resolved").get_json()
check("B9. resolved filter shows it; counts add up", [i["question_id"] for i in d["items"]] == [QS1[1]] and d["resolved"] == 1 and d["active"] == 4)
check("B10. 'all' returns both", len(alice.get("/api/revisit?status=all").get_json()["items"]) == 5)
r = alice.post(f"/api/revisit/{item_id}/status", json={"status": "active"}, headers=H(alice))
check("B11. re-open works", items("alice@example.com")[QS1[1]] == ("active", 2))
check("B12. invalid status -> 400", alice.post(f"/api/revisit/{item_id}/status", json={"status": "deleted"}, headers=H(alice)).status_code == 400
      and alice.post(f"/api/revisit/{item_id}/status", json={}, headers=H(alice)).status_code == 400)
check("B13. someone else's item -> 404, no CSRF -> 400", bob.post(f"/api/revisit/{item_id}/status", json={"status": "resolved"}, headers=H(bob)).status_code == 404
      and alice.post(f"/api/revisit/{item_id}/status", json={"status": "resolved"}).status_code == 400)
alice.post(f"/api/revisit/{item_id}/status", json={"status": "resolved"}, headers=H(alice))
submit(alice, Q1, {QS1[1]: 2}, count_unanswered_as_wrong=False)
check("B14. a resolved question answered wrong again in a quiz comes back as active (times_wrong 3)", items("alice@example.com")[QS1[1]] == ("active", 3))

# ====================================================================== C. practice
for bad in ("0", "101", "abc", "-1"):
    if alice.get(f"/api/revisit/session?limit={bad}").status_code != 400:
        check("C1. bad limit rejected", False, bad)
check("C1. limit outside 1-100 or non-numeric -> 400", alice.get("/api/revisit/session?topic_id=x").status_code == 400)
d = alice.get("/api/revisit/session?limit=50").get_json()
raw = json.dumps(d)
check("C1b. 100 is allowed, 101 is not", alice.get("/api/revisit/session?limit=100").status_code == 200 and alice.get("/api/revisit/session?limit=101").status_code == 400)
check("C2. session has every active question, 4 options each, and no answers", len(d["questions"]) == 5 and all(len(q["options"]) == 4 for q in d["questions"])
      and "correct_index" not in raw and "explanation" not in raw)
check("C3. limit respected", len(alice.get("/api/revisit/session?limit=2").get_json()["questions"]) == 2)
check("C4. topic filter", {q["topic"] for q in alice.get(f"/api/revisit/session?topic_id={T1[0]}").get_json()["questions"]} == {"Stacks"})
check("C5. bob's session is empty", bob.get("/api/revisit/session").get_json()["questions"] == [])

active_ids = [q["id"] for q in alice.get("/api/revisit/session?limit=50").get_json()["questions"]]
before_state = items("alice@example.com")
bad_payloads = {"empty": {"answers": {}}, "list": {"answers": []}, "option 4": {"answers": {str(active_ids[0]): 4}},
                "bool": {"answers": {str(active_ids[0]): True}}, "string id": {"answers": {"x": 1}},
                "flag not bool": {"answers": {str(active_ids[0]): 0}, "count_unanswered_as_wrong": "yes"},
                "not in my list": {"answers": {str(QS1[0]): 0}}, "bob's question": {"answers": {str(QSB[0]): 0}},
                "one good one foreign": {"answers": {str(active_ids[0]): 0, str(QSB[0]): 0}}}
codes = {k: alice.post("/api/revisit/attempt", json=v, headers=H(alice)).status_code for k, v in bad_payloads.items()}
check("C6. malformed / foreign / non-active questions -> 400 each", all(c == 400 for c in codes.values()), codes)
check("C7. ...and a rejected request changed nothing (even the valid half)", items("alice@example.com") == before_state)

right_q, wrong_q, blank_q = active_ids[0], active_ids[1], active_ids[2]
r = alice.post("/api/revisit/attempt", json={"answers": {str(right_q): 0, str(wrong_q): 3, str(blank_q): None}, "count_unanswered_as_wrong": True}, headers=H(alice))
j = r.get_json()
after = items("alice@example.com")
check("C8. correct -> resolved (kept in DB); wrong -> stays active, times_wrong +1; blank with the flag ON -> +1",
      r.status_code == 200 and after[right_q][0] == "resolved" and after[right_q][1] == before_state[right_q][1]
      and after[wrong_q] == ("active", before_state[wrong_q][1] + 1) and after[blank_q] == ("active", before_state[blank_q][1] + 1), (before_state, after))
check("C9. response grades each question and reveals answer + explanation only now",
      j["score"] == 1 and j["total"] == 3 and j["resolved"] == 1 and all("correct_index" in x and x["explanation"] for x in j["results"]) and j["active"] == 4, j["score"])
b4 = items("alice@example.com")
r = alice.post("/api/revisit/attempt", json={"answers": {str(wrong_q): None}, "count_unanswered_as_wrong": False}, headers=H(alice))
check("C10. blank with the flag off leaves the item exactly as it was", r.status_code == 200 and items("alice@example.com")[wrong_q] == b4[wrong_q])
r = alice.post("/api/revisit/attempt", json={"answers": {str(blank_q): None}}, headers=H(alice))
check("C10b. DEFAULT: a blank in a practice round changes nothing (not counted as wrong unless chosen)", r.status_code == 200 and items("alice@example.com")[blank_q] == b4[blank_q])
r = alice.post("/api/revisit/attempt", json={"answers": {str(right_q): 0}}, headers=H(alice))
check("C11. an already-resolved question can't be practised (not in the active list) -> 400", r.status_code == 400)
check("C12. practice needs login and CSRF", app.test_client().post("/api/revisit/attempt", json={}).status_code in (400, 401)
      and alice.post("/api/revisit/attempt", json={"answers": {str(wrong_q): 0}}).status_code == 400)

# ---- revisit filters, facets, single question
d = alice.get("/api/revisit").get_json()
check("C14. list carries topic facets with counts (for the filter drop-down)", all({"id", "name", "unit", "count"} <= set(f) for f in d["topics"]) and sum(f["count"] for f in d["topics"]) == len(d["items"]), d["topics"])
tid = d["items"][0]["topic_id"]
f = alice.get(f"/api/revisit?topic={tid}").get_json()
check("C15. topic filter returns only that topic, but the facet list still shows all topics", {i["topic_id"] for i in f["items"]} == {tid} and len(f["topics"]) == len(d["topics"]))
check("C16. difficulty filter: all seeded questions are 'easy', so 'hard' is empty", len(alice.get("/api/revisit?difficulty=easy").get_json()["items"]) == len(d["items"]) and alice.get("/api/revisit?difficulty=hard").get_json()["items"] == [])
check("C17. bad topic / difficulty values -> 400", alice.get("/api/revisit?topic=x").status_code == 400 and alice.get("/api/revisit?difficulty=insane").status_code == 400)
one = d["items"][0]["question_id"]
s1 = alice.get(f"/api/revisit/session?question_id={one}").get_json()["questions"]
check("C18. practise ONE question: session of exactly that question, no answers inside", [q["id"] for q in s1] == [one] and "correct_index" not in json.dumps(s1))
check("C19. a resolved / foreign question gives an empty session; bad id -> 400",
      alice.get(f"/api/revisit/session?question_id={right_q}").get_json()["questions"] == [] and bob.get(f"/api/revisit/session?question_id={one}").get_json()["questions"] == []
      and alice.get("/api/revisit/session?question_id=abc").status_code == 400)
check("C20. session difficulty filter works", len(alice.get("/api/revisit/session?difficulty=hard").get_json()["questions"]) == 0 and len(alice.get("/api/revisit/session?difficulty=easy").get_json()["questions"]) > 0)
check("C21. 'retake all wrong' = limit 100 returns every active question (here fewer than 100)", len(alice.get("/api/revisit/session?limit=100").get_json()["questions"]) == alice.get("/api/revisit").get_json()["active"])

# ====================================================================== D. library
d = alice.get("/api/quizzes").get_json()
byt = {q["title"]: q for q in d["quizzes"]}
check("D1. alice sees her 2 quizzes only, newest first", [q["title"] for q in d["quizzes"]] == ["Sorting basics", "Data structures drill"], [q["title"] for q in d["quizzes"]])
q1 = byt["Data structures drill"]
check("D2. quiz entries carry unit, difficulty, count, topics, attempt stats",
      q1["unit_name"] == "Unit 1: Linear" and q1["num_questions"] == 6 and [t["name"] for t in q1["topics"]] == ["Queues", "Stacks"]
      and q1["attempts"] == 3 and q1["best_total"] == 6 and q1["best_score"] >= 1, q1)
check("D3. 'Sorting basics' was attempted once and scored 0 of 4 (one wrong, three blank)", byt["Sorting basics"]["attempts"] == 1 and byt["Sorting basics"]["best_score"] == 0 and byt["Sorting basics"]["best_total"] == 4, byt["Sorting basics"])
with app.app_context():
    uid_b = User.query.filter_by(email="bob@example.com").first().id
    db.session.add(Quiz(user_id=uid_b, title="Never taken", unit_name="U", difficulty="easy", num_questions=5))
    db.session.commit()
nt = [q for q in bob.get("/api/quizzes").get_json()["quizzes"] if q["title"] == "Never taken"][0]
check("D3b. a never-attempted quiz: 0 attempts, no best score, no last attempt", nt["attempts"] == 0 and nt["best_score"] is None and nt["last_attempt_at"] is None, nt)
srch = lambda s: [q["title"] for q in alice.get("/api/quizzes", query_string={"q": s}).get_json()["quizzes"]]
check("D4. search by title word, case-insensitive", srch("DRILL") == ["Data structures drill"])
check("D5. search by unit", srch("sorting") == ["Sorting basics"] and srch("unit 2") == ["Sorting basics"])
check("D6. search by topic name", srch("queues") == ["Data structures drill"] and srch("sorting algorithms") == ["Sorting basics"])
check("D7. several words must ALL match", srch("data queues") == ["Data structures drill"] and srch("data sorting") == [])
check("D8. no match -> empty list; blank query -> everything", srch("zzzz") == [] and len(srch("   ")) == 2)
check("D9. wildcard characters are literal: '%' and '_' match nothing here", srch("%") == [] and srch("_") == [] and srch("d_ta") == [])
check("D10. absurdly long / many-word queries don't crash", srch("a" * 5000) == [] and srch(" ".join(["data"] * 50)) == ["Data structures drill"])
check("D11. SQL-ish input is just text", srch("'; DROP TABLE quizzes; --") == [] and len(srch("")) == 2)
tf = lambda t: [q["title"] for q in alice.get("/api/quizzes", query_string={"topic": t}).get_json()["quizzes"]]
check("D12. topic filter by id", tf(T1[0]) == ["Data structures drill"] and tf(T2[0]) == ["Sorting basics"])
check("D13. topic filter + search combine", [q["title"] for q in alice.get("/api/quizzes", query_string={"topic": T1[0], "q": "sorting"}).get_json()["quizzes"]] == [])
check("D14. non-numeric topic -> 400; bob's topic id gives alice nothing", alice.get("/api/quizzes?topic=abc").status_code == 400 and tf(TB[0]) == [])
check("D15. bob only sees his own", sorted(q["title"] for q in bob.get("/api/quizzes").get_json()["quizzes"]) == ["Bob's secret quiz", "Never taken"])
check("D16. logged out -> 401", app.test_client().get("/api/quizzes").status_code == 401)

d = alice.get(f"/api/quizzes/{Q1}/attempts").get_json()
check("D17. attempt history: 3 attempts, newest first, with percent", len(d["attempts"]) == 3 and d["attempts"][0]["id"] > d["attempts"][-1]["id"]
      and all(a["total"] == 6 and 0 <= a["percent"] <= 100 for a in d["attempts"]))
check("D18. another user's history -> 404", bob.get(f"/api/quizzes/{Q1}/attempts").status_code == 404)

# ====================================================================== E. delete
a_ids = []
with app.app_context():
    a_ids = [a.id for a in Attempt.query.filter_by(quiz_id=Q1)]
r = bob.delete(f"/api/quizzes/{Q1}", headers=H(bob))
check("E1. cannot delete someone else's quiz (404) and nothing is lost", r.status_code == 404 and n(Quiz, id=Q1) == 1 and n(Question, quiz_id=Q1) == 6)
check("E2. delete needs CSRF and login", alice.delete(f"/api/quizzes/{Q1}").status_code == 400 and app.test_client().delete(f"/api/quizzes/{Q1}").status_code in (400, 401))
rev_other = {k: v for k, v in items("alice@example.com").items() if k in QS2}
r = alice.delete(f"/api/quizzes/{Q1}", headers=H(alice))
check("E3. delete works", r.status_code == 200 and r.get_json()["deleted_questions"] == 6)
check("E4. quiz, questions, quiz_topics, attempts and attempt answers are gone",
      n(Quiz, id=Q1) == 0 and n(Question, quiz_id=Q1) == 0 and n(QuizTopic, quiz_id=Q1) == 0 and n(Attempt, quiz_id=Q1) == 0
      and all(n(AttemptAnswer, attempt_id=a) == 0 for a in a_ids))
check("E5. its revisit items are gone, other quizzes' items are intact", not (set(items("alice@example.com")) & set(QS1)) and {k: v for k, v in items("alice@example.com").items() if k in QS2} == rev_other)
check("E6. the topics themselves are kept for future quizzes", n(Topic, id=T1[0]) == 1 and n(Topic, id=T1[1]) == 1)
check("E7. bob's quiz is untouched", n(Question, quiz_id=QB) == 3 and n(Quiz, id=QB) == 1)
check("E8. deleting again -> 404; the library no longer lists it; its attempt page is gone",
      alice.delete(f"/api/quizzes/{Q1}", headers=H(alice)).status_code == 404 and [q["title"] for q in alice.get("/api/quizzes").get_json()["quizzes"]] == ["Sorting basics"]
      and alice.get(f"/attempts/{a_ids[0]}").status_code == 404)
left = len(items("alice@example.com", status="active"))
home = alice.get("/").get_data(as_text=True)
check("E9. nav badge shows the remaining active count (or no badge when it is 0; the practice shuffle decides which)",
      (f'aria-label="{left} to revisit"' in home) if left else ('class="nav-badge"' not in home), left)
with app.app_context():
    uid_a = User.query.filter_by(email="alice@example.com").first().id
    RevisitItem.query.filter_by(user_id=uid_a).update({"status": "resolved"})
    db.session.commit()
check("E10. with nothing active the nav shows no badge", 'class="nav-badge"' not in alice.get("/").get_data(as_text=True))
with app.app_context():
    RevisitItem.query.filter_by(user_id=uid_a).update({"status": "active"})
    db.session.commit()
check("E11. with items active again the badge shows the exact count", f'aria-label="{n(RevisitItem, user_id=uid_a, status="active")} to revisit"' in alice.get("/").get_data(as_text=True))

# ====================================================================== F. pages
for path, who, want in [("/revisit", alice, 200), ("/library", alice, 200), ("/revisit", app.test_client(), 302), ("/library", app.test_client(), 302)]:
    check(f"F1. GET {path} as {'user' if want == 200 else 'guest'} -> {want}", who.get(path).status_code == want)
home = alice.get("/").get_data(as_text=True)
check("F2. nav + dashboard link to Library and Revisit", "/library" in home and "/revisit" in home)
check("F3. quiz page has the 'count unanswered as wrong' option in the submit dialog", "confirm-unanswered" in alice.get(f"/quiz/{Q2}").get_data(as_text=True))

failed = [nm for nm, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
if failed:
    print("FAILED:", *failed, sep="\n  ")
    sys.exit(1)
