"""四个复盘任务的调度配置（`config.json` 的 `schedule.*`）。

以前每个任务模块自己读一遍配置、自己定默认值，于是同样一个
「多久跑一次」在 tasks/profile.py 和 scheduler.py 里各写了一份。
搬进主对话之后多一个开关（`in_main`）要读，再各写一份就更容易跑偏 ——
所以收在这里，两边都从这里取。

`in_main` 是 2026-12-01 加的：
    true   这个复盘跑在**主聊天会话**里（bridge 来取题目、跑、把结果送回来），
           调度器就不再叫它 —— 否则子进程和主会话两条路会互相抢
    false  还是老样子：调度器到点叫 /task/<name>，起一次性子进程
所以它是逐个任务翻的，翻一个不影响其他三个。
"""
from __future__ import annotations

import json
import os

# 任务名 → config 里 schedule 下面的节点名。
# 名字不统一（profile 是 profile_refresh，别的都是 xxx_review）是历史原因，
# 改配置会牵动别的代码，所以这里做一次映射，不改配置。
NODES = {
    "profile": "profile_refresh",
    "style": "style_review",
    "relationship": "relationship",
    "review": "persona_review",
}

# 没有配置时的默认周期（小时）。和原来各模块里的默认值保持一致。
DEFAULT_HOURS = {
    "profile": 72.0,
    "style": 72.0,
    "relationship": 72.0,
    "review": 120.0,
}


def _schedule() -> dict:
    path = os.environ.get("CMEM_MAIN_CONFIG") or ""
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return (json.load(f) or {}).get("schedule") or {}
    except Exception:  # noqa: BLE001
        return {}


def node(task: str) -> dict:
    """这个任务的配置节点；没有就是 {}。"""
    got = _schedule().get(NODES.get(task, task)) or {}
    return got if isinstance(got, dict) else {}


def get(task: str, key: str, default=None):
    return node(task).get(key, default)


def in_main(task: str) -> bool:
    """这个任务现在是不是跑在主对话里。"""
    return bool(get(task, "in_main", False))


def interval_hours(task: str) -> float:
    """多久跑一次。hours 优先，其次 days，都没有就用默认值。"""
    cfg = node(task)
    for key, scale in (("hours", 1.0), ("days", 24.0)):
        if key in cfg:
            try:
                return max(0.0, float(cfg[key]) * scale)
            except (TypeError, ValueError):
                continue
    return DEFAULT_HOURS.get(task, 24.0)
