"""量一次 DSH 维护轮次的「底噪」：什么都不干，光开口就要多少 token。

问题来自「提取要不要改走 DSH」。走 DSH 会额外带上：
    You are a coding agent…（persona 前缀）
    agent-instructions
    时间上下文
    dsh-remembers 注入的人格块（画像 + 宪法 + 铁律工具速查）
    所有已启用工具的定义
这个脚本只发一句「只回一个字」，量出来的就是这些的净重。
"""
from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, r"D:\QQBot\dshbot")

import bridge  # noqa: E402


async def pressure(dsh, sid: str) -> int:
    proj = await dsh.projections(sid)
    p = ((proj or {}).get("values") or {}).get("contextPressure") or {}
    return int(p.get("pressureTokens") or 0)


async def main() -> None:
    dsh = bridge.Dsh()
    sid = await dsh.create_session()
    print("新会话", sid)
    before = await pressure(dsh, sid)
    print("开场前 pressure =", before)

    await dsh.prompt(sid, "只回一个字：好")
    proj = await dsh.projections(sid)
    reply = await dsh.wait_reply(sid, int(proj.get("asOfSeq") or 0))
    print("回复:", repr((reply or "")[:40]))

    after = await pressure(dsh, sid)
    print("回复后 pressure =", after)
    print(f"净增 ≈ {after - before} token（含一句“只回一个字：好”和一句回复）")


if __name__ == "__main__":
    asyncio.run(main())
