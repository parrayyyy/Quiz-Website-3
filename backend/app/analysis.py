"""Stage 3: AI analysis of uploaded images + the confirm-topics step.

Flow:  POST /api/analyze  ->  validated extraction stored in `analyses`  ->  /analysis/<id> review page
       PUT  /api/topics   ->  user's kept/renamed topics become rows in `topics` (+ confirmed_json)
"""
import json
import os
from datetime import datetime

from flask import Blueprint, current_app, jsonify, render_template, request, url_for
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from . import ai, extraction as ex
from .models import Analysis, Topic, Upload, db
from .utils import current_user, error, get_owned_or_404, limiter, login_required
from .uploads import _file_path

bp = Blueprint("analysis", __name__)


def _chunks(items: list, size: int):
    size = max(1, size)
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _select_uploads(user_id: int, data: dict):
    """Return (syllabus_uploads, question_uploads, error_response). Explicit id lists are validated:
    every id must be the caller's own upload and sit in the matching zone."""
    mine = {u.id: u for u in Upload.query.filter_by(user_id=user_id).order_by(Upload.created_at, Upload.id).all()}
    result = {}
    for key, zone in (("syllabus_ids", "syllabus"), ("question_ids", "questions")):
        raw = data.get(key)
        if raw is None:
            result[zone] = [u for u in mine.values() if u.zone == zone]
            continue
        if not isinstance(raw, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in raw):
            return None, None, error(f"{key} must be a list of upload ids.", 400)
        picked = []
        for i in dict.fromkeys(raw):  # de-duplicate, keep order
            u = mine.get(i)
            if u is None:
                return None, None, error("One of the selected images was not found.", 404)
            if u.zone != zone:
                return None, None, error(f"Image {i} is not in the {zone} zone.", 400)
            picked.append(u)
        result[zone] = picked
    return result["syllabus"], result["questions"], None


@bp.route("/api/analyze", methods=["POST"])
@login_required
def analyze():
    cfg = current_app.config
    if not ai.is_configured():
        return error("The AI provider is not configured yet. Set AI_API_KEY (and AI_API_BASE_URL / AI_MODEL) "
                     "in backend/.env, then restart the server.", 503)

    user = current_user()
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return error("Request body must be a JSON object.", 400)

    syllabus_up, question_up, err = _select_uploads(user.id, data)
    if err:
        return err
    if not syllabus_up and not question_up:
        return error("Upload at least one image first.", 400)
    mode = "both" if syllabus_up and question_up else ("syllabus" if syllabus_up else "questions")

    # Fail fast BEFORE spending any AI quota: if the result can't be saved (e.g. the `analyses` table was
    # never created), the paid/limited AI calls would be wasted and the result lost.
    try:
        db.session.execute(select(Analysis.id).limit(1)).first()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Database check for the analyses table failed")
        return error("The database check failed: the 'analyses' table is probably missing. Run "
                     "migrations/stage3.sql on your database, then try again. No AI calls were used.", 500)

    # Every analysis costs money: limit per user (checked after cheap validation so typos don't use quota).
    ok, retry = limiter.hit(f"analyze:{user.id}", cfg["ANALYZE_RATE_LIMIT"], cfg["ANALYZE_RATE_WINDOW_SEC"])
    if not ok:
        resp = error("You've reached the analysis limit for now. Please try again later.", 429)
        resp[0].headers["Retry-After"] = str(retry)
        return resp

    # Build our image list (syllabus first) and the data URLs. Done before any slow call.
    images, urls = [], []
    for zone, rows in (("syllabus", syllabus_up), ("questions", question_up)):
        for u in rows:
            entry = {"upload_id": u.id, "name": u.original_name, "zone": zone, "status": "ok", "reason": ""}
            try:
                url = ai.encode_image(_file_path(u))
            except (OSError, ValueError):
                url = None
                entry.update(status="unreadable", reason="The file could not be read on the server. Please re-upload it.")
            images.append(entry)
            urls.append(url)

    # Release the DB connection: the AI calls below can take a minute and must not hold it.
    db.session.commit()

    def run_zone(zone, system, user_text_fn, validator):
        idx = [i for i, im in enumerate(images) if im["zone"] == zone and urls[i]]
        results = []
        for chunk in _chunks(idx, cfg["AI_BATCH_SIZE"]):
            res = ai.chat_json(system, user_text_fn(len(chunk)), [urls[i] for i in chunk],
                               lambda obj, n=len(chunk): validator(obj, n))
            ex.apply_image_report(images, chunk, res["images"])
            results.append(res)
        return results

    try:
        syl_results = run_zone("syllabus", ex.SYLLABUS_SYSTEM, ex.syllabus_user_text, ex.validate_syllabus) if syllabus_up else []
        known = [t["name"] for t in ex.merge_syllabus_topics(syl_results)]
        q_results = run_zone("questions", ex.QUESTIONS_SYSTEM,
                             lambda n: ex.questions_user_text(n, known), ex.validate_questions) if question_up else []
    except ai.AIError as exc:
        return error(exc.message, exc.status)

    result = ex.build_analysis(mode, images, syl_results, q_results)
    if not result["topics"]:
        return error("We couldn't find any usable study content in your images. Try sharper, well-lit photos "
                     "of the printed text.", 422, images=images)

    analysis = Analysis(user_id=user.id, mode=mode, result_json=json.dumps(result, ensure_ascii=False))
    db.session.add(analysis)
    db.session.commit()
    return jsonify({"analysis_id": analysis.id,
                    "redirect": url_for("analysis.analysis_page", analysis_id=analysis.id),
                    "warnings": result["warnings"]}), 201


# ------------------------------------------------------------------ review page + data
@bp.route("/analysis/<int:analysis_id>")
@login_required
def analysis_page(analysis_id: int):
    get_owned_or_404(Analysis, analysis_id)
    return render_template("analysis.html", analysis_id=analysis_id)


@bp.route("/api/analyses/<int:analysis_id>")
@login_required
def get_analysis(analysis_id: int):
    a = get_owned_or_404(Analysis, analysis_id)
    result = json.loads(a.result_json)
    confirmed = json.loads(a.confirmed_json) if a.confirmed_json else None
    kept = {t["key"]: t["name"] for t in confirmed["topics"]} if confirmed else None
    topics = []
    for t in result["topics"]:
        t = dict(t)
        t["selected"] = True if kept is None else t["key"] in kept
        if kept and t["key"] in kept:
            t["name"] = kept[t["key"]]
        topics.append(t)
    return jsonify({
        "id": a.id, "mode": a.mode, "created_at": a.created_at.isoformat() + "Z",
        "images": result["images"], "topics": topics, "questions": result["questions"],
        "warnings": result.get("warnings", []), "confirmed": confirmed is not None,
    })


# ------------------------------------------------------------------ confirm topics
def _get_or_create_topic(user_id: int, unit: str, name: str, subtopics: list, concepts: list) -> Topic:
    topic = Topic.query.filter(Topic.user_id == user_id,
                               func.lower(Topic.unit) == unit.lower(),
                               func.lower(Topic.name) == name.lower()).first()
    payload = {"subtopics": subtopics, "concepts": concepts}
    if topic is None:
        topic = Topic(user_id=user_id, unit=unit, name=name, concepts=json.dumps(payload, ensure_ascii=False))
        db.session.add(topic)
        db.session.flush()  # assigns topic.id
    else:  # same topic seen before: keep what we knew and add anything new
        old = json.loads(topic.concepts) if topic.concepts else {}
        merged = {
            "subtopics": ex._unique(list(old.get("subtopics", [])) + subtopics, 15),
            "concepts": ex._unique(list(old.get("concepts", [])) + concepts, 10),
        }
        topic.concepts = json.dumps(merged, ensure_ascii=False)
    return topic


@bp.route("/api/topics", methods=["PUT"])
@login_required
def confirm_topics():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return error("Request body must be a JSON object.", 400)
    aid = data.get("analysis_id")
    if isinstance(aid, bool) or not isinstance(aid, int):
        return error("analysis_id is required.", 400)
    analysis = get_owned_or_404(Analysis, aid)
    result = json.loads(analysis.result_json)
    base = {t["key"]: t for t in result["topics"]}

    items = data.get("topics")
    if not isinstance(items, list) or len(items) > ex.MAX_TOPICS:
        return error("topics must be a list.", 400)

    chosen, seen = [], set()
    for item in items:
        if not isinstance(item, dict) or item.get("key") not in base:
            return error("Unknown topic in request.", 400)
        key = item["key"]
        if key in seen:
            continue
        seen.add(key)
        if item.get("selected") is True:
            name = ex.clip(item.get("name"), 200)
            if not name:
                return error("Topic names cannot be empty.", 400)
            chosen.append((base[key], name))
    if not chosen:
        return error("Select at least one topic to continue.", 400)

    user = current_user()
    key_to_topic: dict[str, Topic] = {}
    for src, name in chosen:  # unit/concepts come from OUR stored analysis, never from the client
        key_to_topic[src["key"]] = _get_or_create_topic(
            user.id, src["unit"] or ex.DEFAULT_UNIT, name, src["subtopics"], src["concepts"])

    confirmed = {
        "confirmed_at": datetime.utcnow().isoformat() + "Z",
        "topics": [{"key": src["key"], "id": key_to_topic[src["key"]].id, "unit": key_to_topic[src["key"]].unit,
                    "name": key_to_topic[src["key"]].name, "subtopics": src["subtopics"], "concepts": src["concepts"]}
                   for src, _ in chosen],
        "questions": [{"text": q["text"], "difficulty": q["difficulty"], "topic_id": key_to_topic[q["topic_key"]].id}
                      for q in result["questions"] if q["topic_key"] in key_to_topic],
    }
    analysis.confirmed_json = json.dumps(confirmed, ensure_ascii=False)
    db.session.commit()

    distinct = {t.id: t for t in key_to_topic.values()}
    return jsonify({"ok": True, "analysis_id": analysis.id,
                    "topics": [{"id": t.id, "name": t.name, "unit": t.unit} for t in distinct.values()]})
