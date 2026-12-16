"""How the server treats AES and XOR. The ciphers themselves are tested in cipher.test.js."""
import sqlite3
from pathlib import Path

import pytest
from conftest import PASSWORD, Person, packet

from app import createApp

S16, S12 = "c" * 21 + "A==", "c" * 16  # base64 of 16 and 12 bytes


@pytest.mark.parametrize("dataFormat", ["text", "file"])
def test_each_message_keeps_its_cipher(people, chat, dataFormat):
    ann, ben, *_ = people
    socket = ann.socket()
    sent = [packet(chat["sessionID"], b"x" * 64, dataFormat, cipher=cipher) for cipher in ("XOR", "AES", "XOR")]
    assert all(socket.emit("message", message, callback=True)["ok"] for message in sent)
    received = ben.get(f"/get-chat-messages/{ann.id}").json[-3:]
    assert [(m["cipher"], m["IV"], m["salt"]) for m in received] == [(m["cipher"], m["IV"], m["salt"]) for m in sent]


@pytest.mark.parametrize("cipher, change", [
    ("XOR", {"salt": None}), ("XOR", {"salt": S12}), ("XOR", {"IV": S12}), ("XOR", {"salt": 5}),
    ("XOR", {"content": "c" * 60}), ("XOR", {"content": "c" * 43 + "="}), ("AES", {"salt": S16}), ("AES", {"IV": S16}),
    ("AES", {"cipher": "xor"}), ("AES", {"cipher": None}), ("AES", {"cipher": ["AES"]}),
    ("XOR", {"password": "shared secret"}), ("XOR", {"hashedPassword": "ab" * 32})])
def test_bad_ciphers_salts_and_extra_fields_are_refused(people, chat, cipher, change):
    reply = people[0].socket().emit("message", {**packet(chat["sessionID"], cipher=cipher), **change}, callback=True)
    assert "error" in reply


def test_the_other_person_is_told_the_choice(people):
    ann, ben, cat, _ = people
    annSocket, benSocket, catSocket = ann.socket(), ben.socket(), cat.socket()
    assert annSocket.emit("choose-cipher", ben.id, "XOR", callback=True) == {"ok": True}
    assert [(m["name"], m["args"][0]) for m in benSocket.get_received()] == [
        ("cipher", {"userID": ann.id, "cipher": "XOR"})]
    assert catSocket.get_received() == []
    # Ben is told, but his own choice does not change
    assert benSocket.emit("open-chat", ann.id, callback=True) == {"ok": True, "cipher": "AES", "contactCipher": "XOR"}


def test_choosing_needs_a_connection_and_a_real_cipher(people):
    ann, ben, cat, _ = people
    assert "error" in cat.socket().emit("choose-cipher", ann.id, "XOR", callback=True)
    for cipher in ("ROT13", None, ["XOR"]):
        assert "error" in ann.socket().emit("choose-cipher", ben.id, cipher, callback=True)


def test_there_is_nowhere_to_store_a_chat_password(app):
    columns = [row[0] for row in sqlite3.connect(app.config["DATABASE"]).execute(
        "SELECT c.name FROM sqlite_master t, pragma_table_info(t.name) c WHERE t.type = 'table'")]
    assert [name for name in columns if "password" in name.lower()] == ["PasswordHash"]  # the login password


# The schema as it was before XOR came back
OLD_SCHEMA = Path(__file__).with_name("schema_before_xor.sql")


def test_an_older_database_is_upgraded_without_losing_anything(tmp_path):
    settings = dict(DATA_DIR=tmp_path, SECRET_KEY="test", TESTING=True, RATELIMIT_ENABLED=False)
    app = createApp(**settings)
    ann, ben = Person(app), Person(app)
    ann.signup("ann"), ben.signup("ben"), ann.add("ben")
    sessionID = ann.startSession(ben.id).json["sessionID"]
    ann.socket().emit("message", packet(sessionID), callback=True)
    ann.socket().emit("message", packet(sessionID, b"f" * 99, "file"), callback=True)
    before = ben.get(f"/get-chat-messages/{ann.id}").json

    # Move the same rows into a database made with the old schema
    path = tmp_path / "messenger.db"
    db = sqlite3.connect(path)
    rows = {}
    old = sqlite3.connect(":memory:")
    old.executescript(OLD_SCHEMA.read_text())
    for table in ("users", "connections", "sessions", "messages"):
        names = ", ".join(row[1] for row in old.execute(f"PRAGMA table_info({table})"))
        rows[table] = names, db.execute(f"SELECT {names} FROM {table}").fetchall()
    for table in ("messages", "sessions", "connections", "users"):
        db.execute(f"DROP TABLE IF EXISTS {table}")
    db.commit()
    db.executescript(OLD_SCHEMA.read_text())
    for table, (names, values) in rows.items():
        db.executemany(f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' * len(names.split(', ')))})", values)
    db.commit()
    assert "Cipher" not in [row[1] for row in db.execute("PRAGMA table_info(messages)")]

    for _ in range(2):  # the second start finds nothing to do
        app = createApp(**settings)
    for table, (names, values) in rows.items():
        assert db.execute(f"SELECT {names} FROM {table}").fetchall() == values
    ben = Person(app)
    assert ben.login("ben", PASSWORD).status_code == 302
    after = ben.get(f"/get-chat-messages/{ann.id}").json
    assert after == before and {m["cipher"] for m in after} == {"AES"}
    assert ben.get(f"/get-file/{after[1]['messageID']}").data == b"f" * 99

    # And the upgraded tables take XOR, with the same rules as new ones
    ann = Person(app)
    ann.login("ann")
    assert ann.socket().emit("message", packet(sessionID, cipher="XOR"), callback=True)["ok"]
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE messages SET Cipher = 'XOR', Salt = NULL")
