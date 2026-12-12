"""Drop the first memory creation response after the receipt transaction."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import main as companion

send = companion.send
database = Path(next(arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("--database=")))
marker = database.with_suffix(".foreground-reply-dropped")


def lose_once(reply):
    result = reply.get("result")
    if not marker.exists() and isinstance(result, dict) and result.get("text") == "Native foreground committed":
        marker.write_text(result["node_id"], encoding="utf-8")
        return
    send(reply)


if __name__ == "__main__":
    companion.send = lose_once
    companion.main()
