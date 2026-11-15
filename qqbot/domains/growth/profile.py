"""用户画像刷新 —— 只负责叫醒，逻辑全在服务端。

以前这里是「拼一份巨大 prompt → 让 DSH 输出全新四组 → 整份覆盖」，
素材 13k 压着 972 字的画像，结果写成 780 字流水账，专业、KPL、作息全丢。

现在提示词、素材窗口、合并、落库、节流都在后端 `POST /task/profile`：
    素材   上次跑完以来的增量，不再按「最近 90 条」反复读同一批
    改法   模型只出行级操作，现有画像由代码合并
    节流   窗口起点存在服务端 meta 里，这边不另记一份时间

这边不再持有提示词，也不写 /persona/user。
写法跟 style / important / review 一样，等它们也搬完就都剩下这几行。
"""
from __future__ import annotations

import logging

from qqbot.clients.memory import run_task

log = logging.getLogger("qqbot.growth.profile")


async def run() -> bool:
    """跑一次画像刷新。返回这次的增量有没有真的改到画像。

    后端说「还不到时候」或「这段没素材」也算正常，不当失败记。
    """
    result = await run_task("profile")
    if not result.get("ok"):
        log.warning("画像刷新失败：%s", result.get("error") or result)
        return False

    if result.get("skipped"):
        log.debug("画像刷新：%s", result.get("skipped"))
        return False

    if not result.get("changed"):
        log.info("画像刷新：没有要改的（%s）", result.get("reason") or "no-change")
        return False

    log.info("画像已更新：新增 %s 条，改动 %s 条，%s 秒",
             result.get("added", 0), result.get("dropped", 0),
             result.get("elapsed"))
    return True
