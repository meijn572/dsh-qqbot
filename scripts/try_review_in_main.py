"""端到端验一个复盘能不能在主会话里跑。

不碰她真正的聊天会话：另开一个 scratch 会话，把 /task/next 出的题目丢进去，
看她的回复能不能被挖成结果，再用 dry_run 走一遍 apply。

验的是这条链上最容易坏的那一段：
    几千字的任务书 → 她按不按「只返回 JSON」来答 → extract_json 能不能挖出来
（prepare / apply 两头已经单独打过接口了。）

用法：
    python scripts/try_review_in_main.py                 # 默认 profile，dry_run
    python scripts/try_review_in_main.py style review    # 指定任务
    python scripts/try_review_in_main.py profile --apply # 真写
"""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bridge  # noqa: E402


async def one(dsh, task: str, apply: bool) -> None:
    prep = await asyncio.to_thread(
        bridge._svc_post, "/task/next", {"name": task, "force": True}, 180.0)
    if not prep.get("ok") or prep.get("skipped"):
        print(f"[{task}] 取题失败：", prep)
        return
    prompt = prep["prompt"]
    print(f"[{task}] 题目 {len(prompt)} 字，首字={prompt[:1]!r}")

    sid = await dsh.create_session()
    proj = await dsh.projections(sid)
    base = int(proj.get("asOfSeq") or 0)
    await dsh.prompt(sid, prompt)
    reply = await dsh.wait_reply(sid, base, timeout=600.0)
    print(f"[{task}] 她的回复 {len(reply)} 字：{reply[:600]}")
    out = await asyncio.to_thread(
        bridge._svc_post, "/task/apply",
        {"name": task, "raw": reply, "now": prep.get("now"),
         "dry_run": not apply, "seconds": 0}, 120.0)
    keep = ("ok", "dry_run", "changed", "reason", "error",
            "chars_before", "chars_after", "recent_chars", "bond_added",
            "added", "ignored_ops", "bullets", "missed", "by_target")
    print(f"[{task}] apply:", {k: out.get(k) for k in keep if out.get(k) is not None})
    print()


async def main(tasks: list[str], apply: bool) -> None:
    dsh = bridge.Dsh()
    try:
        for task in tasks:
            await one(dsh, task, apply)
    finally:
        await dsh.http.close()


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    asyncio.run(main(args or ["profile"], "--apply" in sys.argv))
