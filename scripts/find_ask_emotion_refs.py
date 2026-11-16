"""清掉 ask_him / emotion 的注入路径之后，确认不会再有东西读它们。"""
import io
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = r"D:\QQBot\dshbot"
SKIP = ("backups", "node_modules", ".git", "__pycache__", ".venv", "logs")
PAT = re.compile(r"ask_him|ask-him|emotion_label|emotion_valence|emotion_arousal")


def main() -> None:
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP]
        for f in filenames:
            if not f.endswith((".py", ".js", ".mjs")):
                continue
            p = os.path.join(dirpath, f)
            try:
                txt = io.open(p, encoding="utf-8", errors="replace").read()
            except Exception:
                continue
            for i, line in enumerate(txt.splitlines(), 1):
                if PAT.search(line) and not line.strip().startswith("#"):
                    rel = os.path.relpath(p, ROOT)
                    print(f"{rel}:{i}  {line.strip()[:100]}")


if __name__ == "__main__":
    main()
