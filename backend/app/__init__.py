"""Application factory."""
import logging
import os

from flask import Flask, jsonify, render_template, request
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.exceptions import HTTPException

from .models import db
from .utils import current_user, error, wants_json

csrf = CSRFProtect()

# Scripts may only come from this site (so an injected <script> or onerror= can't run), pages can't be framed.
_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
        "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")

_MESSAGES = {
    400: "Bad request.",
    401: "Please sign in to continue.",
    403: "You don't have permission to do that.",
    404: "We couldn't find that page.",
    405: "That action isn't allowed here.",
    413: "The upload is too large.",
    429: "Too many requests. Please slow down.",
    500: "Something went wrong on our side. Please try again.",
}


def create_app(overrides: dict | None = None) -> Flask:
    from .config import Config  # imported here so a missing SECRET_KEY fails loudly at startup

    # Make sure errors always reach the terminal, with full tracebacks.
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    app = Flask(__name__)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)

    # Uploads live OUTSIDE the static folder (served only through authenticated routes later).
    upload_dir = app.config["UPLOAD_DIR"]
    if not os.path.isabs(upload_dir):
        upload_dir = os.path.join(os.path.dirname(app.root_path), upload_dir)
    app.config["UPLOAD_DIR"] = upload_dir
    os.makedirs(upload_dir, exist_ok=True)

    db.init_app(app)
    csrf.init_app(app)

    from . import analysis, auth, dashboard, library, quizzes, revisit, uploads
    app.register_blueprint(auth.bp)
    app.register_blueprint(dashboard.bp)
    app.register_blueprint(uploads.bp)
    app.register_blueprint(analysis.bp)
    app.register_blueprint(quizzes.bp)
    app.register_blueprint(library.bp)
    app.register_blueprint(revisit.bp)

    @app.context_processor
    def inject_user():
        # If the database is the thing that failed, the error page must still render.
        try:
            user = current_user()
            return {"current_user": user, "revisit_count": revisit.active_count(user.id) if user else 0,
                    "registration_open": auth.registration_open()}
        except Exception:
            app.logger.exception("current_user() failed while rendering a page")
            db.session.rollback()
            return {"current_user": None, "revisit_count": 0, "registration_open": False}

    @app.after_request
    def security_headers(resp):
        h = resp.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        h.setdefault("Content-Security-Policy", _CSP)
        if not request.path.startswith("/static/"):
            h["Cache-Control"] = "no-store"  # private pages/data must not sit in the browser cache (back button after sign-out)
        if app.config.get("SESSION_COOKIE_SECURE"):
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resp

    @app.route("/healthz")
    def healthz():
        """For you and for monitoring: 200 when the app and the database both answer."""
        try:
            db.session.execute(db.text("SELECT 1"))
            return jsonify({"status": "ok", "database": "ok"})
        except Exception:
            app.logger.exception("Health check: database unreachable")
            db.session.rollback()
            return jsonify({"status": "error", "database": "unreachable"}), 503

    # ---- error handlers ----
    def respond(status: int, message: str):
        if wants_json():
            return error(message, status)
        return render_template("error.html", status=status, message=message), status

    @app.errorhandler(CSRFError)
    def handle_csrf(_e):
        return respond(400, "CSRF token missing or invalid. Reload the page and try again.")

    @app.errorhandler(HTTPException)
    def handle_http(e: HTTPException):
        code = e.code or 500
        if code >= 500:  # a 500 must never be silent
            app.logger.error("HTTP %s on %s %s: %s", code, request.method, request.path,
                             getattr(e, "original_exception", None) or e,
                             exc_info=getattr(e, "original_exception", None))
        return respond(code, _MESSAGES.get(code, e.name))

    @app.errorhandler(Exception)
    def handle_unexpected(e):
        app.logger.exception("Unhandled error")  # full trace goes to the log, never to the user
        db.session.rollback()
        return respond(500, _MESSAGES[500])

    return app
