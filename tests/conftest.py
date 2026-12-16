import base64
import re
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import createApp  # noqa: E402
from app.socket import socketio  # noqa: E402

PASSWORD = "correct horse 9"
PUBLIC_KEY = {"kty": "RSA", "n": "x" * 342, "e": "AQAB", "alg": "RSA-OAEP-256", "ext": True, "key_ops": ["encrypt"]}
WRAPPED = base64.b64encode(b"k" * 256).decode()


class Person:
    """A browser: its cookies, and the CSRF token read from a page."""

    def __init__(self, app, token=None):
        self.app, self.client, self.demoToken = app, app.test_client(), token

    @property
    def headers(self):
        page = self.client.get("/demo").text
        headers = {"X-CSRFToken": re.search(r'name="csrf-token" content="([^"]+)"', page)[1]}
        if self.demoToken:
            headers["X-Demo-Token"] = self.demoToken
        return headers

    def get(self, path):
        return self.client.get(path, headers=self.headers)

    def post(self, path, **kwargs):
        return self.client.post(path, headers=self.headers, **kwargs)

    def signup(self, username, password=PASSWORD):
        reply = self.post("/signup", data={
            "username": username, "password": password, "firstName": username.title(), "lastName": "Test"})
        if reply.status_code == 302:
            from app import queries
            with self.app.app_context():
                self.id = queries.getUser(username).id
        return reply

    def login(self, username, password=PASSWORD):
        return self.post("/login", data={"username": username, "password": password})

    def changePassword(self, new, current=PASSWORD):
        return self.post("/profile", data={"action": "password", "currentPassword": current, "newPassword": new})

    def add(self, other):
        return self.post("/add-user", data={"username": other})

    def socket(self):
        auth = {"demoToken": self.demoToken} if self.demoToken else None
        return socketio.test_client(self.app, flask_test_client=self.client, auth=auth)

    def startSession(self, otherID):
        return self.post(f"/insert-session/{otherID}", json={
            "senderEncryptedAESKey": WRAPPED, "recipientEncryptedAESKey": WRAPPED})


def packet(sessionID, content=None, dataFormat="text", clientID=None, cipher="AES"):
    content = content or b"c" * 48
    b64 = lambda data: base64.b64encode(data).decode()
    return {"sessionID": sessionID, "clientID": clientID or str(uuid.uuid4()), "dataFormat": dataFormat,
            "cipher": cipher, "IV": b64(b"i" * (12 if cipher == "AES" else 16)),
            "salt": None if cipher == "AES" else b64(b"s" * 16),
            "content": content if dataFormat == "file" else b64(content)}


@pytest.fixture
def app(tmp_path):
    return createApp(DATA_DIR=tmp_path, SECRET_KEY="test", TESTING=True, RATELIMIT_ENABLED=False, ALLOW_SIGNUP=True)


@pytest.fixture
def people(app):
    """Ann and Ben are connected. Cat knows Ben only. Eve knows no one."""
    everyone = []
    for name in ("ann", "ben", "cat", "eve"):
        person = Person(app)
        person.signup(name)
        everyone.append(person)
    ann, _ben, cat, _eve = everyone
    ann.add("ben")
    cat.add("ben")
    return everyone


@pytest.fixture
def chat(people):
    """A session from Ann to Ben holding one text and one file."""
    ann, ben, *_ = people
    sessionID = ann.startSession(ben.id).json["sessionID"]
    socket = ann.socket()
    text = socket.emit("message", packet(sessionID), callback=True)
    file = socket.emit("message", packet(sessionID, b"f" * 99, "file"), callback=True)
    assert text["ok"] and file["ok"]
    return {"sessionID": sessionID, "text": text["messageID"], "file": file["messageID"]}
