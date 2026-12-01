"""渲染：把存储里的原始字段变成给模型/给人看的文本。

放在服务端，因为「一条记忆长什么样」应该由数据源定一次，
不该让每个消费方各拼一套。渲染规则改一处，所有流程跟着变。

流程自己管的是「怎么用它」：拼 prompt 的顺序、面板用 HTML 还是纯文本。
"""
from __future__ import annotations

import time

# ---------------------------------------------------------------------------
# 层级
# ---------------------------------------------------------------------------

TIER_LABEL = {
    "L0": "原话",
    "L1": "上次聊到的",
    "L2": "我的判断",
    "L3": "记得的事",
    "L4": "核心记忆",
}

# 哪些层带时间：正文里写的是「今晚」「这两天」这种相对说法，
# 绝对日期靠渲染补 —— 所以会出现相对时间的层都要带。
# L2 是当时的猜测、L4 是核心记忆，都不需要。
TIER_WITH_TIME = ("L0", "L1", "L3")

# 状态给人话。模型看到「open」这种词会当成变量名复述出来。
# 只给「标题没说到」的状态加注。open 不加：那节标题已经写了「还没完的事」，
# 每行再挂一次等于重复。这条清单也只收 open 的，其它状态本来就不该出现。
STATUS_SPOKEN = {
    "closed": "已经完了",
    "dormant": "很久没提了",
    "standalone": "",
    "open": "",
}

# 召回时的优先级：L3 是事件级，比 L1 的细节更该先读到。
# 截断是从尾部砍的，放前面才不会被优先砍掉。
TIER_RANK = {"L3": 0, "L4": 0, "L2": 1, "L1": 2, "L0": 3}


def tier_label(tier: str) -> str:
    return TIER_LABEL.get(str(tier or "").upper(), str(tier or ""))


def render_memory_line(item: dict, *, with_id: bool = False,
                       with_time: bool | None = None,
                       text_chars: int = 0, collapse: bool = True,
                       with_title: bool = False) -> str:
    """一条记忆渲染成一行。

    with_id      带上 [L3:123]，复盘要能溯源
    with_time    带时间戳；None 时按层决定
    text_chars   截断长度，0 表示不截
    with_title   L3 带上标题。标题是她指认某件事的把手 ——
                 写的是「当时发生了什么」，比正文好记，比编号自然。
                 她想细看时用 read_event(title=…) 精确取，不用模糊搜。
                 截断放宽到 32 字：12-01 重写后标题中位 17 字，
                 原来卡 20 会把「…发完就一直看有没有回复」这种尾巴切掉。
    """
    tier = str(item.get("tier") or "").upper()
    text = str(item.get("text") or "").strip()
    if collapse:
        text = text.replace("\n", " ")
    if not text:
        return ""
    if text_chars and len(text) > text_chars:
        text = text[:text_chars]

    label = tier_label(tier)
    title = str(item.get("thread_title") or item.get("title") or "").strip()
    if with_title and title:
        # 标题排在时间前面：她扫一眼就知道是哪件事，不用读完整段
        label = f"{label} · {title[:32]}"
    if with_id and item.get("id"):
        # 复盘要能指回具体条目（source 字段要填这个数字）。
        # 用括注而不是冒号，读起来像注解，不像编号：「上次聊到的（1481）」
        label = f"{label}（{item['id']}）"

    use_time = tier in TIER_WITH_TIME if with_time is None else with_time
    if use_time and item.get("ts"):
        try:
            stamp = time.strftime("%m-%d %H:%M", time.localtime(float(item["ts"])))
            return f"[{label} · {stamp}] {text}"
        except (TypeError, ValueError, OSError):
            pass
    return f"[{label}] {text}"


# ---------------------------------------------------------------------------
# 人格
# ---------------------------------------------------------------------------

# 小节顺序固定：先自己，再关系
SELF_SECTIONS = ("我是谁", "表现", "偏好", "价值取向", "弱点")
OTHER_SECTIONS = ("最近关系", "我们之间")


def split_constitution(text: str) -> dict[str, str]:
    """把核心设定按 ## 切成 {标题: 正文}。"""
    out: dict[str, str] = {}
    cur = None
    buf: list[str] = []
    for line in str(text or "").splitlines():
        if line.startswith("## "):
            if cur is not None:
                out[cur] = "\n".join(buf).strip()
            cur = line[3:].strip()
            buf = []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        out[cur] = "\n".join(buf).strip()
    return out


# 人格里的【L3:123】是溯源标记，给面板和复盘看。
# 模型看到会诱发「你那次说过……」这类逐句复述，所以在渲染时抹掉。
import re as _re
_PERSONA_LINK = _re.compile(r"\s*【L3:\d+】")


def strip_persona_links(text: str) -> str:
    return _PERSONA_LINK.sub("", str(text or ""))


def render_persona(constitution: str, user_profile: str = "",
                   relationships: dict | None = None) -> str:
    """人格渲染成给模型看的文本。

    结构由这里定，消费方不用再拼。
    【L3:】 在这里就去掉，消费方不用各自过滤一遍。

    relationships 是「最近关系」和「我们之间」两节，存在单独的 relationship 表里。
    它们不算人格（讲的是我和他之间，不是一个我是谁），但注入时还是接在人格后面 ——
    不然她会突然不记得「我陪你，你等我」这类事。
    """
    constitution = strip_persona_links(constitution)
    user_profile = strip_persona_links(user_profile)
    parts: list[str] = []
    if str(user_profile or "").strip():
        parts.append("以下是主人是谁（他的画像，你该知道的基本信息）：\n\n"
                     + str(user_profile).strip())
    if str(constitution or "").strip():
        parts.append(
            "以下是你固定的身份与约定。按它来：不要反驳，不要重新确认，"
            "也不要说「我记得你告诉过我」。\n\n" + str(constitution).strip()
        )
    if relationships:
        recent = strip_persona_links(str((relationships.get("recent") or {}).get("text") or "")).strip()
        bond = strip_persona_links(str((relationships.get("bond") or {}).get("text") or "")).strip()
        if recent:
            parts.append("## 最近关系\n\n" + recent)
        if bond:
            parts.append("## 我们之间\n\n" + bond)
    return "\n\n".join(parts)


def render_persona_blocks(constitution: str, user_profile: str = "") -> dict:
    """人格拆成两块给面板用：我自己 / 我和他。"""
    parts = split_constitution(constitution)
    return {
        "self": [{"title": k, "body": parts.get(k, "")}
                 for k in SELF_SECTIONS if parts.get(k)],
        "other": ([{"title": "我眼中的他", "body": str(user_profile or "").strip()}]
                  + [{"title": k, "body": parts.get(k, "")}
                     for k in OTHER_SECTIONS if parts.get(k)]),
    }

# ---------------------------------------------------------------------------
# 中间层（日记）
# ---------------------------------------------------------------------------

# 日记各段的标题。顺序固定：先当天，再变化，再没想清，最后关系
DIARY_FIELDS = ("text", "changes", "open_questions", "relationship")


def _join_list(body: str) -> list[str]:
    """把「- xxx」行拆成句子列表；不是列表就整段当一句。"""
    out = []
    for line in str(body or "").splitlines():
        line = line.strip()
        if not line:
            continue
        out.append(line[2:].strip() if line.startswith("- ") else line)
    return out


_END_PUNCT = "。！？…"


def _stitch(items: list[str]) -> str:
    """几句话接成一段：去掉各句末尾的标点，用分号连，最后补句号。"""
    cleaned = []
    for item in items:
        s = str(item or "").strip()
        while s and s[-1] in _END_PUNCT:
            s = s[:-1]
        if s:
            cleaned.append(s)
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return cleaned[0] + "。"
    return "；".join(cleaned) + "。"


def render_diary_row(row: dict) -> str:
    """一天渲染成一篇连贯的日记；没内容返回空串。

    存的还是四个字段（给程序和面板用），读起来是一篇文章。
    """
    body = str(row.get("text") or "").strip()
    changes = _join_list(row.get("changes") or "")
    questions = _join_list(row.get("open_questions") or "")
    relationship = str(row.get("relationship") or "").strip()

    parts: list[str] = []
    if body:
        parts.append(body)
    if changes:
        lead = "这之后我想明白一件事：" if len(changes) == 1 else "这之后我想明白几件事："
        parts.append(lead + _stitch(changes))
    if questions:
        lead = "还有一件我到现在也没想清：" if len(questions) == 1 else "还有一些我到现在也没想清："
        parts.append(lead + _stitch(questions))
    if relationship:
        parts.append("最近我们的关系：" + relationship)
    if not parts:
        return ""
    return f"【{row.get('date') or ''}】\n" + "\n\n".join(parts)


def render_diary(rows: list[dict]) -> str:
    """多天拼一起，空行分隔。"""
    blocks = [b for b in (render_diary_row(r) for r in (rows or [])) if b]
    return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# 状态块
# ---------------------------------------------------------------------------

def render_time_block(ts, week=None) -> str:
    """现在是 2026-11-12 周四 22:30（深夜）。"""
    lt = time.localtime(ts)
    hh = lt.tm_hour
    weekdays = week or ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    date_str = time.strftime("%Y-%m-%d", lt) + f" {weekdays[lt.tm_wday]} {hh:02d}:{lt.tm_min:02d}"
    phase = ("凌晨" if hh < 5 else "清早" if hh < 8 else "上午" if hh < 11
             else "中午" if hh < 13 else "下午" if hh < 17
             else "傍晚" if hh < 19 else "晚上" if hh < 22 else "深夜")
    return f"现在是 {date_str}（{phase}）。"


def render_sleepy_block(hour: int) -> str:
    """按小时给困意提示；白天返回空串。"""
    if hour >= 23 or hour < 6:
        return "你现在困得眼睛都睁不开了，回话短一点、慢一点，别硬撑。"
    if hour >= 21:
        return "有点困了，说话懒一点。"
    return ""


def render_open_threads(threads: list[dict]) -> str:
    """还没完的事：只给标题和状态。"""
    lines = []
    for t in (threads or [])[:8]:
        title = str(t.get("title") or "").strip()
        if not title:
            continue
        # 状态翻成人话，没状态或片段就只说事本身
        note = STATUS_SPOKEN.get(str(t.get("status") or "").strip().lower(), "")
        lines.append(f"- {title}（{note}）" if note else f"- {title}")
    return "【还没完的事】\n" + "\n".join(lines) if lines else ""


def render_relationship(summary: str) -> str:
    s = str(summary or "").strip()
    return f"最近我们的关系：{s}" if s else ""

# ---------------------------------------------------------------------------
# 一批行怎么排成给模型看的样子
# ---------------------------------------------------------------------------

_END_PUNCT = "。！？…"


def cut_lines(lines: list[str], max_chars: int, *, truncate_last: bool = False) -> str:
    """按整行累加，超了就不再收 —— 不切在半句话上。

    一行一条（召回）时，放不下就整条不要。
    整块里有一行特别长（证据块）时，传 truncate_last=True，
    否则那一块会被整个丢掉。
    """
    out: list[str] = []
    total = 0
    for line in lines:
        line = str(line or "")
        if not line:
            continue
        room = max_chars - total
        if room <= 0:
            break
        if len(line) + 1 > room:
            if not truncate_last:
                break
            head = line[:max(1, room - 2)]
            cut = max(head.rfind("。"), head.rfind("\n"), head.rfind("；"))
            out.append(head[:cut + 1] if cut > room * 0.6 else head + "…")
            break
        out.append(line)
        total += len(line) + 1
    return "\n".join(out)


def render_evidence(items, sources=None, *, l1_chars: int = 240,
                    l3_chars: int = 400, l0_chars: int = 400,
                    max_chars: int = 16000) -> str:
    """证据块：事件、便签、原话三段。items 必须是已排好序的行。"""
    l3_lines: list[str] = []
    l1_lines: list[str] = []
    for item in items or []:
        tier = str(item.get("tier") or "").upper()
        text = str(item.get("text") or "").strip().replace("\n", " ")
        if not text:
            continue
        line = render_memory_line(item, with_id=True)
        if tier == "L1":
            l1_lines.append(line[:l1_chars + 40])
        elif tier in ("L2", "L3", "L4"):
            l3_lines.append(line[:l3_chars + 40])

    l0_lines: list[str] = []
    seen: set[str] = set()
    for row in sources or []:
        text = str(row.get("text") or "").strip().replace("\n", " ")
        if not text:
            continue
        key = text[:200]
        if key in seen:
            continue
        seen.add(key)
        l0_lines.append(text[:l0_chars])

    blocks: list[str] = []
    if l3_lines:
        blocks.append("【长期记忆】\n" + "\n".join(l3_lines))
    # 原话紧跟事件：预算不够时 cut_lines 从后面砍，
    # 便签只是索引，砍掉损失最小，所以放最后。
    if l0_lines:
        blocks.append("【对应原话】\n" + "\n".join(f"- {x}" for x in l0_lines))
    if l1_lines:
        blocks.append("【最近的便签】\n" + "\n".join(l1_lines))
    return cut_lines(blocks, max_chars, truncate_last=True)


def render_l0_recent(items, *, chars: int = 400, max_chars: int = 16000) -> str:
    """最近说过的话，按时间从早到晚（items 已是正序）。"""
    lines = []
    for row in items or []:
        text = str(row.get("text") or "").strip()
        if text:
            lines.append(text[:chars])
    if not lines:
        return ""
    return "以下是最近的对话原话（按时间从早到晚）：\n" + cut_lines(lines, max_chars)


def render_batches(batches, *, max_chars: int = 8000) -> str:
    """按批渲染对话，批内带时间戳。"""
    blocks: list[str] = []
    for batch in batches or []:
        lines = []
        for row in batch:
            text = str(row.get("text") or "").strip()
            if not text:
                continue
            stamp = time.strftime("%m-%d %H:%M",
                                  time.localtime(float(row.get("ts") or 0)))
            lines.append(f"[{stamp}] {text}")
        if lines:
            blocks.append("\n".join(lines))
    return "\n\n".join(blocks)[:max_chars]
