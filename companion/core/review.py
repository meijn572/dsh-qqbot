"""Fixed owner review batches on the private Core host channel."""

from hashlib import sha256
import json
import sqlite3
from uuid import uuid4

from domains import Caller, FrozenEvidence, decode, integer, required_text
from store import write_transaction


BATCH_LIMIT = 32
CHUNK_SIZE = 8192
OPERATION_LIMIT = 24
OPERATION_BYTES = 256 * 1024
IN_FLIGHT = ("active", "ready")
OUTCOMES = ("succeeded", "failed", "cancelled", "deferred", "timed_out", "abandoned")
READ_TOOLS = frozenset(("original_search", "memory_search", "memory_read", "pin_read", "role_read"))
WRITE_TOOLS = frozenset(("memory_create", "memory_revise", "memory_link", "memory_reconnect",
                         "memory_merge", "memory_split", "memory_soft_delete", "pin_set",
                         "role_revise", "role_rollback"))


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(payload):
    return sha256(payload.encode("utf-8")).hexdigest()


def evidence_arguments(name, arguments):
    if "evidence" in arguments:
        yield arguments
    if name == "memory_split":
        parts = arguments["parts"]
        if not isinstance(parts, list) or not all(isinstance(part, dict) for part in parts):
            raise ValueError("invalid review split parts")
        for part in parts:
            if "evidence" in part:
                yield part


class Review:
    def __init__(self, database, owner, memory, cognition, graph, tools, validate_tool):
        self.db = database
        self.owner = owner
        self.memory = memory
        self.cognition = cognition
        self.graph = graph
        self.tools = tools
        self.validate_tool = validate_tool

    def _one(self, sql, *parameters):
        return self.db.execute(sql, parameters).fetchone()

    def _owner(self, owner):
        if owner != self.owner:
            raise ValueError("review owner access denied")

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

    def start(self, owner, batch_id, session_id, run_id):
        self._owner(owner)
        for label, key in (("batch", batch_id), ("session", session_id), ("run", run_id)):
            required_text(key, f"review {label} ID", 200)
        with write_transaction(self.db):
            if previous := self._one("SELECT * FROM review_attempt WHERE run_id=?", run_id):
                if (batch_id, session_id, owner) != (previous["batch_id"], previous["session_id"], previous["owner"]):
                    raise ValueError("review run identity conflict")
                return self._attempt_result(previous)
            batch = self._pending()
            if batch is None or batch["id"] != batch_id:
                raise ValueError("no such pending review batch")
            if self.cognition.active_session(session_id):
                raise ValueError("review requires a separate trusted session")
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

    def status(self, context):
        return self._attempt_result(self._attempt(context))

    def _caller(self, row):
        return Caller(row["session_id"], 0, review_attempt=row["id"], snapshot_through=row["snapshot_through"])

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

    def material(self, context, event_id, offset=0):
        required_text(event_id, "event ID", 400)
        integer(offset, "material offset")
        with write_transaction(self.db):
            attempt = self._attempt(context, IN_FLIGHT)
            row = self._one("SELECT * FROM dialogue WHERE event_id=? AND row_id<=?",
                            event_id, attempt["snapshot_through"])
            if row is None:
                raise ValueError("unknown original event in this review snapshot")
            key = (attempt["id"], row["row_id"], offset)
            delivery = self._one("SELECT * FROM review_delivery WHERE attempt_id=? AND row_id=? AND offset=?", *key)
            if delivery is None and offset:
                prior = self._one("""SELECT 1 FROM review_delivery WHERE attempt_id=? AND row_id=? AND next_offset=?
                    AND acknowledged=1 AND complete=0""", *key)
                if prior is None:
                    raise ValueError("previous material fragment has not been acknowledged")
            serialized = encode(decode(row))
            fragment = serialized[offset:offset + CHUNK_SIZE]
            end = offset + len(fragment)
            complete = end == len(serialized)
            payload = encode({"event_id": event_id, "offset": offset, "next_offset": None if complete else end,
                              "fragment": fragment})
            checksum = digest(payload)
            if delivery is not None:
                if delivery["digest"] != checksum:
                    raise ValueError("material replay differs from original delivery")
                return {"delivery_id": delivery["id"], "payload": payload}
            identifier = uuid4().hex
            self.db.execute("""INSERT INTO review_delivery
                (id,attempt_id,row_id,offset,next_offset,complete,digest) VALUES (?,?,?,?,?,?,?)""",
                (identifier, *key, end, complete, checksum))
            return {"delivery_id": identifier, "payload": payload}

    def acknowledge(self, context, delivery_id, sha256):
        required_text(delivery_id, "delivery ID", 64)
        required_text(sha256, "material digest", 64)
        with write_transaction(self.db):
            attempt = self._attempt(context, IN_FLIGHT)
            delivery = self._one("SELECT * FROM review_delivery WHERE id=? AND attempt_id=?",
                                 delivery_id, attempt["id"])
            if delivery is None or delivery["digest"] != sha256:
                raise ValueError("review material delivery proof mismatch")
            self.db.execute("UPDATE review_delivery SET acknowledged=1 WHERE id=?", (delivery_id,))
            return {"acknowledged": True, "member_complete": bool(delivery["complete"])}

    def _missing(self, attempt):
        return self._one("""
            SELECT count(*) FROM review_member m WHERE m.batch_id=? AND NOT EXISTS (
                SELECT 1 FROM review_delivery d WHERE d.attempt_id=? AND d.row_id=m.row_id
                    AND d.acknowledged=1 AND d.complete=1
            )
        """, attempt["batch_id"], attempt["id"])[0]

    def _require_delivered(self, attempt, event_id):
        if not self._one("""
            SELECT 1 FROM dialogue o JOIN review_delivery d USING(row_id) WHERE o.event_id=? AND o.row_id<=?
                AND d.attempt_id=? AND d.acknowledged=1 AND d.complete=1
        """, event_id, attempt["snapshot_through"], attempt["id"]):
            raise ValueError("evidence requires completely acknowledged original material")

    def evidence_view(self, context, first, last):
        attempt = self._attempt(context, IN_FLIGHT)
        fence = attempt["snapshot_through"]
        endpoints = [self._one("SELECT conversation,source_seq,source_index FROM dialogue WHERE event_id=? AND row_id<=?",
                               required_text(key, "event ID", 400), fence) for key in (first, last)]
        left, right = endpoints
        if not left or not right or left[0] != right[0] or tuple(left)[1:] > tuple(right)[1:]:
            raise ValueError("evidence endpoints must be ordered in one conversation within this review snapshot")
        rows = self.db.execute("""
            SELECT event_id FROM dialogue WHERE conversation=? AND row_id<=? AND (source_seq,source_index)>=(?,?)
                AND (source_seq,source_index)<=(?,?) ORDER BY source_seq,source_index LIMIT 42
        """, (left["conversation"], fence, *tuple(left)[1:], *tuple(right)[1:])).fetchall()
        if len(rows) > 41:
            raise ValueError("evidence view has more than 41 members; split the range")
        members = tuple(row[0] for row in rows)
        for member in members:
            self._require_delivered(attempt, member)
        view = self.memory.handles.add(self._caller(attempt), "evidence view", members)
        return {"view": view, "members": members}

    def tool(self, context, name, arguments, call_id=None):
        if not isinstance(name, str) or name not in READ_TOOLS | WRITE_TOOLS:
            raise ValueError("tool is unavailable in a review attempt; use review material for full originals")
        tool = self.validate_tool(name, arguments, self.tools)
        if name in READ_TOOLS:
            attempt = self._attempt(context, IN_FLIGHT)
            return tool.invoke(self._caller(attempt), **arguments) if tool.contextual else tool.invoke(**arguments)
        required_text(call_id, "review tool call ID", 200)
        encoded = encode(arguments)
        if len(encoded.encode("utf-8")) > OPERATION_BYTES:
            raise ValueError("review operation exceeds the staging budget")
        request_digest = digest(encode([name, arguments]))
        with write_transaction(self.db):
            attempt = self._attempt(context, IN_FLIGHT)
            identifier = attempt["id"]
            previous = self._one("SELECT * FROM review_operation WHERE attempt_id=? AND call_id=?", identifier, call_id)
            if previous:
                if previous["request_digest"] != request_digest:
                    raise ValueError("review tool call replay conflict")
                return self._staged(previous["position"], previous["reserved_node_id"])
            if attempt["state"] != "active":
                raise ValueError("review plan is already confirmed")
            position = self._one("SELECT count(*) FROM review_operation WHERE attempt_id=?", identifier)[0]
            if position >= OPERATION_LIMIT:
                raise ValueError("review operation limit reached")
            if "expected_graph_revision" in arguments:
                expected = integer(arguments["expected_graph_revision"], "expected graph revision")
                if expected != attempt["graph_revision"]:
                    raise ValueError("review structure operation requires the attempt's base graph revision")
            frozen = json.loads(encoded)
            for target in evidence_arguments(name, frozen):
                if target["evidence"] is not None:
                    target["evidence"] = self.memory.select(self._caller(attempt), target["evidence"])
            node_id = uuid4().hex if name == "memory_create" else None
            self.db.execute("INSERT INTO review_operation VALUES (?,?,?,?,?,?,?)",
                            (identifier, position, name, encode(frozen), node_id, call_id, request_digest))
            return self._staged(position, node_id)

    def _staged(self, position, node_id):
        result = {"status": "staged", "position": position}
        if node_id:
            result.update(reserved_node_id=node_id, projected_revision=1)
        return result

    def confirm(self, context, expected_operations):
        integer(expected_operations, "expected operations", 0, OPERATION_LIMIT)
        with write_transaction(self.db):
            attempt = self._attempt(context, IN_FLIGHT)
            if self._missing(attempt):
                raise ValueError("review batch has undelivered material")
            count = self._one("SELECT count(*) FROM review_operation WHERE attempt_id=?", attempt["id"])[0]
            if count != expected_operations:
                raise ValueError("review operation count conflict")
            self.db.execute("UPDATE review_attempt SET state='ready' WHERE id=?", (attempt["id"],))
            return {"status": "ready", "operation_count": count}

    def finish(self, context, terminal_id, outcome):
        return self._finish(context, terminal_id, outcome)

    def cancel(self, context, terminal_id):
        return self._finish(context, terminal_id, "cancelled", late_cancel=True)

    def _finish(self, context, terminal_id, outcome, *, late_cancel=False):
        required_text(terminal_id, "host terminal ID", 200)
        if outcome not in OUTCOMES:
            raise ValueError("review requires a final host outcome")
        terminal_key = encode([terminal_id, outcome])
        with write_transaction(self.db):
            attempt = self._attempt(context)
            if attempt["state"] not in IN_FLIGHT:
                if attempt["terminal_key"] == terminal_key or (late_cancel and attempt["state"] == "completed"):
                    return self._attempt_result(attempt)
                raise ValueError("review terminal replay conflict")
            state, receipt, failure = outcome, None, None
            if outcome == "succeeded":
                try:
                    with write_transaction(self.db):
                        receipt = self._settle(attempt)
                    state = "completed"
                except (ValueError, TypeError, KeyError, sqlite3.IntegrityError) as error:
                    state, failure = "failed", str(error)
            if state != "completed":
                self.db.execute("DELETE FROM review_operation WHERE attempt_id=?", (attempt["id"],))
            self.db.execute("""UPDATE review_attempt SET state=?,terminal_key=?,receipt=?,failure=? WHERE id=?""",
                            (state, terminal_key, encode(receipt) if receipt is not None else None, failure, attempt["id"]))
            return self._attempt_result(self._one("SELECT * FROM review_attempt WHERE id=?", attempt["id"]))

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
        operations = self.db.execute("SELECT * FROM review_operation WHERE attempt_id=? ORDER BY position",
                                     (attempt["id"],)).fetchall()
        if operations and self.graph.revision() != attempt["graph_revision"]:
            raise ValueError("review graph revision conflict; start a new attempt and read again")
        results = [self._apply(attempt, row) for row in operations]
        updated = self.db.execute("UPDATE review_cursor SET through_row=? WHERE through_row=?",
                                  (batch["end_at"], batch["start_after"]))
        if updated.rowcount != 1:
            raise ValueError("review cursor conflict")
        self.db.execute("UPDATE review_batch SET completed=1 WHERE id=?", (batch["id"],))
        return {"status": "committed", "batch_id": batch["id"], "attempt_id": attempt["id"],
                "start_after": batch["start_after"],
                "end_at": batch["end_at"], "member_count": len(selection), "graph_revision": self.graph.revision(),
                "operations": results}

    def _apply(self, attempt, row):
        name, arguments = row["name"], json.loads(row["arguments"])
        caller = self._caller(attempt)
        for target in evidence_arguments(name, arguments):
            groups = target["evidence"]
            if groups is not None:
                for event_id in {event_id for group in groups for event_id in group}:
                    self._require_delivered(attempt, event_id)
                target["evidence"] = FrozenEvidence(caller, groups)
        if "expected_graph_revision" in arguments:
            # The attempt's graph CAS was checked once before applying the ordered plan.
            arguments["expected_graph_revision"] = self.graph.revision()
        tool = self.tools[name]
        if row["reserved_node_id"]:
            result = self.cognition.create_with_id(caller, **arguments, node_id=row["reserved_node_id"])
        elif tool.contextual:
            result = tool.invoke(caller, **arguments)
        else:
            result = tool.invoke(**arguments)
        return {"position": row["position"], "tool": name, "result": result}
