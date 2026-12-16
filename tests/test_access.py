"""Who can reach what. Ann and Ben are connected, Cat knows Ben only, Eve knows no one."""
import sqlite3
from pathlib import Path

import pytest
from conftest import PUBLIC_KEY, WRAPPED, Person, packet

READ_ROUTES = ["/get-chat-users", "/get-connections/{ann}", "/get-RSA-public-key/{ann}",
               "/get-chat-messages/{ann}", "/get-file/{file}"]


@pytest.mark.parametrize("path", READ_ROUTES)
def test_json_routes_need_a_login(app, people, chat, path):
    assert Person(app).get(path.format(ann=people[0].id, file=chat["file"])).status_code == 401


@pytest.mark.parametrize("path", ["/insert-connection/2", "/update-RSA-public-key", "/insert-session/2"])
def test_json_posts_need_a_login(app, people, path):
    assert Person(app).post(path, json={}).status_code == 401


@pytest.mark.parametrize("path", READ_ROUTES[1:])
def test_strangers_cannot_read(people, chat, path):
    ann, ben, cat, eve = people
    path = path.format(ann=ann.id, file=chat["file"])
    assert ben.get(path).status_code == 200
    assert cat.get(path).status_code == 404
    assert eve.get(path).status_code == 404


def test_strangers_cannot_start_a_session(people):
    ann, ben, cat, _ = people
    assert ann.startSession(ben.id).status_code == 200
    assert cat.startSession(ann.id).status_code == 404


def test_suggestions_only_connect_friends_of_friends(people):
    ann, _, cat, eve = people
    assert eve.post(f"/insert-connection/{ann.id}").status_code == 404
    assert cat.post(f"/insert-connection/{ann.id}").status_code == 200
    assert cat.get(f"/get-chat-messages/{ann.id}").status_code == 200


def test_private_keys_are_refused(app, people):
    ann = people[0]
    assert ann.post("/update-RSA-public-key", json={"publicKey": {**PUBLIC_KEY, "d": "secret"}}).status_code == 400
    assert ann.post("/update-RSA-public-key", json={"publicKey": PUBLIC_KEY}).status_code == 200
    columns = [row[1] for row in sqlite3.connect(app.config["DATABASE"]).execute("PRAGMA table_info(users)")]
    assert not [name for name in columns if "private" in name.lower()]


def test_session_keys_must_be_the_right_size(people):
    ann, ben, *_ = people
    reply = ann.post(f"/insert-session/{ben.id}", json={
        "senderEncryptedAESKey": WRAPPED, "recipientEncryptedAESKey": "c2hvcnQ="})
    assert reply.status_code == 400


def test_socket_needs_a_login(app, people):
    assert not Person(app).socket().is_connected()


def test_only_the_session_maker_can_post_to_it(people, chat):
    for person in people[1:]:
        assert "error" in person.socket().emit("message", packet(chat["sessionID"]), callback=True)


def test_socket_open_chat_needs_a_connection(people):
    ann, ben, cat, _ = people
    assert cat.socket().emit("open-chat", ben.id, callback=True) == {"ok": True}
    assert "error" in cat.socket().emit("open-chat", ann.id, callback=True)


def test_messages_reach_only_the_recipient(people):
    ann, ben, cat, eve = people
    sockets = [person.socket() for person in (ben, cat, eve)]
    sessionID = ann.startSession(ben.id).json["sessionID"]
    ann.socket().emit("message", packet(sessionID), callback=True)
    assert [len(socket.get_received()) for socket in sockets] == [1, 0, 0]


@pytest.mark.parametrize("change", [
    {"IV": "c2hvcnQ="}, {"clientID": "../../etc/passwd"}, {"dataFormat": "html"}, {"content": "not base64!"},
    {"content": "A" * 40000}, {"sessionID": "1"}, {"sessionID": 999}])
def test_bad_messages_are_refused(people, chat, change):
    reply = people[0].socket().emit("message", {**packet(chat["sessionID"]), **change}, callback=True)
    assert "error" in reply


def test_oversized_files_are_refused(app, people, chat):
    app.config["MAX_FILE_BYTES"] = 1000
    reply = people[0].socket().emit("message", packet(chat["sessionID"], b"f" * 1001, "file"), callback=True)
    assert "error" in reply


def test_storage_per_person_is_limited(app, people, chat):
    app.config["USER_MAX_BYTES"] = 200  # Ann has already stored 40 + 99 bytes
    socket = people[0].socket()
    assert "full" in socket.emit("message", packet(chat["sessionID"], b"f" * 70, "file"), callback=True)["error"]
    assert socket.emit("message", packet(chat["sessionID"], b"f" * 50, "file"), callback=True)["ok"]
    assert len(list(Path(app.config["UPLOAD_DIR"]).iterdir())) == 2


def test_files_get_random_names_outside_the_web_root(app, people, chat):
    uploads = Path(app.config["UPLOAD_DIR"])
    [stored] = uploads.iterdir()
    assert len(stored.name) == 32 and Path(app.static_folder) not in uploads.parents
    reply = people[1].get(f"/get-file/{chat['file']}")
    assert reply.data == b"f" * 99 and reply.mimetype == "application/octet-stream"


def test_sending_again_does_not_store_twice(app, people, chat):
    ann, ben, *_ = people
    socket, message = ann.socket(), packet(chat["sessionID"], b"f" * 50, "file")
    first = socket.emit("message", message, callback=True)
    assert socket.emit("message", message, callback=True)["messageID"] == first["messageID"]
    assert len(ben.get(f"/get-chat-messages/{ann.id}").json) == 3
    assert len(list(Path(app.config["UPLOAD_DIR"]).iterdir())) == 2


def test_unread_count_resets_when_the_chat_is_opened(people, chat):
    ann, ben, *_ = people
    unread = lambda: next(u for u in ben.get("/get-chat-users").json if u["userID"] == ann.id)["notificationCounter"]
    assert unread() == 2
    ben.socket().emit("open-chat", ann.id, callback=True)
    assert unread() == 0


def test_no_inline_scripts_are_allowed(people):
    page = people[0].get("/dashboard")
    assert "unsafe-inline" not in page.headers["Content-Security-Policy"]
    assert "<script>" not in page.text and "style=" not in page.text
