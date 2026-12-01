"""Stage 6a: the Revisit list ("visit again").

Wrong answers from any quiz attempt are added here. The student can practise them again; a correct
re-attempt marks the item resolved (it is KEPT, with its history), a wrong one keeps it active and
raises times_wrong. Items can also be resolved / re-opened by hand.

Pages: /revisit
API:   GET  /api/revisit?status=active|resolved|all&topic=<id>&difficulty=easy|medium|hard
       GET  /api/revisit/session?limit=&topic_id=&difficulty=&question_id=   questions to practise (NO answers inside)
       POST /api/revisit/attempt                         grade a practice round, update the items
       POST /api/revisit/<id>/status                     {"status": "resolved" | "active"}
"""
import random
from datetime import datetime

from flask import Blueprint, jsonify, render_template, request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from .models import Attempt, AttemptAnswer, Question, Quiz, RevisitItem, Topic, db
from .utils import current_user, error, get_owned_or_404, login_required

bp = Blueprint("revisit", __name__)

MAX_SESSION = 100
DEFAULT_SESSION = 10
HISTORY_LEN = 8


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def record_wrong(user_id: int, question_ids: list[int]) -> int:
    """Add (or re-open) revisit items for these questions. Commits. Returns how many items were touched.
    Safe against a double-submit race: a unique-constraint clash is retried once."""
    question_ids = list(dict.fromkeys(question_ids))
    if not question_ids:
        return 0
    for attempt in (1, 2):
        try:
            now = datetime.utcnow()
            existing = {r.question_id: r for r in RevisitItem.query.filter(
                RevisitItem.user_id == user_id, RevisitItem.question_id.in_(question_ids))}
            for qid in question_ids:
                row = existing.get(qid)
                if row is None:
                    db.session.add(RevisitItem(user_id=user_id, question_id=qid, status="active", times_wrong=1, last_attempted=now))
                else:
                    row.times_wrong += 1
                    row.status = "active"
                    row.last_attempted = now
            db.session.commit()
            return len(question_ids)
        except IntegrityError:
            db.session.rollback()
            if attempt == 2:
                raise
    return 0


def active_count(user_id: int) -> int:
    return RevisitItem.query.filter_by(user_id=user_id, status="active").count()


# ------------------------------------------------------------------ page + list
@bp.route("/revisit")
@login_required
def page():
    return render_template("revisit.html", max_session=MAX_SESSION)


def _history(user_id: int, question_ids: list[int]) -> dict:
    """Outcome of this question in the user's past quiz attempts, newest first (answers are NOT included)."""
    if not question_ids:
        return {}
    rows = (db.session.query(AttemptAnswer.question_id, Attempt.id, Attempt.created_at, AttemptAnswer.selected_index, AttemptAnswer.is_correct)
            .join(Attempt, Attempt.id == AttemptAnswer.attempt_id)
            .filter(Attempt.user_id == user_id, AttemptAnswer.question_id.in_(question_ids))
            .order_by(Attempt.created_at.desc(), Attempt.id.desc()).all())
    out: dict = {}
    for qid, aid, when, sel, ok in rows:
        lst = out.setdefault(qid, [])
        if len(lst) < HISTORY_LEN:
            lst.append({"attempt_id": aid, "at": when.isoformat() + "Z",
                        "outcome": "skipped" if sel is None else ("right" if ok else "wrong")})
    return out


@bp.route("/api/revisit")
@login_required
def list_items():
    user = current_user()
    status = request.args.get("status", "active")
    if status not in ("active", "resolved", "all"):
        return error("status must be active, resolved or all.", 400)
    q = (db.session.query(RevisitItem, Question, Quiz, Topic)
         .join(Question, Question.id == RevisitItem.question_id)
         .join(Quiz, Quiz.id == Question.quiz_id)
         .join(Topic, Topic.id == Question.topic_id)
         .filter(RevisitItem.user_id == user.id))
    if status != "all":
        q = q.filter(RevisitItem.status == status)
    # Topic choices for the filter drop-down: computed BEFORE the filters below, so the list never shrinks to one entry.
    facets = [{"id": tid, "name": name, "unit": unit or "General", "count": cnt} for tid, name, unit, cnt in
              q.with_entities(Topic.id, Topic.name, Topic.unit, func.count(RevisitItem.id))
              .group_by(Topic.id, Topic.name, Topic.unit).order_by(Topic.unit, Topic.name).all()]
    topic = request.args.get("topic", "").strip()
    if topic:
        if not topic.isdigit():
            return error("topic must be a topic id.", 400)
        q = q.filter(Question.topic_id == int(topic))
    diff = request.args.get("difficulty", "").strip()
    if diff:
        if diff not in ("easy", "medium", "hard"):
            return error("difficulty must be easy, medium or hard.", 400)
        q = q.filter(Question.difficulty == diff)
    rows = q.order_by(RevisitItem.times_wrong.desc(), RevisitItem.last_attempted.desc(), RevisitItem.id).limit(500).all()
    hist = _history(user.id, [r[1].id for r in rows])
    items = [{"id": ri.id, "question_id": qu.id, "text": qu.text, "difficulty": qu.difficulty, "topic_id": tp.id, "topic": tp.name,
              "unit": tp.unit or "General", "quiz_id": qz.id, "quiz_title": qz.title, "status": ri.status, "times_wrong": ri.times_wrong,
              "last_attempted": ri.last_attempted.isoformat() + "Z", "history": hist.get(qu.id, [])}
             for ri, qu, qz, tp in rows]
    return jsonify({"items": items, "topics": facets, "active": active_count(user.id),
                    "resolved": RevisitItem.query.filter_by(user_id=user.id, status="resolved").count()})


@bp.route("/api/revisit/<int:item_id>/status", methods=["POST"])
@login_required
def set_status(item_id: int):
    item = get_owned_or_404(RevisitItem, item_id)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("status") not in ("active", "resolved"):
        return error('status must be "active" or "resolved".', 400)
    item.status = data["status"]  # history (times_wrong, attempts) is kept either way
    db.session.commit()
    return jsonify({"ok": True, "id": item.id, "status": item.status, "active": active_count(current_user().id)})


# ------------------------------------------------------------------ practice
def _options(q: Question) -> list[str]:
    return [q.option_a, q.option_b, q.option_c, q.option_d]


@bp.route("/api/revisit/session")
@login_required
def session_questions():
    user = current_user()
    limit = request.args.get("limit", str(DEFAULT_SESSION))
    if not limit.isdigit() or not 1 <= int(limit) <= MAX_SESSION:
        return error(f"limit must be between 1 and {MAX_SESSION}.", 400)
    q = (db.session.query(RevisitItem, Question, Topic)
         .join(Question, Question.id == RevisitItem.question_id).join(Topic, Topic.id == Question.topic_id)
         .filter(RevisitItem.user_id == user.id, RevisitItem.status == "active"))
    tid = request.args.get("topic_id")
    if tid is not None:
        if not tid.isdigit():
            return error("topic_id must be a number.", 400)
        q = q.filter(Question.topic_id == int(tid))
    qid = request.args.get("question_id")
    if qid is not None:
        if not qid.isdigit():
            return error("question_id must be a number.", 400)
        q = q.filter(Question.id == int(qid))
    diff = request.args.get("difficulty")
    if diff:
        if diff not in ("easy", "medium", "hard"):
            return error("difficulty must be easy, medium or hard.", 400)
        q = q.filter(Question.difficulty == diff)
    rows = q.order_by(RevisitItem.times_wrong.desc(), RevisitItem.last_attempted.asc()).limit(int(limit)).all()
    random.shuffle(rows)  # most-missed first would make the session predictable
    return jsonify({"questions": [{"id": qu.id, "text": qu.text, "options": _options(qu), "topic": tp.name, "difficulty": qu.difficulty}
                                  for _, qu, tp in rows]})  # no correct_index / explanation until graded


@bp.route("/api/revisit/attempt", methods=["POST"])
@login_required
def practice_attempt():
    user = current_user()
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("answers"), dict) or not data["answers"]:
        return error("answers must be an object of question id -> chosen option.", 400)
    flag = data.get("count_unanswered_as_wrong", False)
    if not isinstance(flag, bool):
        return error("count_unanswered_as_wrong must be true or false.", 400)

    chosen = {}
    for key, value in data["answers"].items():
        try:
            qid = int(key)
        except (TypeError, ValueError):
            return error("Invalid question id in answers.", 400)
        if value is not None and (not _is_int(value) or not 0 <= value <= 3):
            return error("Each answer must be 0, 1, 2, 3 or null.", 400)
        chosen[qid] = value
    items = {i.question_id: i for i in RevisitItem.query.filter(
        RevisitItem.user_id == user.id, RevisitItem.status == "active", RevisitItem.question_id.in_(list(chosen)))}
    if len(items) != len(chosen):
        return error("One of the questions is not in your active revisit list.", 400)
    questions = {q.id: q for q in Question.query.filter(Question.id.in_(list(chosen)))}

    now, results, resolved = datetime.utcnow(), [], 0
    for qid, sel in chosen.items():
        q, item = questions[qid], items[qid]
        ok = sel is not None and sel == q.correct_index
        was_resolved = False
        if ok:
            item.status, was_resolved = "resolved", True
            resolved += 1
            item.last_attempted = now
        elif sel is not None or flag:  # a wrong answer, or a blank that counts as wrong
            item.times_wrong += 1
            item.last_attempted = now
        results.append({"question_id": qid, "selected_index": sel, "correct_index": q.correct_index, "is_correct": ok,
                        "explanation": q.explanation, "resolved": was_resolved})
    db.session.commit()
    return jsonify({"score": sum(r["is_correct"] for r in results), "total": len(results), "resolved": resolved,
                    "results": results, "active": active_count(user.id)})
