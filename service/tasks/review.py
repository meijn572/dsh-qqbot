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

from prompts.review import REVIEW_SYSTEM, build_task_prompt
from session_run import run as run_session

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
        if op not in ("add", "modify", "remove", "merge"):
            continue
        text = str(item.get("text") or "").strip()[:300]
        old = str(item.get("from") or "").strip()[:300]
        if not text:
            continue
        if op == "merge":
            # 合并要两条以上 + 合并后的文本，否则不合
            srcs = item.get("from")
            if isinstance(srcs, str):
                srcs = [srcs]
            srcs = [str(x).strip() for x in (srcs or []) if str(x).strip()]
            if len(srcs) < 2 or not text:
                continue
            entry = {"op": "merge", "from": srcs, "text": text,
                     "reason": str(item.get("reason") or "").strip()[:200]}
            src = str(item.get("source") or "").strip()
            if src.isdigit():
                entry["source"] = src
            out.append(entry)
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
    import task_config
    return task_config.interval_hours("review") / 24.0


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

def _window(store, body: dict) -> dict:
    """算窗口 + 节流。prepare 和 run 共用。"""
    now = time.time()
    last_run = store.meta_get_float(META_LAST_RUN, 0.0)
    if not last_run:
        last_run = _seed_last_run(store)
    days = _interval_days()
    bypass = bool(body.get("force") or body.get("dry_run"))
    if not bypass and days > 0 and last_run and now - last_run < days * 86400:
        return {"due": False,
                "next_in_min": int((days * 86400 - (now - last_run)) / 60)}
    since = float(body.get("since") or 0) or last_run or (now - 7 * 86400)
    until = float(body.get("until") or 0) or now
    return {"due": True, "now": now, "since": since, "until": until}


def prepare(store, llm, embedder, body: dict) -> dict:
    """只拼任务书，不跑模型、不写候选。"""
    import inputs

    win = _window(store, body)
    if not win["due"]:
        return {"ok": True, "task": "review", "skipped": "too-soon",
                "next_in_min": win["next_in_min"]}

    since, until = win["since"], win["until"]
    # 任务书只带「没被采纳的候选」和 L3 事件 ——
    # 核心设定/画像/关系两节都逐字在 system prompt 里，不再抄第二遍
    events = inputs.events_in_window(store, since, until)
    # 「（内部整理」开头 → 记忆插件整轮不进 L0（任务书跑在主会话里）
    prompt = ("（内部整理，不回复用户）\n\n"
              + REVIEW_SYSTEM + "\n\n"
              + build_task_prompt(_history(), events, since, until,
                                  in_main=bool(body.get("in_main"))))
    return {"ok": True, "task": "review", "prompt": prompt, "expect": "refs",
            "since": since, "until": until, "now": win["now"],
            "prompt_chars": len(prompt), "events_chars": len(events)}


def apply(store, llm, embedder, body: dict) -> dict:
    """把跑回来的候选落盘（仍然等面板点应用，不直接改人格）。"""
    now = float(body.get("now") or 0) or time.time()
    payload = body.get("data")
    if not isinstance(payload, dict):
        return {"ok": False, "task": "review", "error": "bad-shape"}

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
    seconds = round(float(body.get("seconds") or 0), 1)
    if body.get("dry_run"):
        return {"ok": True, "task": "review", "dry_run": True,
                "proposals": cleaned, "ignored_ops": junk,
                "seconds": seconds}

    if not total:
        return {"ok": True, "task": "review", "changed": False,
                "reason": "nothing-to-change", "seconds": seconds}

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
            "seconds": seconds}


def run(store, llm, embedder, body: dict) -> dict:
    """老路：拼提示 → 起子进程 → 落候选。现在只是 prepare + 子进程 + apply。"""
    prep = prepare(store, llm, embedder, body)
    if not prep.get("ok") or not prep.get("prompt"):
        return prep

    result = run_session("review", prep["prompt"], timeout=900, expect="refs")
    if not result.get("ok"):
        return {"ok": False, "task": "review",
                "error": result.get("error"),
                "seconds": round(float(result.get("seconds") or 0), 1),
                "raw_tail": result.get("raw_tail")}

    return apply(store, llm, embedder,
                 {**body, "data": result.get("data"),
                  "now": prep.get("now"),
                  "seconds": result.get("seconds")})