from pathlib import Path

from flask import Flask, jsonify, redirect, request, url_for
from werkzeug.exceptions import RequestEntityTooLarge

from app.config import Config
from app.database import close_db, init_db
from app.services.dataset_loader import DatasetRepository


def create_app(config_class=Config, test_config=None) -> Flask:
    base_dir = Path(__file__).resolve().parent.parent
    app = Flask(
        __name__,
        template_folder=str(base_dir / "templates"),
        static_folder=str(base_dir / "static"),
    )
    app.config.from_object(config_class)
    if test_config:
        app.config.update(test_config)

    # Ensure runtime folders exist and seed default Admin / User accounts on first run
    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    seed_users = [
        {
            "username": app.config.get("ADMIN_USERNAME", "admin"),
            "password": app.config.get("ADMIN_PASSWORD", "admin123"),
            "full_name": app.config.get("ADMIN_FULL_NAME", "Admin Manager"),
            "role": "admin",
        },
        {
            "username": app.config.get("USER_USERNAME", "user"),
            "password": app.config.get("USER_PASSWORD", "user123"),
            "full_name": app.config.get("USER_FULL_NAME", "Field Sales Rep"),
            "role": "user",
        },
    ]
    init_db(Path(app.config["DATABASE_PATH"]), seed_users=seed_users)

    # Load read-only dataset snapshot from T2 Data & T2 Instructions
    app.dataset_repo = DatasetRepository(Path(app.config["DATASET_PATH"]))

    # Teardown DB connection per request
    app.teardown_appcontext(close_db)

    # Register blueprints
    from app.routes.auth import auth_bp, get_current_user
    from app.routes.pages import pages_bp
    from app.routes.dashboard import dashboard_bp
    from app.routes.clients import clients_bp
    from app.routes.audio import audio_bp
    from app.routes.visits import visits_bp
    from app.routes.followups import followups_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(pages_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(clients_bp)
    app.register_blueprint(audio_bp)
    app.register_blueprint(visits_bp)
    app.register_blueprint(followups_bp)

    # Protect pages & APIs when AUTH_REQUIRED is enabled
    @app.before_request
    def require_authentication():
        if not app.config.get("AUTH_REQUIRED", True):
            return None
        public_paths = {"/login", "/logout", "/register", "/api/auth/login", "/api/auth/logout", "/api/auth/register"}
        if request.path in public_paths or request.path.startswith("/static/"):
            return None
        if get_current_user() is None:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required.", "error_code": "AUTH_REQUIRED"}), 401
            return redirect(url_for("auth.login_page"))
        return None

    # Security headers
    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    # JSON error handlers for API routes
    @app.errorhandler(RequestEntityTooLarge)
    def handle_file_too_large(_err):
        max_mb = int(app.config.get("MAX_CONTENT_LENGTH", 25 * 1024 * 1024) / (1024 * 1024))
        return jsonify({"error": f"Uploaded audio exceeds the {max_mb} MB limit."}), 413

    @app.errorhandler(404)
    def handle_404(_err):
        return jsonify({"error": "Requested resource not found."}), 404

    @app.errorhandler(500)
    def handle_500(_err):
        return jsonify({"error": "An unexpected server error occurred."}), 500

    return app
