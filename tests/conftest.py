"""Tests run on SQLite. To run them on Postgres, set TEST_DATABASE_URL by hand.

Nothing here reads .env or DATABASE_URL, so the tests can never reach the database the app really uses.
"""
import base64
import os
import re
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app as appPackage  # noqa: E402
from app import createApp  # noqa: E402
from app.db import getDB  # noqa: E402
from app.socket import socketio  # noqa: E402

appPackage.load_dotenv = lambda: None
for name in ("USE_POSTGRES", "DATABASE_URL", "SECRET_KEY", "DATA_DIR", "RENDER"):
    os.environ.pop(name, None)
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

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


def query(app, statement, values=()):
    """Reads or changes the database directly. Returns any rows as tuples."""
    with app.app_context():
        cursor = getDB().execute(statement, values)
        rows = [tuple(row) for row in cursor.fetchall()] if cursor.description else []
        getDB().commit()
        return rows


def columns(app, table):
    with app.app_context():
        return [column[0].lower() for column in getDB().execute(f"SELECT * FROM {table}").description]


@pytest.fixture
def database():
    """Settings for an empty database. On Postgres that is a new schema, which is removed afterwards."""
    if not TEST_DATABASE_URL:
        yield {}
        return
    name = f"test_{uuid.uuid4().hex}"
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        separator = "&" if "?" in TEST_DATABASE_URL else "?"
        yield {"POSTGRES_URL": f"{TEST_DATABASE_URL}{separator}options=-csearch_path%3D{name}"}
        db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))


@pytest.fixture
def app(tmp_path, database):
    app = createApp(DATA_DIR=tmp_path / "data", SECRET_KEY="test", TESTING=True, RATELIMIT_ENABLED=False,
                    ALLOW_SIGNUP=True, **database)
    yield app
    if "postgres" in app.extensions:
        app.extensions["postgres"].close()
        assert not (tmp_path / "data").exists()  # nothing may depend on the disk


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
