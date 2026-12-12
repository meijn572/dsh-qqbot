"""Isolated Companion database and durable runtime projections."""

from contextlib import contextmanager
import json
import sqlite3
from pathlib import Path

APPLICATION_ID = 0x434F4D50
SCHEMA_VERSION = 10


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


REVIEW_BATCHES = """
    CREATE TABLE review_cursor (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        through_row INTEGER NOT NULL CHECK (through_row >= 0)
    );
    INSERT INTO review_cursor VALUES (1, 0);
    CREATE TABLE review_batch (
        id TEXT PRIMARY KEY,
        start_after INTEGER NOT NULL,
        end_at INTEGER NOT NULL CHECK (end_at > start_after),
        completed INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1))
    );
    CREATE UNIQUE INDEX review_pending ON review_batch(completed) WHERE completed=0;
    CREATE TABLE review_member (
        batch_id TEXT NOT NULL REFERENCES review_batch,
        position INTEGER NOT NULL,
        row_id INTEGER NOT NULL UNIQUE REFERENCES dialogue,
        PRIMARY KEY (batch_id, position)
    );
    CREATE TABLE review_attempt (
        id TEXT PRIMARY KEY,
        batch_id TEXT NOT NULL REFERENCES review_batch,
        owner TEXT NOT NULL,
        session_id TEXT NOT NULL,
        run_id TEXT NOT NULL UNIQUE,
        graph_revision INTEGER NOT NULL,
        state TEXT NOT NULL CHECK (state IN
            ('active','ready','completed','failed','cancelled','deferred','timed_out','abandoned')),
        terminal_key TEXT,
        receipt TEXT,
        failure TEXT
    );
    CREATE INDEX review_session ON review_attempt(session_id);
    CREATE INDEX review_batch_attempts ON review_attempt(batch_id);
    CREATE UNIQUE INDEX review_in_flight ON review_attempt(batch_id) WHERE state IN ('active','ready');
    CREATE TABLE review_delivery (
        id TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL REFERENCES review_attempt,
        row_id INTEGER NOT NULL REFERENCES dialogue,
        offset INTEGER NOT NULL,
        next_offset INTEGER NOT NULL,
        complete INTEGER NOT NULL CHECK (complete IN (0,1)),
        digest TEXT NOT NULL,
        acknowledged INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0,1)),
        UNIQUE (attempt_id, row_id, offset)
    );
    CREATE INDEX review_coverage ON review_delivery(attempt_id, row_id) WHERE acknowledged=1 AND complete=1;
    CREATE TABLE review_operation (
        attempt_id TEXT NOT NULL REFERENCES review_attempt,
        position INTEGER NOT NULL,
        name TEXT NOT NULL,
        arguments TEXT NOT NULL,
        reserved_node_id TEXT,
        call_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        PRIMARY KEY (attempt_id, position),
        UNIQUE (attempt_id, call_id)
    );
"""


EXPLORATION = """
    CREATE TABLE exploration_entry (
        id TEXT PRIMARY KEY,
        content TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('open','closed')),
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL CHECK (updated_at >= created_at),
        last_reviewed_at INTEGER,
        version INTEGER NOT NULL CHECK (version >= 1)
    );
    CREATE TABLE exploration_run (
        id TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        session_id TEXT NOT NULL,
        run_id TEXT NOT NULL UNIQUE,
        snapshot_through INTEGER NOT NULL CHECK (snapshot_through >= 0),
        graph_revision INTEGER NOT NULL,
        state TEXT NOT NULL CHECK (state IN
            ('active','ready','completed','failed','cancelled','deferred','timed_out','abandoned')),
        terminal_key TEXT,
        receipt TEXT,
        failure TEXT
    );
    CREATE INDEX exploration_session ON exploration_run(session_id);
    CREATE TABLE exploration_delivery (
        id TEXT PRIMARY KEY,
        execution_id TEXT NOT NULL REFERENCES exploration_run,
        row_id INTEGER NOT NULL REFERENCES dialogue,
        offset INTEGER NOT NULL,
        next_offset INTEGER NOT NULL,
        complete INTEGER NOT NULL CHECK (complete IN (0,1)),
        digest TEXT NOT NULL,
        acknowledged INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0,1)),
        UNIQUE (execution_id, row_id, offset)
    );
    CREATE INDEX exploration_coverage ON exploration_delivery(execution_id, row_id)
        WHERE acknowledged=1 AND complete=1;
    CREATE TABLE exploration_operation (
        execution_id TEXT NOT NULL REFERENCES exploration_run,
        position INTEGER NOT NULL,
        name TEXT NOT NULL,
        arguments TEXT NOT NULL,
        reserved_node_id TEXT,
        call_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        reserved_entry_id TEXT,
        PRIMARY KEY (execution_id, position),
        UNIQUE (execution_id, call_id)
    );
    ALTER TABLE review_operation ADD COLUMN reserved_entry_id TEXT;
"""


NATIVE_CONTEXT = """
    CREATE TABLE session_pin_context (
        conversation TEXT PRIMARY KEY REFERENCES session_snapshot,
        token TEXT NOT NULL UNIQUE,
        injected_seq INTEGER
    );
    CREATE TABLE session_pin_item (
        conversation TEXT NOT NULL REFERENCES session_pin_context,
        binding_id TEXT NOT NULL,
        binding_version INTEGER NOT NULL,
        node_id TEXT NOT NULL,
        node_revision INTEGER NOT NULL,
        PRIMARY KEY (conversation,binding_id),
        FOREIGN KEY (binding_id,binding_version) REFERENCES pin_revision(binding_id,version),
        FOREIGN KEY (node_id,node_revision) REFERENCES revision(node_id,revision)
    );
    CREATE TABLE native_review (
        attempt_id TEXT PRIMARY KEY REFERENCES review_attempt,
        prompt_id TEXT NOT NULL UNIQUE,
        turn INTEGER NOT NULL,
        start_seq INTEGER NOT NULL,
        end_seq INTEGER,
        outcome TEXT
    );
"""


ADMISSION_AND_RECEIPTS = """
    CREATE TABLE legacy_inbox_boundary (
        through_row INTEGER NOT NULL
    );
    INSERT INTO legacy_inbox_boundary SELECT coalesce(max(row_id),0) FROM dialogue;
    CREATE TABLE foreground_receipt (
        conversation TEXT NOT NULL REFERENCES session_snapshot,
        turn INTEGER NOT NULL,
        call_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        result TEXT NOT NULL,
        PRIMARY KEY (conversation, turn, call_id)
    );
"""


def add_review_schema(conn):
    apply_schema(conn, REVIEW_BATCHES)
    for action in ("UPDATE", "DELETE"):
        conn.execute(f"""CREATE TRIGGER dialogue_no_{action.lower()} BEFORE {action} ON dialogue
            BEGIN SELECT RAISE(ABORT, 'dialogue is append-only'); END""")
    conn.execute("""CREATE TRIGGER dialogue_no_replace BEFORE INSERT ON dialogue
        WHEN EXISTS (SELECT 1 FROM dialogue WHERE row_id=NEW.row_id OR event_id=NEW.event_id OR
            (conversation,source_seq,source_index)=(NEW.conversation,NEW.source_seq,NEW.source_index))
        BEGIN SELECT RAISE(ABORT, 'dialogue identity is immutable'); END""")
    conn.execute("""CREATE TRIGGER dialogue_append_order AFTER INSERT ON dialogue
        WHEN NEW.row_id <= 0 OR NEW.row_id < (SELECT max(row_id) FROM dialogue)
        BEGIN SELECT RAISE(ABORT, 'dialogue ingest order must advance'); END""")


def add_review_snapshot(conn):
    # SQLite validates ADD COLUMN against existing rows before the backfill.
    conn.execute("""ALTER TABLE review_batch ADD COLUMN snapshot_through INTEGER NOT NULL
        DEFAULT 9223372036854775807 CHECK (typeof(snapshot_through)='integer' AND snapshot_through >= end_at)""")
    conn.execute("""UPDATE review_batch SET snapshot_through=(SELECT coalesce(max(row_id),0) FROM dialogue)""")
    conn.execute("""CREATE TRIGGER review_snapshot_insert BEFORE INSERT ON review_batch
        WHEN NEW.snapshot_through <> (SELECT coalesce(max(row_id),0) FROM dialogue)
            OR EXISTS (SELECT 1 FROM review_batch WHERE id=NEW.id)
        BEGIN SELECT RAISE(ABORT, 'review batch requires a new ID and the current snapshot'); END""")
    conn.execute("""CREATE TRIGGER review_snapshot_immutable BEFORE UPDATE OF snapshot_through ON review_batch
        WHEN NEW.snapshot_through <> OLD.snapshot_through
        BEGIN SELECT RAISE(ABORT, 'review batch snapshot is immutable'); END""")


@contextmanager
def write_transaction(conn):
    """Own a write transaction or use a savepoint inside the caller's transaction."""
    if not conn.in_transaction:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            yield
        return
    conn.execute("SAVEPOINT companion_write")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK TO companion_write")
        raise
    finally:
        conn.execute("RELEASE companion_write")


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


def preserve_revision_defaults(conn):
    # v9 cleared omitted role support and ordinary related references.
    # Make that explicit only in pending frozen plans. Their request digests
    # still identify the original, unmodified tool arguments for replay.
    for operations, runs, key in (("review_operation", "review_attempt", "attempt_id"),
                                  ("exploration_operation", "exploration_run", "execution_id")):
        rows = conn.execute(f"""
            SELECT o.rowid, o.name, o.arguments FROM {operations} o
            JOIN {runs} r ON o.{key}=r.id WHERE r.state IN ('active','ready')
            AND o.name IN ('role_revise','memory_revise')
        """).fetchall()
        for rowid, name, encoded in rows:
            args = json.loads(encoded)
            if args.get("related") is None:
                args["related"] = []
            if name == "role_revise" and args.get("evidence") is None:
                args["evidence"] = []
            conn.execute(f"UPDATE {operations} SET arguments=? WHERE rowid=?", (json.dumps(args), rowid))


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
            version = 5
        if version == 5:
            add_review_schema(conn)
            version = 6
        if version == 6:
            add_review_snapshot(conn)
            version = 7
        if version == 7:
            apply_schema(conn, EXPLORATION)
            version = 8
        if version == 8:
            apply_schema(conn, NATIVE_CONTEXT)
            version = 9
        if version == 9:
            apply_schema(conn, ADMISSION_AND_RECEIPTS)
            preserve_revision_defaults(conn)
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
    add_review_schema(conn)
    add_review_snapshot(conn)
    apply_schema(conn, EXPLORATION + NATIVE_CONTEXT + ADMISSION_AND_RECEIPTS)
