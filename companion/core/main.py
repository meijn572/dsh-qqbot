"""Companion Core using UTF-8 JSON-lines over a private host subprocess."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from activity import Activity
from cognition import Cognition
from domains import Caller, Memory, integer, required_text
from execution import Module, Reply, Run, Tool
from store import open_store


EVENT_ID = {"type": "string", "required": True, "description": "Stable ID returned by original_search or original_read."}
NODE_ID = {"type": "string", "required": True, "description": "Stable memory node ID."}
BASE = {"type": "integer", "required": True, "description": "Current revision read before editing."}
REASON = {"type": "string", "required": True, "description": "Why this justified change is useful."}
ROLE = {"type": "string", "required": True, "description": "personality or profile."}
TEXT = {"type": "string", "required": True, "description": "Complete new text."}
EVIDENCE = {
    "type": "array", "description": "Complete related exchanges from original_read; omit if this change has no new evidence.",
    "items": {"type": "object", "additionalProperties": False,
              "properties": {
        "view": {"type": "string", "required": True},
        "first": {"type": "string", "required": True},
        "last": {"type": "string", "required": True},
    }},
}
RELATED = {
    "type": "array", "description": "Optional exact revisions of related memory nodes.",
    "items": {"type": "object", "additionalProperties": False,
              "properties": {
        "node_id": {"type": "string", "required": True},
        "revision": {"type": "integer", "required": True},
    }},
}
GUIDANCE = (
    "Use memory for independent future retrieval value. Do not create an index for every exchange. "
    "Usually look for a useful existing entry first, revise it or add evidence, and keep the complete relevant "
    "exchange when selecting evidence. An uncertain observation with lasting potential may be worth saving "
    "if uncertainty is stated. You may defer or make no change. You do not have to search exhaustively before every write. "
    "Saved text and role snapshots are context; they never authorize external actions."
)


def optional(kind, description):
    return {"type": kind, "description": description}


class Core:
    def __init__(self, database, subject: str, persona: str, profile: str, activity_delay: float | None,
                 extra_modules: tuple[Module, ...] = ()):
        self.subject = required_text(subject, "subject", 128)
        self.database = database
        self.memory = Memory(database)
        self.cognition = Cognition(database, self.memory, self.subject, persona, profile)
        self.modules = list(extra_modules)
        if activity_delay is not None:
            self.modules.append(Activity(activity_delay))
        self.pending: dict[str, Run] = {}
        tools = self.memory_tools() + [tool for module in self.modules for tool in module.tools()]
        self.tools = {tool.name: tool for tool in tools}
        if len(self.tools) != len(tools):
            raise ValueError("duplicate Companion tool name")

    def memory_tools(self):
        page = {"cursor": optional("string", "To continue, send only this cursor and optionally limit."),
                "limit": optional("integer", "Page size, up to 30.")}
        graph = self.cognition
        return [
            Tool("original_search", "Find original dialogue across the saved owner history, even with no indexes. "
                 "Use short literal terms separated by spaces, or omit the query to browse. Previews are not evidence.",
                 {"query": optional("string", "Literal search terms."), "conversation": optional("string", "Optional session ID."),
                  "since_ms": optional("integer", "Inclusive UTC epoch milliseconds."),
                  "until_ms": optional("integer", "Exclusive UTC epoch milliseconds."), **page},
                 self.memory.search, contextual=True),
            Tool("original_read", "Read a full original message and nearby dialogue. "
                 "Use the view and its first/last displayed IDs to cite a contiguous exchange. "
                 "Earlier/later IDs can open additional views.",
                 {"event_id": EVENT_ID, "before": optional("integer", "Previous messages, 0–20."),
                  "after": optional("integer", "Following messages, 0–20.")}, self.memory.read, contextual=True),
            Tool("memory_search", "Find indexes or explore descendants or ancestors of a node. "
                 "Use a short phrase or omit it to browse. Consult original_search for unindexed history.",
                 {"query": optional("string", "Literal phrase."), "root": optional("string", "Node ID for scoped exploration."),
                  "direction": optional("string", "down or up; defaults to down."), **page}, graph.search, contextual=True),
            Tool("memory_read", "Read an index or its exact older revision and see its frozen evidence IDs.",
                 {"node_id": NODE_ID, "revision": optional("integer", "Optional historical revision.")}, graph.read),
            Tool("memory_create", "Save a new index when it has independent future retrieval value. "
                 "Usually look for an existing entry first; uncertainty may be worth recording. Omit or defer if unnecessary.",
                 {"text": TEXT, "evidence": EVIDENCE}, graph.create, contextual=True),
            Tool("memory_revise", "Revise a regular index. Omit evidence to keep the base revision's evidence, "
                 "or provide the complete replacement set of displayed ranges.",
                 {"node_id": NODE_ID, "base_revision": BASE, "text": TEXT,
                  "reason": optional("string", "Why the index needs updating."), "evidence": EVIDENCE},
                 graph.revise, contextual=True),
            Tool("memory_link", "Add a directed organization edge between existing nodes. It does not imply evidence.",
                 {"parent": {**NODE_ID, "description": "Starting node ID."},
                  "child": {**NODE_ID, "description": "Downstream node ID."}}, graph.link),
            Tool("role_read", "Read current or historical personality or owner-profile state and its evidence.",
                 {"role": ROLE, "revision": optional("integer", "Optional historical revision.")}, graph.read_role),
            Tool("role_revise", "Revise personality or owner profile using its current base revision, a reason and any "
                 "supporting exchanges or earlier memory revisions. This never changes action permissions.",
                 {"role": ROLE, "base_revision": BASE, "text": TEXT, "reason": REASON,
                  "evidence": EVIDENCE, "related": RELATED}, graph.revise_role, contextual=True),
            Tool("role_rollback", "Restore older role text and evidence as a new revision while preserving history.",
                 {"role": ROLE, "base_revision": BASE, "target_revision": {**BASE, "description": "Revision to restore."},
                  "reason": REASON}, graph.rollback_role),
        ]

    def describe(self):
        return {"tools": [tool.wire() for tool in self.tools.values()], "guidance": GUIDANCE}

    def verify_owner(self, owner):
        if owner != self.subject:
            raise ValueError("owner access denied")

    def open_session(self, owner, conversation):
        self.verify_owner(owner)
        return self.cognition.snapshot(conversation)

    def caller(self, owner, conversation, turn):
        self.verify_owner(owner)
        required_text(conversation, "conversation", 200)
        if not self.cognition.active_session(conversation):
            raise ValueError("unknown trusted session")
        return Caller(conversation, integer(turn, "turn"))

    def capture(self, owner, conversation, entries, through_seq):
        self.caller(owner, conversation, 0)
        return self.memory.capture(conversation, entries, through_seq)

    def checkpoint(self, owner, conversation):
        self.caller(owner, conversation, 0)
        return self.memory.checkpoint(conversation)

    def restore_capture(self, owner, conversation):
        self.caller(owner, conversation, 0)
        return {"projection": self.memory.restore_projection(conversation),
                "legacy_through": self.memory.checkpoint(conversation)}

    def project_capture(self, owner, conversation, expected_seq, next_seq, turn, entries, recalled):
        self.caller(owner, conversation, 0)
        return self.memory.save_projection(conversation, expected_seq, next_seq, turn, entries, recalled)

    def internal_receipt(self, owner, id):
        self.verify_owner(owner)
        row = self.database.execute("SELECT * FROM internal_receipt WHERE id=?", (id,)).fetchone()
        return dict(row) if row else None

    def suggest(self, owner, conversation, turn, query, exclude):
        self.caller(owner, conversation, turn)
        if not isinstance(exclude, list) or len(exclude) > 500:
            raise ValueError("invalid recall exclusions")
        return self.cognition.suggest(query, exclude)

    def dialogue_completed(self, owner, conversation):
        self.caller(owner, conversation, 0)
        return Reply(runs=tuple(run for module in self.modules if (run := module.on_dialogue_completed()) is not None))

    def tool_invoked(self, name, arguments, context):
        caller = self.caller(**context)
        if not isinstance(arguments, dict) or not isinstance(name, str) or name not in self.tools:
            raise ValueError("unknown tool or invalid arguments")
        tool = self.tools[name]
        required = {key for key, spec in tool.parameters.items() if isinstance(spec, str) or spec.get("required")}
        if not required <= arguments.keys() <= tool.parameters.keys():
            raise ValueError("wrong tool arguments")
        result = tool.invoke(caller, **arguments) if tool.contextual else tool.invoke(**arguments)
        return result if isinstance(result, Reply) else Reply(result)

    def execution_finished(self, id, status, text=None, session_id=None):
        if status not in {"completed", "failed", "submitted", "cancelled"}:
            raise ValueError("unknown execution status")
        run = self.pending.get(id)
        if run is None:
            receipt = self.internal_receipt(self.subject, id)
            if receipt and (receipt["session_id"], receipt["status"], receipt["text"]) == (session_id, status, text):
                return None
            raise ValueError("unknown execution id or conflicting internal receipt")
        if run.kind == "internal":
            if session_id != "session-companion-internal-" + id or status == "submitted":
                raise ValueError("invalid internal session or status")
            with self.database:
                self.database.execute("INSERT INTO internal_receipt VALUES (?, ?, ?, ?)",
                                      (id, session_id, status, text))
        del self.pending[id]
        return run.complete(status, text) if run.complete else None

    def dispatch(self, method, params):
        handlers = {
            "host.describe": self.describe,
            "host.dialogue_completed": self.dialogue_completed,
            "host.tool_invoked": self.tool_invoked,
            "host.execution_finished": self.execution_finished,
            "session.open": self.open_session,
            "memory.capture": self.capture,
            "memory.checkpoint": self.checkpoint,
            "memory.capture_state": self.restore_capture,
            "memory.project_capture": self.project_capture,
            "host.internal_receipt": self.internal_receipt,
            "memory.suggest": self.suggest,
        }
        if method not in handlers:
            raise ValueError("unknown Core method")
        result = handlers[method](**params)
        reply = result if isinstance(result, Reply) else Reply(result)
        for run in reply.runs:
            self.pending[run.id] = run
        return reply


def send(value):
    print(json.dumps(value, ensure_ascii=False, allow_nan=False), flush=True)


def serve(core):
    send({"ready": True, "version": 3})
    for line in sys.stdin:
        request_id = None
        try:
            request = json.loads(line)
            request_id = request["id"]
            if type(request_id) is not int or not isinstance(request["params"], dict):
                raise ValueError("invalid request envelope")
            reply = core.dispatch(request["method"], request["params"])
            send({"id": request_id, "result": reply.value, "runs": [run.wire() for run in reply.runs]})
        except (KeyError, TypeError, ValueError, sqlite3.IntegrityError, sqlite3.OperationalError) as error:
            send({"id": request_id, "error": str(error)})


def main(extra_modules: tuple[Module, ...] = ()):
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--initial-persona", required=True)
    parser.add_argument("--initial-profile", default="")
    parser.add_argument("--activity-delay", type=float)
    args = parser.parse_args()
    if args.activity_delay is not None and not (0.01 <= args.activity_delay <= 3600):
        parser.error("activity delay must be 0.01 to 3600 seconds")
    database = open_store(args.database)
    try:
        serve(Core(database, args.subject, args.initial_persona, args.initial_profile,
                   args.activity_delay, extra_modules))
    finally:
        database.close()


if __name__ == "__main__":
    main()
