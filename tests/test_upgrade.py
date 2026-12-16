"""Older SQLite databases are upgraded when the app starts. (Postgres starts with the current tables.)"""
import sqlite3
from pathlib import Path

import pytest
from conftest import PASSWORD, Person, packet

from app import createApp

# Before XOR came back, and before files moved into the database
OLD_SCHEMAS = ["schema_before_xor.sql", "schema_with_file_paths.sql"]


@pytest.mark.parametrize("schema", OLD_SCHEMAS)
def test_an_older_database_is_upgraded_without_losing_anything(tmp_path, schema):
    settings = dict(DATA_DIR=tmp_path, SECRET_KEY="test", TESTING=True, RATELIMIT_ENABLED=False)
    app = createApp(**settings)
    ann, ben = Person(app), Person(app)
    ann.signup("ann"), ben.signup("ben"), ann.add("ben")
    sessionID = ann.startSession(ben.id).json["sessionID"]
    ann.socket().emit("message", packet(sessionID), callback=True)
    ann.socket().emit("message", packet(sessionID, b"f" * 99, "file"), callback=True)
    before = ben.get(f"/get-chat-messages/{ann.id}").json

    # Move the same rows into a database made with the old schema, and the file into a folder
    path, uploads = tmp_path / "messenger.db", tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "a1b2").write_bytes(b"f" * 99)
    db = sqlite3.connect(path)
    old = sqlite3.connect(":memory:")
    old.executescript(Path(__file__).with_name(schema).read_text())
    rows = {}
    for table in ("users", "connections", "sessions", "messages"):
        names = ", ".join(row[1] for row in old.execute(f"PRAGMA table_info({table})") if row[1] != "FilePath")
        rows[table] = names, db.execute(f"SELECT {names} FROM {table}").fetchall()
    for table in ("files", "messages", "sessions", "connections", "users"):
        db.execute(f"DROP TABLE {table}")
    db.commit()
    db.executescript(Path(__file__).with_name(schema).read_text())
    for table, (names, values) in rows.items():
        db.executemany(f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' * len(names.split(', ')))})", values)
    db.execute("UPDATE messages SET FilePath = 'a1b2' WHERE DataFormat = 'file'")
    db.commit()

    for _ in range(2):  # the second start finds nothing to do
        app = createApp(**settings)
    for table, (names, values) in rows.items():
        assert db.execute(f"SELECT {names} FROM {table}").fetchall() == values
    assert list(uploads.iterdir()) == []
    ben = Person(app)
    assert ben.login("ben", PASSWORD).status_code == 302
    after = ben.get(f"/get-chat-messages/{ann.id}").json
    assert after == before and {m["cipher"] for m in after} == {"AES"}
    assert ben.get(f"/get-file/{after[1]['messageID']}").data == b"f" * 99

    # And the upgraded tables take XOR and files, with the same rules as new ones
    ann = Person(app)
    ann.login("ann")
    for dataFormat in ("text", "file"):
        assert ann.socket().emit("message", packet(sessionID, cipher="XOR", dataFormat=dataFormat), callback=True)["ok"]
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE messages SET Cipher = 'XOR', Salt = NULL")
