"""在她真正的聊天会话里跑一轮复盘（验内部轮 + 落库，不换会话）。

和 try_review_in_main 的区别：那个另开 scratch 会话，验的是「题目 → 回复 → 解析」；
这个在她自己的会话里跑，验的是另外两件 scratch 验不到的：

  一、这轮会不会被抓进 L0（任务书以「（内部整理」开头，插件应该整轮跳过）
  二、apply 之后她的人格/关系写进去了没有

默认不换会话（rotate=False）：她刚换过会话，为验一次流程再换一次不值。
换会话那条路等自然到期时走。

用法：
    python scripts/run_review_in_chat.py review 6      # 6 小时窗口，跑人格复盘
    python scripts/run_review_in_chat.py style 6
"""
from __future__ import annotations

import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bridge  # noqa: E402


async def main(task: str, hours: float, rotate: bool) -> None:
    dsh = bridge.Dsh()
    try:
        out = await bridge.review_once(
            dsh, bridge.OWNER_CHAT_KEY, task,
            force=True, since=time.time() - hours * 3600, rotate=rotate)
        print("结果:", {k: out.get(k) for k in
                       ("ok", "skipped", "changed", "reason", "error",
                        "seconds", "recent_chars", "bond_added", "added",
                        "ignored_ops")})
    finally:
        await dsh.http.close()


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    task = args[0] if args else "review"
    hours = float(args[1]) if len(args) > 1 else 6.0
    asyncio.run(main(task, hours, "--rotate" in sys.argv))
