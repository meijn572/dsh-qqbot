"""Suppress one completed Review reply after the real Core has committed it."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import main as companion

send = companion.send
database = Path(next(arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("--database=")))
marker = database.with_suffix(".review-reply-dropped")


def send_with_lost_reply(value):
    result = value.get("result")
    if (not marker.exists() and isinstance(result, dict) and result.get("state") == "completed"
            and (result.get("receipt") or {}).get("status") == "committed"):
        marker.touch()
        return
    send(value)


if __name__ == "__main__":
    companion.send = send_with_lost_reply
    companion.main()
