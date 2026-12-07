"""SQLite schema and the in-place Companion v1 to v2 migration."""

import sqlite3
from pathlib import Path


APPLICATION_ID = 0x434F4D50
SCHEMA_VERSION = 2

_ADD_PROVENANCE = """
    ALTER TABLE dialogue ADD COLUMN occurred_at_ms INTEGER;
    ALTER TABLE dialogue ADD COLUMN source_seq INTEGER;
    ALTER TABLE dialogue ADD COLUMN source_index INTEGER;
    ALTER TABLE recall_note ADD COLUMN evidence_ids TEXT;
    ALTER TABLE recall_note ADD COLUMN generated_at_ms INTEGER;
    CREATE INDEX dialogue_occurrence ON dialogue
        (subject, occurred_at_ms DESC, conversation, source_seq DESC, source_index DESC);
"""


def open_store(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        app_id = conn.execute("PRAGMA application_id").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if app_id == APPLICATION_ID:
            if version == 1:
                # Old rows have no recoverable occurrence time or evidence list.
                conn.executescript(
                    "BEGIN IMMEDIATE;\n" + _ADD_PROVENANCE + "PRAGMA user_version = 2;\nCOMMIT;"
                )
            elif version != SCHEMA_VERSION:
                raise ValueError(f"unsupported Companion schema version {version}")
            return conn
        existing = conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table' LIMIT 1").fetchone()
        if app_id or version or existing:
            raise ValueError("database is not a Companion schema database")
        conn.executescript(f"""
            BEGIN IMMEDIATE;
            PRAGMA application_id = {APPLICATION_ID};
            PRAGMA user_version = {SCHEMA_VERSION};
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
            {_ADD_PROVENANCE}
            COMMIT;
        """)
        return conn
    except Exception:
        conn.close()
        raise
