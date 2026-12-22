"""Authentication & Role-Based Access Control (Admin / User) blueprint."""

from __future__ import annotations

import re
from functools import wraps

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from app.database import get_db

auth_bp = Blueprint("auth", __name__)


def get_current_user() -> dict | None:
    """Return the signed-in user dict from session, verifying still active in SQLite."""
    user_id = session.get("user_id")
    if not user_id:
        return None
    db = get_db()
    row = db.execute(
        "SELECT id, username, full_name, role, is_active, last_login_at, created_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if not row or not row["is_active"]:
        session.clear()
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "full_name": row["full_name"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "last_login_at": row["last_login_at"],
        "created_at": row["created_at"],
    }


def admin_required(fn):
    """Require an authenticated admin user for sensitive API actions."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_app.config.get("AUTH_REQUIRED", True):
            return fn(*args, **kwargs)
        user = get_current_user()
        if not user:
            return jsonify({"error": "Authentication required.", "error_code": "AUTH_REQUIRED"}), 401
        if user["role"] != "admin":
            return jsonify({
                "error": "Admin access required for this action.",
                "error_code": "FORBIDDEN_ADMIN_ONLY",
            }), 403
        return fn(*args, **kwargs)
    return wrapper


@auth_bp.route("/login", methods=["GET"])
def login_page():
    if get_current_user():
        return redirect(url_for("pages.index"))
    role_hint = (request.args.get("role") or "user").strip().lower()
    if role_hint not in {"admin", "user"}:
        role_hint = "user"
    registered = request.args.get("registered") == "1"
    return render_template("login.html", initial_role=role_hint, registered=registered)


@auth_bp.route("/register", methods=["GET"])
def register_page():
    if get_current_user():
        return redirect(url_for("pages.index"))
    return render_template("register.html")


@auth_bp.route("/api/auth/register", methods=["POST"])
def api_register():
    """Public self-registration endpoint. Always creates a standard 'user' account (never admin)."""
    payload = request.get_json(silent=True) or {}
    full_name = str(payload.get("full_name") or "").strip()
    username = str(payload.get("username") or "").strip().lower()
    password = str(payload.get("password") or "")
    confirm_password = str(payload.get("confirm_password") or "")

    if not full_name or len(full_name) < 2:
        return jsonify({"error": "Please enter your full name (at least 2 characters)."}), 400
    if not re.fullmatch(r"[a-z0-9._-]{3,32}", username):
        return jsonify({
            "error": "Username must be 3–32 characters using only letters, numbers, dots, underscores, or hyphens.",
        }), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters long."}), 400
    if confirm_password and password != confirm_password:
        return jsonify({"error": "Passwords do not match."}), 400

    db = get_db()
    existing = db.execute("SELECT id FROM users WHERE LOWER(username) = ?", (username,)).fetchone()
    if existing:
        return jsonify({"error": f"Username '{username}' is already taken. Please choose another."}), 409

    cur = db.execute(
        "INSERT INTO users (username, full_name, password_hash, role, is_active) VALUES (?, ?, ?, 'user', 1)",
        (username, full_name, generate_password_hash(password)),
    )
    db.commit()

    return jsonify({
        "message": "Account created successfully! Redirecting to User Login...",
        "user": {
            "id": cur.lastrowid,
            "username": username,
            "full_name": full_name,
            "role": "user",
        },
        "redirect": "/login?role=user&registered=1",
    }), 201


@auth_bp.route("/logout", methods=["GET"])
def logout_redirect():
    session.clear()
    return redirect(url_for("auth.login_page"))


@auth_bp.route("/api/auth/login", methods=["POST"])
def api_login():
    payload = request.get_json(silent=True) or {}
    username = str(payload.get("username") or "").strip().lower()
    password = str(payload.get("password") or "")
    requested_role = str(payload.get("role") or "").strip().lower()

    if not username or not password:
        return jsonify({"error": "Please enter both username and password."}), 400
    if requested_role and requested_role not in {"admin", "user"}:
        return jsonify({"error": "Invalid login type selected."}), 400

    db = get_db()
    row = db.execute(
        "SELECT id, username, full_name, password_hash, role, is_active FROM users WHERE LOWER(username) = ?",
        (username,),
    ).fetchone()

    if not row or not check_password_hash(row["password_hash"], password):
        return jsonify({"error": "Invalid username or password."}), 401

    if not row["is_active"]:
        return jsonify({"error": "This account has been disabled. Contact an administrator."}), 403

    if requested_role and row["role"] != requested_role:
        expected_label = "Admin Login" if row["role"] == "admin" else "User Login"
        return jsonify({
            "error": f"This account belongs to {row['role'].upper()}. Please switch to the '{expected_label}' tab.",
            "error_code": "ROLE_MISMATCH",
        }), 403

    db.execute("UPDATE users SET last_login_at = datetime('now') WHERE id = ?", (row["id"],))
    db.commit()

    session.clear()
    session["user_id"] = row["id"]
    session["role"] = row["role"]
    session.permanent = bool(payload.get("remember", False))

    return jsonify({
        "message": "Login successful.",
        "user": {
            "id": row["id"],
            "username": row["username"],
            "full_name": row["full_name"],
            "role": row["role"],
        },
        "redirect": "/",
    })


@auth_bp.route("/api/auth/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"message": "Signed out successfully.", "redirect": "/login"})


@auth_bp.route("/api/auth/me", methods=["GET"])
def api_me():
    user = get_current_user()
    if not user:
        return jsonify({"error": "Not authenticated."}), 401
    return jsonify({"user": user})


@auth_bp.route("/api/auth/users", methods=["GET"])
@admin_required
def list_users():
    db = get_db()
    rows = db.execute(
        "SELECT id, username, full_name, role, is_active, last_login_at, created_at FROM users ORDER BY role ASC, username ASC"
    ).fetchall()
    return jsonify({
        "users": [
            {
                "id": r["id"],
                "username": r["username"],
                "full_name": r["full_name"],
                "role": r["role"],
                "is_active": bool(r["is_active"]),
                "last_login_at": r["last_login_at"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    })


@auth_bp.route("/api/auth/users", methods=["POST"])
@admin_required
def create_user():
    payload = request.get_json(silent=True) or {}
    username = str(payload.get("username") or "").strip().lower()
    full_name = str(payload.get("full_name") or "").strip()
    password = str(payload.get("password") or "")
    role = str(payload.get("role") or "user").strip().lower()

    if not username or len(username) < 3 or " " in username:
        return jsonify({"error": "Username must be at least 3 characters with no spaces."}), 400
    if not full_name:
        return jsonify({"error": "Full name is required."}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters."}), 400
    if role not in {"admin", "user"}:
        return jsonify({"error": "Role must be 'admin' or 'user'."}), 400

    db = get_db()
    existing = db.execute("SELECT id FROM users WHERE LOWER(username) = ?", (username,)).fetchone()
    if existing:
        return jsonify({"error": f"Username '{username}' already exists."}), 409

    cur = db.execute(
        "INSERT INTO users (username, full_name, password_hash, role, is_active) VALUES (?, ?, ?, ?, 1)",
        (username, full_name, generate_password_hash(password), role),
    )
    db.commit()

    return jsonify({
        "message": f"Account '{username}' created.",
        "user": {
            "id": cur.lastrowid,
            "username": username,
            "full_name": full_name,
            "role": role,
            "is_active": True,
        },
    }), 201


@auth_bp.route("/api/auth/users/<int:user_id>", methods=["PATCH"])
@admin_required
def update_user(user_id: int):
    payload = request.get_json(silent=True) or {}
    db = get_db()
    existing = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not existing:
        return jsonify({"error": f"User #{user_id} not found."}), 404

    current = get_current_user()
    if current and current["id"] == user_id and payload.get("is_active") is False:
        return jsonify({"error": "You cannot disable your own active admin account."}), 400

    full_name = str(payload.get("full_name", existing["full_name"])).strip() or existing["full_name"]
    role = str(payload.get("role", existing["role"])).strip().lower()
    if role not in {"admin", "user"}:
        return jsonify({"error": "Role must be 'admin' or 'user'."}), 400
    is_active = int(bool(payload["is_active"])) if "is_active" in payload else existing["is_active"]

    if payload.get("password"):
        new_pw = str(payload["password"])
        if len(new_pw) < 6:
            return jsonify({"error": "New password must be at least 6 characters."}), 400
        db.execute(
            "UPDATE users SET full_name = ?, role = ?, is_active = ?, password_hash = ? WHERE id = ?",
            (full_name, role, is_active, generate_password_hash(new_pw), user_id),
        )
    else:
        db.execute(
            "UPDATE users SET full_name = ?, role = ?, is_active = ? WHERE id = ?",
            (full_name, role, is_active, user_id),
        )
    db.commit()
    return jsonify({"message": "Account updated."})
