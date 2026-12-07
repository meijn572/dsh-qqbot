"""Test-only static module composition using the production Core entrypoint."""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from execution import Module, Run
from main import main


class ExtraModule(Module):
    def __init__(self, path: Path):
        self.path = path
        self.offered = False

    def on_dialogue_completed(self):
        if self.offered:
            return None
        self.offered = True

        def complete(status, text):
            self.path.write_text(json.dumps({"status": status, "text": text, "pid": os.getpid()}), encoding="utf-8")

        return Run("internal", "FIXTURE_EXTRA_MODULE: reply TEST_MODULE_RECEIPT.", complete=complete)


if __name__ == "__main__":
    database = next(arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("--database="))
    main((ExtraModule(Path(database).parent / "extra-module.json"),))
