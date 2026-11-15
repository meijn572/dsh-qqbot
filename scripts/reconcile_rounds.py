"""对账：这一小时桥接处理了几轮、插件报了几次 turn_end、L0 落了几条。

三者数量不一致就说明有轮次在某一环丢了。逐条打出来，按时间排。
"""
import io
import json
import os
import re
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
HOOK = r"C:\Users\12152\.dsh-qqbot\hook-events.jsonl"
BLOG = r"D:\QQBot\dshbot\logs\bridge.log"

SINCE = time.time() - 3600


def hhmmss(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts))


def main() -> None:
    events = []

    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    for r in conn.execute(
        "SELECT id, text, ts FROM memory WHERE tier='L0' AND ts>=? ORDER BY ts", (SINCE,)
    ):
        events.append((r["ts"], "L0写入", f"[{r['id']}] {str(r['text'])[:60]!r}"))

    if os.path.exists(HOOK):
        for line in io.open(HOOK, encoding="utf-8", errors="replace"):
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            ts = float(ev.get("ts") or 0)
            if ts < SINCE:
                continue
            kind = ev.get("event")
            if kind == "pre_step":
                events.append((ts, "pre_step", f"recall={ev.get('recall_chars')}"))
            elif kind == "turn_end":
                ok = ev.get("stored")
                extra = f"id={ev.get('id')}" if ok else f"reason={ev.get('reason')}"
                events.append((ts, "turn_end", f"stored={ok} {extra}"))

    if os.path.exists(BLOG):
        pat = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ INFO (合并 \d+ 条消息后处理|reply|选择不回)")
        for line in io.open(BLOG, encoding="utf-8", errors="replace"):
            m = pat.match(line)
            if not m:
                continue
            ts = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
            if ts < SINCE:
                continue
            events.append((ts, "bridge:" + m.group(2)[:6], line.strip()[24:130]))

    events.sort(key=lambda x: x[0])
    print(f"{'时间':<9} {'来源':<16} 内容")
    for ts, kind, detail in events:
        print(f"{hhmmss(ts):<9} {kind:<16} {detail}")


if __name__ == "__main__":
    main()
