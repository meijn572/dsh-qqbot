"""Fixed owner review batches and their captured-cursor settlement."""

import json
from uuid import uuid4

from domains import integer, required_text
from planned_execution import IN_FLIGHT, PlannedExecution
from store import write_transaction


BATCH_LIMIT = 32


class Review(PlannedExecution):
    kind = "review"
    execution_table = "review_attempt"
    execution_key = "attempt_id"
    delivery_table = "review_delivery"
    operation_table = "review_operation"

    def _cursor(self):
        return self._one("SELECT through_row FROM review_cursor WHERE singleton=1")[0]

    def _pending(self):
        return self._one("SELECT * FROM review_batch WHERE completed=0")

    def _batch(self, batch):
        count = self._one("SELECT count(*) FROM review_member WHERE batch_id=?", batch["id"])[0]
        return {"batch_id": batch["id"], "start_after": batch["start_after"], "end_at": batch["end_at"],
                "snapshot_through": batch["snapshot_through"], "member_count": count,
                "completed": bool(batch["completed"])}

    def candidate(self, owner):
        self._owner(owner)
        with self.db:
            self.db.execute("BEGIN")
            cursor, pending = self._cursor(), self._pending()
            if pending:
                attempt = self._one("SELECT state FROM review_attempt WHERE batch_id=? ORDER BY rowid DESC LIMIT 1",
                                    pending["id"])
                state = "in_flight" if attempt and attempt[0] in IN_FLIGHT else "retry" if attempt else "prepared"
                return {"cursor": cursor, "state": state, "batch": self._batch(pending)}
            latest = self._one("SELECT row_id FROM dialogue WHERE row_id>? ORDER BY row_id LIMIT 1", cursor)
            return {"cursor": cursor, "state": "new_material" if latest else "empty", "batch": None}

    def prepare(self, owner, limit=BATCH_LIMIT):
        self._owner(owner)
        integer(limit, "batch limit", 1, BATCH_LIMIT)
        with write_transaction(self.db):
            if batch := self._pending():
                return self._batch(batch)
            cursor = self._cursor()
            rows = self.db.execute("SELECT row_id FROM dialogue WHERE row_id>? ORDER BY row_id LIMIT ?",
                                   (cursor, limit)).fetchall()
            if not rows:
                return None
            batch_id = uuid4().hex
            self.db.execute("""INSERT INTO review_batch (id,start_after,end_at,snapshot_through)
                SELECT ?,?,?,max(row_id) FROM dialogue""", (batch_id, cursor, rows[-1][0]))
            self.db.executemany("INSERT INTO review_member VALUES (?,?,?)",
                                ((batch_id, pos, row[0]) for pos, row in enumerate(rows)))
            return self._batch(self._one("SELECT * FROM review_batch WHERE id=?", batch_id))

    def _attempt_result(self, row):
        return {"context": {key: row[key] for key in ("owner", "session_id", "run_id", "batch_id")}
                           | {"attempt_id": row["id"]},
                "state": row["state"], "graph_revision": row["graph_revision"],
                "failure": row["failure"], "receipt": json.loads(row["receipt"]) if row["receipt"] else None}

    def start(self, owner, batch_id, session_id, run_id, *, foreground=False):
        self._owner(owner)
        if type(foreground) is not bool:
            raise ValueError("invalid review session mode")
        for label, key in (("batch", batch_id), ("session", session_id), ("run", run_id)):
            required_text(key, f"review {label} ID", 200)
        with write_transaction(self.db):
            if self.cognition.active_session(session_id) != foreground or self._one(
                    "SELECT 1 FROM exploration_run WHERE session_id=? OR run_id=?", session_id, run_id):
                raise ValueError("review requires a separate trusted session and run, or a registered foreground session")
            if previous := self._one("SELECT * FROM review_attempt WHERE run_id=?", run_id):
                if (batch_id, session_id, owner) != (previous["batch_id"], previous["session_id"], previous["owner"]):
                    raise ValueError("review run identity conflict")
                return self._attempt_result(previous)
            batch = self._pending()
            if batch is None or batch["id"] != batch_id:
                raise ValueError("no such pending review batch")
            if self._one("SELECT 1 FROM review_attempt WHERE batch_id=? AND state IN ('active','ready')", batch_id):
                raise ValueError("review batch already has an in-flight attempt")
            identifier = uuid4().hex
            self.db.execute("""INSERT INTO review_attempt
                (id,batch_id,owner,session_id,run_id,graph_revision,state) VALUES (?,?,?,?,?,?,'active')""",
                (identifier, batch_id, owner, session_id, run_id, self.graph.revision()))
            return self._attempt_result(self._one("SELECT * FROM review_attempt WHERE id=?", identifier))

    def _attempt(self, context, states=None):
        keys = {"owner", "batch_id", "attempt_id", "session_id", "run_id"}
        if not isinstance(context, dict) or context.keys() != keys:
            raise ValueError("invalid trusted review context")
        for key in keys:
            required_text(context[key], key, 200)
        self._owner(context["owner"])
        row = self._one("""SELECT a.*,b.snapshot_through FROM review_attempt a
            JOIN review_batch b ON b.id=a.batch_id WHERE a.id=?""", context["attempt_id"])
        if not row or any(context[key] != row[key] for key in keys - {"attempt_id"}):
            raise ValueError("review attempt identity mismatch")
        if states is not None and row["state"] not in states:
            raise ValueError(f"review attempt is {row['state']}")
        return row

    def page(self, context, offset=0, limit=8):
        attempt = self._attempt(context, IN_FLIGHT)
        integer(offset, "member offset", 0, BATCH_LIMIT)
        integer(limit, "member page limit", 1, BATCH_LIMIT)
        rows = self.db.execute("""
            SELECT m.position,d.row_id,d.event_id,d.conversation,d.role,d.occurred_at_ms,
                d.source_seq,d.source_index,substr(d.text,1,180) AS preview,
                length(d.text)>180 AS preview_truncated
            FROM review_member m JOIN dialogue d USING(row_id)
            WHERE m.batch_id=? AND m.position>=? ORDER BY m.position LIMIT ?
        """, (attempt["batch_id"], offset, limit + 1)).fetchall()
        return {"kind": "preview", "members": [dict(row) for row in rows[:limit]],
                "next_offset": rows[-1]["position"] if len(rows) > limit else None}

    def _missing(self, attempt):
        return self._one("""
            SELECT count(*) FROM review_member m WHERE m.batch_id=? AND NOT EXISTS (
                SELECT 1 FROM review_delivery d WHERE d.attempt_id=? AND d.row_id=m.row_id
                    AND d.acknowledged=1 AND d.complete=1
            )
        """, attempt["batch_id"], attempt["id"])[0]

    def _confirm_coverage(self, attempt):
        if self._missing(attempt):
            raise ValueError("review batch has undelivered material")

    def _settle(self, attempt):
        if attempt["state"] != "ready" or self._missing(attempt):
            raise ValueError("review needs complete material and explicit confirmation")
        batch = self._pending()
        if batch is None or batch["id"] != attempt["batch_id"] or batch["start_after"] != self._cursor():
            raise ValueError("review cursor conflict")
        selection = self.db.execute("SELECT row_id FROM review_member WHERE batch_id=? ORDER BY position",
                                    (batch["id"],)).fetchall()
        prefix = self.db.execute("SELECT row_id FROM dialogue WHERE row_id>? AND row_id<=? ORDER BY row_id",
                                 (batch["start_after"], batch["end_at"])).fetchall()
        if not selection or selection != prefix or selection[-1][0] != batch["end_at"]:
            raise ValueError("review batch range conflict")
        results = self._apply_operations(attempt)
        updated = self.db.execute("UPDATE review_cursor SET through_row=? WHERE through_row=?",
                                  (batch["end_at"], batch["start_after"]))
        if updated.rowcount != 1:
            raise ValueError("review cursor conflict")
        self.db.execute("UPDATE review_batch SET completed=1 WHERE id=?", (batch["id"],))
        return {"status": "committed", "batch_id": batch["id"], "attempt_id": attempt["id"],
                "start_after": batch["start_after"],
                "end_at": batch["end_at"], "member_count": len(selection), "graph_revision": self.graph.revision(),
                "operations": results}
