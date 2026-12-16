"""The public demo: two throwaway users on one page, and a view of what the server stored."""
import base64
import math
import secrets
import time

from flask import Blueprint, current_app, jsonify, render_template, request
from itsdangerous import BadSignature, URLSafeSerializer

from . import limiter, queries

demo = Blueprint("demo", __name__)


def serializer():
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt="demo-user")


def userFromToken(token):
    """Demo users have no password or cookie, only a signed token held by the page."""
    try:
        user = queries.getUserByID(serializer().loads(token))
    except (BadSignature, TypeError):
        return None
    return user if user and user.demoID else None


def deleteExpired():
    queries.deleteExpiredUsers()
    current_app.extensions["nextDemoExpiry"] = queries.getNextExpiry() or math.inf


def purgeExpired():
    """Runs before requests, but only uses the database once a demo has ended, so that Neon can sleep."""
    if request.endpoint not in ("static", "health") and time.time() >= current_app.extensions["nextDemoExpiry"]:
        deleteExpired()


@demo.get("/demo")
def page():
    return render_template("demo.html")


@demo.post("/demo/start")
@limiter.limit("10 per minute; 60 per hour")
def start():
    if queries.countDemos() >= current_app.config["DEMO_MAX_ACTIVE"]:
        return jsonify(error="The demo is busy. Try again in a few minutes."), 503
    demoID = secrets.token_hex(6)
    expiresAt = int(time.time()) + current_app.config["DEMO_MINUTES"] * 60
    users = []
    for name in ("Alice", "Bob"):
        userID = queries.insertUser(f"{name.lower()}-{demoID}", None, name, "Demo", demoID, expiresAt)
        users.append({"userID": userID, "firstName": name, "token": serializer().dumps(userID)})
    queries.insertConnection(users[0]["userID"], users[1]["userID"])
    extensions = current_app.extensions
    extensions["nextDemoExpiry"] = min(extensions["nextDemoExpiry"], expiresAt)
    return jsonify(users=users, expiresAt=expiresAt)


@demo.get("/demo/server-view")
def serverView():
    """The real stored rows for this demo, read back from the database."""
    user = userFromToken(request.headers.get("X-Demo-Token", ""))
    if user is None:
        return jsonify(error="This demo has expired."), 401
    names = {u["UserID"]: u["FirstName"] for u in queries.getDemoUsers(user.demoID)}
    messages = []
    for row in queries.getDemoMessages(user.demoID):
        content = row["EncryptedContent"]
        if content is None:
            content = (row["FileStart"] or b"").hex(" ")
        messages.append({
            "messageID": row["MessageID"], "sender": names[row["SenderID"]], "recipient": names[row["RecipientID"]],
            "timestamp": row["Timestamp"], "dataFormat": row["DataFormat"], "size": row["Size"],
            "cipher": row["Cipher"],
            "IV": row["IV"], "salt": row["Salt"], "content": content,
        })
    return jsonify(messages=messages)


@demo.post("/demo/tamper")
@limiter.limit("60 per minute")
def tamper():
    """Lets a visitor play a dishonest server, inside their own demo chat only."""
    user = userFromToken(request.headers.get("X-Demo-Token", ""))
    if user is None:
        return jsonify(error="This demo has expired."), 401
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    messageID, content = data.get("messageID"), data.get("content")
    try:
        size = len(base64.b64decode(content, validate=True))
    except (TypeError, ValueError):
        return jsonify(error="That is not valid scrambled text."), 400
    if type(messageID) is not int or not queries.changeDemoMessage(user.demoID, messageID, content, size):
        return jsonify(error="There is no such message in this demo."), 404
    return jsonify(ok=True)
