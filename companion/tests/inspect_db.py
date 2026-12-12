"""Inspect a Companion trial database without opening it for writes."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


TABLES = (
    "dialogue", "node", "revision", "evidence", "role_binding", "edge", "session_snapshot", "capture_checkpoint",
    "session_projection", "session_recall", "internal_receipt", "graph_state", "node_replacement", "pin_binding",
    "pin_revision", "graph_change", "review_cursor", "review_batch", "review_attempt", "exploration_entry",
    "exploration_run", "review_member", "review_delivery", "review_operation", "native_review",
    "session_pin_context", "session_pin_item",
)


def rows(conn, query):
    return [dict(row) for row in conn.execute(query)]


def summary(conn):
    return {
        "cursor_through": conn.execute("SELECT through_row FROM review_cursor").fetchone()[0],
        "originals": conn.execute("SELECT count(*) FROM dialogue").fetchone()[0],
        "active_global_pins": conn.execute("SELECT count(*) FROM pin_binding WHERE scope='global' AND active=1").fetchone()[0],
        "roles": rows(conn, """SELECT b.purpose, r.revision, r.text
            FROM role_binding b JOIN node n ON n.id=b.node_id JOIN revision r ON (n.id,n.head)=(r.node_id,r.revision)
            ORDER BY b.purpose"""),
        "notebook": rows(conn, """SELECT id,status,version,content FROM exploration_entry ORDER BY rowid"""),
        "recent_reviews": rows(conn, """SELECT a.session_id,n.turn,a.batch_id,a.id AS attempt_id,a.state,n.outcome,
            b.start_after,b.end_at,a.failure,a.receipt,
            (SELECT count(*) FROM review_operation o WHERE o.attempt_id=a.id AND a.state IN ('active','ready')) AS staged_operations
            FROM review_attempt a JOIN review_batch b ON b.id=a.batch_id LEFT JOIN native_review n ON n.attempt_id=a.id
            ORDER BY a.rowid DESC LIMIT 8"""),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--summary", action="store_true", help="Show current roles, notebook and recent Review status.")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    with closing(sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        tables = TABLES + (("foreground_receipt",) if conn.execute("PRAGMA user_version").fetchone()[0] >= 10 else ())
        result = summary(conn) if args.summary else {table: rows(conn, f"SELECT * FROM {table} ORDER BY rowid") for table in tables}
        print(json.dumps(result, ensure_ascii=False, indent=2 if args.summary else None))
