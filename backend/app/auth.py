"""Register / login / logout. Session based, hashed passwords."""
import re

from flask import (Blueprint, current_app, jsonify, redirect, render_template,
                   request, session, url_for)
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from .models import User, db
from .utils import current_user, login_required, rate_limit_auth, safe_next_url, wants_json

bp = Blueprint("auth", __name__, url_prefix="/auth")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Compared against when the email is unknown, so timing does not reveal valid emails.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def _payload() -> dict:
    if request.is_json:
        return request.get_json(silent=True) or {}
    return request.form.to_dict()


def _fail(template: str, message: str, status: int, **ctx):
    """JSON error for API clients, re-rendered form for browsers."""
    if wants_json():
        return jsonify({"error": {"status": status, "message": message}}), status
    return render_template(template, error=message, **ctx), status


def registration_open() -> bool:
    """Open when enabled in .env, and ALWAYS for the very first account (so a fresh install can't lock you out)."""
    return bool(current_app.config["ALLOW_REGISTRATION"]) or User.query.count() == 0


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        if current_user():
            return redirect(url_for("dashboard.index"))
        return render_template("register.html", closed=not registration_open())

    if not registration_open():
        return _fail("register.html", "New accounts are turned off on this site.", 403, closed=True)

    limited = rate_limit_auth("register")
    if limited:
        return _fail("register.html", "Too many attempts. Please wait a minute and try again.", 429)

    data = _payload()
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    ctx = {"name": name, "email": email}

    if not name or len(name) > 100:
        return _fail("register.html", "Please enter your name (max 100 characters).", 400, **ctx)
    if len(email) > 255 or not EMAIL_RE.match(email):
        return _fail("register.html", "Please enter a valid email address.", 400, **ctx)
    min_len = current_app.config["MIN_PASSWORD_LENGTH"]
    if len(password) < min_len:
        return _fail("register.html", f"Password must be at least {min_len} characters.", 400, **ctx)
    if len(password) > 128:
        return _fail("register.html", "Password is too long (max 128 characters).", 400, **ctx)

    if User.query.filter_by(email=email).first():
        return _fail("register.html", "An account with this email already exists.", 409, **ctx)

    user = User(name=name, email=email, password_hash=generate_password_hash(password))
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:  # two simultaneous registrations with the same email
        db.session.rollback()
        return _fail("register.html", "An account with this email already exists.", 409, **ctx)

    session.clear()
    session["user_id"] = user.id
    session.permanent = True
    if wants_json():
        return jsonify({"user": {"id": user.id, "name": user.name, "email": user.email}}), 201
    return redirect(url_for("dashboard.index"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        if current_user():
            return redirect(url_for("dashboard.index"))
        return render_template("login.html", next=safe_next_url(request.args.get("next")))

    limited = rate_limit_auth("login")
    if limited:
        return _fail("login.html", "Too many attempts. Please wait a minute and try again.", 429)

    data = _payload()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    next_url = safe_next_url(data.get("next"))

    user = User.query.filter_by(email=email).first()
    # Same work and same message for "no such email" and "wrong password".
    ok = check_password_hash(user.password_hash if user else _DUMMY_HASH, password)
    if not user or not ok:
        return _fail("login.html", "Invalid email or password.", 401, email=email, next=next_url)

    session.clear()  # drop any pre-login session data (session fixation)
    session["user_id"] = user.id
    session.permanent = True
    if wants_json():
        return jsonify({"user": {"id": user.id, "name": user.name, "email": user.email}})
    return redirect(next_url or url_for("dashboard.index"))


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    if wants_json():
        return jsonify({"ok": True})
    return redirect(url_for("auth.login"))
