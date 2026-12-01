"""关系复盘：取素材 → 调模型 → 写回 relationship 的两节。

和另外三个不一样的地方：
    recent  每次整段覆盖
    bond    只往后追加，已有条目一个字不动

所以 bond 的处理不是「让模型重写」，是「让模型只给新增的那几条」，
代码自己追加 —— 否则模型可能悄悄把旧条目改掉或删掉。
"""
from __future__ import annotations

import time

from prompts.relationship import RELATIONSHIP_SYSTEM, build_task_prompt
from session_run import run as run_session

META_LAST_RUN = "relationship.last_run"


def _interval_hours() -> float:
    """节流读主配置的 schedule.relationship.hours，默认 72 小时。"""
    import task_config
    return task_config.interval_hours("relationship")


def _window(store, body: dict) -> dict:
    """算窗口 + 节流。prepare 和 run 共用，少一份就少一处会算错的地方。"""
    now = time.time()
    last_run = store.meta_get_float(META_LAST_RUN, 0.0)
    hours = _interval_hours()
    bypass = bool(body.get("force") or body.get("dry_run"))
    if not bypass and hours > 0 and last_run and now - last_run < hours * 3600:
        return {"due": False,
                "next_in_min": int((hours * 3600 - (now - last_run)) / 60)}
    since = float(body.get("since") or 0) or last_run or (now - 3 * 86400)
    until = float(body.get("until") or 0) or now
    return {"due": True, "now": now, "since": since, "until": until}


def prepare(store, llm, embedder, body: dict) -> dict:
    """只拼任务书，不跑模型、不写关系两节。"""
    import inputs

    win = _window(store, body)
    if not win["due"]:
        return {"ok": True, "task": "relationship", "skipped": "too-soon",
                "next_in_min": win["next_in_min"]}

    since, until = win["since"], win["until"]
    # 任务书不再贴「我们之间」（system prompt 里逐字都有），改成给 L3 事件
    events = inputs.events_in_window(store, since, until)
    # 「（内部整理」开头 → 记忆插件整轮不进 L0（任务书跑在主会话里）
    prompt = ("（内部整理，不回复用户）\n\n"
              + RELATIONSHIP_SYSTEM + "\n\n"
              + build_task_prompt(events, since, until,
                                  in_main=bool(body.get("in_main"))))
    return {"ok": True, "task": "relationship", "prompt": prompt,
            "expect": "recent", "since": since, "until": until,
            "now": win["now"], "prompt_chars": len(prompt),
            "events_chars": len(events)}


def apply(store, llm, embedder, body: dict) -> dict:
    """把跑回来的「最近关系」和 bond 的改动落到库上。"""
    now = float(body.get("now") or 0) or time.time()
    payload = body.get("data")
    if not isinstance(payload, dict):
        return {"ok": False, "error": "bad-shape", "task": "relationship"}

    old = store.get_relationships()
    # 模型跑通了就算处理过这一窗，哪怕它说没东西要改
    if not body.get("dry_run"):
        store.meta_set(META_LAST_RUN, f"{now:.3f}")

    recent_new = str(payload.get("recent") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    seconds = round(float(body.get("seconds") or 0), 1)

    # ops 是新的；bond_add 是旧的写法，转成 add op 继续认
    bond_ops = payload.get("ops")
    ops = [dict(x) for x in bond_ops if isinstance(x, dict)] \
        if isinstance(bond_ops, list) else []
    legacy = payload.get("bond_add")
    if isinstance(legacy, list):
        ops.extend({"op": "add", "text": str(x)} for x in legacy if str(x).strip())

    old_recent = str((old.get("recent") or {}).get("text") or "")
    applied = store.apply_relationship_ops(ops, dry_run=True)
    bond_new = str(applied.get("text") or "")
    bond_added = int(applied.get("applied") or 0)
    missed = list(applied.get("missed") or [])

    changed_recent = bool(recent_new) and recent_new != old_recent.strip()
    changed_bond = bond_added > 0

    if not changed_recent and not changed_bond:
        return {"ok": True, "task": "relationship", "changed": False,
                "reason": "nothing-to-change", "seconds": seconds}

    if body.get("dry_run"):
        return {"ok": True, "task": "relationship", "dry_run": True, "changed": True,
                "recent_chars": len(recent_new), "bond_added": bond_added,
                "reason": reason, "preview_recent": recent_new,
                "preview_bond": bond_new, "missed": missed,
                "seconds": seconds}

    try:
        if changed_recent:
            store.set_relationship_slot("recent", recent_new)
        if changed_bond:
            store.apply_relationship_ops(ops)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"write-failed: {exc}", "task": "relationship"}

    return {"ok": True, "task": "relationship", "changed": True,
            "recent_chars": len(recent_new), "bond_added": bond_added,
            "chars_before": len(old_recent), "reason": reason,
            "missed": missed,
            "seconds": seconds}


def run(store, llm, embedder, body: dict) -> dict:
    """老路：拼提示 → 起子进程 → 落库。现在只是 prepare + 子进程 + apply。"""
    prep = prepare(store, llm, embedder, body)
    if not prep.get("ok") or not prep.get("prompt"):
        return prep

    result = run_session("relationship", prep["prompt"], timeout=900,
                         expect="recent")
    if not result.get("ok"):
        return {"ok": False, "task": "relationship",
                "error": result.get("error"),
                "seconds": round(float(result.get("seconds") or 0), 1),
                "raw_tail": result.get("raw_tail")}

    return apply(store, llm, embedder,
                 {**body, "data": result.get("data"),
                  "now": prep.get("now"),
                  "seconds": result.get("seconds")})
