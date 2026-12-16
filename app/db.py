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


def initDB(app):
    app.teardown_appcontext(closeDB)
    with app.app_context():
        db = getDB()
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript((Path(__file__).parent / "schema.sql").read_text())
        db.commit()
