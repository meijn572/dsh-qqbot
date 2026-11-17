"""旧节名 → 新节名，六处引用同步。

    我们怎么对彼此   →  最近关系
    我们之间有什么   →  我们之间
"""
import io
import sys

sys.stdout.reconfigure(encoding="utf-8")

FILES = [
    r"D:\QQBot\dshbot\service\render.py",
    r"D:\QQBot\dshbot\qqbot\domains\growth\review.py",
    r"D:\QQBot\dshbot\panel_readers.py",
    r"D:\QQBot\dshbot\web\app.js",
]

PAIRS = [
    ("我们怎么对彼此", "最近关系"),
    ("我们之间有什么", "我们之间"),
]

for path in FILES:
    src = io.open(path, encoding="utf-8-sig").read()
    before = src
    hits = 0
    for old, new in PAIRS:
        n = src.count(old)
        if n:
            src = src.replace(old, new)
            hits += n
    if src != before:
        io.open(path, "w", encoding="utf-8").write(src)
        print(f"{path.rsplit(chr(92), 1)[-1]}: 改 {hits} 处")
    else:
        print(f"{path.rsplit(chr(92), 1)[-1]}: 无变化")
