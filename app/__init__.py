import os
import secrets
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, request, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from . import queries
from .db import initDB

csrf = CSRFProtect()
limiter = Limiter(get_remote_address, storage_uri="memory://")
loginManager = LoginManager()

MAX_FILE_BYTES = 5 * 1024 * 1024


def localSecret(dataDir):
    """A random key kept outside the repo, so logins survive a restart."""
    path = dataDir / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text()


def createApp(**overrides):
    load_dotenv()
    app = Flask(__name__)

    dataDir = Path(overrides.pop("DATA_DIR", None) or os.getenv("DATA_DIR") or app.instance_path).resolve()
    uploads = dataDir / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)

    app.config.update(
        DATABASE=str(dataDir / "messenger.db"),
        UPLOAD_DIR=str(uploads),
        MAX_FILE_BYTES=MAX_FILE_BYTES,
        MAX_CONTENT_LENGTH=256 * 1024,
        ALLOW_SIGNUP=os.getenv("ALLOW_SIGNUP", "1") != "0",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SECURE_COOKIES", "0") == "1",
        WTF_CSRF_TIME_LIMIT=None,
        DEMO_MINUTES=30,
        DEMO_MAX_MESSAGES=100,
        DEMO_MAX_FILE_BYTES=1024 * 1024,
        DEMO_MAX_ACTIVE=200,
    )
    app.config.update(overrides)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = os.getenv("SECRET_KEY") or localSecret(dataDir)

    if os.getenv("TRUST_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    from .demo import demo, purgeExpired
    from .routes import routes
    from .socket import socketio
    from .views import views

    initDB(app)
    csrf.init_app(app)
    limiter.init_app(app)
    loginManager.init_app(app)
    # With no cors_allowed_origins set, Socket.IO only accepts pages from this site
    socketio.init_app(app, async_mode="threading", max_http_buffer_size=MAX_FILE_BYTES + 64 * 1024)

    app.before_request(purgeExpired)
    app.register_blueprint(routes)
    app.register_blueprint(views)
    app.register_blueprint(demo)

    @loginManager.user_loader
    def loadUser(userID):
        return queries.getUserByID(userID)

    @loginManager.unauthorized_handler
    def unauthorized():
        return redirect(url_for("routes.login"))

    @app.errorhandler(CSRFError)
    def csrfFailed(_error):
        return jsonify(error="This page is out of date. Refresh it and try again."), 400

    @app.errorhandler(429)
    def tooMany(_error):
        return jsonify(error="Too many attempts. Wait a minute and try again."), 429

    @app.after_request
    def securityHeaders(response):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data:; connect-src 'self' ws: wss:; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    return app
