"""关系复盘：取素材 → 调模型 → 写回 relationship 的两节。

和另外三个不一样的地方：
    recent  每次整段覆盖
    bond    只往后追加，已有条目一个字不动

所以 bond 的处理不是「让模型重写」，是「让模型只给新增的那几条」，
代码自己追加 —— 否则模型可能悄悄把旧条目改掉或删掉。
"""
from __future__ import annotations

import json
import os
import time

from prompts.relationship import RELATIONSHIP_SYSTEM, build_task_prompt
from session_run import run as run_session

META_LAST_RUN = "relationship.last_run"


def _interval_hours() -> float:
    """节流读主配置的 schedule.relationship.hours，默认 24 小时。

    默认跟画像刷新（profile_refresh.hours）对齐：关系两节在 system prompt 里，
    而 system 只在建会话时写一次，所以关系更新要等下一次换会话才生效。
    两边都是 24 小时，这个延迟就自然被画像那一次重建吸收掉了。
    """
    path = os.environ.get("CMEM_MAIN_CONFIG") or ""
    if not path:
        return 24.0
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        sched = (data or {}).get("schedule") or {}
        node = sched.get("relationship") or {}
        if node.get("hours"):
            return max(0.0, float(node["hours"]))
        return 24.0
    except Exception:  # noqa: BLE001
        return 24.0


def run(store, llm, embedder, body: dict) -> dict:
    import inputs
    now = time.time()
    last_run = store.meta_get_float(META_LAST_RUN, 0.0)
    hours = _interval_hours()
    bypass = bool(body.get("force") or body.get("dry_run"))
    if not bypass and hours > 0 and last_run and now - last_run < hours * 3600:
        return {"ok": True, "task": "relationship", "skipped": "too-soon",
                "next_in_min": int((hours * 3600 - (now - last_run)) / 60)}

    # 窗口：上次跑到现在；第一次跑退 3 天。
    since = float(body.get("since") or 0) or last_run or (now - 3 * 86400)
    until = float(body.get("until") or 0) or now

    old = store.get_relationships()
    # 任务书不再贴「我们之间」（system prompt 里逐字都有），改成给 L3 事件
    events = inputs.events_in_window(store, since, until)
    prompt = (RELATIONSHIP_SYSTEM + "\n\n"
              + build_task_prompt(events, since, until))
    result = run_session("relationship", prompt, timeout=900, expect="recent")
    if not result.get("ok"):
        return {"ok": False, "task": "relationship",
                "error": result.get("error"),
                "seconds": round(float(result.get("seconds") or 0), 1),
                "raw_tail": result.get("raw_tail")}

    payload = result.get("data")
    if not isinstance(payload, dict):
        return {"ok": False, "error": "bad-shape", "task": "relationship"}

    # 模型跑通了就算处理过这一窗，哪怕它说没东西要改
    if not body.get("dry_run"):
        store.meta_set(META_LAST_RUN, f"{now:.3f}")

    recent_new = str(payload.get("recent") or "").strip()
    reason = str(payload.get("reason") or "").strip()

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
                "reason": "nothing-to-change", "seconds": round(float(result.get("seconds") or 0), 1)}

    if body.get("dry_run"):
        return {"ok": True, "task": "relationship", "dry_run": True, "changed": True,
                "recent_chars": len(recent_new), "bond_added": bond_added,
                "reason": reason, "preview_recent": recent_new,
                "preview_bond": bond_new, "missed": missed,
                "seconds": round(float(result.get("seconds") or 0), 1)}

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
            "seconds": round(float(result.get("seconds") or 0), 1)}
