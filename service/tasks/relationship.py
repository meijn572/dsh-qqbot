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

from prompts.relationship import RELATIONSHIP_SYSTEM, build_user_message
from session import TaskSession

META_LAST_RUN = "relationship.last_run"


def _interval_hours() -> float:
    """节流读主配置的 schedule.relationship.hours，没有就用 important 那套 hours。"""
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
        # 退路：沿用 important_check 的时段配置（一天两次）
        return 12.0
    except Exception:  # noqa: BLE001
        return 24.0


def _append_bond(old: str, adds: list[str]) -> str:
    """把新条目追加到 bond 末尾，已有的原样保留。"""
    existing = [l for l in str(old or "").splitlines() if l.strip()]
    seen = {l.strip() for l in existing}
    out = list(existing)
    for item in adds:
        text = str(item or "").strip()
        if not text:
            continue
        line = text if text.startswith("- ") else "- " + text
        if line.strip() in seen:
            continue
        seen.add(line.strip())
        out.append(line)
    return "\n".join(out)


def run(store, llm, embedder, body: dict) -> dict:
    import inputs

    now = time.time()
    last_run = store.meta_get_float(META_LAST_RUN, 0.0)
    hours = _interval_hours()
    bypass = bool(body.get("force") or body.get("dry_run"))
    if not bypass and hours > 0 and last_run and now - last_run < hours * 3600:
        return {"ok": True, "task": "relationship", "skipped": "too-soon",
                "next_in_min": int((hours * 3600 - (now - last_run)) / 60)}

    req_body = dict(body)
    if last_run and "since" not in req_body:
        req_body["since"] = last_run
    data = inputs.run(store, "important", req_body, embedder)
    blocks = data.get("blocks") or {}

    user = build_user_message(blocks)

    sess = TaskSession(store, "relationship")
    result = sess.turn(llm, RELATIONSHIP_SYSTEM, user, max_tokens=1500, json_mode=True)
    if not result.get("ok"):
        out = {"ok": False, "error": result.get("error"), "task": "relationship",
               "usage": result.get("usage")}
        raw = str(result.get("raw") or "")
        if raw:
            out["raw"] = raw[:600]
        return out

    payload = result.get("data")
    if not isinstance(payload, dict):
        return {"ok": False, "error": "bad-shape", "task": "relationship",
                "usage": result.get("usage"),
                "raw": str(result.get("raw") or "")[:600]}

    # 模型跑通了就算处理过这一窗，哪怕它说没东西要改
    if not body.get("dry_run"):
        store.meta_set(META_LAST_RUN, f"{now:.3f}")

    recent_new = str(payload.get("recent") or "").strip()
    bond_add = payload.get("bond_add")
    adds = [str(x) for x in bond_add] if isinstance(bond_add, list) else []
    reason = str(payload.get("reason") or "").strip()

    old = store.get_relationships()
    old_recent = str((old.get("recent") or {}).get("text") or "")
    old_bond = str((old.get("bond") or {}).get("text") or "")
    bond_new = _append_bond(old_bond, adds)

    changed_recent = bool(recent_new) and recent_new != old_recent.strip()
    changed_bond = bond_new != old_bond.strip()

    if not changed_recent and not changed_bond:
        return {"ok": True, "task": "relationship", "changed": False,
                "reason": "nothing-to-change", "usage": result.get("usage"),
                "turns": sess.turns()}

    if body.get("dry_run"):
        return {"ok": True, "task": "relationship", "dry_run": True, "changed": True,
                "recent_chars": len(recent_new), "bond_added": len(adds),
                "reason": reason, "preview_recent": recent_new,
                "preview_bond": bond_new, "usage": result.get("usage"),
                "turns": sess.turns()}

    try:
        if changed_recent:
            store.set_relationship_slot("recent", recent_new)
        if changed_bond:
            store.set_relationship_slot("bond", bond_new)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"write-failed: {exc}", "task": "relationship"}

    return {"ok": True, "task": "relationship", "changed": True,
            "recent_chars": len(recent_new), "bond_added": len(adds),
            "chars_before": len(old_recent), "reason": reason,
            "usage": result.get("usage"), "turns": sess.turns()}
