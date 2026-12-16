import sqlite3
from pathlib import Path

from flask import current_app, g


def getDB():
    """One connection per request (or per socket event)."""
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def closeDB(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# Columns added since the first SQLite version: (table, column, definition). These match schema.sql.
CIPHER = "TEXT NOT NULL DEFAULT 'AES' CHECK (Cipher IN ('AES', 'XOR'))"
ADDED_COLUMNS = [
    ("connections", "Cipher", CIPHER),
    ("messages", "Cipher", CIPHER),
    ("messages", "Salt", "TEXT CHECK ((Cipher = 'XOR') = (Salt IS NOT NULL))"),
]


def upgrade(db):
    """Adds any missing columns to an older database. Everything already stored was sent with AES."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        for table, column, definition in ADDED_COLUMNS:
            existing = [row["name"] for row in db.execute(f"PRAGMA table_info({table})")]
            if existing and column not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def initDB(app):
    app.teardown_appcontext(closeDB)
    with app.app_context():
        db = getDB()
        db.execute("PRAGMA journal_mode = WAL")
        upgrade(db)
        db.executescript((Path(__file__).parent / "schema.sql").read_text())
        db.commit()
