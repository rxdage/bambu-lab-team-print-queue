import os
import secrets
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    name TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (client TEXT, name TEXT, stamp INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('member','operator')), recipient TEXT NOT NULL DEFAULT '',
    session_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, owner INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL, setup TEXT NOT NULL, filename TEXT NOT NULL, digest TEXT NOT NULL,
    sliced INTEGER NOT NULL, notify INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'queued'
        CHECK(state IN ('queued','reserved','printing','pickup','closed','cancelled')),
    result TEXT NOT NULL DEFAULT '', submitted TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS one_plate ON jobs ((1))
    WHERE state IN ('reserved','printing','pickup');
CREATE TABLE IF NOT EXISTS files (job INTEGER PRIMARY KEY REFERENCES jobs(id), body BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS submissions (
    owner INTEGER REFERENCES users(id), nonce TEXT NOT NULL, job INTEGER REFERENCES jobs(id),
    PRIMARY KEY(owner,nonce)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, job INTEGER NOT NULL REFERENCES jobs(id),
    actor INTEGER NOT NULL REFERENCES users(id), state TEXT NOT NULL,
    stamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY, job INTEGER NOT NULL REFERENCES jobs(id),
    author INTEGER NOT NULL REFERENCES users(id), part TEXT NOT NULL,
    observed TEXT NOT NULL, scope TEXT NOT NULL, advice TEXT NOT NULL, shared INTEGER NOT NULL,
    stamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS notices (
    job INTEGER PRIMARY KEY REFERENCES jobs(id), recipient TEXT NOT NULL, message_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending', tries INTEGER NOT NULL DEFAULT 0,
    due INTEGER NOT NULL DEFAULT 0
);
"""


def data_path():
    return Path(os.environ.get("PLATE_DATA", "data")) / "relay.sqlite3"


def connect(path):
    db = sqlite3.connect(path, timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def initialize(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
        db.execute(
            "INSERT OR IGNORE INTO settings VALUES ('session_key', ?)",
            (secrets.token_hex(32),),
        )
        db.execute("INSERT OR IGNORE INTO settings VALUES ('station', '')")
        return db.execute(
            "SELECT value FROM settings WHERE name='session_key'"
        ).fetchone()[0]
