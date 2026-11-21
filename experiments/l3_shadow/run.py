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
import re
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
    ap.add_argument("--until", type=float, default=0.0,
                    help="窗口截止的 unix 秒；默认现在")
    args = ap.parse_args()

    prompt = PROMPT_FILE.read_text(encoding="utf-8")
    until = float(args.until or 0) or time.time()
    when = time.strftime("%m-%d %H:%M", time.localtime(until))
    read_args = f"hours={args.hours}"
    if args.until:
        read_args += f", until={int(until)}"
    prompt += (f"\n\n（本次窗口：截止到 {when}，往回 {args.hours} 小时。"
               f"用 read_window({read_args}) 读。）")

    set_run_window(until - args.hours * 3600, until)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tag = f"-{args.tag}" if args.tag else ""
    raw_path = OUT_DIR / f"raw-{stamp}{tag}.log"
    out_path = OUT_DIR / f"events-{stamp}{tag}.json"

    env = dict(os.environ)
    env["DSH_HOME"] = DSH_HOME
    # 定格：让服务端只返回「窗口结束前就存在、且没被之后改过」的记忆。
    # 不加这个的话，模型会看到窗口之后才写出来的事件 —— 等于拿答案对答案。
    env["CMEM_AS_OF"] = str(int(until))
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
        # 跑崩了不等于「今天没有值得记的」。别把两者混成一个空结果。
        failed = {
            "run_status": "failed",
            "termination_reason": f"no_json_exit_{proc.returncode}",
            "events": [],
            "raw_tail": (proc.stdout or "")[-600:],
        }
        fail_path = OUT_DIR / f"FAILED-{stamp}{tag}.json"
        fail_path.write_text(json.dumps(failed, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        print(f"[shadow] 没挖到 JSON —— 记为 failed（不是「没有记忆」）→ {fail_path.name}")
        return 4

    # 窗口写进 JSON：服务端读它来校验 anchor。
    # 不能用文件名里的时间 —— 那是起跑时刻，不是窗口末端。
    data["_window"] = {"since": int(until - args.hours * 3600),
                       "until": int(until), "hours": args.hours}
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    events = data.get("events") or []
    status = str(data.get("run_status") or "complete")
    reason = str(data.get("incomplete_reason") or "")
    print(f"[shadow] {status}"
          + (f"（{reason}）" if reason else "")
          + f"，事件 {len(events)} 条 → {out_path.name}")
    for ev in events:
        text = str(ev.get("text") or "")
        op = str(ev.get("op") or "create")
        tid = ev.get("thread_id")
        tag = f"{op}#{tid}" if tid else op
        kinds = derived_kinds(ev)
        print(f"  [{'+'.join(kinds) or '?'}|{tag}] {ev.get('title')}  {len(text)} 字")
        print(f"      {text[:100]}")
        if ev.get("seen"):
            print(f"      seen={ev.get('seen')}")
    skipped = data.get("skipped") or []
    if skipped:
        print(f"[shadow] 没写的 {len(skipped)} 条：")
        for it in skipped:
            reason = str(it.get("reason") or "?")
            tid = it.get("thread_id")
            refs = it.get("refs")
            tag = f"{reason}#{tid}" if tid else reason
            extra = f" refs={refs}" if refs else ""
            print(f"  ({tag}) {str(it.get('what') or '')[:66]}{extra}")
    audit(events, skipped)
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


OBLIGATIONS = {
    "change": "A",
    "anchor": "B",
    "impact": "C",
    "conclusion": "D",
}


_TS_CACHE: dict[int, float] = {}
MIN_CHANGE_GAP = 12 * 3600


def memory_ts(mem_id: int) -> float:
    """按 id 反查时间。模型报的时间不能信，来源 id 是真的就行。"""
    if mem_id in _TS_CACHE:
        return _TS_CACHE[mem_id]
    try:
        import sqlite3
        conn = sqlite3.connect(r"C:\\Users\\12152\\.dsh-qqbot\\remembers-data\\memories.db")
        row = conn.execute("SELECT ts FROM memory WHERE id=?", (int(mem_id),)).fetchone()
        conn.close()
        ts = float(row[0]) if row else 0.0
    except Exception:  # noqa: BLE001
        ts = 0.0
    _TS_CACHE[int(mem_id)] = ts
    return ts


def _side(node) -> tuple[str, int]:
    """before / after 解成 (事实, 来源 id)。兼容老格式（纯字符串）。"""
    if isinstance(node, dict):
        return str(node.get("fact") or "").strip(), int(node.get("source_ref") or 0)
    return str(node or "").strip(), 0


def check_change(ev: dict) -> tuple[bool, list[str]]:
    """A 类到底成不成立。返回（通过与否, 问题列表）。"""
    ob = ev.get("obligations") or {}
    ch = ob.get("change")
    if not ch:
        return False, []
    if not isinstance(ch, dict):
        return False, ["change 不是对象"]
    issues: list[str] = []
    subject = str(ch.get("subject") or "").strip().lower()
    if subject not in ("user", "us"):
        issues.append(f"subject={subject or '空'}（只能是 user / us，agent 不算）")
    dim = str(ch.get("dimension") or "").strip()
    if not dim:
        issues.append("没写 dimension")
    before_fact, b_ref = _side(ch.get("before"))
    after_fact, a_ref = _side(ch.get("after"))
    if not before_fact or not after_fact:
        issues.append("before/after 有一边是空的")
    if not b_ref or not a_ref:
        issues.append("before/after 缺 source_ref")
    else:
        b_ts, a_ts = memory_ts(b_ref), memory_ts(a_ref)
        if not b_ts:
            issues.append(f"before 来源 {b_ref} 不存在")
        if not a_ts:
            issues.append(f"after 来源 {a_ref} 不存在")
        if b_ts and a_ts:
            if a_ts <= b_ts:
                issues.append(f"after({a_ref}) 不晚于 before({b_ref})")
            elif a_ts - b_ts < MIN_CHANGE_GAP:
                gap_h = (a_ts - b_ts) / 3600
                issues.append(f"两条来源只隔 {gap_h:.1f} 小时（要 ≥12）")
    return (not issues), issues


def derived_kinds(ev: dict) -> list[str]:
    """类型由「哪些义务真的站得住」算出来，不由模型选。

    A 要用完整校验，不是「填了两句话」就算。
    """
    ob = ev.get("obligations") or {}
    kinds: list[str] = []
    if check_change(ev)[0]:
        kinds.append("A")
    for key, code in (("anchor", "B"), ("impact", "C"), ("conclusion", "D")):
        if str(ob.get(key) or "").strip():
            kinds.append(code)
    return kinds


_NOISE = re.compile(r"[\s，。、；：！？,.;:!?\"'“”‘’「」『』（）()《》\-…—]+")


def _squash(text: str) -> str:
    """去掉空白和标点再比 —— 原话里常有换行，模型抄的时候会补个逗号。"""
    return _NOISE.sub("", str(text or ""))


_WINDOW_TEXT: str | None = None
_RUN_WINDOW: tuple[float, float] = (0.0, 0.0)


def set_run_window(since: float, until: float) -> None:
    """记住这一轮用的是哪段窗口 —— 复跑固定窗口时不能用「现在」去算。"""
    global _RUN_WINDOW, _WINDOW_TEXT
    _RUN_WINDOW = (float(since), float(until))
    _WINDOW_TEXT = None


def window_text() -> str:
    """窗口里 L0/L1 的全文，用来核对 anchor 是不是真的说过。"""
    global _WINDOW_TEXT
    if _WINDOW_TEXT is not None:
        return _WINDOW_TEXT
    try:
        import sqlite3
        import time
        since, until = _RUN_WINDOW
        if not until:
            since, until = time.time() - 24 * 3600, time.time()
        conn = sqlite3.connect(r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db")
        rows = conn.execute(
            "SELECT text FROM memory WHERE tier IN ('L0','L1') AND ts>=? AND ts<?",
            (since, until)).fetchall()
        conn.close()
        _WINDOW_TEXT = "\n".join(str(r[0] or "") for r in rows)
    except Exception:  # noqa: BLE001
        _WINDOW_TEXT = ""
    return _WINDOW_TEXT


def audit(events: list[dict], skipped: list[dict] | None = None) -> None:
    """校验：op/thread_id 配套、thread_id 存在、seen 是真事件、skipped 分类对。"""
    skipped = skipped or []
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

        # 义务：至少交一样；change 要两个都在；anchor 要真说过
        kinds = derived_kinds(ev)
        if not kinds:
            problems.append(f"{title}: 四种义务一样都没交，不该成为事件")
        ch = (ev.get("obligations") or {}).get("change")
        if ch:
            ok, issues = check_change(ev)
            for issue in issues:
                problems.append(f"{title}: change — {issue}")
        anchor = str((ev.get("obligations") or {}).get("anchor") or "").strip()
        if anchor:
            probe = _squash(anchor)
            if probe and probe not in _squash(window_text()):
                problems.append(f"{title}: anchor 在窗口材料里找不到 —— 「{probe[:26]}」")
    covered = eligible_fail = beyond = 0
    for it in skipped:
        reason = str(it.get("reason") or "").strip().lower()
        tid = it.get("thread_id")
        what = str(it.get("what") or "?")
        if reason == "covered_by":
            covered += 1
            if not tid:
                problems.append(f"skipped「{what}」: covered_by 但没给 thread_id")
            elif not _event_exists(int(tid)):
                problems.append(f"skipped「{what}」: thread_id {tid} 不存在")
        elif reason == "not_eligible":
            eligible_fail += 1
            if tid:
                problems.append(f"skipped「{what}」: not_eligible 却给了 thread_id {tid}")
        elif reason == "beyond_abcd":
            beyond += 1
            if not it.get("refs"):
                problems.append(f"skipped「{what}」: beyond_abcd 必须给 refs")
        else:
            problems.append(
                f"skipped「{what}」: reason 只能是 covered_by / not_eligible / beyond_abcd")

    total = len(events)
    print(f"\n[audit] 写了 {total} 条：create {creates} ／ update {updates}"
          f" ／ 带 seen 的 {sum(1 for e in events if e.get('seen'))} 条")
    print(f"[audit] 没写 {len(skipped)} 条：covered_by {covered}"
          f" ／ not_eligible {eligible_fail} ／ beyond_abcd {beyond}")

    # 义务分布：哪一类在干活
    tally = {c: 0 for c in "ABCD"}
    multi = 0
    for ev in events:
        ks = derived_kinds(ev)
        for k in ks:
            tally[k] += 1
        if len(ks) > 1:
            multi += 1
    a = len(events) or 1
    print("[audit] 义务分布：" + "  ".join(f"{k} {v}" for k, v in tally.items())
          + f" ／ 多义务 {multi}/{a} ({multi / a:.0%})")
    claimed_a = sum(1 for ev in events if (ev.get("obligations") or {}).get("change"))
    passed_a = sum(1 for ev in events if check_change(ev)[0])
    print(f"[audit] A 类：声称 {claimed_a} 条，通过校验 {passed_a} 条"
          + (f"（{passed_a}/{claimed_a} = {passed_a / claimed_a:.0%}）" if claimed_a else ""))
    if problems:
        print("[audit] 发现问题：")
        for p in problems:
            print("   · " + p)
    else:
        print("[audit] 校验通过")


if __name__ == "__main__":
    sys.exit(main())
