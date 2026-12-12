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

    def start_native(self, owner, batch_id, session_id, run_id, prompt_id, turn, start_seq):
        required_text(prompt_id, "native prompt ID", 200)
        integer(turn, "native turn", 1)
        integer(start_seq, "native start sequence")
        with write_transaction(self.db):
            result = self.start(owner, batch_id, session_id, run_id, foreground=True)
            attempt_id = result["context"]["attempt_id"]
            previous = self._one("SELECT prompt_id,turn,start_seq FROM native_review WHERE attempt_id=?", attempt_id)
            if previous and tuple(previous) != (prompt_id, turn, start_seq):
                raise ValueError("native review start conflict")
            if previous is None:
                self.db.execute("INSERT INTO native_review (attempt_id,prompt_id,turn,start_seq) VALUES (?,?,?,?)",
                                (attempt_id, prompt_id, turn, start_seq))
            return {**result, "notebook": self._open_notebook()}

    def _open_notebook(self):
        count = self._one("SELECT count(*) FROM exploration_entry WHERE status='open'")[0]
        rows = self.db.execute("SELECT id,version,content FROM exploration_entry WHERE status='open' ORDER BY rowid")
        budget, visible = 12000, []
        for row in rows:
            budget -= len(json.dumps(dict(row), ensure_ascii=False))
            if budget < 0:
                break
            visible.append(dict(row))
        return {"entries": visible, "omitted": count - len(visible)}

    def native_terminal(self, context, prompt_id, turn, end_seq, outcome):
        integer(turn, "native turn", 1)
        integer(end_seq, "native end sequence")
        if outcome not in ("succeeded", "failed", "cancelled", "timed_out", "deferred"):
            raise ValueError("invalid native terminal outcome")
        with write_transaction(self.db):
            attempt = self._attempt(context)
            native = self._one("SELECT * FROM native_review WHERE attempt_id=?", attempt["id"])
            if (not native or (native["prompt_id"], native["turn"]) != (prompt_id, turn)
                    or end_seq <= native["start_seq"]):
                raise ValueError("native review terminal identity mismatch")
            if native["outcome"] is not None:
                if (native["end_seq"], native["outcome"]) != (end_seq, outcome):
                    raise ValueError("native terminal replay conflict")
                return True
            if attempt["state"] not in IN_FLIGHT or (outcome == "succeeded" and attempt["state"] != "ready"):
                raise ValueError("review cannot accept this native terminal")
            self.db.execute("UPDATE native_review SET end_seq=?,outcome=? WHERE attempt_id=?",
                            (end_seq, outcome, attempt["id"]))
            return True

    def native_pending(self, owner):
        self._owner(owner)
        rows = self.db.execute("""SELECT a.*,n.prompt_id,n.turn,n.start_seq,n.end_seq,n.outcome
            FROM native_review n JOIN review_attempt a ON a.id=n.attempt_id
            WHERE a.state IN ('active','ready') ORDER BY a.rowid""")
        return [{**self._attempt_result(row), **{key: row[key] for key in
                 ("prompt_id", "turn", "start_seq", "end_seq", "outcome")}} for row in rows]

    def latest_native_result(self, conversation):
        # Never fall back to an older success if recovery is incomplete.
        row = self._one("""SELECT a.state,a.failure,n.turn FROM review_attempt a
            JOIN native_review n ON n.attempt_id=a.id WHERE a.session_id=?
            ORDER BY n.turn DESC LIMIT 1""", conversation)
        if not row:
            return None
        return dict(row) | {"state": "unresolved"} if row["state"] in IN_FLIGHT else dict(row)

    def finish(self, context, terminal_id, outcome):
        with write_transaction(self.db):
            attempt = self._attempt(context)
            native = self._one("SELECT * FROM native_review WHERE attempt_id=?", attempt["id"])
            if native:
                expected = (f"{native['prompt_id']}:{native['end_seq']}", native["outcome"])
                if (terminal_id, outcome) != expected and (terminal_id, outcome) != (
                        f"{native['prompt_id']}:abandoned", "abandoned"):
                    raise ValueError("native review requires its recorded terminal")
            return super().finish(context, terminal_id, outcome)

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
        missing = self._missing(attempt)
        return {"kind": "preview", "members": [dict(row) for row in rows[:limit]],
                "remaining_unread": len(missing), "unread_positions": missing,
                "next_offset": rows[-1]["position"] if len(rows) > limit else None}

    def _missing(self, attempt):
        return [row[0] for row in self.db.execute("""
            SELECT m.position FROM review_member m WHERE m.batch_id=? AND NOT EXISTS (
                SELECT 1 FROM review_delivery d WHERE d.attempt_id=? AND d.row_id=m.row_id
                    AND d.acknowledged=1 AND d.complete=1
            ) ORDER BY m.position
        """, (attempt["batch_id"], attempt["id"]))]

    def _confirm_coverage(self, attempt):
        missing = self._missing(attempt)
        if missing:
            raise ValueError(f"review batch has undelivered material at positions {missing}. Page through review_members")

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
