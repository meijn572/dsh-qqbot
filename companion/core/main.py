"""Companion Core using UTF-8 JSON-lines over stdin/stdout."""

import argparse
import json
import sys
from pathlib import Path

from activity import Activity
from domains import Memory, Personality, required_text
from execution import Module, Reply, Run, Tool
from review import RecallReview
from store import open_store


class Core:
    def __init__(self, database, subject: str, persona: str, activity_delay: float | None,
                 extra_modules: tuple[Module, ...] = ()):
        required_text(subject, "subject", 128)
        self.personality = Personality(database, subject, persona)
        self.memory = Memory(database, subject)
        self.modules = [RecallReview(self.memory), *extra_modules]
        if activity_delay is not None:
            self.modules.append(Activity(activity_delay))
        tools = [Tool(
            "companion_update_personality",
            "Update the durable companion persona when the user asks for a personality change.",
            {"text": "Complete new companion persona."}, self.update_personality,
        )]
        tools.extend(tool for module in self.modules for tool in module.tools())
        self.tools = {tool.name: tool for tool in tools}
        if len(self.tools) != len(tools):
            raise ValueError("duplicate Companion tool name")
        self.pending: dict[str, Run] = {}

    def update_personality(self, text: str) -> Reply:
        revision = self.personality.update(text)["revision"]
        return Reply(f"Saved personality revision {revision}")

    def describe(self) -> list[dict]:
        return [tool.wire() for tool in self.tools.values()]

    def dialogue_completed(self) -> Reply:
        return Reply(runs=tuple(run for module in self.modules if (run := module.on_dialogue_completed()) is not None))

    def tool_invoked(self, name: str, arguments: dict) -> Reply:
        if not isinstance(arguments, dict) or name not in self.tools:
            raise ValueError("unknown tool or invalid arguments")
        tool = self.tools[name]
        if set(arguments) != set(tool.parameters):
            raise ValueError("wrong tool arguments")
        return tool.invoke(**arguments)

    def execution_finished(self, id: str, status: str, text: str | None = None) -> str | None:
        if status not in {"completed", "failed", "submitted", "cancelled"}:
            raise ValueError("unknown execution status")
        run = self.pending.pop(id, None)
        if run is None:
            raise ValueError("unknown execution id")
        return run.complete(status, text) if run.complete else None

    def dispatch(self, method: str, params: dict) -> Reply:
        handlers = {
            "host.describe": self.describe,
            "host.dialogue_completed": self.dialogue_completed,
            "host.tool_invoked": self.tool_invoked,
            "host.execution_finished": self.execution_finished,
            "personality.get": self.personality.get,
            "personality.update": self.personality.update,
            "memory.record": self.memory.record,
            "memory.recent": self.memory.recent,
            "memory.recall": self.memory.recall,
            "memory.note_evidence": self.memory.note_evidence,
        }
        if method not in handlers:
            raise ValueError("unknown Core method")
        result = handlers[method](**params)
        reply = result if isinstance(result, Reply) else Reply(result)
        for run in reply.runs:
            self.pending[run.id] = run
        return reply


def send(value: dict):
    print(json.dumps(value, ensure_ascii=False, allow_nan=False), flush=True)


def serve(core: Core):
    send({"ready": True, "version": 2})
    for line in sys.stdin:
        request_id = None
        try:
            request = json.loads(line)
            request_id = request["id"]
            if type(request_id) is not int or not isinstance(request["params"], dict):
                raise ValueError("invalid request envelope")
            reply = core.dispatch(request["method"], request["params"])
            send({"id": request_id, "result": reply.value, "runs": [run.wire() for run in reply.runs]})
        except (KeyError, TypeError, ValueError) as error:
            send({"id": request_id, "error": str(error)})


def main(extra_modules: tuple[Module, ...] = ()):
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--initial-persona", default="You are a friendly, attentive companion.")
    parser.add_argument("--activity-delay", type=float)
    args = parser.parse_args()
    if args.activity_delay is not None and not (0.01 <= args.activity_delay <= 3600):
        parser.error("activity delay must be 0.01 to 3600 seconds")
    database = open_store(args.database)
    try:
        serve(Core(database, args.subject, args.initial_persona, args.activity_delay, extra_modules))
    finally:
        database.close()


if __name__ == "__main__":
    main()
