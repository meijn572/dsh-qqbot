"""Independent long-term exploration and its durable terminal records."""

import json
from uuid import uuid4

from domains import required_text
from planned_execution import PlannedExecution
from store import write_transaction


class Exploration(PlannedExecution):
    kind = "exploration"
    execution_table = "exploration_run"
    execution_key = "execution_id"
    delivery_table = "exploration_delivery"
    operation_table = "exploration_operation"

    def _attempt_result(self, row):
        return {"context": {key: row[key] for key in ("owner", "session_id", "run_id")}
                           | {"execution_id": row["id"]},
                "state": row["state"], "snapshot_through": row["snapshot_through"],
                "graph_revision": row["graph_revision"], "failure": row["failure"],
                "receipt": json.loads(row["receipt"]) if row["receipt"] else None}

    def start(self, owner, session_id, run_id):
        self._owner(owner)
        required_text(session_id, "exploration session ID", 200)
        required_text(run_id, "exploration run ID", 200)
        with write_transaction(self.db):
            if previous := self._one("SELECT * FROM exploration_run WHERE run_id=?", run_id):
                if (session_id, owner) != (previous["session_id"], previous["owner"]):
                    raise ValueError("exploration run identity conflict")
                return self._attempt_result(previous)
            if self.cognition.active_session(session_id) or self._one(
                    "SELECT 1 FROM review_attempt WHERE session_id=? OR run_id=?", session_id, run_id):
                raise ValueError("exploration requires a separate trusted session and run")
            identifier = uuid4().hex
            self.db.execute("""INSERT INTO exploration_run
                (id,owner,session_id,run_id,snapshot_through,graph_revision,state)
                SELECT ?,?,?,?,coalesce(max(row_id),0),?,'active' FROM dialogue""",
                (identifier, owner, session_id, run_id, self.graph.revision()))
            return self._attempt_result(self._one("SELECT * FROM exploration_run WHERE id=?", identifier))

    def _attempt(self, context, states=None):
        keys = {"owner", "execution_id", "session_id", "run_id"}
        if not isinstance(context, dict) or context.keys() != keys:
            raise ValueError("invalid trusted exploration context")
        for key in keys:
            required_text(context[key], key, 200)
        self._owner(context["owner"])
        row = self._one("SELECT * FROM exploration_run WHERE id=?", context["execution_id"])
        if not row or any(context[key] != row[key] for key in keys - {"execution_id"}):
            raise ValueError("exploration run identity mismatch")
        if states is not None and row["state"] not in states:
            raise ValueError(f"exploration run is {row['state']}")
        return row

    def _settle(self, attempt):
        if attempt["state"] != "ready":
            raise ValueError("exploration needs explicit confirmation")
        operations = self._apply_operations(attempt, require_current_graph=True)
        return {"status": "committed", "execution_id": attempt["id"], "run_id": attempt["run_id"],
                "snapshot_through": attempt["snapshot_through"], "graph_revision": self.graph.revision(),
                "operations": operations}
