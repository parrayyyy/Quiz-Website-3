"""Dashboard (extended in later stages)."""
from flask import Blueprint, render_template

from .models import Attempt, Quiz, RevisitItem, db
from .utils import current_user, login_required

bp = Blueprint("dashboard", __name__)


@bp.route("/")
@login_required
def index():
    user = current_user()
    stats = {
        "quizzes": db.session.query(Quiz).filter_by(user_id=user.id).count(),
        "attempts": db.session.query(Attempt).filter_by(user_id=user.id).count(),
        "revisit": db.session.query(RevisitItem).filter_by(user_id=user.id, status="active").count(),
    }
    return render_template("dashboard.html", user=user, stats=stats)
