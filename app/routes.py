"""Pages and forms: sign up, log in, chats, profile."""
import re

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from . import limiter, queries

routes = Blueprint("routes", __name__)

# Checked when a username does not exist, so both failures take about the same time
DUMMY_HASH = generate_password_hash("not a real password")


def validate(username=None, password=None, names=()):
    """Returns the first problem found, or None."""
    for name in names:
        if not 1 <= len(name) <= 25 or not name.isprintable():
            return "Names must be 1 to 25 characters."
    if username is not None and not re.fullmatch(r"[A-Za-z0-9_]{3,20}", username):
        return "Usernames are 3 to 20 letters, numbers or underscores."
    if password is not None and not 8 <= len(password) <= 128:
        return "Passwords must be 8 to 128 characters."
    return None


def field(name):
    return request.form.get(name, "").strip()


@routes.get("/")
def home():
    return redirect(url_for("routes.dashboard" if current_user.is_authenticated else "routes.login"))


@routes.route("/signup", methods=["GET", "POST"])
@limiter.limit("20 per hour", methods=["POST"])
def signup():
    if not current_app.config["ALLOW_SIGNUP"]:
        return redirect(url_for("demo.page"))
    if request.method == "POST":
        username, password = field("username"), request.form.get("password", "")
        firstName, lastName = field("firstName"), field("lastName")
        error = validate(username, password, (firstName, lastName))
        if not error and queries.getUser(username):
            error = "That username is taken."
        if error:
            flash(error, "error")
        else:
            userID = queries.insertUser(username, generate_password_hash(password), firstName, lastName)
            login_user(queries.getUserByID(userID))
            return redirect(url_for("routes.dashboard"))
    return render_template("signup.html")


@routes.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    if request.method == "POST":
        user = queries.getUser(field("username"))
        correct = check_password_hash(user.passwordHash if user else DUMMY_HASH, request.form.get("password", ""))
        if user and correct:
            login_user(user)
            return redirect(url_for("routes.dashboard"))
        flash("Wrong username or password.", "error")
    return render_template("login.html")


@routes.post("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("routes.login"))


@routes.get("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html")


@routes.post("/add-user")
@login_required
@limiter.limit("30 per minute")
def addUser():
    other = queries.getUser(field("username"))
    if other is None:
        flash("No one has that username.", "error")
    elif other.id == current_user.id:
        flash("You cannot add yourself.", "error")
    elif queries.connectionExists(current_user.id, other.id):
        flash(f"{other.username} is already in your chats.", "error")
    else:
        queries.insertConnection(current_user.id, other.id)
    return redirect(url_for("routes.dashboard"))


@routes.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        action, error = request.form.get("action"), None
        if action == "name":
            firstName, lastName = field("firstName"), field("lastName")
            error = validate(names=(firstName, lastName))
            if not error:
                queries.updateName(current_user.id, firstName, lastName)
        elif action == "username":
            username = field("username")
            existing = queries.getUser(username)
            error = validate(username=username)
            if not error and existing and existing.id != current_user.id:
                error = "That username is taken."
            if not error:
                queries.updateUsername(current_user.id, username)
        elif action == "password":
            new = request.form.get("newPassword", "")
            error = validate(password=new)
            if not check_password_hash(current_user.passwordHash, request.form.get("currentPassword", "")):
                error = "Your current password is wrong."
            if not error:
                queries.updatePassword(current_user.id, generate_password_hash(new))
        else:
            error = "Nothing to change."
        flash(error or "Saved.", "error" if error else "success")
        return redirect(url_for("routes.profile"))
    return render_template("profile.html")


@routes.get("/recommendations")
@login_required
def recommendations():
    return render_template("recommendations.html")
