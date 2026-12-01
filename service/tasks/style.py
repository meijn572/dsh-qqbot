"""风格复盘：取当前这一段 → 起一次性会话 → 写一份提议等人确认。

和以前单次调用的区别：**素材不再由后端拼**。会话自己用 read_window 读那几天
的原话、自己决定重点看哪儿，然后输出同样形状的 JSON。

和 profile 的区别在最后一步：profile 直接改画像，风格只产提议。
风格改的是「她说话的方式」，改错了会连着影响每一句话，所以要先看一眼。
"""
from __future__ import annotations

import difflib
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


def _bullets(text: str) -> list[str]:
    """把一段风格拆成条目（去掉「- 」前缀和空行）。"""
    out = []
    for line in str(text or "").splitlines():
        item = line.strip()
        if item.startswith("- "):
            item = item[2:].strip()
        elif item.startswith("· "):
            item = item[2:].strip()
        if item:
            out.append(item)
    return out


def _diff_bullets(old: str, new: str) -> list[dict]:
    """逐条对比新旧风格，返回 [{"from": 旧, "to": 新}]。

    只给面板看（面板现在只显示整段提议），所以做得粗：按行做序列对齐，
    改一条记一对，删掉的 to 为空，新增的 from 为空。上限 20 条 —— 再多
    面板也放不下，而真正要判断的是「整体像不像」。

    2026-12-01 补：这个函数以前只有调用、没有定义，于是**只要她真给出了
    一段新风格，这里就 NameError**，提议一个都落不下来（子进程那条路也是）。
    面板的 /api/style 之所以还看得到东西，是插件时期留下的旧文件。
    """
    left = _bullets(old)
    right = _bullets(new)
    out: list[dict] = []
    matcher = difflib.SequenceMatcher(None, left, right)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        for k in range(max(i2 - i1, j2 - j1)):
            out.append({
                "from": left[i1 + k] if i1 + k < i2 else "",
                "to": right[j1 + k] if j1 + k < j2 else "",
            })
            if len(out) >= 20:
                return out
    return out


def _interval_days() -> float:
    """节流天数读主配置的 schedule.style_review.days。"""
    import task_config
    return task_config.interval_hours("style") / 24.0


def _window(store, body: dict) -> dict:
    """算窗口 + 节流。prepare 和 run 共用，少一份就少一处会算错的地方。"""
    now = time.time()
    last_run = store.meta_get_float(META_LAST_RUN, 0.0)
    days = _interval_days()
    bypass = bool(body.get("force") or body.get("dry_run"))
    if not bypass and days > 0 and last_run and now - last_run < days * 86400:
        return {"due": False,
                "next_in_min": int((days * 86400 - (now - last_run)) / 60)}
    since = float(body.get("since") or 0) or last_run
    if not since:
        since = now - 3 * 86400
    until = float(body.get("until") or 0) or now
    return {"due": True, "now": now, "since": since, "until": until}


def prepare(store, llm, embedder, body: dict) -> dict:
    """只拼任务书，不跑模型、不写提议。"""
    import inputs

    win = _window(store, body)
    if not win["due"]:
        return {"ok": True, "task": "style", "skipped": "too-soon",
                "next_in_min": win["next_in_min"]}

    # 当前风格段：constitution 里 <!-- style:begin --> 到 end 之间
    persona = inputs.persona_block(store)
    current = str(inputs._style_block(
        str(persona.get("constitution") or "")) or "").strip()
    if not current:
        # 核心设定里没有 style 标记 —— 这时不该让会话凭空造一段
        return {"ok": True, "task": "style", "skipped": "no-style-block"}

    # 任务书不再贴当前风格（system prompt 里逐字都有），改成给 L3 事件
    since, until = win["since"], win["until"]
    events = inputs.events_in_window(store, since, until)
    # 「（内部整理」这个开头是给记忆插件看的：INTERNAL_HEAD 命中就整轮不进 L0。
    # 任务书跑在主会话里，不带这个前缀会被当成主人说的话存一条。
    prompt = ("（内部整理，不回复用户）\n\n"
              + STYLE_SYSTEM + "\n\n"
              + build_task_prompt(events, since, until,
                                  in_main=bool(body.get("in_main"))))
    return {"ok": True, "task": "style", "prompt": prompt, "expect": "style",
            "since": since, "until": until, "now": win["now"],
            "prompt_chars": len(prompt), "current_chars": len(current)}


def apply(store, llm, embedder, body: dict) -> dict:
    """把跑回来的风格提议落盘（只产候选，等面板点确认）。"""
    import inputs

    now = float(body.get("now") or 0) or time.time()
    payload = body.get("data")
    if not isinstance(payload, dict):
        return {"ok": False, "error": "bad-shape", "task": "style"}

    persona = inputs.persona_block(store)
    current = str(inputs._style_block(
        str(persona.get("constitution") or "")) or "").strip()

    # 跑通了就算处理过这一窗，哪怕结论是「不用改」
    if not body.get("dry_run"):
        store.meta_set(META_LAST_RUN, f"{now:.3f}")

    style = str(payload.get("style") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    seconds = round(float(body.get("seconds") or 0), 1)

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


def run(store, llm, embedder, body: dict) -> dict:
    """老路：拼提示 → 起子进程 → 落盘。现在只是 prepare + 子进程 + apply。"""
    prep = prepare(store, llm, embedder, body)
    if not prep.get("ok") or not prep.get("prompt"):
        return prep

    result = run_session("style", prep["prompt"], timeout=900, expect="style")
    if not result.get("ok"):
        return {"ok": False, "task": "style", "error": result.get("error"),
                "seconds": round(float(result.get("seconds") or 0), 1),
                "raw_tail": result.get("raw_tail")}

    return apply(store, llm, embedder,
                 {**body, "data": result.get("data"),
                  "now": prep.get("now"),
                  "seconds": result.get("seconds")})
