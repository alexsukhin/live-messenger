"""Live messages. The server checks who may post where, and passes on ciphertext it cannot read."""
import re
import threading

import psycopg
from flask import current_app, request, session
from flask_login import current_user
from flask_socketio import ConnectionRefusedError, SocketIO, join_room, leave_room

from . import queries
from .demo import userFromToken
from .limits import storageError
from .views import isBase64

MAX_TEXT_BYTES = 16 * 1024
MESSAGE_FIELDS = {"sessionID", "clientID", "dataFormat", "cipher", "IV", "salt", "content"}


def validCipher(cipher, IV, salt, size):
    """Each cipher has its own sizes. XOR content is a 32-byte password check, then whole 16-byte blocks."""
    if cipher == "AES":
        return isBase64(IV, 12, 12) and salt is None and size >= 17
    if cipher == "XOR":
        return isBase64(IV, 16, 16) and isBase64(salt, 16, 16) and size >= 48 and size % 16 == 0
    return False


def userRoom(userID):
    return f"user_{userID}"


def chatRoom(userID, otherID):
    """Joined while userID has the chat with otherID open."""
    return f"room_{userID}_{otherID}"


class ChatSocketIO(SocketIO):
    # Held while checking the limits and storing, so that two messages cannot both take the last of the space
    storing = threading.Lock()

    def room_exists(self, room):
        return room in self.server.manager.rooms.get("/", {})

    def chatUser(self):
        """Looked up on every event, so an expired demo user stops working at once."""
        return queries.getUserByID(session.get("chatUserID"))

    def drop(self, userID):
        """Closes a user's connections. Browsers that are still logged in connect again by themselves."""
        for sid, _ in list(self.server.manager.get_participants("/", userRoom(userID))):
            self.server.disconnect(sid)

    def handle_error(self, error):
        """Runs when an event fails. If the database was asleep or unreachable, the browser is told to try again."""
        asleep = isinstance(error, psycopg.OperationalError) and not isinstance(error, psycopg.errors.DiskFull)
        current_app.logger.error("Socket event failed", exc_info=error)
        if request.event["message"] == "connect":
            raise ConnectionRefusedError("retry" if asleep else "failed")
        return {"error": "The server is not ready.", "retry": True} if asleep else {"error": "Something went wrong."}

    def handle_connect(self, auth=None):
        token = auth.get("demoToken") if isinstance(auth, dict) else None
        if token:
            user = userFromToken(token)
        else:
            user = current_user if current_user.is_authenticated else None
        if user is None:
            return False
        session["chatUserID"] = user.id
        join_room(userRoom(user.id))

    def handle_open_chat(self, otherID):
        user = self.chatUser()
        if user is None or type(otherID) is not int or not queries.connectionExists(user.id, otherID):
            return {"error": "You are not connected to this user."}
        if session.get("openRoom"):
            leave_room(session["openRoom"])
        session["openRoom"] = chatRoom(user.id, otherID)
        join_room(session["openRoom"])
        queries.resetNotificationCounter(user.id, otherID)
        return {"ok": True, "cipher": queries.getCipher(user.id, otherID),
                "contactCipher": queries.getCipher(otherID, user.id)}

    def handle_choose_cipher(self, otherID, cipher):
        """Tells the other person what this one now sends with. It changes nothing about how they send."""
        user = self.chatUser()
        if user is None or type(otherID) is not int or not queries.connectionExists(user.id, otherID):
            return {"error": "You are not connected to this user."}
        if cipher not in ("AES", "XOR"):
            return {"error": "That is not a cipher."}
        queries.updateCipher(user.id, otherID, cipher)
        self.emit("cipher", {"userID": user.id, "cipher": cipher}, to=userRoom(otherID))
        return {"ok": True}

    def handle_close_chat(self):
        if session.get("openRoom"):
            leave_room(session.pop("openRoom"))

    def handle_message(self, data):
        """Stores one encrypted message. The reply tells the sender whether it was saved."""
        user = self.chatUser()
        if user is None:
            return {"error": "You are no longer logged in."}
        if not isinstance(data, dict) or set(data) != MESSAGE_FIELDS:
            return {"error": "That message was not valid."}

        chat = queries.getSession(data["sessionID"]) if type(data["sessionID"]) is int else None
        # Only the person who made a session may post to it
        if chat is None or chat["SenderID"] != user.id or \
                not queries.connectionExists(user.id, chat["RecipientID"]):
            return {"error": "You cannot post to this chat."}

        clientID, content = data["clientID"], data["content"]
        cipher, IV, salt = data["cipher"], data["IV"], data["salt"]
        if not isinstance(clientID, str) or not re.fullmatch(r"[0-9a-f-]{36}", clientID):
            return {"error": "That message was not valid."}

        config = current_app.config
        if data["dataFormat"] == "text" and isBase64(content, 17, MAX_TEXT_BYTES):
            size = len(content) * 3 // 4 - content.count("=")
        elif data["dataFormat"] == "file" and isinstance(content, bytes):
            limit = config["DEMO_MAX_FILE_BYTES"] if user.demoID else config["MAX_FILE_BYTES"]
            if not 17 <= len(content) <= limit:
                return {"error": f"Files can be up to {limit // (1024 * 1024)} MB."}
            size = len(content)
        else:
            return {"error": "That message is too long."}

        if not validCipher(cipher, IV, salt, size):
            return {"error": "That message was not valid."}

        # A file's real name and type are inside its encrypted content, so they never reach the server
        with self.storing:
            error = storageError(user, size)
            if error:
                return {"error": error}
            messageID, new = queries.insertMessage(
                chat, clientID, data["dataFormat"], content, size, cipher, IV, salt)

        row = queries.getMessage(messageID)
        if new:
            recipientID = chat["RecipientID"]
            if not self.room_exists(chatRoom(recipientID, user.id)):
                queries.incrementNotificationCounter(recipientID, user.id)
            self.emit("message", queries.messageFor(recipientID, row), to=userRoom(recipientID))
            # The sender's other tabs. This one already shows the message.
            self.emit("message", queries.messageFor(user.id, row), to=userRoom(user.id), skip_sid=request.sid)
        return {"ok": True, "messageID": messageID, "timestamp": row["Timestamp"]}


socketio = ChatSocketIO()

socketio.on_error_default(socketio.handle_error)
socketio.on_event("connect", socketio.handle_connect)
socketio.on_event("open-chat", socketio.handle_open_chat)
socketio.on_event("close-chat", socketio.handle_close_chat)
socketio.on_event("choose-cipher", socketio.handle_choose_cipher)
socketio.on_event("message", socketio.handle_message)
