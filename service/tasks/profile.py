"""画像刷新：按时间窗读增量，一条条改，不重写整份。

以前的写法是「给旧画像 + 15k 素材 → 模型输出全新四组」，
结果是 972 字的画像被重写成 780 字流水账，专业、KPL 全丢了。

现在三件事：
    按窗口取素材   上次跑完以来，不按条数。窗口大小由频率决定（1 天约 1400 字，
                   按「最近 90 条」是 11000 字，而且同一批会被反复读）
    只让它挑操作   add / edit / merge / drop，一次一条；代码按行合并，
                   没被点到的条目一个字都不动
    跑完记 last_run 存 meta，任务自己管节流，调用方只管叫醒它

为什么不是「只让模型 add/drop」：那样「改」和「合并」只能靠删了再加，
条目会被挪到组末尾，画像顺序越改越乱。给它 edit/merge 反而更克制 ——
每个操作都必须照抄原句，点不到就跳过，不会连带动别的行。
"""
from __future__ import annotations

import re
import time

from prompts.profile import PROFILE_SYSTEM, build_task_prompt
from session_run import run as run_session

# 上次成功跑完的时间。窗口从这里开始，所以它只在前进的路上。
META_LAST_RUN = "profile.last_run"

GROUPS = {
    "stable_traits": "稳定特质与气质",
    "values": "价值观、动机与意义感",
    "emotion": "情绪模式与调节方式",
    "cognition": "认知风格与决策方式",
    "relationship": "关系模式与依恋倾向",
    "boundary": "边界、敏感点与防御机制",
    "identity": "身份角色与社会关系图谱",
    "rhythm": "习惯、仪式与生活节律",
    "interest": "兴趣、能力与审美偏好",
    "narrative": "自我叙事、目标与成长阶段",
}

# 标题认不认得出来，决定这一组能不能被改。认不出的组整块原样保留。
# 一份画像写过好几种标题，别因为字面不同就把整组丢了。
ALIASES = {
    # 新的十组
    "稳定特质与气质": "stable_traits",
    "价值观、动机与意义感": "values",
    "价值观与动机": "values",
    "情绪模式与调节方式": "emotion",
    "情绪模式": "emotion",
    "认知风格与决策方式": "cognition",
    "认知风格": "cognition",
    "关系模式与依恋倾向": "relationship",
    "关系模式": "relationship",
    "边界、敏感点与防御机制": "boundary",
    "边界与敏感点": "boundary",
    "身份角色与社会关系图谱": "identity",
    "身份角色": "identity",
    "习惯、仪式与生活节律": "rhythm",
    "习惯与生活节律": "rhythm",
    "兴趣、能力与审美偏好": "interest",
    "兴趣与审美": "interest",
    "自我叙事、目标与成长阶段": "narrative",
    "自我叙事": "narrative",
    # 老的四组：迁移前写下的画像还认得出
    "他是谁": "identity",
    "他是什么样的人": "stable_traits",
    "他平时什么样子": "rhythm",
    "他平时什么样": "rhythm",
    "他的偏好": "interest",
    "他喜欢什么": "interest",
    "他的价值取向": "values",
    "他看重什么": "values",
}


def _window(store, body: dict) -> dict:
    """算这次要覆盖的时间窗，顺便做节流判断。

    prepare 和 run 共用 —— 少一份就少一处会算错的地方。
    """
    now = time.time()
    last_run = store.meta_get_float(META_LAST_RUN, 0.0)
    hours = _interval_hours()
    # dry_run 和 force 都不受节流限制，否则没法手工验证
    bypass = bool(body.get("force") or body.get("dry_run"))
    if not bypass and hours > 0 and last_run and now - last_run < hours * 3600:
        return {"due": False,
                "next_in_min": int((hours * 3600 - (now - last_run)) / 60)}
    # 窗口：上次跑到现在；第一次跑退 3 天。
    since = float(body.get("since") or 0) or last_run or (now - 3 * 86400)
    until = float(body.get("until") or 0) or now
    return {"due": True, "now": now, "since": since, "until": until,
            "last_run": last_run}


def prepare(store, llm, embedder, body: dict) -> dict:
    """只拼任务书，不跑模型、不写库。

    搬进主对话之后，"跑"这一步是 bridge 在主聊天会话里做的，
    service 只负责把题目出好 —— 这样两边都不用知道对方的窗口怎么算。
    """
    import inputs
    win = _window(store, body)
    if not win["due"]:
        return {"ok": True, "task": "profile", "skipped": "too-soon",
                "next_in_min": win["next_in_min"]}

    since, until = win["since"], win["until"]
    draft = str(store.get_user_profile() or "").strip()
    events = inputs.events_in_window(store, since, until)
    # 「（内部整理」这个开头不是给人看的，是给记忆插件的判据：
    # INTERNAL_HEAD 命中 → 整轮不进 L0。复盘的任务书有三千字，
    # 跑在主会话里如果不带这个前缀，会被当成主人说的话存一条 L0，
    # 她过几天翻记忆会看到「主人让我改画像」这种根本没发生过的事。
    prompt = ("（内部整理，不回复用户）\n\n"
              + PROFILE_SYSTEM + "\n\n"
              + build_task_prompt(events, since, until,
                                  in_main=bool(body.get("in_main"))))
    return {"ok": True, "task": "profile", "prompt": prompt, "expect": "ops",
            "since": since, "until": until, "now": win["now"],
            "prompt_chars": len(prompt), "profile_chars": len(draft),
            "events_chars": len(events)}


def apply(store, llm, embedder, body: dict) -> dict:
    """把跑回来的 ops 落到画像上。

    从 run() 尾巴上原样拆出来的 —— 以前这段和"拼提示"黏在一起，
    搬的时候只能整段搬走；拆开之后子进程和主会话两条路都走这里。
    """
    now = float(body.get("now") or 0) or time.time()
    payload = body.get("data")
    if not isinstance(payload, dict):
        return {"ok": False, "error": "bad-shape", "task": "profile"}

    old_text = str(store.get_user_profile() or "").strip()
    ops, junk = _clean_ops(payload.get("ops"))
    # 模型跑通了就算处理过这一窗素材，哪怕它说没东西要改。
    # 不推进的话，同一窗会被反复读、反复问。
    if not body.get("dry_run"):
        store.meta_set(META_LAST_RUN, f"{now:.3f}")
    seconds = round(float(body.get("seconds") or 0), 1)

    if not ops:
        return {"ok": True, "task": "profile", "changed": False,
                "reason": "nothing-to-change", "seconds": seconds,
                "ignored_ops": junk}

    new_text, stats = apply_ops(old_text, ops)

    if body.get("dry_run"):
        return {"ok": True, "task": "profile", "dry_run": True,
                "changed": new_text != old_text, "ops": stats,
                "ignored_ops": junk, "preview": new_text,
                # 提到顶层：review_runs 读的是这里，面板靠它报「哪几句没对上」
                "missed": (stats or {}).get("missed") or [],
                "seconds": seconds}

    if new_text == old_text:
        return {"ok": True, "task": "profile", "changed": False,
                "reason": "no-op", "ops": stats, "ignored_ops": junk,
                "missed": (stats or {}).get("missed") or [],
                "seconds": seconds}

    try:
        store.set_user_profile(new_text)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"write-failed: {exc}", "task": "profile"}

    return {"ok": True, "task": "profile", "changed": True,
            "ops": stats, "ignored_ops": junk,
            "missed": (stats or {}).get("missed") or [],
            "chars_before": len(old_text), "chars_after": len(new_text),
            "seconds": seconds}


def run(store, llm, embedder, body: dict) -> dict:
    """老路：拼提示 → 起子进程 → 写库。

    现在它只是 prepare + 子进程 + apply 的组合 —— 逻辑不再有第二份。
    留着是因为主会话那条路万一不好使，还能退回这里跑。
    """
    prep = prepare(store, llm, embedder, body)
    if not prep.get("ok") or not prep.get("prompt"):
        return prep

    result = run_session("profile", prep["prompt"], timeout=900, expect="ops")
    if not result.get("ok"):
        return {"ok": False, "task": "profile",
                "error": result.get("error"),
                "seconds": round(float(result.get("seconds") or 0), 1),
                "raw_tail": result.get("raw_tail")}

    return apply(store, llm, embedder,
                 {**body, "data": result.get("data"),
                  "now": prep.get("now"),
                  "seconds": result.get("seconds")})


def _interval_hours() -> float:
    """多久跑一次。配置的 schedule.profile_refresh 决定（默认 72 小时）。"""
    import task_config
    return task_config.interval_hours("profile")


# ---------------------------------------------------------------------------
# 一条条改：add / edit / merge / drop
# ---------------------------------------------------------------------------

def _clean_line(value) -> str:
    """条目文本：去掉可能的「- 」前缀和首尾空白。"""
    text = str(value or "").strip()
    while text[:2] in ("- ", "· ", "• "):
        text = text[2:].strip()
    return text[:200]


def _group_key(value) -> str | None:
    """组名：认 key（stable_facts），也认中文标题（他是谁）。"""
    text = str(value or "").strip()
    if text in GROUPS:
        return text
    return ALIASES.get(text)


def _clean_ops(raw) -> tuple[list[dict], int]:
    """把模型给的操作洗干净。返回 (操作列表, 被丢掉几条)。

    只认四种 op；缺字段、组名不对、from 为空的一律丢掉 —— 宁可这条不改，
    也不要拿着半截数据去改画像。
    """
    if not isinstance(raw, list):
        return [], 0
    out: list[dict] = []
    junk = 0
    for item in raw:
        if not isinstance(item, dict):
            junk += 1
            continue
        op = str(item.get("op") or "").strip().lower()
        if op == "add":
            group = _group_key(item.get("group"))
            text = _clean_line(item.get("text"))
            if group and text:
                out.append({"op": "add", "group": group, "text": text})
            else:
                junk += 1
        elif op == "drop":
            src = _clean_line(item.get("from"))
            if src:
                out.append({"op": "drop", "from": src})
            else:
                junk += 1
        elif op == "edit":
            src = _clean_line(item.get("from"))
            to = _clean_line(item.get("to"))
            if src and to and src != to:
                out.append({"op": "edit", "from": src, "to": to})
            else:
                junk += 1
        elif op == "merge":
            srcs = item.get("from")
            if isinstance(srcs, str):
                srcs = [srcs]
            lines = [_clean_line(x) for x in (srcs or [])]
            lines = [x for x in lines if x]
            to = _clean_line(item.get("to"))
            if len(lines) >= 2 and to:
                out.append({"op": "merge", "from": lines, "to": to})
            else:
                junk += 1
        else:
            junk += 1
    return out, junk


def apply_ops(old_text: str, ops: list[dict]) -> tuple[str, dict]:
    """按顺序执行操作，返回 (新画像, 统计)。

    每个操作都必须按原句精确找到那一行；找不到就跳过并记进 missed，
    绝不猜「大概是这条」。没被点到的条目一个字都不动。
    """
    blocks = _parse_blocks(old_text)
    counts = {"add": 0, "edit": 0, "merge": 0, "drop": 0}
    missed: list[str] = []

    for op in ops:
        kind = op["op"]
        if kind == "add":
            block = _ensure_block(blocks, op["group"])
            if op["text"] in block["items"]:
                continue
            block["items"].append(op["text"])
            counts["add"] += 1
            continue

        if kind in ("edit", "drop"):
            found = _find_line(blocks, op["from"])
            if found is None:
                missed.append(op["from"])
                continue
            block, index = found
            if kind == "drop":
                block["items"].pop(index)
                counts["drop"] += 1
            else:
                block["items"][index] = op["to"]
                counts["edit"] += 1
            continue

        # merge：找第一条能找到的位置，合并后放在那儿，其余删掉
        hits: list[tuple[dict, int]] = []
        for src in op["from"]:
            found = _find_line(blocks, src)
            if found is not None and found not in hits:
                hits.append(found)
        if not hits:
            missed.extend(op["from"])
            continue
        hits.sort(key=lambda pair: blocks.index(pair[0]))
        block, index = hits[0]
        block["items"][index] = op["to"]
        for other_block, other_index in reversed(hits[1:]):
            other_block["items"].pop(other_index)
        counts["merge"] += 1

    return _render_blocks(blocks), {"ops": counts, "missed": missed}


def _ensure_block(blocks: list[dict], key: str) -> dict:
    for block in blocks:
        if block["key"] == key:
            return block
    block = {"title": GROUPS[key], "key": key, "items": []}
    blocks.append(block)
    return block


def _find_line(blocks: list[dict], text: str) -> tuple[dict, int] | None:
    want = text.strip()
    for block in blocks:
        for index, item in enumerate(block["items"]):
            if item.strip() == want:
                return block, index
    return None


def _render_blocks(blocks: list[dict]) -> str:
    lines: list[str] = []
    for block in blocks:
        items = block["items"]
        if not items:
            continue          # 组被删空了就整组不输出
        if block["title"]:
            lines.append(f"**{block['title']}**")
        lines.extend(f"- {x}" for x in items)
        if block["title"]:
            lines.append("")
    return "\n".join(lines).strip()


def _parse_blocks(text: str) -> list[dict]:
    """按顺序拆成 [{title, key, items}]。

    key 为 None 表示标题没认出来 —— 这种块原样保留，不允许丢。
    条目支持 "- " / "· " / "• " 开头；既不是标题也不是条目的行当成上一行的续行。
    """
    blocks: list[dict] = []
    cur: dict | None = None
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^\*\*(.+?)\*\*$", line)
        if m:
            title = m.group(1).strip()
            cur = {"title": title, "key": ALIASES.get(title), "items": []}
            blocks.append(cur)
            continue
        bullet = line[:2] in ("- ", "· ", "• ")
        if bullet:
            item = line[2:].strip()
            if not item:
                continue
            if cur is None:
                cur = {"title": "", "key": None, "items": []}
                blocks.append(cur)
            cur["items"].append(item)
            continue
        # 续行：拼回上一行，别让它单独成一个假条目
        if cur and cur["items"]:
            cur["items"][-1] = (cur["items"][-1] + line).strip()
        else:
            if cur is None:
                cur = {"title": "", "key": None, "items": []}
                blocks.append(cur)
            cur["items"].append(line)
    return blocks


def split_profile(text: str) -> dict[str, list[str]]:
    """把现有画像拆成 {组名: [条目]}。认不出的组不出现在结果里。"""
    out: dict[str, list[str]] = {}
    for block in _parse_blocks(text):
        if block["key"] and block["items"]:
            out.setdefault(block["key"], []).extend(block["items"])
    return out
