"""Stage 4: configure + generate a quiz, take it, submit an attempt.

Pages:  /quiz/new  (choose topics, difficulty, count)   /quiz/<id>  (take it)   /attempts/<id>  (score + review)
API:    GET  /api/topics                 the user's topics (+ which ones an analysis confirmed)
        POST /api/quizzes/generate       AI writes + validates the MCQs, saves the quiz
        GET  /api/quizzes/<id>           quiz + questions WITHOUT answers
        POST /api/quizzes/<id>/attempts  grade on the server, save the attempt
        GET  /api/attempts/<id>          score + full review (answers and explanations)
"""
import json
import random

from flask import Blueprint, current_app, jsonify, render_template, request, url_for
from sqlalchemy.exc import SQLAlchemyError

from . import ai, analytics, generation as gen, revisit
from .extraction import clip, norm
from .models import Analysis, Attempt, AttemptAnswer, Question, Quiz, QuizTopic, Topic, db
from .utils import current_user, error, get_owned_or_404, limiter, login_required

bp = Blueprint("quizzes", __name__)

MAX_TOPICS_PER_QUIZ = 60
MAX_TIME_TAKEN = 24 * 3600


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _topic_info(t: Topic) -> dict:
    try:
        extra = json.loads(t.concepts) if t.concepts else {}
    except ValueError:
        extra = {}
    if isinstance(extra, list):  # older format: just a list of concepts
        extra = {"concepts": extra}
    if not isinstance(extra, dict):
        extra = {}
    strs = lambda v: [x for x in v if isinstance(x, str)] if isinstance(v, list) else []
    return {"name": t.name, "unit": t.unit or "General",
            "subtopics": strs(extra.get("subtopics")), "concepts": strs(extra.get("concepts"))}


# ------------------------------------------------------------------ setup page + topics
@bp.route("/quiz/new")
@login_required
def new_page():
    return render_template("quiz_new.html", min_q=gen.MIN_QUESTIONS, max_q=gen.MAX_QUESTIONS)


@bp.route("/api/topics")
@login_required
def list_topics():
    user = current_user()
    topics = Topic.query.filter_by(user_id=user.id).order_by(Topic.unit, Topic.name).all()
    preselected = []
    raw = request.args.get("analysis_id", "")
    if raw.isdigit():
        analysis = get_owned_or_404(Analysis, int(raw))
        if analysis.confirmed_json:
            preselected = [t["id"] for t in json.loads(analysis.confirmed_json)["topics"]]
    return jsonify({"topics": [{"id": t.id, "unit": t.unit or "General", "name": t.name} for t in topics],
                    "preselected": preselected})


# ------------------------------------------------------------------ generation
def _generate(slots, topics, samples, rng, cfg):
    """Write the questions for `slots` in batches. Returns (questions, warnings); raises AIError if
    nothing usable could be produced. Questions the model gets wrong are re-requested (the missing
    slots only), at most AI_MAX_RETRIES extra rounds per batch."""
    log = current_app.logger
    kept_norms = [norm(q) for qs in samples.values() for q in qs]  # never copy the user's own questions
    questions, fatal, last_retryable = [], None, None

    for batch in gen.batches(slots, cfg["GEN_BATCH_SIZE"]):
        pending = {s["slot"]: s for s in batch}
        written = {}
        for _ in range(1 + cfg["AI_MAX_RETRIES"]):
            if not pending:
                break
            seen = kept_norms + [norm(q["text"]) for q in questions] + [norm(q["text"]) for q in written.values()]
            prompt = gen.user_text(list(pending.values()), topics, samples,
                                   [q["text"] for q in questions] + [q["text"] for q in written.values()])
            try:
                res = ai.chat_json(gen.SYSTEM, prompt, [],
                                   lambda obj, p=dict(pending), k=seen: gen.validate_batch(obj, p, k), retries=0)
            except ai.AIError as exc:
                if exc.retryable:  # unreadable output: ask again
                    last_retryable = exc
                    continue
                fatal = exc  # quota, key, network...: retrying only burns more quota
                break
            if res["rejected"]:
                log.warning("Generation: rejected %d question(s): %s", len(res["rejected"]), "; ".join(res["rejected"][:5]))
            for slot, q in res["accepted"].items():
                written[slot] = dict(q, topic_id=pending[slot]["topic_id"], difficulty=pending[slot]["difficulty"])
                pending.pop(slot)
        questions += [written[k] for k in sorted(written)]
        if fatal:
            break

    warnings = []
    if not questions:
        raise fatal or last_retryable or ai.AIError("The AI did not produce any usable questions. Please try again.", 502)
    questions = [gen.maybe_shuffle(q, rng) for q in questions]
    if len(questions) < len(slots):
        why = f" ({fatal.message})" if fatal else ""
        warnings.append(f"Only {len(questions)} of the {len(slots)} questions you asked for could be generated{why}.")
    return questions, warnings


def _default_title(names: list[str]) -> str:
    title = ", ".join(names[:3]) + (f" (+{len(names) - 3} more)" if len(names) > 3 else "")
    return clip(title or "Quiz", 200)


@bp.route("/api/quizzes/generate", methods=["POST"])
@login_required
def generate():
    cfg = current_app.config
    if not ai.is_configured():
        return error("The AI provider is not configured yet. Set AI_API_KEY in backend/.env and restart the server.", 503)
    user = current_user()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return error("Request body must be a JSON object.", 400)

    ids = data.get("topic_ids")
    if (not isinstance(ids, list) or not ids or len(ids) > MAX_TOPICS_PER_QUIZ
            or not all(_is_int(i) for i in ids)):
        return error("Choose at least one topic.", 400)
    ids = list(dict.fromkeys(ids))
    mode = data.get("difficulty")
    if mode not in gen.MODES:
        return error("Difficulty must be easy, medium, hard or mixed.", 400)
    count = data.get("count")
    if not _is_int(count) or not gen.MIN_QUESTIONS <= count <= gen.MAX_QUESTIONS:
        return error(f"Number of questions must be between {gen.MIN_QUESTIONS} and {gen.MAX_QUESTIONS}.", 400)
    if data.get("title") is not None and not isinstance(data.get("title"), str):
        return error("Title must be text.", 400)
    title = clip(data.get("title"), 200)

    rows = Topic.query.filter(Topic.user_id == user.id, Topic.id.in_(ids)).all()
    if len(rows) != len(ids):
        return error("One of the selected topics was not found.", 404)
    topics = {t.id: _topic_info(t) for t in rows}

    samples = {}  # the user's own question-paper questions, used only as style examples
    aid = data.get("analysis_id")
    if aid is not None:
        if not _is_int(aid):
            return error("analysis_id must be a number.", 400)
        analysis = get_owned_or_404(Analysis, aid)
        if analysis.confirmed_json:
            for q in json.loads(analysis.confirmed_json).get("questions", []):
                if q.get("topic_id") in topics:
                    samples.setdefault(q["topic_id"], []).append(q["text"])

    ok, retry = limiter.hit(f"generate:{user.id}", cfg["GENERATE_RATE_LIMIT"], cfg["GENERATE_RATE_WINDOW_SEC"])
    if not ok:
        resp = error("You've reached the quiz generation limit for now. Please try again later.", 429)
        resp[0].headers["Retry-After"] = str(retry)
        return resp

    rng = random.Random()
    slots = gen.plan_slots(list(topics), count, mode, rng)
    db.session.commit()  # release the DB connection: the AI calls below can take a while
    try:
        questions, warnings = _generate(slots, topics, samples, rng, cfg)
    except ai.AIError as exc:
        return error(exc.message, exc.status)

    used = list(dict.fromkeys(q["topic_id"] for q in questions))
    if len(set(s["topic_id"] for s in slots)) < len(topics):
        warnings.insert(0, f"{len(topics)} topics were selected but only {len(set(s['topic_id'] for s in slots))} "
                           f"fit into {count} questions, so the rest were left out. Choose more questions to cover them all.")
    units = {topics[t]["unit"] for t in used}
    try:
        quiz = Quiz(user_id=user.id, title=title or _default_title([topics[t]["name"] for t in used]),
                    unit_name=clip(next(iter(units)) if len(units) == 1 else "Mixed units", 200),
                    difficulty=mode, num_questions=len(questions))
        db.session.add(quiz)
        db.session.flush()
        db.session.add_all(QuizTopic(quiz_id=quiz.id, topic_id=t) for t in used)
        db.session.add_all(Question(
            quiz_id=quiz.id, topic_id=q["topic_id"], text=q["text"], option_a=q["options"][0], option_b=q["options"][1],
            option_c=q["options"][2], option_d=q["options"][3], correct_index=q["correct_index"],
            explanation=q["explanation"], difficulty=q["difficulty"]) for q in questions)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Saving the generated quiz failed")
        return error("The quiz was generated but could not be saved. Check the server log.", 500)
    return jsonify({"quiz_id": quiz.id, "count": len(questions), "warnings": warnings,
                    "redirect": url_for("quizzes.take_page", quiz_id=quiz.id)}), 201


# ------------------------------------------------------------------ taking a quiz
def _questions(quiz_id: int) -> list[Question]:
    return Question.query.filter_by(quiz_id=quiz_id).order_by(Question.id).all()


def _options(q: Question) -> list[str]:
    return [q.option_a, q.option_b, q.option_c, q.option_d]


@bp.route("/quiz/<int:quiz_id>")
@login_required
def take_page(quiz_id: int):
    get_owned_or_404(Quiz, quiz_id)
    return render_template("quiz_take.html", quiz_id=quiz_id)


@bp.route("/api/quizzes/<int:quiz_id>")
@login_required
def get_quiz(quiz_id: int):
    quiz = get_owned_or_404(Quiz, quiz_id)
    topics = {t.id: t.name for t in Topic.query.join(QuizTopic, QuizTopic.topic_id == Topic.id)
              .filter(QuizTopic.quiz_id == quiz.id)}
    return jsonify({  # NOTE: no correct_index / explanation here, so answers can't be read before submitting
        "id": quiz.id, "title": quiz.title, "unit_name": quiz.unit_name, "difficulty": quiz.difficulty,
        "num_questions": quiz.num_questions,
        "questions": [{"id": q.id, "text": q.text, "options": _options(q), "topic": topics.get(q.topic_id, ""),
                       "difficulty": q.difficulty} for q in _questions(quiz.id)],
    })


@bp.route("/api/quizzes/<int:quiz_id>/attempts", methods=["POST"])
@login_required
def submit_attempt(quiz_id: int):
    quiz = get_owned_or_404(Quiz, quiz_id)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("answers"), dict):
        return error("answers must be an object of question id -> chosen option.", 400)
    questions = _questions(quiz.id)
    by_id = {q.id: q for q in questions}

    chosen = {}
    for key, value in data["answers"].items():
        try:
            qid = int(key)
        except (TypeError, ValueError):
            return error("Invalid question id in answers.", 400)
        if qid not in by_id:
            return error("An answer refers to a question that is not in this quiz.", 400)
        if value is not None and (not _is_int(value) or not 0 <= value <= 3):
            return error("Each answer must be 0, 1, 2, 3 or null.", 400)
        chosen[qid] = value

    flag = data.get("count_unanswered_as_wrong", False)
    if not isinstance(flag, bool):
        return error("count_unanswered_as_wrong must be true or false.", 400)
    taken = data.get("time_taken")
    taken = min(max(taken, 0), MAX_TIME_TAKEN) if _is_int(taken) else None
    score = sum(1 for q in questions if chosen.get(q.id) == q.correct_index)
    attempt = Attempt(quiz_id=quiz.id, user_id=current_user().id, score=score, total=len(questions), time_taken=taken)
    db.session.add(attempt)
    db.session.flush()
    db.session.add_all(AttemptAnswer(attempt_id=attempt.id, question_id=q.id, selected_index=chosen.get(q.id),
                                     is_correct=chosen.get(q.id) == q.correct_index) for q in questions)
    db.session.commit()
    # Wrong answers go to the Revisit list; blanks only when the student chose "count unanswered as wrong".
    wrong = [q.id for q in questions if (chosen.get(q.id) is not None and chosen.get(q.id) != q.correct_index)
             or (flag and chosen.get(q.id) is None)]
    try:
        added = revisit.record_wrong(current_user().id, wrong)
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not update the revisit list (the attempt itself was saved)")
        added = 0
    return jsonify({"attempt_id": attempt.id, "score": score, "total": len(questions), "revisit_added": added,
                    "redirect": url_for("quizzes.attempt_page", attempt_id=attempt.id)}), 201


# ------------------------------------------------------------------ result (basic; charts come in Stage 5)
@bp.route("/attempts/<int:attempt_id>")
@login_required
def attempt_page(attempt_id: int):
    get_owned_or_404(Attempt, attempt_id)
    return render_template("attempt.html", attempt_id=attempt_id)


def _flag(name: str, default: bool = False) -> bool:
    """Query-string switch: only an explicit yes (1/true/yes/on) turns it on; anything else is off."""
    raw = request.args.get(name)
    return default if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")


@bp.route("/api/attempts/<int:attempt_id>")
@login_required
def get_attempt(attempt_id: int):
    """Score + topic-wise analysis + full review. ?count_unanswered_as_wrong=1 counts unanswered
    questions as wrong in the accuracy figures (default: they are left out, as the spec says)."""
    cfg = current_app.config
    unanswered_wrong = _flag("count_unanswered_as_wrong")
    attempt = get_owned_or_404(Attempt, attempt_id)
    quiz = db.session.get(Quiz, attempt.quiz_id)
    answers = {a.question_id: a for a in AttemptAnswer.query.filter_by(attempt_id=attempt.id)}
    topic_rows = {t.id: t for t in Topic.query.join(QuizTopic, QuizTopic.topic_id == Topic.id)
                  .filter(QuizTopic.quiz_id == attempt.quiz_id)}
    items = []
    for q in _questions(attempt.quiz_id):
        a = answers.get(q.id)
        t = topic_rows.get(q.topic_id)
        items.append({"id": q.id, "text": q.text, "options": _options(q), "correct_index": q.correct_index,
                      "selected_index": a.selected_index if a else None, "is_correct": bool(a and a.is_correct),
                      "explanation": q.explanation, "topic_id": q.topic_id, "topic": t.name if t else "",
                      "unit": (t.unit if t else "") or "", "difficulty": q.difficulty})
    strong, average = cfg["STRONG_THRESHOLD"], cfg["AVERAGE_THRESHOLD"]
    stats = analytics.topic_stats(items, strong, average, unanswered_wrong)
    focus = []
    for s in analytics.focus_list(stats):
        info = _topic_info(topic_rows[s["topic_id"]]) if s["topic_id"] in topic_rows else {"subtopics": [], "concepts": []}
        focus.append(dict(s, subtopics=info["subtopics"][:6], concepts=info["concepts"][:6]))
    return jsonify({"id": attempt.id, "quiz_id": attempt.quiz_id, "quiz_title": quiz.title if quiz else "",
                    "score": attempt.score, "total": attempt.total, "time_taken": attempt.time_taken,
                    "created_at": attempt.created_at.isoformat() + "Z", "questions": items,
                    "count_unanswered_as_wrong": unanswered_wrong,
                    "overall": analytics.overall(items, unanswered_wrong), "topics": stats, "focus": focus,
                    "thresholds": {"strong": round(strong * 100), "average": round(average * 100)},
                    "revisit_active": revisit.active_count(attempt.user_id)})
