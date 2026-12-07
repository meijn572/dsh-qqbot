"""Companion Core using UTF-8 JSON-lines over stdin/stdout."""

import argparse
import json
import sys
from pathlib import Path

from activity import Activity
from domains import Memory, Personality, required_text
from store import open_store


class Core:
    def __init__(self, database, subject: str, persona: str, activity_delay: float | None):
        required_text(subject, "subject", 128)
        self.personality = Personality(database, subject, persona)
        self.memory = Memory(database, subject)
        self.activity = None if activity_delay is None else Activity(activity_delay)

    def dispatch(self, method: str, params: dict):
        if method == "activity.offer":
            return self.activity.offer() if self.activity else None
        handlers = {
            "personality.get": self.personality.get,
            "personality.update": self.personality.update,
            "memory.record": self.memory.record,
            "memory.recent": self.memory.recent,
            "memory.recall": self.memory.recall,
            "memory.prepare_note": self.memory.prepare_note,
            "memory.finish_note": self.memory.finish_note,
        }
        if method not in handlers:
            raise ValueError("unknown Core method")
        return handlers[method](**params)


def send(value: dict):
    print(json.dumps(value, ensure_ascii=False, allow_nan=False), flush=True)


def serve(core: Core):
    send({"ready": True, "version": 1})
    for line in sys.stdin:
        request_id = None
        try:
            request = json.loads(line)
            request_id = request["id"]
            if type(request_id) is not int or not isinstance(request["params"], dict):
                raise ValueError("invalid request envelope")
            result = core.dispatch(request["method"], request["params"])
            send({"id": request_id, "result": result})
        except (KeyError, TypeError, ValueError) as error:
            send({"id": request_id, "error": str(error)})


def main():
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
        serve(Core(database, args.subject, args.initial_persona, args.activity_delay))
    finally:
        database.close()


if __name__ == "__main__":
    main()
