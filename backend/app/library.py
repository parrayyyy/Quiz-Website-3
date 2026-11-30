"""Stage 6b: the saved-quiz library.

Page: /library
API:  GET    /api/quizzes?q=&topic=          my quizzes (search words must all match the title, unit or a topic name)
      GET    /api/quizzes/<id>/attempts      attempt history of one quiz, newest first
      DELETE /api/quizzes/<id>               delete a quiz with its questions, attempts and revisit items
"""
from flask import Blueprint, jsonify, render_template, request
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from .models import Attempt, AttemptAnswer, Question, Quiz, QuizTopic, RevisitItem, Topic, db
from .utils import current_user, error, get_owned_or_404, login_required

bp = Blueprint("library", __name__)

MAX_RESULTS = 200
MAX_TERMS = 6


def _like(term: str) -> str:
    """Escape LIKE wildcards so a search for '50%' or 'a_b' means exactly that."""
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@bp.route("/library")
@login_required
def page():
    return render_template("library.html")


@bp.route("/api/quizzes")
@login_required
def list_quizzes():
    user = current_user()
    query = Quiz.query.filter(Quiz.user_id == user.id)

    topic = request.args.get("topic", "").strip()
    if topic:
        if not topic.isdigit():
            return error("topic must be a topic id.", 400)
        query = query.filter(Quiz.id.in_(select(QuizTopic.quiz_id).where(QuizTopic.topic_id == int(topic))))

    terms = request.args.get("q", "").split()[:MAX_TERMS]
    for term in terms:
        pat = _like(term[:80])
        in_topic = select(QuizTopic.quiz_id).join(Topic, Topic.id == QuizTopic.topic_id).where(Topic.name.ilike(pat, escape="\\"))
        query = query.filter(or_(Quiz.title.ilike(pat, escape="\\"), Quiz.unit_name.ilike(pat, escape="\\"), Quiz.id.in_(in_topic)))

    quizzes = query.order_by(Quiz.created_at.desc(), Quiz.id.desc()).limit(MAX_RESULTS).all()
    ids = [q.id for q in quizzes]
    topics: dict = {}
    stats: dict = {}
    if ids:
        for qid, tid, name in (db.session.query(QuizTopic.quiz_id, Topic.id, Topic.name).join(Topic, Topic.id == QuizTopic.topic_id)
                               .filter(QuizTopic.quiz_id.in_(ids)).order_by(Topic.name)):
            topics.setdefault(qid, []).append({"id": tid, "name": name})
        for qid, n, best, total, last in (db.session.query(Attempt.quiz_id, func.count(Attempt.id), func.max(Attempt.score),
                                                           func.max(Attempt.total), func.max(Attempt.created_at))
                                          .filter(Attempt.user_id == user.id, Attempt.quiz_id.in_(ids)).group_by(Attempt.quiz_id)):
            stats[qid] = (n, best, total, last)
    out = []
    for qz in quizzes:
        n, best, total, last = stats.get(qz.id, (0, None, None, None))
        out.append({"id": qz.id, "title": qz.title, "unit_name": qz.unit_name, "difficulty": qz.difficulty,
                    "num_questions": qz.num_questions, "created_at": qz.created_at.isoformat() + "Z", "topics": topics.get(qz.id, []),
                    "attempts": n, "best_score": best, "best_total": total, "last_attempt_at": last.isoformat() + "Z" if last else None})
    return jsonify({"quizzes": out, "truncated": len(quizzes) == MAX_RESULTS})


@bp.route("/api/quizzes/<int:quiz_id>/attempts")
@login_required
def quiz_attempts(quiz_id: int):
    quiz = get_owned_or_404(Quiz, quiz_id)
    rows = Attempt.query.filter_by(quiz_id=quiz.id, user_id=current_user().id).order_by(Attempt.created_at.desc(), Attempt.id.desc()).all()
    return jsonify({"quiz_id": quiz.id, "title": quiz.title, "attempts": [
        {"id": a.id, "score": a.score, "total": a.total, "percent": round(100 * a.score / a.total) if a.total else 0,
         "time_taken": a.time_taken, "created_at": a.created_at.isoformat() + "Z"} for a in rows]})


@bp.route("/api/quizzes/<int:quiz_id>", methods=["DELETE"])
@login_required
def delete_quiz(quiz_id: int):
    """Explicit deletes in dependency order: MySQL would cascade by itself, but SQLite (tests) does not."""
    quiz = get_owned_or_404(Quiz, quiz_id)
    qs = select(Question.id).where(Question.quiz_id == quiz.id)
    try:
        n_questions = Question.query.filter_by(quiz_id=quiz.id).count()
        AttemptAnswer.query.filter(AttemptAnswer.attempt_id.in_(select(Attempt.id).where(Attempt.quiz_id == quiz.id))).delete(synchronize_session=False)
        AttemptAnswer.query.filter(AttemptAnswer.question_id.in_(qs)).delete(synchronize_session=False)
        RevisitItem.query.filter(RevisitItem.question_id.in_(qs)).delete(synchronize_session=False)
        Attempt.query.filter_by(quiz_id=quiz.id).delete(synchronize_session=False)
        Question.query.filter_by(quiz_id=quiz.id).delete(synchronize_session=False)
        QuizTopic.query.filter_by(quiz_id=quiz.id).delete(synchronize_session=False)
        db.session.delete(quiz)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        from flask import current_app
        current_app.logger.exception("Deleting quiz %s failed", quiz_id)
        return error("The quiz could not be deleted. Check the server log.", 500)
    return jsonify({"ok": True, "deleted_questions": n_questions})
