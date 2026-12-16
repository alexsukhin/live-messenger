import os
import secrets
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, request, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from . import queries
from .db import getDB, initDB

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


def environmentSecret():
    secret = os.getenv("SECRET_KEY")
    if secret and len(secret) < 32:
        raise RuntimeError("SECRET_KEY must be at least 32 characters. See .env.example.")
    return secret


def failure(code, title, message):
    """Page scripts get JSON. Anything else gets a page."""
    if "X-CSRFToken" in request.headers:
        return jsonify(error=message), code
    return render_template("error.html", title=title, message=message), code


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
        USER_MAX_BYTES=100 * 1024 * 1024,
        MAX_CONTENT_LENGTH=256 * 1024,
        ALLOW_SIGNUP=os.getenv("ALLOW_SIGNUP", "1") != "0",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SECURE_COOKIES", "0") == "1",
        WTF_CSRF_TIME_LIMIT=None,
        DEMO_MINUTES=30,
        DEMO_MAX_MESSAGES=100,
        DEMO_MAX_FILE_BYTES=1024 * 1024,
        DEMO_MAX_BYTES=3 * 1024 * 1024,
        DEMO_MAX_ACTIVE=200,
        DEMO_MAX_TOTAL_BYTES=100 * 1024 * 1024,
    )
    app.config.update(overrides)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = environmentSecret() or localSecret(dataDir)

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
    # Added last so that it covers Socket.IO too. Gives the visitor's own address, host and https
    if os.getenv("TRUST_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    app.before_request(purgeExpired)
    app.register_blueprint(routes)
    app.register_blueprint(views)
    app.register_blueprint(demo)

    @loginManager.user_loader
    def loadUser(loginID):
        return queries.getUserByLogin(loginID)

    @loginManager.unauthorized_handler
    def unauthorized():
        return redirect(url_for("routes.login"))

    @app.errorhandler(CSRFError)
    def csrfFailed(_error):
        return failure(400, "Page expired", "This page is out of date. Go back, refresh it and try again.")

    @app.errorhandler(429)
    def tooMany(_error):
        return failure(429, "Slow down", "Too many attempts. Wait a few minutes and try again.")

    @app.errorhandler(404)
    @app.errorhandler(405)
    def notFound(error):
        return failure(error.code, "Not found", "There is nothing at this address.")

    @app.errorhandler(413)
    def tooLarge(_error):
        return failure(413, "Too large", "That was too large to send.")

    @app.errorhandler(500)
    def serverError(_error):
        return failure(500, "Something broke", "That did not work. Try again in a moment.")

    # Hosts call this every few seconds, which also keeps expired demos from lingering on a quiet site
    @app.get("/health")
    def health():
        getDB().execute("SELECT 1 FROM users LIMIT 1")
        return jsonify(status="ok")

    @app.after_request
    def securityHeaders(response):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data:; connect-src 'self' ws: wss:; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if app.config["SESSION_COOKIE_SECURE"]:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    return app
