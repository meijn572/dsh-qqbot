"""Shared material delivery and atomic plans for trusted Companion executions."""

from hashlib import sha256
import json
import sqlite3
from uuid import uuid4

from domains import Caller, FrozenEvidence, decode, integer, required_text
from store import write_transaction


CHUNK_SIZE = 8192
OPERATION_LIMIT = 24
OPERATION_BYTES = 256 * 1024
IN_FLIGHT = ("active", "ready")
OUTCOMES = ("succeeded", "failed", "cancelled", "deferred", "timed_out", "abandoned")
READ_TOOLS = frozenset(("original_search", "memory_search", "memory_read", "pin_read", "role_read",
                        "entry_list", "entry_read", "global_pin_list"))
WRITE_TOOLS = frozenset(("memory_create", "memory_revise", "memory_link", "memory_reconnect",
                         "memory_merge", "memory_split", "memory_soft_delete", "pin_set",
                         "role_revise", "role_rollback", "entry_create", "entry_update", "entry_close",
                         "entry_reopen", "entry_mark_reviewed"))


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


class PlannedExecution:
    def __init__(self, database, owner, memory, cognition, graph, tools, validate_tool, entries):
        self.db = database
        self.owner = owner
        self.memory = memory
        self.cognition = cognition
        self.graph = graph
        self.tools = tools
        self.validate_tool = validate_tool
        self.entries = entries

    def _one(self, sql, *parameters):
        return self.db.execute(sql, parameters).fetchone()

    def _owner(self, owner):
        if owner != self.owner:
            raise ValueError(f"{self.kind} owner access denied")

    def status(self, context):
        return self._attempt_result(self._attempt(context))

    def _caller(self, row):
        return Caller(row["session_id"], 0, execution_id=row["id"], execution_kind=self.kind,
                      snapshot_through=row["snapshot_through"])

    def material(self, context, event_id, offset=0):
        required_text(event_id, "event ID", 400)
        integer(offset, "material offset")
        with write_transaction(self.db):
            attempt = self._attempt(context, IN_FLIGHT)
            row = self._one("SELECT * FROM dialogue WHERE event_id=? AND row_id<=?",
                            event_id, attempt["snapshot_through"])
            if row is None:
                raise ValueError(f"unknown original event in this {self.kind} snapshot")
            key = (attempt["id"], row["row_id"], offset)
            delivery = self._one(f"SELECT * FROM {self.delivery_table} WHERE {self.execution_key}=? AND row_id=? AND offset=?", *key)
            if delivery is None and offset:
                prior = self._one(f"""SELECT 1 FROM {self.delivery_table} WHERE {self.execution_key}=? AND row_id=? AND next_offset=?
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
            self.db.execute(f"""INSERT INTO {self.delivery_table}
                (id,{self.execution_key},row_id,offset,next_offset,complete,digest) VALUES (?,?,?,?,?,?,?)""",
                (identifier, *key, end, complete, checksum))
            return {"delivery_id": identifier, "payload": payload}

    def acknowledge(self, context, delivery_id, sha256):
        required_text(delivery_id, "delivery ID", 64)
        required_text(sha256, "material digest", 64)
        with write_transaction(self.db):
            attempt = self._attempt(context, IN_FLIGHT)
            delivery = self._one(f"SELECT * FROM {self.delivery_table} WHERE id=? AND {self.execution_key}=?",
                                 delivery_id, attempt["id"])
            if delivery is None or delivery["digest"] != sha256:
                raise ValueError(f"{self.kind} material delivery proof mismatch")
            self.db.execute(f"UPDATE {self.delivery_table} SET acknowledged=1 WHERE id=?", (delivery_id,))
            return {"acknowledged": True, "member_complete": bool(delivery["complete"])}

    def _require_delivered(self, attempt, event_id):
        if not self._one(f"""
            SELECT 1 FROM dialogue o JOIN {self.delivery_table} d USING(row_id) WHERE o.event_id=? AND o.row_id<=?
                AND d.{self.execution_key}=? AND d.acknowledged=1 AND d.complete=1
        """, event_id, attempt["snapshot_through"], attempt["id"]):
            raise ValueError("evidence requires completely acknowledged original material")

    def evidence_view(self, context, first, last):
        attempt = self._attempt(context, IN_FLIGHT)
        fence = attempt["snapshot_through"]
        endpoints = [self._one("SELECT conversation,source_seq,source_index FROM dialogue WHERE event_id=? AND row_id<=?",
                               required_text(key, "event ID", 400), fence) for key in (first, last)]
        left, right = endpoints
        if not left or not right or left[0] != right[0] or tuple(left)[1:] > tuple(right)[1:]:
            raise ValueError(f"evidence endpoints must be ordered in one conversation within this {self.kind} snapshot")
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
            raise ValueError(f"tool is unavailable in this {self.kind} execution; use {self.kind} material for full originals")
        tool = self.validate_tool(name, arguments, self.tools)
        if name in READ_TOOLS:
            attempt = self._attempt(context, IN_FLIGHT)
            return tool.invoke(self._caller(attempt), **arguments) if tool.contextual else tool.invoke(**arguments)
        required_text(call_id, f"{self.kind} tool call ID", 200)
        encoded = encode(arguments)
        if len(encoded.encode("utf-8")) > OPERATION_BYTES:
            raise ValueError(f"{self.kind} operation exceeds the staging budget")
        request_digest = digest(encode([name, arguments]))
        with write_transaction(self.db):
            attempt = self._attempt(context, IN_FLIGHT)
            identifier = attempt["id"]
            previous = self._one(f"SELECT * FROM {self.operation_table} WHERE {self.execution_key}=? AND call_id=?", identifier, call_id)
            if previous:
                if previous["request_digest"] != request_digest:
                    raise ValueError(f"{self.kind} tool call replay conflict")
                return self._staged(previous["position"], previous["reserved_node_id"], previous["reserved_entry_id"])
            if attempt["state"] != "active":
                raise ValueError(f"{self.kind} plan is already confirmed")
            position = self._one(f"SELECT count(*) FROM {self.operation_table} WHERE {self.execution_key}=?", identifier)[0]
            if position >= OPERATION_LIMIT:
                raise ValueError(f"{self.kind} operation limit reached")
            if "expected_graph_revision" in arguments:
                expected = integer(arguments["expected_graph_revision"], "expected graph revision")
                if expected != attempt["graph_revision"]:
                    raise ValueError(f"{self.kind} structure operation requires the attempt's base graph revision")
            frozen = json.loads(encoded)
            for target in evidence_arguments(name, frozen):
                if target["evidence"] is not None:
                    target["evidence"] = self.memory.select(self._caller(attempt), target["evidence"])
            if name == "entry_mark_reviewed":
                self.entries.require_read(self._caller(attempt), frozen["entry_id"], frozen["expected_version"],
                                          frozen.pop("read_receipt"))
            node_id = uuid4().hex if name == "memory_create" else None
            entry_id = uuid4().hex if name == "entry_create" else None
            self.db.execute(f"""INSERT INTO {self.operation_table}
                ({self.execution_key},position,name,arguments,reserved_node_id,call_id,request_digest,reserved_entry_id)
                VALUES (?,?,?,?,?,?,?,?)""",
                (identifier, position, name, encode(frozen), node_id, call_id, request_digest, entry_id))
            if self.cognition.active_session(attempt["session_id"]):
                # In a live owner session the model stops before settlement.
                # Validate the ordered prefix while it can still correct this
                # call. Never publish speculative writes or weaken final CAS.
                self.db.execute("SAVEPOINT preview_plan")
                try:
                    self._apply_operations(attempt)
                finally:
                    self.db.execute("ROLLBACK TO preview_plan")
                    self.db.execute("RELEASE preview_plan")
            return self._staged(position, node_id, entry_id)

    def _staged(self, position, node_id, entry_id):
        result = {"status": "staged", "position": position}
        if node_id:
            result.update(reserved_node_id=node_id, projected_revision=1)
        if entry_id:
            result.update(reserved_entry_id=entry_id, projected_version=1)
        return result

    def describe(self, context):
        self._attempt(context, IN_FLIGHT)
        return {"tools": [tool.wire() for name, tool in self.tools.items() if name in READ_TOOLS | WRITE_TOOLS],
                "guidance": ("Choose a direction from any number of exploration entries, the DAG or original dialogue. "
                             "Use an entry only when useful. Read its full content before explicitly marking it reviewed. "
                             "Write only changes you judge worthwhile. A plan may contain zero operations.")}

    def _confirm_coverage(self, attempt):
        """Executions without a fixed batch have no required member coverage."""

    def confirm(self, context, expected_operations):
        integer(expected_operations, "expected operations", 0, OPERATION_LIMIT)
        with write_transaction(self.db):
            attempt = self._attempt(context, IN_FLIGHT)
            self._confirm_coverage(attempt)
            count = self._one(f"SELECT count(*) FROM {self.operation_table} WHERE {self.execution_key}=?", attempt["id"])[0]
            if count != expected_operations:
                raise ValueError(f"{self.kind} operation count conflict")
            self.db.execute(f"UPDATE {self.execution_table} SET state='ready' WHERE id=?", (attempt["id"],))
            return {"status": "ready", "operation_count": count}

    def finish(self, context, terminal_id, outcome):
        return self._finish(context, terminal_id, outcome)

    def cancel(self, context, terminal_id):
        return self._finish(context, terminal_id, "cancelled", late_cancel=True)

    def _finish(self, context, terminal_id, outcome, *, late_cancel=False):
        required_text(terminal_id, "host terminal ID", 200)
        if outcome not in OUTCOMES:
            raise ValueError(f"{self.kind} requires a final host outcome")
        terminal_key = encode([terminal_id, outcome])
        with write_transaction(self.db):
            attempt = self._attempt(context)
            if attempt["state"] not in IN_FLIGHT:
                if attempt["terminal_key"] == terminal_key or (late_cancel and attempt["state"] == "completed"):
                    return self._attempt_result(attempt)
                raise ValueError(f"{self.kind} terminal replay conflict")
            state, receipt, failure = outcome, None, None
            if outcome == "succeeded":
                try:
                    with write_transaction(self.db):
                        receipt = self._settle(attempt)
                    state = "completed"
                except (ValueError, TypeError, KeyError, OverflowError, sqlite3.IntegrityError) as error:
                    state, failure = "failed", str(error)
            if state != "completed":
                self.db.execute(f"DELETE FROM {self.operation_table} WHERE {self.execution_key}=?", (attempt["id"],))
            self.db.execute(f"""UPDATE {self.execution_table} SET state=?,terminal_key=?,receipt=?,failure=? WHERE id=?""",
                            (state, terminal_key, encode(receipt) if receipt is not None else None, failure, attempt["id"]))
            return self._attempt_result(self._one(f"SELECT * FROM {self.execution_table} WHERE id=?", attempt["id"]))

    def _apply_operations(self, attempt, *, require_current_graph=False):
        operations = self.db.execute(f"""SELECT * FROM {self.operation_table}
            WHERE {self.execution_key}=? ORDER BY position""", (attempt["id"],)).fetchall()
        if (operations or require_current_graph) and self.graph.revision() != attempt["graph_revision"]:
            raise ValueError(f"{self.kind} graph revision conflict; start a new execution and read again")
        return [self._apply(attempt, row) for row in operations]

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
        elif row["reserved_entry_id"]:
            result = self.entries.create(**arguments, entry_id=row["reserved_entry_id"])
        elif tool.contextual:
            result = tool.invoke(caller, **arguments)
        else:
            result = tool.invoke(**arguments)
        return {"position": row["position"], "tool": name, "result": result}
