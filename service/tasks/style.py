"""风格复盘：取素材 → 调模型 → 写一份提议等人确认。

和 profile 的区别在最后一步：profile 直接改画像，风格只产提议。
风格改的是「她说话的方式」，改错了会连着影响每一句话，所以要先看一眼。
"""
from __future__ import annotations

import json
import os
import time

from prompts.style import STYLE_SYSTEM, build_user_message
from session import TaskSession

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

    # 窗口就是「上次跑到现在的全部」。第一次跑没有游标，配方自己退 3 天。
    req_body = dict(body)
    if last_run and "since" not in req_body:
        req_body["since"] = last_run
    data = inputs.run(store, "style", req_body, embedder)
    blocks = data.get("blocks") or {}
    current = str(blocks.get("style") or "").strip()
    if not current:
        # 核心设定里没有 style 标记 —— 这时不该让模型凭空造一段
        return {"ok": True, "task": "style", "skipped": "no-style-block"}

    user = build_user_message(blocks)

    sess = TaskSession(store, "style")
    result = sess.turn(llm, STYLE_SYSTEM, user, max_tokens=1200, json_mode=True)
    if not result.get("ok"):
        out = {"ok": False, "error": result.get("error"), "task": "style",
               "usage": result.get("usage")}
        raw = str(result.get("raw") or "")
        if raw:
            out["raw"] = raw[:600]
        return out

    payload = result.get("data")
    if not isinstance(payload, dict):
        return {"ok": False, "error": "bad-shape", "task": "style",
                "usage": result.get("usage"),
                "raw": str(result.get("raw") or "")[:600]}

    # 跑通了就算处理过这一窗，哪怕结论是「不用改」
    if not body.get("dry_run"):
        store.meta_set(META_LAST_RUN, f"{now:.3f}")

    style = str(payload.get("style") or "").strip()
    reason = str(payload.get("reason") or "").strip()

    if not style:
        return {"ok": True, "task": "style", "changed": False,
                "reason": "nothing-to-change", "usage": result.get("usage"),
                "turns": sess.turns()}

    # 长度和条数是这一节的硬约束 —— 它要嵌进人格，太长了会撑爆
    bullets = [line for line in style.splitlines() if line.strip().startswith("- ")]
    if not (MIN_CHARS <= len(style) <= MAX_CHARS):
        return {"ok": False, "task": "style", "error": f"bad-length: {len(style)}",
                "usage": result.get("usage")}
    if not (MIN_BULLETS <= len(bullets) <= MAX_BULLETS):
        return {"ok": False, "task": "style", "error": f"bad-bullets: {len(bullets)}",
                "usage": result.get("usage")}

    if _same_ish(style, current):
        return {"ok": True, "task": "style", "changed": False,
                "reason": "too-similar", "usage": result.get("usage")}

    proposal = {"style": style, "reason": reason, "base": current,
                "ts": int(now)}
    if body.get("dry_run"):
        return {"ok": True, "task": "style", "dry_run": True, "changed": True,
                "ops": {"bullets": len(bullets)}, "preview": style,
                "reason": reason, "usage": result.get("usage"),
                "turns": sess.turns()}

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
            "usage": result.get("usage"), "turns": sess.turns()}
