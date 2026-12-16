import base64
import sqlite3
from pathlib import Path

import pytest
from conftest import Person, packet

from app.demo import deleteExpired


def startDemo(app):
    users = Person(app).post("/demo/start").json["users"]
    people = []
    for user in users:
        person = Person(app, user["token"])
        person.id = user["userID"]
        people.append(person)
    return people


@pytest.fixture
def pair(app):
    return startDemo(app)


def send(sender, recipient, **kwargs):
    sessionID = sender.startSession(recipient.id).json["sessionID"]
    return sender.socket().emit("message", packet(sessionID, **kwargs), callback=True)


def test_server_view_is_the_stored_row(app, pair):
    alice, bob = pair
    assert send(alice, bob)["ok"]
    [shown] = alice.get("/demo/server-view").json["messages"]
    [stored] = sqlite3.connect(app.config["DATABASE"]).execute("SELECT EncryptedContent FROM messages").fetchone()
    assert shown["content"] == stored and (shown["sender"], shown["recipient"]) == ("Alice", "Bob")


def test_demos_cannot_see_each_other_or_real_users(app, people, pair):
    alice, bob = pair
    carol, _ = startDemo(app)
    send(alice, bob)
    assert carol.get("/demo/server-view").json["messages"] == []
    assert carol.get(f"/get-chat-messages/{alice.id}").status_code == 404
    assert alice.get(f"/get-connections/{people[0].id}").status_code == 404
    assert Person(app).get("/demo/server-view").status_code == 401


def test_real_users_cannot_add_demo_users(app, people, pair):
    [name] = sqlite3.connect(app.config["DATABASE"]).execute(
        "SELECT Username FROM users WHERE UserID = ?", (pair[0].id,)).fetchone()
    people[0].add(name)
    assert [u["username"] for u in people[0].get("/get-chat-users").json] == ["ben"]


def test_a_made_up_token_is_refused(app):
    assert Person(app, "1.forged").get("/get-chat-users").status_code == 401


def test_expired_demos_are_deleted(app, people, chat, pair):
    alice, bob = pair
    send(alice, bob, content=b"f" * 60, dataFormat="file")
    socket = alice.socket()
    sessionID = alice.startSession(bob.id).json["sessionID"]
    db = sqlite3.connect(app.config["DATABASE"])
    with db:
        db.execute("UPDATE users SET ExpiresAt = 1 WHERE DemoID IS NOT NULL")
    with app.app_context():
        deleteExpired()
    counts = [db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in ("users", "sessions", "messages")]
    assert counts == [4, 1, 2]  # the real accounts and their chat are untouched
    assert len(list(Path(app.config["UPLOAD_DIR"]).iterdir())) == 1
    assert alice.get("/get-chat-users").status_code == 401
    assert "error" in socket.emit("message", packet(sessionID), callback=True)


def tamper(person, messageID, content):
    return person.post("/demo/tamper", json={"messageID": messageID, "content": base64.b64encode(content).decode()})


def test_a_visitor_can_change_their_own_stored_message(pair):
    alice, bob = pair
    messageID = send(alice, bob)["messageID"]
    assert tamper(alice, messageID, b"x" * 48).status_code == 200
    [message] = bob.get(f"/get-chat-messages/{alice.id}").json
    assert base64.b64decode(message["content"]) == b"x" * 48
    assert [m["content"] for m in alice.get("/demo/server-view").json["messages"]] == [message["content"]]


def test_tampering_stays_inside_the_visitors_own_demo(app, people, chat, pair):
    alice, bob = pair
    carol, dave = startDemo(app)
    theirs = send(carol, dave)["messageID"]
    database = sqlite3.connect(app.config["DATABASE"])
    before = database.execute("SELECT * FROM messages").fetchall()
    assert tamper(alice, chat["text"], b"x" * 48).status_code == 404  # a real chat
    assert tamper(alice, theirs, b"x" * 48).status_code == 404  # someone else's demo
    assert tamper(people[0], chat["text"], b"x" * 48).status_code == 401  # a real user, on their own message
    people[0].demoToken = "forged"
    assert tamper(people[0], chat["text"], b"x" * 48).status_code == 401
    assert database.execute("SELECT * FROM messages").fetchall() == before


def test_tampering_cannot_store_anything_bigger_or_other(pair):
    alice, bob = pair
    text, file = send(alice, bob)["messageID"], send(alice, bob, dataFormat="file")["messageID"]
    assert tamper(alice, text, b"x" * 49).status_code == 404
    assert tamper(alice, file, b"x" * 48).status_code == 404
    assert tamper(alice, True, b"x" * 48).status_code == 404
    for content in (None, 5, "not base64!", ["a"]):
        assert alice.post("/demo/tamper", json={"messageID": text, "content": content}).status_code == 400
    assert alice.post("/demo/tamper", json=[]).status_code == 400


def test_demo_limits(app, pair):
    alice, bob = pair
    app.config.update(DEMO_MAX_MESSAGES=1, DEMO_MAX_ACTIVE=1)
    assert send(alice, bob)["ok"]
    assert "limit" in send(alice, bob)["error"]
    assert Person(app).post("/demo/start").status_code == 503


@pytest.mark.parametrize("setting", ["DEMO_MAX_BYTES", "DEMO_MAX_TOTAL_BYTES"])
def test_demo_storage_is_limited(app, people, chat, pair, setting):
    app.config[setting] = 100  # the real chat's 147 bytes do not count
    assert send(*pair, content=b"f" * 60, dataFormat="file")["ok"]
    assert "error" in send(*pair, content=b"f" * 60, dataFormat="file")
    assert "error" in send(pair[1], pair[0], content=b"f" * 60, dataFormat="file")
    assert len(list(Path(app.config["UPLOAD_DIR"]).iterdir())) == 2
