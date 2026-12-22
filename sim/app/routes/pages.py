from flask import Blueprint, render_template

from app.routes.auth import get_current_user

pages_bp = Blueprint("pages", __name__)


@pages_bp.route("/")
def index():
    return render_template("index.html", current_user=get_current_user())
