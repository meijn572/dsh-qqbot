import json
import sqlite3
import sys
from pathlib import Path

with sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True) as conn:
    conn.row_factory = sqlite3.Row
    value = {
        "personality": dict(conn.execute("SELECT text, revision FROM personality").fetchone()),
        "dialogue": [dict(row) for row in conn.execute(
            """SELECT event_id, conversation, role, text, attachments, occurred_at_ms, source_seq, source_index
               FROM dialogue ORDER BY row_id"""
        )],
        "notes": [dict(row) for row in conn.execute("SELECT text, evidence_ids, generated_at_ms FROM recall_note ORDER BY row_id")],
    }
    print(json.dumps(value))
