"""给服务调用：起影子会话，把 JSON 打到 stdout。

为什么要有这一层：服务本身跑在 venv 的 python 里，从那里直接 spawn
dsh 会被拒（EPERM: 写不了 profiles/<name>/cordis.yml）。用系统 python
起这个脚本、再由它起 dsh 就正常。原因没查到根上，但这个差别是稳定的：
    D:\\python\\python.exe 起 dsh     exit 0
    venv\\Scripts\\python.exe 起 dsh  EPERM

用法（服务端）：
    python run_shadow.py --hours 24 --until <unix> --as-of <unix>
stdout 只有一段 JSON：{"ok": bool, "events": [...], "skipped": [...], ...}
失败时 {"ok": false, "error": "..."}，退出码非 0。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

DSH_EXE = os.environ.get("CMEM_DSH_EXE") or r"D:\ds_harness\DeepSeek Harness.exe"
DSH_CLI = os.environ.get("CMEM_DSH_CLI") or (
    r"D:\ds_harness\resources\app.asar\dsh\node_modules"
    r"\@deepseek-ai\dsh-desktop-host\lib\cli.js")
DSH_HOME = os.environ.get("DSH_HOME") or r"C:\Users\12152\.dsh-qqbot"
PROFILE = os.environ.get("CMEM_SHADOW_PROFILE") or "l3-shadow"
PROMPT = os.environ.get("CMEM_SHADOW_PROMPT") or (
    r"D:\QQBot\dshbot\experiments\l3_shadow\prompt.md")


def extract_json(text: str) -> dict | None:
    """从输出里挖最后一个形如 {"events": [...]} 的对象。"""
    for start in range(len(text) - 1, -1, -1):
        if text[start] != "{":
            continue
        try:
            obj, _ = json.JSONDecoder().raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "events" in obj:
            return obj
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=24)
    ap.add_argument("--until", type=float, default=0)
    ap.add_argument("--as-of", type=float, default=0)
    ap.add_argument("--timeout", type=float, default=900)
    args = ap.parse_args()

    until = args.until or time.time()
    as_of = args.as_of or until
    try:
        prompt = open(PROMPT, encoding="utf-8").read()
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"prompt:{exc}"}, ensure_ascii=False))
        return 2
    prompt += (f"\n\n（本次窗口：截止到 "
               f"{time.strftime('%m-%d %H:%M', time.localtime(until))}，"
               f"往回 {args.hours:.0f} 小时。"
               f"用 read_window(hours={args.hours:.0f}, until={int(until)}) 读。）")

    env = dict(os.environ)
    env["DSH_HOME"] = DSH_HOME
    env["ELECTRON_RUN_AS_NODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # 定格：只让它看见这个窗口结束之前的库
    env["CMEM_AS_OF"] = str(int(as_of))

    cmd = [DSH_EXE, "--expose-internals", DSH_CLI, "--profile", PROFILE, prompt]
    try:
        proc = subprocess.run(cmd, cwd=DSH_HOME, capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=args.timeout, env=env)
    except subprocess.TimeoutExpired:
        print(json.dumps({"ok": False, "error": "timeout"}, ensure_ascii=False))
        return 3
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)[:300]}, ensure_ascii=False))
        return 4

    data = extract_json(proc.stdout or "")
    if data is None:
        detail = (proc.stderr or proc.stdout or "")[-400:]
        print(json.dumps({"ok": False, "error": "no-json",
                          "exit": proc.returncode, "detail": detail},
                         ensure_ascii=False))
        return 5
    data["ok"] = True
    print(json.dumps(data, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
