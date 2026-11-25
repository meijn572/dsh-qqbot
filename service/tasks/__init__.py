"""任务执行器：读素材 → 调模型（带会话）→ 落库。

和 /input/<recipe> 的区别：
    /input  只给素材，不调模型，无副作用
    /task   调模型、写库、维护会话，有副作用

每个任务一个模块，放在 tasks/ 下面，导出 run(store, llm, embedder, body)。
提示词放 prompts/<name>.py，取数走 inputs 的配方 —— 这边只管串起来和落库。

加一个任务：
    1. 写 tasks/<name>.py 的 run()
    2. 写 prompts/<name>.py 的 system + user
    3. 在下面 TASKS 里登记
"""
from __future__ import annotations

import importlib
import time

# 任务名 → 模块路径。模块要导出 run()。
TASKS = {
    "profile": "tasks.profile",
    "style": "tasks.style",
    "relationship": "tasks.relationship",
    "review": "tasks.review",
}


def run(store, llm, embedder, name: str, body: dict) -> dict:
    key = str(name or "").strip().lower()
    mod_path = TASKS.get(key)
    if mod_path is None:
        return {"ok": False, "error": f"unknown task: {name}",
                "available": sorted(TASKS)}
    if llm is None or not getattr(llm, "enabled", False):
        return {"ok": False, "error": "llm-disabled", "task": key}

    started = time.time()
    try:
        mod = importlib.import_module(mod_path)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"load-failed: {exc}", "task": key}

    try:
        out = mod.run(store, llm, embedder, body or {})
    except Exception as exc:  # noqa: BLE001
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "task": key}
        out["elapsed"] = round(time.time() - started, 2)
        _record(store, key, out)
        return out

    out.setdefault("task", key)
    out["elapsed"] = round(time.time() - started, 2)
    _record(store, key, out)
    return out


def _record(store, key: str, out: dict) -> None:
    """记一条运行记录。失败不影响任务本身 —— 记录是观测，不是功能。"""
    try:
        import review_runs
        # elapsed 和 seconds 二选一，取有值的那个
        if not out.get("seconds") and out.get("elapsed"):
            out = {**out, "seconds": out["elapsed"]}
        review_runs.record(store, key, out)
    except Exception:  # noqa: BLE001
        pass
