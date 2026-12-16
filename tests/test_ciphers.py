"""How the server treats AES and XOR. The ciphers themselves are tested in cipher.test.js."""
import sqlite3
from pathlib import Path

import psycopg
import pytest
from conftest import PASSWORD, Person, columns, packet, query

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
    names = [name for table in ("users", "connections", "sessions", "messages", "files") for name in columns(app, table)]
    assert [name for name in names if "password" in name] == ["passwordhash"]  # the login password


def test_the_database_checks_the_salt_too(app, chat):
    with pytest.raises((sqlite3.IntegrityError, psycopg.IntegrityError)):
        query(app, "UPDATE messages SET Cipher = 'XOR', Salt = NULL")
