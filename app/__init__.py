import os
import secrets
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from flask import Flask, current_app, g, jsonify, redirect, render_template, request, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import AnonymousUserMixin, LoginManager
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from . import queries
from .db import initDB

csrf = CSRFProtect()
loginManager = LoginManager()

MB = 1024 * 1024
MAX_FILE_BYTES = 5 * MB


def visitorAddress():
    """Who to count for the rate limits. Some hosts give the visitor's address in a header of their own."""
    return request.headers.get(current_app.config["CLIENT_IP_HEADER"], "") or get_remote_address()


limiter = Limiter(visitorAddress, storage_uri="memory://")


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


def chosenPostgres():
    """The address of the Postgres database, or None for SQLite.

    DATABASE_URL does nothing without USE_POSTGRES=1, so an address left in .env cannot change where data goes.
    """
    if os.getenv("USE_POSTGRES") != "1":
        if os.getenv("RENDER"):
            raise RuntimeError("Render deletes local files when it restarts, so SQLite would lose everything. "
                               "Set USE_POSTGRES=1 and DATABASE_URL.")
        return None
    url = os.getenv("DATABASE_URL") or ""
    if not url.startswith(("postgresql://", "postgres://")):
        raise RuntimeError("USE_POSTGRES is 1, so DATABASE_URL must be set to an address that starts with postgresql://")
    return url


def failure(code, title, message, **extra):
    """Page scripts get JSON. Anything else gets a page."""
    if "X-CSRFToken" in request.headers:
        return jsonify(error=message, **extra), code
    return render_template("error.html", title=title, message=message), code


def createApp(**overrides):
    load_dotenv()
    app = Flask(__name__)

    postgresURL = overrides.pop("POSTGRES_URL", None) or chosenPostgres()
    dataDir = Path(overrides.pop("DATA_DIR", None) or os.getenv("DATA_DIR") or app.instance_path).resolve()

    app.config.update(
        DATABASE=str(dataDir / "messenger.db"),
        MAX_FILE_BYTES=MAX_FILE_BYTES,
        USER_MAX_BYTES=100 * MB,
        MAX_TOTAL_BYTES=10 * 1024 * MB,
        MAX_CONTENT_LENGTH=256 * 1024,
        CLIENT_IP_HEADER=os.getenv("CLIENT_IP_HEADER", ""),
        ALLOW_SIGNUP=os.getenv("ALLOW_SIGNUP", "1") != "0",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SECURE_COOKIES", "0") == "1",
        WTF_CSRF_TIME_LIMIT=None,
        DEMO_MINUTES=30,
        DEMO_MAX_MESSAGES=100,
        DEMO_MAX_FILE_BYTES=1 * MB,
        DEMO_MAX_BYTES=3 * MB,
        DEMO_MAX_ACTIVE=200,
        DEMO_MAX_TOTAL_BYTES=100 * MB,
    )
    if postgresURL:
        # Fits in a free 1 GB database, with room for indexes and for rows that are deleted but not yet cleared
        app.config.update(USER_MAX_BYTES=25 * MB, MAX_TOTAL_BYTES=300 * MB, DEMO_MAX_TOTAL_BYTES=60 * MB)
    app.config.update(overrides)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = environmentSecret()
        if not app.config["SECRET_KEY"] and postgresURL:
            raise RuntimeError("SECRET_KEY must be set when using Postgres, or every restart would log everyone out. "
                               "See .env.example.")
    if not postgresURL:
        dataDir.mkdir(parents=True, exist_ok=True)
        app.config["SECRET_KEY"] = app.config["SECRET_KEY"] or localSecret(dataDir)

    from .demo import deleteExpired, demo, purgeExpired
    from .routes import routes
    from .socket import socketio
    from .views import views

    initDB(app, postgresURL)
    with app.app_context():
        deleteExpired()
    if postgresURL:
        app.extensions["postgres"].close()  # Opens again in whichever process serves the app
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

    @app.errorhandler(psycopg.OperationalError)
    def databaseAsleep(error):
        app.logger.error("The database did not answer: %s", type(error).__name__)
        if isinstance(error, psycopg.errors.DiskFull):
            return failure(507, "Storage full", "This server's storage is full.")
        g._login_user = AnonymousUserMixin()  # Or showing the page would look the user up, and fail again
        reply = app.make_response(failure(
            503, "Waking up", "The database is waking up. This page will try again by itself.", retry=True))
        if request.method == "GET":
            reply.headers["Refresh"] = "5"
        return reply

    # Hosts call this every few seconds. It leaves the database alone, because using it would keep Neon awake
    @app.get("/health")
    def health():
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
