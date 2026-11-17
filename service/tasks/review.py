"""人格复盘：读这几天的记录，产出「要不要改人格」的候选。

它和另外三个的根本区别：**一个字都不写进人格。**
候选落到 review-proposals.json，面板上一条条摆着，等人点「应用」。

为什么这么谨慎：人格改错一句，之后每一轮说话都带着那句。
画像改错了下一轮还能自己纠回来，人格不行。

窗口和节流跟 profile/style 一样：meta 存 last_run，任务自己管，
调用方（scheduler）只管叫醒它。
"""
from __future__ import annotations

import json
import os
import time

from prompts.review import REVIEW_SYSTEM, build_user_message
from session import TaskSession

META_LAST_RUN = "review.last_run"

# 三节各最多提几条。多了面板看不过来，也会把真该改的埋掉。
MAX_PER_TARGET = 3
# 最近候选喂多少天，避免反复提同一条（尤其被拒过的）。
HISTORY_DAYS = 30
HISTORY_PER_TARGET = 5

# target → 核心设定里的标题，应用的时候要用
TARGETS = ("preference", "judgment", "weakness")


# ---------------------------------------------------------------------------
# 候选文件：和面板共读同一份 JSON
#
# 位置必须和面板对齐（persona-roles/state/review-proposals.json），
# 不然又会出现「后端写了、面板读到空」那种事。
# ---------------------------------------------------------------------------

def _state_dir() -> str:
    home = os.environ.get("DSH_HOME") or ""
    if not home:
        # 退路：数据目录的上一层。DSH_HOME 没设时也别把候选写丢。
        data_dir = os.environ.get("CMEM_DATA_DIR") or "."
        home = os.path.dirname(data_dir)
    return os.path.join(home, "persona-roles", "state")


def _proposals_path() -> str:
    return os.path.join(_state_dir(), "review-proposals.json")


def _plugin_state_path() -> str:
    return os.path.join(_state_dir(), "review-state.json")


def _load_items() -> list[dict]:
    try:
        with open(_proposals_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    items = data.get("items") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


def _save_items(items: list[dict]) -> None:
    path = _proposals_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"version": 1, "items": items[-200:]}, handle,
                  ensure_ascii=False, indent=1)


def _history() -> str:
    """最近提过的候选，按 target 分。让模型别重复提、尤其别重提被拒的。"""
    cutoff = time.time() - HISTORY_DAYS * 86400
    lines: list[str] = []
    items = _load_items()
    for target in TARGETS:
        seen = [x for x in items
                if x.get("target") == target
                and float(x.get("created_at") or 0) >= cutoff][-HISTORY_PER_TARGET:]
        for item in seen:
            op = (item.get("ops") or [{}])[0]
            text = str(op.get("text") or "")[:120]
            lines.append(f"[{target}][{item.get('status')}] {op.get('op')} {text}")
    return "\n".join(lines) or "（没有历史候选）"


def _new_id(target: str) -> str:
    return f"{target}-{int(time.time() * 1000)}"


def _clean_ops(raw, target: str) -> list[dict]:
    """洗成 {op, text, from, reason, source}。

    宁可这条不写，也不要拿着半截数据去改人格：text 空、op 不认识的直接丢。
    """
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw[:MAX_PER_TARGET]:
        if not isinstance(item, dict):
            continue
        op = str(item.get("op") or "add").strip().lower()
        if op not in ("add", "modify", "remove"):
            continue
        text = str(item.get("text") or "").strip()[:300]
        old = str(item.get("from") or "").strip()[:300]
        if not text:
            continue
        if op in ("modify", "remove") and not old:
            continue          # 改/删必须有原句，否则应用时对不上
        entry = {"op": op, "text": text,
                 "reason": str(item.get("reason") or "").strip()[:200]}
        if old:
            entry["from"] = old
        source = str(item.get("source") or "").strip()
        if source.isdigit():
            entry["source"] = int(source)
        out.append(entry)
    return out


def _diff_known(target: str, entry: dict, items: list[dict]) -> bool:
    """同 target 下正文一样的候选已经有过（不管状态），就不再重提。"""
    text = entry.get("text")
    for item in items:
        if item.get("target") != target:
            continue
        for op in item.get("ops") or []:
            if op.get("text") == text:
                return True
    return False


def _add_proposals(target: str, ops: list[dict], items: list[dict],
                   evidence: list[str]) -> int:
    added = 0
    for entry in ops:
        if _diff_known(target, entry, items):
            continue
        items.append({
            "id": _new_id(target),
            "target": target,
            "ops": [entry],
            "reason": entry.get("reason") or "人格复盘",
            "evidence": (evidence or [])[:8],
            "created_at": int(time.time()),
            "status": "pending",
        })
        added += 1
    return added


# ---------------------------------------------------------------------------
# 节流
# ---------------------------------------------------------------------------

def _interval_days() -> float:
    """schedule.persona_review.days，默认 5 天。"""
    path = os.environ.get("CMEM_MAIN_CONFIG") or ""
    if path:
        try:
            with open(path, encoding="utf-8") as handle:
                node = ((json.load(handle) or {}).get("schedule") or {}).get(
                    "persona_review") or {}
            if isinstance(node, dict) and node.get("days"):
                return max(0.0, float(node["days"]))
        except Exception:  # noqa: BLE001
            pass
    return 5.0


def _seed_last_run(store) -> float:
    """第一次由后端跑时，接上插件记的 last_run。

    不接的话 since=0，第一次会把全库记录读一遍 —— 又慢又没必要。
    """
    try:
        with open(_plugin_state_path(), encoding="utf-8") as handle:
            value = (json.load(handle) or {}).get("last_run")
        return float(value or 0)
    except (OSError, ValueError, TypeError):
        return 0.0


# ---------------------------------------------------------------------------
# 一次完整的复盘
# ---------------------------------------------------------------------------

def run(store, llm, embedder, body: dict) -> dict:
    import inputs

    now = time.time()
    last_run = store.meta_get_float(META_LAST_RUN, 0.0)
    if not last_run:
        last_run = _seed_last_run(store)

    days = _interval_days()
    bypass = bool(body.get("force") or body.get("dry_run"))
    if not bypass and days > 0 and last_run and now - last_run < days * 86400:
        return {"ok": True, "task": "review", "skipped": "too-soon",
                "next_in_min": int((days * 86400 - (now - last_run)) / 60)}

    req_body = dict(body)
    if last_run and "since" not in req_body:
        req_body["since"] = last_run
    data = inputs.run(store, "review", req_body, embedder)
    if not data.get("ok"):
        return {"ok": False, "task": "review", "error": data.get("error")}

    blocks = dict(data.get("blocks") or {})
    blocks["history"] = _history()
    if not str(blocks.get("evidence") or "").strip():
        # 这段时间确实没记录。不推进 last_run —— 等有东西了再看。
        return {"ok": True, "task": "review", "skipped": "no-material",
                "since": last_run or None}

    user = build_user_message(blocks)
    sess = TaskSession(store, "review")
    result = sess.turn(llm, REVIEW_SYSTEM, user, max_tokens=1200, json_mode=True)
    if not result.get("ok"):
        out = {"ok": False, "task": "review", "error": result.get("error"),
               "usage": result.get("usage")}
        raw = str(result.get("raw") or "")
        if raw:
            out["raw"] = raw[:600]
        return out

    payload = result.get("data")
    if not isinstance(payload, dict):
        return {"ok": False, "task": "review", "error": "bad-shape",
                "usage": result.get("usage"),
                "raw": str(result.get("raw") or "")[:600]}

    # 模型跑通了就算看过这一窗，哪怕它一条都没提
    if not body.get("dry_run"):
        store.meta_set(META_LAST_RUN, f"{now:.3f}")

    evidence = [str(x) for x in (payload.get("refs") or [])][:8]
    cleaned: dict[str, list[dict]] = {}
    junk = 0
    for target in TARGETS:
        raw = payload.get(target)
        ops = _clean_ops(raw, target)
        if isinstance(raw, list):
            junk += max(0, len(raw) - len(ops))
        cleaned[target] = ops

    total = sum(len(v) for v in cleaned.values())
    if body.get("dry_run"):
        return {"ok": True, "task": "review", "dry_run": True,
                "proposals": cleaned, "ignored_ops": junk,
                "usage": result.get("usage"), "turns": sess.turns(),
                "prompt_chars": len(user)}

    if not total:
        return {"ok": True, "task": "review", "changed": False,
                "reason": "nothing-to-change", "usage": result.get("usage"),
                "turns": sess.turns(), "prompt_chars": len(user)}

    items = _load_items()
    before = len(items)
    counts: dict[str, int] = {}
    for target in TARGETS:
        counts[target] = _add_proposals(target, cleaned[target], items, evidence)
    added = len(items) - before
    if added:
        try:
            _save_items(items)
        except OSError as exc:
            return {"ok": False, "task": "review", "error": f"write-failed: {exc}"}

    return {"ok": True, "task": "review", "changed": added > 0,
            "added": added, "by_target": counts, "ignored_ops": junk,
            "duplicates": total - added,
            "usage": result.get("usage"), "turns": sess.turns()}
