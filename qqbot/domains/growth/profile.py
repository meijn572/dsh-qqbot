"""用户画像刷新 —— 只负责触发，逻辑在服务端。

以前这里是「拼一份巨大 prompt → 让 DSH 输出全新四组 → 整份覆盖」，
素材 13k 压着 972 字的画像，结果写成 780 字流水账，专业、KPL、作息全丢。

现在提示词、素材、合并、落库都在后端 `POST /task/profile`：
模型只输出 add / drop，现有画像由代码增量合并。
这边不再持有提示词，也不再直接写 /persona/user ——
写法跟 style / important / review 一样，等它们也搬完就都剩下这几行。
"""
from __future__ import annotations

import json
import logging
import time

from qqbot.clients.memory import run_task
from settings import DSH_HOME

log = logging.getLogger("qqbot.growth.profile")
STATE = DSH_HOME / "persona-roles" / "state" / "profile-refresh-state.json"


async def run() -> bool:
    """跑一次画像刷新。返回这次的增量有没有真的改到画像。

    只要任务本身跑通了就记 last_run —— 包括「没有要改的」。
    否则每 10 分钟重试一次，每次都白烧一万 token。
    """
    result = await run_task("profile")
    if not result.get("ok"):
        log.warning("画像刷新失败：%s", result.get("error") or result)
        return False

    _mark_run()

    if not result.get("changed"):
        log.info("画像刷新：没有要改的（%s）", result.get("reason") or "no-change")
        return False

    log.info("画像已更新：新增 %s 条，删掉 %s 条，%s 秒",
             result.get("added", 0), result.get("dropped", 0),
             result.get("elapsed"))
    return True


def _mark_run() -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({"last_run": int(time.time())}, ensure_ascii=False),
                         encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
