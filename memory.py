"""Local context and explicitly saved notes for the monitor workspace."""
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path


SHORT_TTL = 24 * 60 * 60
SCHEMA = """
CREATE TABLE IF NOT EXISTS short_memory (
    session TEXT NOT NULL,
    profile TEXT NOT NULL,
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    updated REAL NOT NULL,
    PRIMARY KEY (session, profile, kind)
);
CREATE TABLE IF NOT EXISTS long_memory (
    profile TEXT NOT NULL,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (profile, name)
);
"""


class ConversationMemory:
    def __init__(self, path, *, clock=time.time):
        self.path = Path(path)
        self.clock = clock

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(SCHEMA)
            with db:
                db.execute("DELETE FROM short_memory WHERE updated <= ?", (self.clock() - SHORT_TTL,))
                yield db

    def recent(self, session, profile, kind):
        with self.connect() as db:
            row = db.execute(
                "SELECT value FROM short_memory WHERE session = ? AND profile = ? AND kind = ?",
                (session, profile, kind),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def track(self, session, profile, kind, value):
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO short_memory VALUES (?, ?, ?, ?, ?)",
                (session, profile, kind, json.dumps(value, ensure_ascii=False), self.clock()),
            )

    def clear(self, session, profile, kind=None):
        with self.connect() as db:
            db.execute(
                "DELETE FROM short_memory WHERE session = ? AND profile = ? "
                "AND (? IS NULL OR kind = ?)",
                (session, profile, kind, kind),
            )

    def remember(self, profile, name, value):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO long_memory VALUES (?, ?, ?)", (profile, name, value))

    def notes(self, profile):
        with self.connect() as db:
            return dict(db.execute("SELECT name, value FROM long_memory WHERE profile = ? ORDER BY name",
                                   (profile,)))

    def forget(self, profile, name):
        with self.connect() as db:
            cursor = db.execute("DELETE FROM long_memory WHERE profile = ? AND name = ?", (profile, name))
            return cursor.rowcount > 0
