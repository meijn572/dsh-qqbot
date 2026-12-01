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

想让这个任务能搬到主对话里跑，还要拆出两半：
    prepare(store, llm, embedder, body) -> {"ok": True, "prompt": ..., "expect": ...}
    apply(store, llm, embedder, body)   -> 同 run() 的返回，data 从 body["data"] 取
run() 保持 = prepare + 起子进程 + apply，这样两条路只有一份逻辑。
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

# 结果 JSON 里必须有的键。子进程那条路用它判断「有没有拿到结果」，
# 主会话那条路（bridge 把她的原话整段送回来）也用它挖 JSON ——
# 所以只在这里写一遍，别在两个地方各写一份。
EXPECT = {
    "profile": "ops",
    "style": "style",
    "relationship": "recent",
    "review": "refs",
}


def run(store, llm, embedder, name: str, body: dict, *,
        mode: str = "run") -> dict:
    """跑一个任务。

    `mode` 决定走哪一半（2026-12-01 加的，为了把复盘搬进主对话）：

        run      拼提示 + 起子进程 + 写库，一件不落（原来的行为）
        prepare  只拼提示，把 prompt 交出去，不碰模型也不写库
        apply    拿外面跑回来的 data（JSON）写库

    为什么需要拆：复盘原先是 `--profile review` 起一个一次性子进程，
    证据得靠 read_window 重新读一遍（一次 2~5 万字）。搬进主聊天会话后，
    原话本来就在上下文里，但「跑」这一步就不归 service 管了 ——
    它得把 prompt 交给 bridge，等 bridge 在主会话里跑完再把 data 送回来。

    子进程那条路留着当回退：prepare/apply 拆开之后 run 就是它俩的组合，
    所以两条路只有一份业务逻辑。
    """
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

    if mode not in ("run", "prepare", "apply"):
        return {"ok": False, "error": f"bad-mode: {mode}", "task": key}

    if mode == "apply" and not isinstance((body or {}).get("data"), dict):
        # 主会话那条路送回来的是她的原话整段，不是干净的 JSON ——
        # 里面可能裹着 [[state:…]]、一两句说明、甚至中文引号。
        # 挖 JSON 这件事在 session_run 里已经有一份（子进程那边用的同一个），
        # 所以在这儿转一道手，不另写。
        raw = str((body or {}).get("raw") or "")
        if raw.strip():
            try:
                from session_run import extract_json
                body = {**(body or {}), "data": extract_json(raw, EXPECT.get(key))}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "task": key,
                        "error": f"extract-failed: {exc}"}

    try:
        if mode == "prepare":
            out = mod.prepare(store, llm, embedder, body or {})
        elif mode == "apply":
            out = mod.apply(store, llm, embedder, body or {})
        else:
            out = mod.run(store, llm, embedder, body or {})
    except Exception as exc:  # noqa: BLE001
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "task": key}
        out["elapsed"] = round(time.time() - started, 2)
        if mode != "prepare":
            _record(store, key, out)
        return out

    out.setdefault("task", key)
    out["mode"] = mode
    out["elapsed"] = round(time.time() - started, 2)
    # prepare 不算「跑过一次」—— 它只是把题目递出去，没有结果可记。
    # 记了会把面板上的运行记录刷成一片「成功但没改」。
    if mode != "prepare":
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
