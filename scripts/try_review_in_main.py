"""端到端验一次「复盘在主会话里跑」。

不碰她真正的聊天会话：另开一个 scratch 会话，把 /task/next 出的题目丢进去，
看她的回复能不能被挖成 ops，再用 dry_run 走一遍 apply。

验的是这条链上最容易坏的那一段：
    三千字的任务书 → 她按不按「只返回 JSON」来答 → extract_json 能不能挖出来
（prepare / apply 两头已经单独打过接口了。）

用法：
    python scripts/try_review_in_main.py            # dry_run，不写画像
    python scripts/try_review_in_main.py --apply    # 真写
"""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bridge  # noqa: E402


async def main(apply: bool) -> None:
    prep = await asyncio.to_thread(
        bridge._svc_post, "/task/next", {"name": "profile", "force": True}, 180.0)
    if not prep.get("ok") or prep.get("skipped"):
        print("取题失败：", prep)
        return
    prompt = prep["prompt"]
    print(f"题目 {len(prompt)} 字，第一个字={prompt[:1]!r}")

    dsh = bridge.Dsh()
    try:
        sid = await dsh.create_session()
        print("scratch 会话", sid)
        proj = await dsh.projections(sid)
        base = int(proj.get("asOfSeq") or 0)
        await dsh.prompt(sid, prompt)
        reply = await dsh.wait_reply(sid, base, timeout=600.0)
        print(f"\n--- 她的回复 {len(reply)} 字 ---\n{reply[:1500]}\n--- 完 ---")
        out = await asyncio.to_thread(
            bridge._svc_post, "/task/apply",
            {"name": "profile", "raw": reply, "now": prep.get("now"),
             "dry_run": not apply, "seconds": 0}, 120.0)
        print("apply:", {k: out.get(k) for k in
                         ("ok", "dry_run", "changed", "reason", "error",
                          "chars_before", "chars_after")})
        if out.get("ops"):
            print("ops:", out["ops"])
        if out.get("ignored_ops"):
            print("丢掉的条数:", out["ignored_ops"])
        if out.get("missed"):
            print("没对上的原句:", out["missed"])
    finally:
        await dsh.http.close()


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
