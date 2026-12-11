"""Read-only inspection of an isolated Companion fixture database."""

import json
import sqlite3
import sys
from pathlib import Path


with sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True) as conn:
    conn.row_factory = sqlite3.Row
    tables = ("dialogue", "node", "revision", "evidence", "role_binding", "edge", "session_snapshot", "capture_checkpoint",
              "session_projection", "session_recall", "internal_receipt",
              "graph_state", "node_replacement", "pin_binding", "pin_revision", "graph_change", "review_cursor", "review_batch", "review_attempt",
              "exploration_entry", "exploration_run", "review_member", "review_delivery", "review_operation", "native_review", "session_pin_context", "session_pin_item")
    print(json.dumps({table: [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                      for table in tables}, ensure_ascii=True))
