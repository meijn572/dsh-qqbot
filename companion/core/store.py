"""Isolated Companion database and durable runtime projections."""

import sqlite3
from pathlib import Path

APPLICATION_ID = 0x434F4D50
SCHEMA_VERSION = 5


SESSION_PROJECTIONS = """
    CREATE TABLE session_projection (
        conversation TEXT PRIMARY KEY,
        next_seq INTEGER NOT NULL CHECK (next_seq >= 0),
        turn TEXT,
        commit_digest TEXT NOT NULL
    );
    CREATE TABLE session_recall (
        conversation TEXT NOT NULL REFERENCES session_projection,
        node_id TEXT NOT NULL,
        revision INTEGER NOT NULL,
        PRIMARY KEY (conversation, node_id, revision)
    );
    CREATE TABLE internal_receipt (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL UNIQUE,
        status TEXT NOT NULL CHECK (status IN ('completed', 'failed', 'cancelled')),
        text TEXT
    );
"""


GRAPH_MAINTENANCE = """
    ALTER TABLE node ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1));
    CREATE TABLE node_replacement (
        source TEXT NOT NULL REFERENCES node,
        target TEXT NOT NULL REFERENCES node,
        PRIMARY KEY (source, target),
        CHECK (source <> target)
    );
    CREATE TABLE pin_binding (
        id TEXT PRIMARY KEY,
        node_id TEXT NOT NULL REFERENCES node,
        scope TEXT NOT NULL CHECK (scope IN ('global', 'contextual')),
        active INTEGER NOT NULL CHECK (active IN (0, 1)),
        version INTEGER NOT NULL CHECK (version >= 1)
    );
    CREATE UNIQUE INDEX pin_one_active_scope ON pin_binding(node_id, scope) WHERE active=1;
    CREATE INDEX pin_node ON pin_binding(node_id, id);
    CREATE TABLE pin_revision (
        binding_id TEXT NOT NULL REFERENCES pin_binding,
        version INTEGER NOT NULL,
        node_id TEXT NOT NULL REFERENCES node,
        scope TEXT NOT NULL CHECK (scope IN ('global', 'contextual')),
        active INTEGER NOT NULL CHECK (active IN (0, 1)),
        action TEXT NOT NULL,
        related_binding TEXT REFERENCES pin_binding,
        PRIMARY KEY (binding_id, version)
    );
    CREATE INDEX pin_revision_node ON pin_revision(node_id);
    CREATE TABLE graph_change (
        revision INTEGER PRIMARY KEY,
        operation TEXT NOT NULL,
        detail TEXT NOT NULL
    );
"""


def apply_schema(conn, schema):
    for statement in schema.split(";"):
        if statement.strip():
            conn.execute(statement)


def open_store(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            create_or_check(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def create_or_check(conn: sqlite3.Connection):
    app_id = conn.execute("PRAGMA application_id").fetchone()[0]
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if app_id == APPLICATION_ID:
        if version == 3:
            apply_schema(conn, SESSION_PROJECTIONS)
            conn.execute("PRAGMA user_version = 4")
            version = 4
        if version == 4:
            apply_schema(conn, GRAPH_MAINTENANCE)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            raise ValueError(f"unsupported Companion schema version {version}; select a new database")
        return
    existing = conn.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
    if app_id or version or existing:
        raise ValueError("database is not a Companion schema database")
    schema = f"""
        PRAGMA application_id = {APPLICATION_ID};
        PRAGMA user_version = {SCHEMA_VERSION};
        CREATE TABLE owner (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            subject TEXT NOT NULL
        );
        CREATE TABLE dialogue (
            row_id INTEGER PRIMARY KEY,
            event_id TEXT NOT NULL UNIQUE,
            conversation TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
            text TEXT NOT NULL,
            attachments TEXT NOT NULL,
            occurred_at_ms INTEGER NOT NULL,
            source_seq INTEGER NOT NULL,
            source_index INTEGER NOT NULL,
            UNIQUE (conversation, source_seq, source_index)
        );
        CREATE INDEX dialogue_occurrence ON dialogue (occurred_at_ms DESC, row_id DESC);
        CREATE TABLE capture_checkpoint (
            conversation TEXT PRIMARY KEY,
            through_seq INTEGER NOT NULL
        );
        CREATE TABLE node (
            id TEXT PRIMARY KEY,
            head INTEGER NOT NULL,
            FOREIGN KEY (id, head) REFERENCES revision (node_id, revision)
                DEFERRABLE INITIALLY DEFERRED
        );
        CREATE TABLE revision (
            node_id TEXT NOT NULL REFERENCES node,
            revision INTEGER NOT NULL,
            base_revision INTEGER,
            text TEXT NOT NULL,
            reason TEXT NOT NULL,
            related TEXT NOT NULL,
            PRIMARY KEY (node_id, revision)
        );
        CREATE TABLE evidence (
            node_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            segment INTEGER NOT NULL,
            position INTEGER NOT NULL,
            event_id TEXT NOT NULL REFERENCES dialogue(event_id),
            PRIMARY KEY (node_id, revision, segment, position),
            FOREIGN KEY (node_id, revision) REFERENCES revision
        );
        CREATE TABLE edge (
            parent TEXT NOT NULL REFERENCES node,
            child TEXT NOT NULL REFERENCES node,
            PRIMARY KEY (parent, child),
            CHECK (parent <> child)
        );
        CREATE INDEX edge_child ON edge (child, parent);
        CREATE TABLE role_binding (
            purpose TEXT PRIMARY KEY CHECK (purpose IN ('personality', 'profile')),
            node_id TEXT NOT NULL UNIQUE REFERENCES node
        );
        CREATE TABLE session_snapshot (
            conversation TEXT PRIMARY KEY,
            personality_id TEXT NOT NULL,
            personality_rev INTEGER NOT NULL,
            profile_id TEXT NOT NULL,
            profile_rev INTEGER NOT NULL,
            FOREIGN KEY (personality_id, personality_rev) REFERENCES revision,
            FOREIGN KEY (profile_id, profile_rev) REFERENCES revision
        );
        CREATE TABLE graph_state (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            revision INTEGER NOT NULL
        );
        INSERT INTO graph_state VALUES (1, 0);
    """
    apply_schema(conn, schema + SESSION_PROJECTIONS + GRAPH_MAINTENANCE)
