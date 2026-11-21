"""关系复盘的一次性会话：起一个 headless dsh，让它读材料、排序、写两节。

和 l3_shadow 同一套骨架，差别是：
  · 任务书换成 prompt.md（重点是「先排序再写」）
  · 输出字段是 candidates / recent / bond_add / reason
  · 结果不直接写库，先在终端看

用法：
    python run.py --hours 72            # 这三天
    python run.py --hours 72 --tag t1
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

BOT = Path(r"D:\QQBot\dshbot")
HERE = BOT / "experiments" / "rel_shadow"
PROMPT_FILE = HERE / "prompt.md"
OUT_DIR = Path(r"C:\Users\12152\.dsh-qqbot\runtime\rel-shadow")
DSH_HOME = Path(r"C:\Users\12152\.dsh-qqbot")

# 和 l3_shadow 一致：直接起 Electron exe + cli.js。
# 不用 dsh.cmd —— 那是 cmd 批处理，多行参数会被换行截断。
DSH_EXE = r"D:\ds_harness\DeepSeek Harness.exe"
DSH_CLI = (r"D:\ds_harness\resources\app.asar\dsh\node_modules"
           r"\@deepseek-ai\dsh-desktop-host\lib\cli.js")

PROFILE = "l3-shadow"     # 和影子共用 profile（同样只给记忆读工具）


def extract_json(text: str) -> dict | None:
    """从输出里挖出第一个完整 JSON 对象。"""
    start = text.find("{")
    while start >= 0:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=72)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--tag", default="")
    ap.add_argument("--until", type=float, default=0.0)
    args = ap.parse_args()

    prompt = PROMPT_FILE.read_text(encoding="utf-8")
    until = float(args.until or 0) or time.time()
    when = time.strftime("%m-%d %H:%M", time.localtime(until))
    read_args = f"hours={args.hours}"
    if args.until:
        read_args += f", until={int(until)}"
    prompt += (f"\n\n（本次窗口：截止到 {when}，往回 {args.hours} 小时。"
               f"用 read_window({read_args}) 读。）")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tag = f"-{args.tag}" if args.tag else ""
    raw_path = OUT_DIR / f"raw-{stamp}{tag}.log"
    out_path = OUT_DIR / f"rel-{stamp}{tag}.json"

    env = dict(os.environ)
    env["DSH_HOME"] = str(DSH_HOME)
    env["CMEM_AS_OF"] = str(int(until))
    env["ELECTRON_RUN_AS_NODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("DEEPSEEK_API_KEY",
                   Path(r"D:\QQBot\secret\deepseek.key").read_text(encoding="utf-8").strip())

    cmd = [DSH_EXE, "--expose-internals", DSH_CLI, "--profile", PROFILE, prompt]
    print(f"[rel] 起会话：profile={PROFILE}  prompt {len(prompt)} 字")
    started = time.time()
    try:
        proc = subprocess.run(cmd, cwd=str(DSH_HOME), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=args.timeout,
                              env=env)
    except subprocess.TimeoutExpired as exc:
        print(f"[rel] 超时（{args.timeout}s）")
        raw_path.write_text(str(exc.stdout or ""), encoding="utf-8")
        return 2

    raw = (proc.stdout or "") + "\n---STDERR---\n" + (proc.stderr or "")
    raw_path.write_text(raw, encoding="utf-8")
    print(f"[rel] 跑完 {time.time() - started:.0f}s，exit={proc.returncode}，"
          f"输出 {len(raw)} 字 → {raw_path.name}")

    data = extract_json(proc.stdout or "")
    if not data:
        failed = {"run_status": "failed",
                  "termination_reason": f"no_json_exit_{proc.returncode}",
                  "raw_tail": (proc.stdout or "")[-600:]}
        (OUT_DIR / f"FAILED-{stamp}{tag}.json").write_text(
            json.dumps(failed, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[rel] 没挖到 JSON → FAILED")
        return 4

    data["_window"] = {"since": int(until - args.hours * 3600),
                       "until": int(until), "hours": args.hours}
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                        encoding="utf-8")

    cands = data.get("candidates") or []
    print(f"[rel] 候选 {len(cands)} 条（按重到轻）：")
    for c in cands:
        w = str(c.get("weight") or "?")
        mark = f"[{w}]"
        print(f"  {mark} {str(c.get('title'))[:50]}")
        if c.get("why"):
            print(f"       {str(c['why'])[:90]}")
        if c.get("below"):
            print(f"       （不够格：{str(c['below'])[:70]}）")

    recent = str(data.get("recent") or "")
    adds = data.get("bond_add") or []
    print(f"\n[rel] recent {len(recent)} 字")
    print("  " + recent.replace("\n", "\n  "))
    print(f"\n[rel] bond_add {len(adds)} 条")
    for a in adds:
        print("  + " + str(a)[:120])
    print(f"\n[rel] reason: {str(data.get('reason') or '')[:200]}")
    print(f"\n[rel] 存到 {out_path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
