"""SQLite schema for a new Companion database."""

import sqlite3
from pathlib import Path


APPLICATION_ID = 0x434F4D50


def open_store(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        app_id = conn.execute("PRAGMA application_id").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if app_id == APPLICATION_ID and version == 1:
            return conn
        existing = conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table' LIMIT 1").fetchone()
        if app_id or version or existing:
            raise ValueError("database is not a Companion schema v1 database")
        conn.executescript(f"""
            BEGIN IMMEDIATE;
            PRAGMA application_id = {APPLICATION_ID};
            PRAGMA user_version = 1;
            CREATE TABLE personality (
                subject TEXT PRIMARY KEY,
                text TEXT NOT NULL,
                revision INTEGER NOT NULL
            );
            CREATE TABLE dialogue (
                row_id INTEGER PRIMARY KEY,
                subject TEXT NOT NULL,
                event_id TEXT NOT NULL,
                conversation TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                text TEXT NOT NULL,
                attachments TEXT NOT NULL,
                UNIQUE (subject, event_id)
            );
            CREATE INDEX dialogue_recent ON dialogue (subject, row_id DESC);
            CREATE TABLE recall_note (
                row_id INTEGER PRIMARY KEY,
                subject TEXT NOT NULL,
                task_id TEXT NOT NULL,
                text TEXT NOT NULL,
                UNIQUE (subject, task_id)
            );
            CREATE INDEX recall_note_recent ON recall_note (subject, row_id DESC);
            COMMIT;
        """)
        return conn
    except Exception:
        conn.close()
        raise
