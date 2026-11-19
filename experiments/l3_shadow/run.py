"""影子归并：起一个一次性 dsh 会话，让它自己读材料、自己判断、自己写。

不落库。结果写到 runtime/l3-shadow/<时间>.json，人工和服务端那批对比。

为什么不用 dsh.cmd：那是 cmd 批处理，多行参数会被换行截断 ——
第一次跑就只送进去标题那一行（userLen=13）。这里直接起 Electron exe + cli.js，
用 CreateProcess 传参，换行原样保留。

用法：
    python experiments/l3_shadow/run.py
    python experiments/l3_shadow/run.py --hours 24 --tag first
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

BOT = Path(r"D:\QQBot\dshbot")
DSH_EXE = r"D:\ds_harness\DeepSeek Harness.exe"
DSH_CLI = (r"D:\ds_harness\resources\app.asar\dsh\node_modules"
           r"\@deepseek-ai\dsh-desktop-host\lib\cli.js")
DSH_HOME = r"C:\Users\12152\.dsh-qqbot"
PROFILE = "l3-shadow"
PROMPT_FILE = BOT / "experiments" / "l3_shadow" / "prompt.md"
OUT_DIR = Path(DSH_HOME) / "runtime" / "l3-shadow"


def extract_json(text: str) -> dict | None:
    """从模型最后一段输出里挖出 {"events": [...]}。"""
    s = (text or "").strip()
    if not s:
        return None
    for start in range(len(s) - 1, -1, -1):
        if s[start] != "{":
            continue
        try:
            obj, _ = json.JSONDecoder().raw_decode(s, start)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "events" in obj:
            return obj
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--tag", default="")
    args = ap.parse_args()

    prompt = PROMPT_FILE.read_text(encoding="utf-8")
    prompt += f"\n\n（本次窗口：最近 {args.hours} 小时。用 read_window(hours={args.hours}) 读。）"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tag = f"-{args.tag}" if args.tag else ""
    raw_path = OUT_DIR / f"raw-{stamp}{tag}.log"
    out_path = OUT_DIR / f"events-{stamp}{tag}.json"

    env = dict(os.environ)
    env["DSH_HOME"] = DSH_HOME
    env["ELECTRON_RUN_AS_NODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("DEEPSEEK_API_KEY",
                   Path(r"D:\QQBot\secret\deepseek.key").read_text(encoding="utf-8").strip())

    cmd = [DSH_EXE, "--expose-internals", DSH_CLI, "--profile", PROFILE, prompt]
    print(f"[shadow] 起会话：profile={PROFILE}  prompt {len(prompt)} 字")
    started = time.time()
    try:
        proc = subprocess.run(cmd, cwd=DSH_HOME, capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=args.timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        print(f"[shadow] 超时（{args.timeout}s）")
        raw_path.write_text(str(exc.stdout or ""), encoding="utf-8")
        return 2

    raw = (proc.stdout or "") + "\n---STDERR---\n" + (proc.stderr or "")
    raw_path.write_text(raw, encoding="utf-8")
    print(f"[shadow] 跑完 {time.time() - started:.0f}s，exit={proc.returncode}，"
          f"输出 {len(raw)} 字 → {raw_path.name}")

    data = extract_json(proc.stdout or "")
    if not data:
        print("[shadow] 没挖到 JSON —— 见 raw 日志")
        return 3

    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    events = data.get("events") or []
    print(f"[shadow] 事件 {len(events)} 条 → {out_path.name}")
    for ev in events:
        text = str(ev.get("text") or "")
        op = str(ev.get("op") or "create")
        tid = ev.get("thread_id")
        tag = f"{op}#{tid}" if tid else op
        print(f"  [{ev.get('kind')}|{tag}] {ev.get('title')}  {len(text)} 字")
        print(f"      {text[:100]}")
        if ev.get("seen"):
            print(f"      seen={ev.get('seen')}")
    audit(events)
    return 0


def _event_exists(event_id: int) -> bool:
    try:
        import urllib.request
        url = f"http://127.0.0.1:8081/memories?tier=L3&limit=1&q=&offset=0"
        # 直接查 /threads/get 更准，但它按标题查；这里用 /memories 全量翻太贵，
        # 改成查一次 /search 的空查询不可靠 —— 用 sqlite 直连最省事。
        import sqlite3
        conn = sqlite3.connect(r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db")
        row = conn.execute(
            "SELECT 1 FROM memory WHERE id=? AND tier='L3'", (event_id,)).fetchone()
        conn.close()
        return bool(row)
    except Exception:  # noqa: BLE001
        return False


def audit(events: list[dict]) -> None:
    """三件事：op/thread_id 配套、thread_id 存在、seen 是不是真事件。"""
    problems = []
    updates = creates = 0
    for ev in events:
        op = str(ev.get("op") or "create").strip().lower()
        tid = ev.get("thread_id")
        title = str(ev.get("title") or "?")
        if op == "update":
            updates += 1
            if not tid:
                problems.append(f"{title}: op=update 但没给 thread_id")
            elif not _event_exists(int(tid)):
                problems.append(f"{title}: thread_id {tid} 在库里不存在")
        else:
            creates += 1
            if tid:
                problems.append(f"{title}: op=create 却给了 thread_id {tid}")
        for sid in (ev.get("seen") or []):
            if not _event_exists(int(sid)):
                problems.append(f"{title}: seen 里的 {sid} 不是真实事件")
    total = len(events)
    print(f"\n[audit] 共 {total} 条：create {creates} ／ update {updates}"
          f" ／ 带 seen 的 {sum(1 for e in events if e.get('seen'))} 条")
    if problems:
        print("[audit] 发现问题：")
        for p in problems:
            print("   · " + p)
    else:
        print("[audit] 三项校验都通过")


if __name__ == "__main__":
    sys.exit(main())
