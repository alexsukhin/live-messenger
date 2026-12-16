"""Opens the database: SQLite by default, or Postgres. The SQL itself is the same for both."""
import sqlite3
import threading
from pathlib import Path

import psycopg
from flask import current_app, g
from psycopg_pool import ConnectionPool, PoolTimeout

SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")


def getDB():
    """One connection per request (or per socket event)."""
    if "db" not in g:
        postgres = current_app.extensions.get("postgres")
        g.db = PostgresConnection(postgres.getPool()) if postgres else openSQLite(current_app.config["DATABASE"])
    return g.db


def closeDB(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def initDB(app, postgresURL=None):
    app.teardown_appcontext(closeDB)
    if postgresURL:
        app.extensions["postgres"] = Postgres(postgresURL)
    else:
        path = Path(app.config["DATABASE"])
        db = openSQLite(path)
        db.execute("PRAGMA journal_mode = WAL")
        addColumns(db)
        db.executescript(SCHEMA)
        importFiles(db, path.parent / "uploads")
        db.close()


# SQLite

def openSQLite(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


# Columns added since the first SQLite version: (table, column, definition). These match schema.sql.
CIPHER = "TEXT NOT NULL DEFAULT 'AES' CHECK (Cipher IN ('AES', 'XOR'))"
ADDED_COLUMNS = [
    ("connections", "Cipher", CIPHER),
    ("messages", "Cipher", CIPHER),
    ("messages", "Salt", "TEXT CHECK ((Cipher = 'XOR') = (Salt IS NOT NULL))"),
]


def columnNames(db, table):
    return [row["name"] for row in db.execute(f"PRAGMA table_info({table})")]


def addColumns(db):
    """Adds any missing columns to an older database. Everything already stored was sent with AES."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        for table, column, definition in ADDED_COLUMNS:
            existing = columnNames(db, table)
            if existing and column not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def importFiles(db, folder):
    """Older versions kept encrypted files in a folder. Moves them in, and deletes the originals once that is saved."""
    if "FilePath" not in columnNames(db, "messages"):
        return
    moved = []
    with db:
        db.execute("BEGIN IMMEDIATE")
        for row in db.execute("SELECT MessageID, FilePath FROM messages WHERE FilePath IS NOT NULL").fetchall():
            path = folder / row["FilePath"]
            if path.is_file():
                db.execute("INSERT INTO files (MessageID, Content) VALUES (?, ?)", (row["MessageID"], path.read_bytes()))
                moved.append(path)
        db.execute("ALTER TABLE messages DROP COLUMN FilePath")
    for path in moved:
        path.unlink(missing_ok=True)


# Postgres

class Row:
    """Like sqlite3.Row: columns by name in any case, or by position."""

    def __init__(self, values, positions):
        self.values, self.positions = values, positions

    def __getitem__(self, key):
        return self.values[self.positions[key.lower()] if isinstance(key, str) else key]

    def __iter__(self):
        return iter(self.values)


def rowFactory(cursor):
    positions = {column.name: i for i, column in enumerate(cursor.description or [])}
    return lambda values: Row(values, positions)


class PostgresConnection:
    """A connection from the pool that is used in the same way as a SQLite one."""

    def __init__(self, pool):
        self.pool, self.connection = pool, pool.getconn()

    def execute(self, sql, values=()):
        return self.connection.execute(sql.replace("?", "%s"), values)

    def executemany(self, sql, rows):
        self.connection.cursor().executemany(sql.replace("?", "%s"), rows)

    def commit(self):
        self.connection.commit()

    def close(self):
        try:
            self.connection.rollback()  # Ends the transaction that reading starts
        except psycopg.OperationalError:
            pass  # The connection was lost, so the pool throws it away
        self.pool.putconn(self.connection)


class Postgres:
    """A small pool of connections that never uses the database by itself, so that Neon can go to sleep.

    Neon drops any open connections when it does, so each one is tested before use. The pool's own threads replace
    the ones that are gone. Some hosts, such as Render, load the app in one process and then serve it from a copy,
    which threads are not part of. So the pool opens on first use, and createApp closes it once the app is ready.
    """

    def __init__(self, url):
        self.url, self.pool, self.lock = url, None, threading.Lock()
        try:
            with self.getPool().connection(timeout=25) as connection:
                connection.execute(SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT",
                                                  "INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY")
                                   .replace("BLOB", "BYTEA"))
        except PoolTimeout:
            self.close()
            raise RuntimeError("Could not reach the Postgres database. Check DATABASE_URL.") from None

    def getPool(self):
        with self.lock:
            if self.pool is None:
                self.pool = ConnectionPool(
                    self.url, min_size=0, max_size=10, timeout=15, open=True, check=ConnectionPool.check_connection,
                    kwargs={"row_factory": rowFactory, "connect_timeout": 10, "prepare_threshold": None})
            return self.pool

    def close(self):
        """Closes every connection and thread. The next use opens them again."""
        with self.lock:
            pool, self.pool = self.pool, None
        if pool is not None:
            pool.close()
