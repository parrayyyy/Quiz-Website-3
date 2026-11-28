"""Image upload endpoints (Stage 2).

Security model:
  * the file CONTENT is verified with Pillow, the extension alone is never trusted
  * every image is re-encoded (strips EXIF/GPS and any hidden payload) and resized
  * files live in UPLOAD_DIR/<user_id>/<random>.jpg, OUTSIDE the static folder
  * the original filename is sanitised and only stored as a display label
  * every read/delete goes through get_owned_or_404 (other users get 404)
"""
import io
import os
import uuid
import warnings

from flask import Blueprint, current_app, jsonify, render_template, request, send_file
from PIL import Image, ImageOps
from werkzeug.utils import secure_filename

from .models import Upload, db
from .utils import current_user, error, get_owned_or_404, login_required

bp = Blueprint("uploads", __name__)

ZONES = ("syllabus", "questions")
ALLOWED_EXT = ("jpg", "jpeg", "png", "webp")
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_SIDE = 2000          # longest side after resize (px)
MIN_SIDE = 100           # smaller than this is unreadable
JPEG_QUALITY = 85
Image.MAX_IMAGE_PIXELS = 50_000_000  # decompression-bomb guard (Pillow errors at 2x this)


class ImageRejected(Exception):
    """Raised with a human-readable reason shown to the user."""


# ------------------------------------------------------------------ helpers
def _user_dir(user_id: int) -> str:
    return os.path.join(current_app.config["UPLOAD_DIR"], str(user_id))


def _file_path(upload: Upload) -> str:
    # stored_name is a server-generated hex name, never user input
    return os.path.join(_user_dir(upload.user_id), upload.stored_name)


def _remove_file(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _clean_name(raw: str | None) -> str:
    name = secure_filename(raw or "") or "image"
    return name[:200]


def _serialize(u: Upload) -> dict:
    return {
        "id": u.id,
        "zone": u.zone,
        "name": u.original_name,
        "size_bytes": u.size_bytes,
        "url": f"/api/uploads/{u.id}/file",
        "created_at": u.created_at.isoformat() + "Z",
    }


def _limits() -> dict:
    cfg = current_app.config
    return {"max_files": cfg["MAX_FILES_PER_ZONE"], "max_file_mb": cfg["MAX_FILE_MB"],
            "allowed": list(ALLOWED_EXT)}


def process_image(data: bytes) -> bytes:
    """Verify `data` is a real JPEG/PNG/WebP, then return a clean, resized JPEG."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as probe:
                fmt = probe.format
                probe.verify()  # structural check; the file must be reopened afterwards
            if fmt not in ALLOWED_FORMATS:
                raise ImageRejected("Unsupported image type. Use JPG, PNG or WebP.")
            with Image.open(io.BytesIO(data)) as img:
                img.load()
                img = ImageOps.exif_transpose(img)  # honour phone-camera rotation
                if min(img.size) < MIN_SIDE:
                    raise ImageRejected(f"Image is too small to read (minimum {MIN_SIDE}px on each side).")
                if img.mode in ("RGBA", "LA", "P"):
                    img = img.convert("RGBA")
                    background = Image.new("RGB", img.size, (255, 255, 255))
                    background.paste(img, mask=img.getchannel("A"))
                    img = background
                elif img.mode != "RGB":
                    img = img.convert("RGB")
                img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
                out = io.BytesIO()
                img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
                return out.getvalue()
    except ImageRejected:
        raise
    except Exception:
        # truncated, corrupt, not an image, decompression bomb, ...
        raise ImageRejected("This file is not a valid image or is too large/corrupt to read.")


# ------------------------------------------------------------------ routes
@bp.route("/upload")
@login_required
def upload_page():
    return render_template("upload.html")


@bp.route("/api/uploads", methods=["GET"])
@login_required
def list_uploads():
    zone = request.args.get("zone")
    if zone is not None and zone not in ZONES:
        return error("zone must be 'syllabus' or 'questions'.", 400)
    q = Upload.query.filter_by(user_id=current_user().id)
    if zone:
        q = q.filter_by(zone=zone)
    rows = q.order_by(Upload.created_at, Upload.id).all()
    return jsonify({"uploads": [_serialize(u) for u in rows], "limits": _limits()})


@bp.route("/api/uploads", methods=["POST"])
@login_required
def create_uploads():
    zone = request.form.get("zone", "")
    if zone not in ZONES:
        return error("zone must be 'syllabus' or 'questions'.", 400)
    files = [f for f in request.files.getlist("files") if f and f.filename]
    if not files:
        return error("No files received.", 400)

    user = current_user()
    cfg = current_app.config
    max_bytes = cfg["MAX_FILE_MB"] * 1024 * 1024
    max_files = cfg["MAX_FILES_PER_ZONE"]
    room = max_files - Upload.query.filter_by(user_id=user.id, zone=zone).count()

    accepted, failed, written = [], [], []
    os.makedirs(_user_dir(user.id), exist_ok=True)

    try:
        for f in files:
            label = _clean_name(f.filename)
            ext = label.rsplit(".", 1)[-1].lower() if "." in label else ""

            if len(accepted) >= room:
                failed.append({"name": label, "reason": f"Limit reached: at most {max_files} images per zone."})
                continue
            if ext not in ALLOWED_EXT:
                failed.append({"name": label, "reason": "Unsupported file type. Use JPG, PNG or WebP."})
                continue
            raw = f.stream.read(max_bytes + 1)  # bounded read: never loads a huge file
            if len(raw) > max_bytes:
                failed.append({"name": label, "reason": f"File is larger than {cfg['MAX_FILE_MB']} MB."})
                continue
            if not raw:
                failed.append({"name": label, "reason": "File is empty."})
                continue
            try:
                clean = process_image(raw)
            except ImageRejected as exc:
                failed.append({"name": label, "reason": str(exc)})
                continue

            stored = f"{uuid.uuid4().hex}.jpg"
            path = os.path.join(_user_dir(user.id), stored)
            with open(path, "wb") as fh:
                fh.write(clean)
            written.append(path)
            row = Upload(user_id=user.id, zone=zone, original_name=label,
                         stored_name=stored, mime_type="image/jpeg", size_bytes=len(clean))
            db.session.add(row)
            accepted.append(row)

        db.session.commit()
    except Exception:
        db.session.rollback()
        for p in written:  # do not leave orphan files if the database write failed
            _remove_file(p)
        raise

    if not accepted:
        reason = failed[0]["reason"] if len(failed) == 1 else "None of the files could be uploaded."
        return error(reason, 400, failed=failed)
    return jsonify({"uploaded": [_serialize(u) for u in accepted], "failed": failed}), 201


@bp.route("/api/uploads/<int:upload_id>/file")
@login_required
def get_file(upload_id: int):
    upload = get_owned_or_404(Upload, upload_id)
    path = _file_path(upload)
    if not os.path.isfile(path):
        return error("File is missing on the server.", 404)
    resp = send_file(path, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "private, max-age=3600"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.route("/api/uploads/<int:upload_id>", methods=["DELETE"])
@login_required
def delete_upload(upload_id: int):
    upload = get_owned_or_404(Upload, upload_id)
    path = _file_path(upload)
    db.session.delete(upload)
    db.session.commit()
    _remove_file(path)  # only after the DB commit succeeded
    return jsonify({"ok": True})


@bp.route("/api/uploads", methods=["DELETE"])
@login_required
def clear_zone():
    zone = request.args.get("zone", "")
    if zone not in ZONES:
        return error("zone must be 'syllabus' or 'questions'.", 400)
    rows = Upload.query.filter_by(user_id=current_user().id, zone=zone).all()
    paths = [_file_path(u) for u in rows]
    for u in rows:
        db.session.delete(u)
    db.session.commit()
    for p in paths:
        _remove_file(p)
    return jsonify({"ok": True, "deleted": len(paths)})
