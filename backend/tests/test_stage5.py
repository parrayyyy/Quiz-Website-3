"""Stage 5 checks (topic-wise results). Run from backend/:  python -m tests.test_stage5
Quizzes are built straight in the database (no AI involved); attempts go through the real submit endpoint.
"""
import json
import os
import re
import sys
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["DB_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")

from app import analytics as an, create_app  # noqa: E402
from app.models import Question, Quiz, QuizTopic, Topic, User, db  # noqa: E402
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


# ====================================================================== A. pure maths
C = lambda correct, counted: an.classify(correct, counted, 0.75, 0.50)
check("A1. 75% is Strong (boundary)", C(3, 4) == "strong" and C(75, 100) == "strong")
check("A2. just under 75% is Average", C(74, 100) == "average" and C(2, 3) == "average")
check("A3. 50% is Average (boundary)", C(1, 2) == "average" and C(50, 100) == "average")
check("A4. just under 50% is Weak; 0% is Weak", C(49, 100) == "weak" and C(1, 3) == "weak" and C(0, 5) == "weak")
check("A5. 100% is Strong; nothing counted is 'none'", C(5, 5) == "strong" and C(0, 0) == "none")
check("A6. float-risky thresholds still hit exactly (0.7 with 7/10, 0.6 with 3/5)",
      an.classify(7, 10, 0.7, 0.4) == "strong" and an.classify(3, 5, 0.6, 0.4) == "strong")


def it(tid, name, sel, ok):
    return {"topic_id": tid, "topic": name, "unit": "U", "selected_index": sel, "is_correct": ok}


items = [it(1, "A", 0, True), it(1, "A", 1, False), it(1, "A", None, False), it(1, "A", None, False),   # A: 1 right,1 wrong,2 blank
         it(2, "B", 0, True), it(2, "B", 0, True), it(2, "B", 0, True), it(2, "B", 1, False),          # B: 3/4
         it(3, "C", None, False), it(3, "C", None, False)]                                           # C: all blank
s = {r["name"]: r for r in an.topic_stats(items, 0.75, 0.5, True)}
check("A7. blanks count as wrong: A = 1/4 = 25% weak, B = 75% strong, C = 0% weak",
      (s["A"]["accuracy"], s["A"]["status"]) == (25.0, "weak") and (s["B"]["accuracy"], s["B"]["status"]) == (75.0, "strong")
      and (s["C"]["accuracy"], s["C"]["status"]) == (0.0, "weak"), s)
s = {r["name"]: r for r in an.topic_stats(items, 0.75, 0.5, False)}
check("A8. blanks left out: A = 1/2 = 50% average; C has no data", (s["A"]["accuracy"], s["A"]["status"]) == (50.0, "average")
      and s["C"]["accuracy"] is None and s["C"]["status"] == "none" and s["A"]["counted"] == 2, s["C"])
order = [r["name"] for r in an.topic_stats(items, 0.75, 0.5, True)]
check("A9. sorted weakest first, strong last", order == ["C", "A", "B"], order)
check("A10. overall: 4 correct of 10 (blanks wrong) / of 6 (blanks left out)",
      an.overall(items, True)["accuracy"] == 40.0 and an.overall(items, False)["accuracy"] == round(100 * 4 / 6, 1))
check("A11. overall of an empty list is safe", an.overall([], True)["accuracy"] is None and an.topic_stats([], .75, .5) == [])
check("A12. focus list = weak + average only, weakest first",
      [f["name"] for f in an.focus_list(an.topic_stats(items, 0.75, 0.5, True))] == ["C", "A"])

# ====================================================================== B. API
alice, bob = new_user("alice@example.com"), new_user("bob@example.com")
with app.app_context():
    uid = User.query.filter_by(email="alice@example.com").first().id
    tops = [Topic(user_id=uid, unit="Unit 1", name="Stacks", concepts=json.dumps({"subtopics": ["push", "pop"], "concepts": ["LIFO", "overflow"]})),
            Topic(user_id=uid, unit="Unit 1", name="Queues", concepts=json.dumps({"subtopics": [], "concepts": []})),
            Topic(user_id=uid, unit="Unit 2", name="Sorting", concepts=json.dumps(["stability", "O(n log n)"]))]  # older list format
    db.session.add_all(tops)
    db.session.flush()
    quiz = Quiz(user_id=uid, title="Mixed", unit_name="Mixed units", difficulty="mixed", num_questions=12)
    db.session.add(quiz)
    db.session.flush()
    db.session.add_all(QuizTopic(quiz_id=quiz.id, topic_id=t.id) for t in tops)
    qs = []
    for i in range(12):  # 4 per topic, correct answer is always index 0
        qs.append(Question(quiz_id=quiz.id, topic_id=tops[i % 3].id, text=f"Q{i} text here", option_a="a", option_b="b", option_c="c",
                           option_d="d", correct_index=0, explanation="why", difficulty="easy"))
    db.session.add_all(qs)
    db.session.commit()
    QID, TOP, QS = quiz.id, [t.id for t in tops], [q.id for q in qs]
# questions by topic: Stacks = QS[0,3,6,9], Queues = QS[1,4,7,10], Sorting = QS[2,5,8,11]
ans = {}
for q in (QS[0], QS[3], QS[6], QS[9]):  ans[str(q)] = 0            # Stacks: 4/4 right -> strong
for q in (QS[1], QS[4], QS[7]):         ans[str(q)] = 0            # Queues: 3 right, 1 blank
ans[str(QS[10])] = None
ans[str(QS[2])] = 0; ans[str(QS[5])] = 1; ans[str(QS[8])] = 2      # Sorting: 1 right, 2 wrong, 1 blank (QS[11] missing)
r = alice.post(f"/api/quizzes/{QID}/attempts", json={"answers": ans, "time_taken": 300}, headers={"X-CSRFToken": token(alice)})
AID = r.get_json()["attempt_id"]
d = alice.get(f"/api/attempts/{AID}").get_json()
t = {x["name"]: x for x in d["topics"]}
check("B1. score 8/12 comes back", d["score"] == 8 and d["total"] == 12)
check("B2. Stacks 4/4 -> 100% strong", (t["Stacks"]["accuracy"], t["Stacks"]["status"]) == (100.0, "strong"))
check("B3. default: blanks are NOT counted as wrong. Queues 3 right + 1 blank -> 3/3 = 100% strong, blank still reported", (t["Queues"]["accuracy"], t["Queues"]["status"], t["Queues"]["unanswered"], t["Queues"]["counted"]) == (100.0, "strong", 1, 3), t["Queues"])
check("B4. default: Sorting 1 right, 2 wrong, 1 blank -> 1/3 = 33.3% weak", (t["Sorting"]["accuracy"], t["Sorting"]["status"], t["Sorting"]["wrong"], t["Sorting"]["unanswered"]) == (33.3, "weak", 2, 1), t["Sorting"])
check("B5. weakest topic listed first", [x["name"] for x in d["topics"]][0] == "Sorting")
check("B6. thresholds reported for the legend", d["thresholds"] == {"strong": 75, "average": 50})
check("B7. focus list is exactly the weak/average topics, with concepts (new and old storage formats)",
      [f["name"] for f in d["focus"]] == ["Sorting"] and d["focus"][0]["concepts"] == ["stability", "O(n log n)"], d["focus"])
d2 = alice.get(f"/api/attempts/{AID}?count_unanswered_as_wrong=1").get_json()
t2 = {x["name"]: x for x in d2["topics"]}
check("B8. flag ON (the student's choice): Queues 3/4 = 75% strong, Sorting 1/4 = 25% weak", t2["Queues"]["accuracy"] == 75.0 and t2["Sorting"]["accuracy"] == 25.0 and d2["count_unanswered_as_wrong"] and not d["count_unanswered_as_wrong"], (t2["Queues"]["accuracy"], t2["Sorting"]["accuracy"]))
check("B9. flag spellings: 1/true/yes/on/TRUE turn it on; 0, false, banana and empty leave it off",
      all(alice.get(f"/api/attempts/{AID}?count_unanswered_as_wrong={v}").get_json()["count_unanswered_as_wrong"] for v in ("1", "true", "yes", "on", "TRUE"))
      and not any(alice.get(f"/api/attempts/{AID}?count_unanswered_as_wrong={v}").get_json()["count_unanswered_as_wrong"] for v in ("0", "false", "banana", "")))
check("B10. the flag changes the analysis but never the stored score", d2["score"] == d["score"] == 8)
check("B11. overall accuracy: 8 correct of 10 answered = 80% by default; 8 of 12 = 66.7% when blanks count", d["overall"]["accuracy"] == 80.0 and d["overall"]["unanswered"] == 2 and d2["overall"]["accuracy"] == 66.7, (d["overall"], d2["overall"]))
check("B12. review items carry topic + unit", all(q["topic"] and q["unit"] for q in d["questions"]) and len(d["questions"]) == 12)

app.config["STRONG_THRESHOLD"], app.config["AVERAGE_THRESHOLD"] = 0.60, 0.20
d3 = alice.get(f"/api/attempts/{AID}?count_unanswered_as_wrong=1").get_json()
t3 = {x["name"]: x["status"] for x in d3["topics"]}
check("B13. thresholds come from config: at 60/20, Sorting (25%) becomes Average; legend follows",
      t3["Sorting"] == "average" and d3["thresholds"] == {"strong": 60, "average": 20}, t3)
app.config["STRONG_THRESHOLD"], app.config["AVERAGE_THRESHOLD"] = 0.75, 0.50

check("B14. another user gets 404", bob.get(f"/api/attempts/{AID}").status_code == 404)
check("B15. logged-out gets 401", app.test_client().get(f"/api/attempts/{AID}").status_code == 401)

# perfect + empty attempts
r = alice.post(f"/api/quizzes/{QID}/attempts", json={"answers": {str(q): 0 for q in QS}}, headers={"X-CSRFToken": token(alice)})
d4 = alice.get(f"/api/attempts/{r.get_json()['attempt_id']}").get_json()
check("B16. all correct: every topic strong, focus list empty", {x["status"] for x in d4["topics"]} == {"strong"} and d4["focus"] == [])
r = alice.post(f"/api/quizzes/{QID}/attempts", json={"answers": {}}, headers={"X-CSRFToken": token(alice)})
aid0 = r.get_json()["attempt_id"]
d5 = alice.get(f"/api/attempts/{aid0}?count_unanswered_as_wrong=1").get_json()
d6 = alice.get(f"/api/attempts/{aid0}").get_json()
check("B17. nothing answered + blanks counted: all weak at 0%", {x["status"] for x in d5["topics"]} == {"weak"} and d5["overall"]["accuracy"] == 0.0)
check("B18. nothing answered, default (blanks left out): 'no data', no crash, empty focus list, accuracy n/a", {x["status"] for x in d6["topics"]} == {"none"} and d6["focus"] == [] and d6["overall"]["accuracy"] is None)
t_att = {x["name"]: x for x in d6["topics"]}
check("B18b. the 'attempted' figure (correct + wrong) is 0 and unanswered is 4 for every topic", all(x["correct"] + x["wrong"] == 0 and x["unanswered"] == 4 for x in d6["topics"]))
check("B19. result page loads and ships Chart.js locally (no CDN)",
      alice.get(f"/attempts/{AID}").status_code == 200 and "js/vendor/chart.umd.js" in alice.get(f"/attempts/{AID}").get_data(as_text=True)
      and "cdn" not in alice.get(f"/attempts/{AID}").get_data(as_text=True).lower())
check("B20. vendored Chart.js file is served", alice.get("/static/js/vendor/chart.umd.js").status_code == 200)

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
if failed:
    print("FAILED:", *failed, sep="\n  ")
    sys.exit(1)
