"""DSH hook 端点：召回与写入策略放在服务端。"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from memory_core import MemoryInput

_DATA_DIR = Path(os.environ.get("CMEM_DATA_DIR") or ".")
HOOK_LOG = Path(os.environ.get("CMEM_HOOK_LOG") or (_DATA_DIR.parent / "hook-events.jsonl"))

# 注入块和占位符都从 query 里剥掉：它们不是「话题」。
# bridge-note 里是表情描述、词库提示、SKIP 规则；占位符是 [表情包] 这种。
_NOTE_BLOCK = re.compile(r"\[\[bridge-note\]\].*?\[\[/bridge-note\]\]", re.S)
_PLACEHOLDER = re.compile(r"\[(?:表情包|图片|视频|语音|文件|网页|链接|转发)[^\]]*\]")
_SPACES = re.compile(r"\s+")

# 清洗完还这么短，就不召回：一个表情、一句「嗯」查不出什么，
# 但 BM25 会拿「表情包」这种高频词凑满几十条。
MIN_QUERY_CHARS = 8

# 这些消息不是「他说的话」，不进召回输入：
#   time-context          时间快照
#   host:bridge-outbound  回灌的「她刚才说过的」
#   recall / state / person  插件自己注入的块（记忆召回、身体状态、说话人）
#
# 后三个以前漏了，于是每轮 query 都被「以下是你记得的事」「身体：有点困」
# 这种固定文本占掉，上一轮的召回还被当成新话题去搜，越滚越偏。
_SKIP_SOURCES = {
    "time-context", "host:bridge-outbound",
    "recall", "state", "person", "agent-instructions", "runtime-context",
}

# 内容层面的保险：插件注入都包在 <dsh-remembers …> 里，
# source.kind 万一漏网，按内容再剥一次。
_INJECT_BLOCK = re.compile(r"<dsh-remembers[\s\S]*?</dsh-remembers>")

# 她自己的情绪/身体标记。会话历史里留着（下一轮她要看得见），
# 但那不是话题内容 —— 拼 query 时带着会把「无」「笑着」这种词喂给 BM25。
_SELF_REPORT = re.compile(r"\[\[(?:mood|state):[^\]]*\]\]")


def _log(event: dict) -> None:
    try:
        HOOK_LOG.parent.mkdir(parents=True, exist_ok=True)
        with HOOK_LOG.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"ts": int(time.time()), **event}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _content_text(content) -> str:
    """DSH 传的是片段数组（[{"type":"text","text":…}]），不是字符串。"""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and str(part.get("type") or "text") == "text":
            parts.append(str(part.get("text") or ""))
    return "\n".join(p for p in parts if p)


def _clean(text: str) -> str:
    out = _NOTE_BLOCK.sub(" ", str(text or ""))
    out = _INJECT_BLOCK.sub(" ", out)
    out = _SELF_REPORT.sub(" ", out)
    out = _PLACEHOLDER.sub(" ", out)
    return _SPACES.sub(" ", out).strip()


def _query(messages, *, max_chars: int = 1000,
           min_chars: int = MIN_QUERY_CHARS) -> str:
    """拼召回用的 query：只留「他说的话」和「她回的话」。

    以前这里是 str(content)，而 content 是片段数组，于是 query 变成了
    Python repr（[{'type': 'text', 'text': …}]），每次检索都掺着
    type / text / {} / 引号这些噪声，bridge-note 里的表情描述也一起进来了。
    """
    texts: list[str] = []
    for item in messages or []:
        if isinstance(item, dict):
            role = str(item.get("role") or "")
            source = item.get("source")
            kind = str(source.get("kind") or "") if isinstance(source, dict) else ""
            if kind in _SKIP_SOURCES:
                continue
            content = _content_text(item.get("content"))
        else:
            role = ""
            content = str(item)
        if role not in ("user", "assistant"):
            continue
        cleaned = _clean(content)
        if cleaned:
            texts.append(cleaned)
    text = "\n".join(texts[-4:])[-max_chars:].strip()
    return text if len(text) >= min_chars else ""


def pre_step(store, embedder, body: dict) -> dict:
    """对话前一步：只负责召回。

    人格由 persona.mjs 走 /persona 注入，这里不再重复渲染一份
    （以前算了一遍 system，插件根本没读过）。
    """
    import inputs

    query = _query(body.get("messages"))
    recall = ""
    entries: list[dict] = []
    if query:
        got = inputs.run(store, "recall", {
            "query": query,
            # 只搜 L3，不再搜 L1。
            #
            # L1 是 50 字级的摘要，L3 是 200 字级的叙事（起因、转折、
            # 各方反应、边界在哪都写着）。两个一起召回等于同一件事说两遍，
            # 而配额是有限的。
            #
            # 原话不缺：L3 底下直接挂着 L0（derived_from），
            # recipe_recall 命中 L3 时会挑 2-3 句附在下面。
            "tiers": ["L3"],
            "limits": {"L3": 12},
            "scope": body.get("scope") or "",
            "max_chars": 3000,
            # 这是真实对话里的召回 —— 只有这条路径算「她想起来了」
            "mark_recall": True,
        }, embedder)
        recall = str(got.get("text") or "")
        # 结构化条目：插件按 id 过滤本会话已注入过的，只注入新的。
        # 不去重的话同一件事会在历史里重复注入几十遍（实测召回占会话 81%）。
        got_entries = got.get("entries")
        if isinstance(got_entries, list):
            entries = [e for e in got_entries if isinstance(e, dict)]
    _log({
        "event": "pre_step",
        "request_id": body.get("request_id") or "",
        "session": body.get("session") or "",
        "scope": body.get("scope") or "",
        "recall_chars": len(recall),
    })
    return {"ok": True, "recall": recall, "entries": entries}

def turn_end(store, lock, gate, embedder, body: dict) -> dict:
    user = str(body.get("user") or "").strip()
    assistant = str(body.get("assistant") or "").strip()
    # 只有两边都空，才是「这轮什么都没发生」。
    # 原来要求 user 非空且至少两个字，于是：
    #   · 唤醒轮（她那句主动说的话）整轮被拒 —— 她记不住自己说过
    #   · 单字回应（「吱」「嗯」）也被判成 empty，插件侧 a7e88b5 修了，这边漏了
    if not user and not assistant:
        _log({"event": "turn_end", "session": body.get("session") or "", "scope": body.get("scope") or "", "stored": False, "reason": "empty"})
        return {"ok": True, "stored": False, "reason": "empty"}

    context = str(body.get("context") or "")
    if user:
        result = gate.score(user, context)
    else:
        # 唤醒轮：没有主人这句话可判。她主动开口本身就是要记住的事，
        # 直接放行，不拿惊讶度门控去判「值不值得记」。
        result = {"store": True, "score": None, "reason": ""}
    if not result.get("store"):
        # 被门控拒了。除了记日志，也把这一轮存成候选 ——
        # 它偶尔会拒掉真该留的那轮（典型：他重发同一条，她那 279 字回复
        # 因为和前一条重叠被判不值得存，于是「她怎么答的」就没了）。
        # 不自动放行（那样寒暄也会进来），存下来等人在面板上看一眼。
        # 纯寒暄不存：那些拒得对，存了只是噪音。
        if str(result.get("reason") or "") != "small_talk":
            try:
                import l0_candidates
                l0_candidates.add(body, result)
            except Exception:  # noqa: BLE001
                pass
        _log({
            "event": "turn_end",
            "session": body.get("session") or "",
            "scope": body.get("scope") or "",
            "stored": False,
            "reason": result.get("reason"),
            "surprisal": result.get("score"),
        })
        return {"ok": True, "stored": False, "surprisal": result.get("score"), "reason": result.get("reason")}
    merged = "\n".join(
        part for part in (
            f"主人：{user}" if user else "",
            f"我：{assistant}" if assistant else "",
        ) if part
    )
    extra_tags = body.get("tags") if isinstance(body.get("tags"), list) else []
    tags = ["raw", f"session:{body.get('session') or ''}"]
    for tag in extra_tags[:20]:
        value = str(tag or "").strip()
        if value.startswith("sticker:") and value.split(":", 1)[1] in {"inbox", "cache", "tmp"}:
            continue
        if value and len(value) <= 180 and value not in tags:
            tags.append(value)
    vec = None
    vec_model = None
    if embedder.enabled:
        vec = embedder.embed_one(merged)
        vec_model = embedder.model if vec else None
    with lock:
        mid = store.add(MemoryInput(
            text=merged,
            tier="L0",
            tags=tags,
            vec=vec,
            vec_model=vec_model,
            user_id=str(body.get("user_id") or ""),
            scope=str(body.get("scope") or "global"),
            nickname=str(body.get("nickname") or ""),
            # 她自己每轮报的情绪（[[mood:实际|表现]]），插件解析后传进来。
            # 和 emotion_label 不是一回事：那个是 L1 抽取时给的标签，
            # 这个是她在那一刻自己写的。
            mood_actual=(str(body.get("mood_actual") or "")[:200] or None),
            mood_shown=(str(body.get("mood_shown") or "")[:200] or None),
        ))
        # 身体轴：把这轮的 [[state:...]] 折进数值。
        # 基线漂移在 store.apply_body 里先算，再叠她报的增量。
        state_text = str(body.get("state_text") or "").strip()
        wake_text = str(body.get("wake_text") or "").strip()
        # 2026-11-26：不再要求 state_text 非空才跑 apply_body。
        # 疲劳靠时间漂、精神头靠半衰落 —— 她这轮什么都没报，
        # 数值也该跟着时间走。以前只在 state_text 非空时才更新，
        # 于是没报的轮次全冻住。
        if state_text or wake_text:
            try:
                got = store.apply_body(state_text, wake_text=wake_text)
                before = got.get("before") or {}
                # 记到这条 L0 上 —— 面板现在把身体变动直接显示在那一轮原话下面，
                # 不再单独列一张变动表（脱离那一轮看不出这句话干了什么）。
                try:
                    store.set_body_delta(mid, state_text, got)
                except Exception:  # noqa: BLE001
                    pass
                _log({
                    "event": "body",
                    # 她原话（「困比刚才困点」），面板上要显示这个
                    "text": state_text[:60],
                    "seen": got.get("seen"),
                    "fatigue": round(got.get("fatigue") or 0, 3),
                    "fatigue_before": round(float(before.get("fatigue") or 0), 3),
                    "level": got.get("level"),
                    "wake": round(got.get("wake") or 0, 3),
                    "wake_before": round(float(before.get("wake") or 0), 3),
                    "wake_level": got.get("wake_level"),
                    "slept": got.get("slept"),
                    "libido": round(got.get("arousal_d") or 0, 3),
                    "libido_before": round(float(before.get("arousal_d") or 0), 3),
                    "libido_level": got.get("libido_level"),
                })
            except Exception as exc:  # noqa: BLE001
                _log({"event": "body_error", "error": str(exc)[:200]})
    _log({
        "event": "turn_end",
        "session": body.get("session") or "",
        "scope": body.get("scope") or "",
        "stored": True,
        "id": mid,
        "surprisal": result.get("score"),
        "mood": body.get("mood_actual") or "",
    })
    return {"ok": True, "stored": True, "id": mid, "surprisal": result.get("score")}
