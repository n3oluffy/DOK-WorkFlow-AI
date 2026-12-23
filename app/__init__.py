import os
from datetime import timedelta
from pathlib import Path

from flask import Flask, g, request, session
from werkzeug.security import generate_password_hash

from .db import init_db


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    secret = os.environ.get("SECRET_KEY")
    app.config.from_mapping(
        SECRET_KEY=secret,
        MAX_CONTENT_LENGTH=16 * 1024 * 1024,
        UPLOAD_FOLDER=str(Path(app.instance_path) / "uploads"),
        DATABASE=str(Path(app.instance_path) / "workflow.sqlite3"),
        ALLOWED_EXTENSIONS={"pdf", "png", "jpg", "jpeg", "tif", "tiff"},
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "").lower()
        in {"1", "true", "yes"},
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SESSION_REFRESH_EACH_REQUEST=False,
        LOGIN_RATE_LIMIT=5,
        LOGIN_RATE_WINDOW=900,
        LOGIN_RATE_COOLDOWN=900,
        REGISTER_RATE_LIMIT=5,
        REGISTER_RATE_WINDOW=3600,
        REGISTER_RATE_COOLDOWN=3600,
    )
    if test_config:
        app.config.update(test_config)
    configured_secret = app.config.get("SECRET_KEY")
    if (
        not isinstance(configured_secret, str)
        or len(configured_secret) < 32
        or configured_secret == "replace" + "-with-a-random-secret"
    ):
        raise RuntimeError(
            "Set a SECRET_KEY with at least 32 characters before starting the application."
        )
    app.config["DUMMY_PASSWORD_HASH"] = generate_password_hash(
        os.urandom(32).hex(), method="scrypt"
    )
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    init_db(app)

    from .auth import bp as auth_bp
    from .auth import csrf_token, load_current_user, validate_csrf
    from .routes import bp as main_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def csrf_protect():
        # Create the token before rendering any form, including login forms.
        if request.method == "GET" and "_csrf_token" not in session:
            csrf_token()
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            validate_csrf()

    @app.before_request
    def load_user():
        load_current_user()

    @app.context_processor
    def inject_user():
        return {"current_user": getattr(g, "user", None)}

    from .db import close_db

    app.teardown_appcontext(close_db)
    return app
