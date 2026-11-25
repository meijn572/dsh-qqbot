"""风格复盘：取当前这一段 → 起一次性会话 → 写一份提议等人确认。

和以前单次调用的区别：**素材不再由后端拼**。会话自己用 read_window 读那几天
的原话、自己决定重点看哪儿，然后输出同样形状的 JSON。

和 profile 的区别在最后一步：profile 直接改画像，风格只产提议。
风格改的是「她说话的方式」，改错了会连着影响每一句话，所以要先看一眼。
"""
from __future__ import annotations

import json
import os
import time

from prompts.style import STYLE_SYSTEM, build_task_prompt
from session_run import run as run_session

META_LAST_RUN = "style.last_run"
MIN_CHARS = 120
MAX_CHARS = 600
MIN_BULLETS = 4
MAX_BULLETS = 14


def _proposal_path() -> str:
    """提议落在人格目录下 —— 面板从那里读，写入方必须和它对齐。

    原来插件写 persona-roles/state/style-proposal.json，面板读同一个文件。
    搬到后端时我错用了 CMEM_DATA_DIR，于是面板一直读到空（/api/style 的
    proposal 永远是 {}）。这里改回人格目录。
    """
    dsh_home = os.environ.get("DSH_HOME") or ""
    if not dsh_home:
        # 退路：DSH_HOME 没设就放在数据目录旁边，至少不会丢
        data_dir = os.environ.get("CMEM_DATA_DIR") or "."
        return os.path.join(os.path.dirname(data_dir), "persona-roles",
                            "state", "style-proposal.json")
    return os.path.join(dsh_home, "persona-roles", "state", "style-proposal.json")


def _same_ish(new: str, old: str) -> bool:
    """新旧风格几乎一样就不产提议 —— 风格本来就不该天天动。"""
    head = 60
    if new[:head] != old[:head]:
        return False
    return abs(len(new) - len(old)) < 20


def _interval_days() -> float:
    """节流天数读主配置的 schedule.style_review.days。"""
    import json as _json
    path = os.environ.get("CMEM_MAIN_CONFIG") or ""
    if not path:
        return 3.0
    try:
        with open(path, encoding="utf-8") as handle:
            data = _json.load(handle)
        node = ((data or {}).get("schedule") or {}).get("style_review") or {}
        return max(0.0, float(node.get("days", 3)))
    except Exception:  # noqa: BLE001
        return 3.0


def run(store, llm, embedder, body: dict) -> dict:
    import inputs

    now = time.time()
    last_run = store.meta_get_float(META_LAST_RUN, 0.0)
    days = _interval_days()
    bypass = bool(body.get("force") or body.get("dry_run"))
    if not bypass and days > 0 and last_run and now - last_run < days * 86400:
        return {"ok": True, "task": "style", "skipped": "too-soon",
                "next_in_min": int((days * 86400 - (now - last_run)) / 60)}

    # 当前风格段：constitution 里 <!-- style:begin --> 到 end 之间
    persona = inputs.persona_block(store)
    current = str(inputs._style_block(
        str(persona.get("constitution") or "")) or "").strip()
    if not current:
        # 核心设定里没有 style 标记 —— 这时不该让会话凭空造一段
        return {"ok": True, "task": "style", "skipped": "no-style-block"}

    # 窗口：上次跑到现在。第一次跑（没游标）退 3 天。
    since = float(body.get("since") or 0) or last_run
    if not since:
        since = now - 3 * 86400
    until = float(body.get("until") or 0) or now

    # 任务书不再贴当前风格（system prompt 里逐字都有），改成给 L3 事件
    events = inputs.events_in_window(store, since, until)
    prompt = (STYLE_SYSTEM + "\n\n"
              + build_task_prompt(events, since, until))
    result = run_session("style", prompt, timeout=900, expect="style")
    if not result.get("ok"):
        return {"ok": False, "task": "style", "error": result.get("error"),
                "seconds": round(float(result.get("seconds") or 0), 1),
                "raw_tail": result.get("raw_tail")}

    payload = result.get("data")
    if not isinstance(payload, dict):
        return {"ok": False, "error": "bad-shape", "task": "style"}

    # 跑通了就算处理过这一窗，哪怕结论是「不用改」
    if not body.get("dry_run"):
        store.meta_set(META_LAST_RUN, f"{now:.3f}")

    style = str(payload.get("style") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    seconds = round(float(result.get("seconds") or 0), 1)

    if not style:
        return {"ok": True, "task": "style", "changed": False,
                "reason": "nothing-to-change", "seconds": seconds}

    # 长度和条数是这一节的硬约束 —— 它要嵌进人格，太长了会撑爆
    bullets = [line for line in style.splitlines() if line.strip().startswith("- ")]
    if not (MIN_CHARS <= len(style) <= MAX_CHARS):
        return {"ok": False, "task": "style",
                "error": f"bad-length: {len(style)}", "seconds": seconds}
    if not (MIN_BULLETS <= len(bullets) <= MAX_BULLETS):
        return {"ok": False, "task": "style",
                "error": f"bad-bullets: {len(bullets)}", "seconds": seconds}

    if _same_ish(style, current):
        return {"ok": True, "task": "style", "changed": False,
                "reason": "too-similar", "seconds": seconds}

    # 顺手记一份「改动了哪几条」，只给面板看，不参与写入。
    # 风格仍然整段产出 + 人工确认（它影响每一句话，改错了要能整体对比），
    # 但四个复盘的「改了哪几条」口径统一在这里。
    changed = _diff_bullets(current, style)
    proposal = {"style": style, "reason": reason, "base": current,
                "changed": changed, "ts": int(now)}
    if body.get("dry_run"):
        return {"ok": True, "task": "style", "dry_run": True, "changed": True,
                "ops": {"bullets": len(bullets)}, "preview": style,
                "reason": reason, "seconds": seconds}

    path = _proposal_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(proposal, handle, ensure_ascii=False, indent=1)
    except OSError as exc:
        return {"ok": False, "task": "style", "error": f"write-failed: {exc}"}

    return {"ok": True, "task": "style", "changed": True,
            "chars_before": len(current), "chars_after": len(style),
            "bullets": len(bullets), "reason": reason,
            "seconds": seconds}
