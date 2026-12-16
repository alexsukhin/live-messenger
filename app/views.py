"""JSON routes used by the page scripts. Each one checks that the caller may see what they ask for."""
import base64
import json
from functools import wraps

from flask import Blueprint, Response, abort, g, jsonify, request
from flask_login import current_user

from . import limiter, queries
from .demo import userFromToken
from .limits import storageError

views = Blueprint("views", __name__)


def chatUserRequired(view):
    """Accepts a logged-in user, or a demo user through its token. Sets g.user."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        token = request.headers.get("X-Demo-Token")
        if token:
            g.user = userFromToken(token)
        else:
            g.user = current_user if current_user.is_authenticated else None
        if g.user is None:
            return jsonify(error="You are not logged in."), 401
        return view(*args, **kwargs)
    return wrapped


def requireConnection(otherID):
    # 404 and not 403, so the reply does not reveal whether the user exists
    if not queries.connectionExists(g.user.id, otherID):
        abort(404)


def isBase64(value, minBytes, maxBytes):
    if not isinstance(value, str) or len(value) > maxBytes * 2:
        return False
    try:
        return minBytes <= len(base64.b64decode(value, validate=True)) <= maxBytes
    except ValueError:
        return False


def validPublicKey(value):
    """Only a public RSA-2048 JWK. Anything holding a private part is refused."""
    if not isinstance(value, dict) or set(value) - {"kty", "n", "e", "alg", "ext", "key_ops"}:
        return False
    return value.get("kty") == "RSA" and value.get("e") == "AQAB" and \
        isinstance(value.get("n"), str) and len(value["n"]) == 342


@views.errorhandler(404)
def notFound(_error):
    return jsonify(error="Not found."), 404


@views.get("/get-chat-users")
@chatUserRequired
def getChatUsers():
    return jsonify(queries.getChatUsers(g.user.id))


@views.get("/get-connections/<int:userID>")
@chatUserRequired
def getConnections(userID):
    """Your own contacts, or those of a direct contact (used for suggestions)."""
    if userID != g.user.id:
        requireConnection(userID)
    return jsonify(queries.getConnections(userID))


@views.post("/insert-connection/<int:otherID>")
@chatUserRequired
def insertConnection(otherID):
    """Adds a suggested user. Only works for someone you share a contact with."""
    if otherID == g.user.id or not queries.shareConnection(g.user.id, otherID):
        abort(404)
    queries.insertConnection(g.user.id, otherID)
    return jsonify(ok=True)


@views.get("/get-RSA-public-key/<int:userID>")
@chatUserRequired
def getPublicKey(userID):
    if userID != g.user.id:
        requireConnection(userID)
    user = queries.getUserByID(userID)
    return jsonify(json.loads(user.publicRSAKey) if user and user.publicRSAKey else None)


@views.post("/update-RSA-public-key")
@chatUserRequired
def updatePublicKey():
    data = request.get_json(silent=True)
    publicKey = data.get("publicKey") if isinstance(data, dict) else None
    if not validPublicKey(publicKey):
        return jsonify(error="That is not a valid public key."), 400
    queries.updateRSAPublicKey(g.user.id, json.dumps(publicKey))
    return jsonify(ok=True)


@views.post("/insert-session/<int:recipientID>")
@chatUserRequired
@limiter.limit("60 per minute")
def insertSession(recipientID):
    requireConnection(recipientID)
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    senderKey, recipientKey = data.get("senderEncryptedAESKey"), data.get("recipientEncryptedAESKey")
    if not (isBase64(senderKey, 256, 256) and isBase64(recipientKey, 256, 256)):
        return jsonify(error="Invalid session keys."), 400
    error = storageError(g.user, 0)
    if error:
        return jsonify(error=error), 507
    return jsonify(sessionID=queries.insertSession(g.user.id, recipientID, senderKey, recipientKey))


@views.get("/get-chat-messages/<int:otherID>")
@chatUserRequired
def getChatMessages(otherID):
    requireConnection(otherID)
    return jsonify(queries.getChatMessages(g.user.id, otherID))


@views.get("/get-file/<int:messageID>")
@chatUserRequired
def getFile(messageID):
    """Still encrypted. Only the two people in the chat can download it."""
    message = queries.getMessage(messageID)
    if message is None or g.user.id not in (message["SenderID"], message["RecipientID"]):
        abort(404)
    content = queries.getFile(messageID)
    if content is None:
        abort(404)
    return Response(content, mimetype="application/octet-stream", headers={"Content-Disposition": "attachment"})
