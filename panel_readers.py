"""本鱼的小面板：只读展示机器人状态、心情、记忆、表情包、日志。"""

import io
import json
import os
import re
import socket
import urllib.error
import urllib.request
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from settings import BOT_DIR as BOT, CMEM_BASE, DSH_HOME as HOME, HEALTH_FILE, PANEL_PORT, QR_FILE, STATE_FILE, WORKSPACE
from qqbot.domains.group.lexicon import (
    KINDS,
    STATUSES,
    delete_entry as delete_lexicon_entry,
    list_entries as list_lexicon_entries,
    upsert_entry as upsert_lexicon_entry,
)
from qqbot.domains.growth import proposals as growth_review
from qqbot.domains.media.library import clean_facets, clean_label
from qqbot.domains.media.meta import lookup_ref as resolve_sticker_ref

DB = HOME / "memory" / "memory.db"
PERSONA = HOME / "memory" / "persona-chat.md"
BILI = HOME / "bili-duty"
STICKERS = BOT / "stickers"
AUT_DIR = HOME / "bili-autonomy"
AUT_INTERESTS = AUT_DIR / "interests.json"
AUT_STATE = AUT_DIR / "state.json"
AUT_OUT = AUT_DIR / "out"
SLANG_DIR = HOME / "persona-roles" / "state"
# 「表现」段的标记。面板可以用 /api/style 提议改这段，改完写回核心设定。
# 这三个常量在初始提交里就有，后来被误删，但 10 处引用还在 ——
# 结果 /api/style 每次 500，前端 await 抛异常，人格栏整块空白。
STYLE_PROPOSAL = HOME / "persona-roles" / "state" / "style-proposal.json"
STYLE_BEGIN = "<!-- style:begin -->"
STYLE_END = "<!-- style:end -->"


def groupslang_payload() -> dict:
    groups: dict[str, list[dict]] = {}
    for entry in list_lexicon_entries(kind="slang"):
        scope = str(entry.get("scope") or "")
        if not scope.startswith("group:"):
            continue
        gid = scope.split(":", 1)[1]
        examples = entry.get("examples") or []
        groups.setdefault(gid, []).append({
            "term": entry.get("term") or "",
            "meaning": entry.get("meaning") or "",
            "example": examples[0] if examples else "",
            "aliases": entry.get("aliases") or [],
            "count": int(entry.get("count") or 0),
            "last_seen": int(entry.get("last_seen") or 0),
        })
    logs = {}
    log_dir = HOME / "group-log"
    if log_dir.is_dir():
        for path in log_dir.glob("*.jsonl"):
            try:
                logs[path.stem] = len(path.read_text(encoding="utf-8").splitlines())
            except Exception:  # noqa: BLE001
                logs[path.stem] = 0
    last = ""
    state_path = SLANG_DIR / "group-slang-state.json"
    if state_path.exists():
        try:
            last = str(json.loads(state_path.read_text(encoding="utf-8")).get("date") or "")
        except Exception:  # noqa: BLE001
            last = ""
    # 词库统一在 lexicon（slang 表已退役），这里读统一源
    learned = [x for x in list_lexicon_entries() if str(x.get("meaning") or "").strip()]
    return {"groups": groups, "logs": logs, "last_extract": last, "service_slang": learned}


def lexicon_payload() -> dict:
    entries = []
    for entry in list_lexicon_entries():
        scope = str(entry.get("scope") or "global")
        examples = entry.get("examples") or []
        category = "group" if scope.startswith("group:") else "network"
        entries.append({
            "id": entry.get("id") or "",
            "category": category,
            "kind": entry.get("kind") or "",
            "scope": scope.split(":", 1)[1] if category == "group" else "global",
            "status": entry.get("status") or "stable",
            "term": entry.get("term") or "",
            "aliases": entry.get("aliases") or [],
            "meaning": entry.get("meaning") or "",
            "example": examples[0] if examples else "",
            "count": int(entry.get("count") or 0),
            "last_seen": int(entry.get("last_seen") or 0),
        })
    entries.sort(key=lambda item: (item["kind"], item["category"], item["term"]))
    return {"entries": entries, "kinds": list(KINDS), "statuses": list(STATUSES)}


def lexicon_lookup_payload(query: str, scope: str = "", kind: str = "", status: str = "") -> dict:
    q = str(query or "").strip().lower()
    if not q:
        return {"query": "", "terms": []}
    wanted_scope = str(scope or "").strip()
    if wanted_scope.startswith("group:"):
        wanted_scope = wanted_scope.split(":", 1)[1]
    out = []
    for item in lexicon_payload().get("entries") or []:
        if scope and str(item.get("scope") or "") != wanted_scope:
            continue
        if kind and str(item.get("kind") or "") != kind:
            continue
        if status and str(item.get("status") or "") != status:
            continue
        fields = [str(item.get("term") or ""), " ".join(item.get("aliases") or []), str(item.get("meaning") or "")]
        hay = " ".join(fields).lower()
        if q not in hay:
            continue
        score = 0
        if q == str(item.get("term") or "").lower() or q in [str(a).lower() for a in (item.get("aliases") or [])]:
            score += 100
        elif q in str(item.get("term") or "").lower():
            score += 50
        if q in str(item.get("meaning") or "").lower():
            score += 20
        out.append((score, item))
    out.sort(key=lambda pair: pair[0], reverse=True)
    return {"query": q, "terms": [item for _, item in out[:20]]}


def lexicon_search_payload(query: str) -> dict:
    q = str(query or "").strip().lower()
    if not q:
        return {"query": "", "terms": [], "stickers": []}
    terms = lexicon_lookup_payload(q).get("terms") or []
    stickers = []
    for item in sticker_payload().get("items") or []:
        facet_hay = " ".join([
            " ".join(str(t) for t in (item.get("identity") or [])),
            " ".join(str(t) for t in (item.get("action") or [])),
            " ".join(str(t) for t in (item.get("expression") or [])),
            " ".join(str(t) for t in (item.get("generic") or [])),
        ]).lower()
        caption = str(item.get("caption") or "").lower()
        if q in facet_hay or (q not in facet_hay and q in caption):
            stickers.append(item)
    return {
        "query": q,
        "terms": terms[:8],
        "stickers": stickers[:8],
    }


def lexicon_add(kind: str, term: str, meaning: str, example: str = "", aliases: str | list = "",
                status: str = "stable", scope: str = "") -> dict:
    term = str(term or "").strip()[:40]
    meaning = str(meaning or "").strip()[:300]
    example = str(example or "").strip()[:300]
    kind = str(kind or "meme").strip()
    status = str(status or "stable").strip()
    if kind not in KINDS:
        kind = "meme"
    if status not in STATUSES:
        status = "stable"
    if isinstance(aliases, str):
        aliases = [x.strip() for x in re.split(r"[,，、\s]+", aliases) if x.strip()]
    aliases = [str(x).strip()[:40] for x in (aliases or []) if str(x).strip()][:12]
    if not term:
        return {"ok": False, "error": "term required"}
    if not scope:
        if kind == "slang":
            config = read_json(BOT / "config.json") or {}
            groups = config.get("allowed_groups") or []
            if not groups:
                return {"ok": False, "error": "没有配置群号"}
            scope = f"group:{groups[0]}"
        else:
            scope = "global"
    entry = upsert_lexicon_entry(
        term,
        kind=kind,
        scope=scope,
        status=status,
        meaning=meaning,
        aliases=aliases,
        examples=[example] if example else [],
        source="panel",
    )
    if not entry:
        return {"ok": False, "error": "写入失败"}
    return {"ok": True, "id": entry.get("id"), "entry": entry}


def lexicon_delete(entry_id: str = "", category: str = "", term: str = "") -> dict:
    entry_id = str(entry_id or "").strip()
    if entry_id:
        return {"ok": delete_lexicon_entry(entry_id)}
    term = str(term or "").strip()
    if not term:
        return {"ok": False, "error": "id required"}
    targets = list_lexicon_entries()
    if category == "group":
        config = read_json(BOT / "config.json") or {}
        groups = config.get("allowed_groups") or []
        scope = f"group:{groups[0]}" if groups else ""
        targets = [e for e in targets if e.get("scope") == scope]
    elif category == "network":
        targets = [e for e in targets if e.get("scope") == "global"]
    target = next((e for e in targets if e.get("term") == term), None)
    if not target:
        return {"ok": False, "error": "没找到词条"}
    return {"ok": delete_lexicon_entry(str(target.get("id") or ""))}


PORTS = {
    "DSH 实例": 60773,
    "记忆服务": 8081,
    "OneBot WS": 3001,
    "OneBot HTTP": 3000,
    # 原来这里是 AstrBot 时代的 6185 / 6199，那两个服务早就没了 ——
    # 异常栏因此一直报「没在跑：AstrBot 面板」，是假警报。
    # 假警报会让人习惯性忽略整栏，所以删掉。
    "面板": 6080,
}


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.15)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def tail(path: Path, n: int = 120) -> str:
    if not path.exists():
        return "(文件不存在)"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-n:])
    except OSError as exc:
        return f"(读取失败: {exc})"


def read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def cmem_get(path: str) -> dict:
    try:
        with urllib.request.urlopen(CMEM_BASE + path, timeout=4) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def health() -> dict:
    data = read_json(HEALTH_FILE)
    if not data:
        return {"alive": False, "age": None}
    age = time.time() - int(data.get("ts", 0)) / 1000
    return {"alive": age < 120, "age": round(age, 1), "pid": data.get("pid")}


def session_events_payload(limit: int = 20) -> dict:
    """最近的会话变动：换会话、压缩、维护会话轮换。

    桥接和插件各写各的（换会话在桥接、压缩在插件），落同一个 jsonl。
    只读最后 N 条，文件不存在就返回空。
    """
    path = HOME / "memory" / "session-events.jsonl"
    if not path.exists():
        return {"events": [], "count": 0}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"events": [], "count": 0}
    events = []
    for line in lines[-max(1, min(limit, 200)):]:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        ts = float(row.get("ts") or 0)
        kind = str(row.get("kind") or "")
        chat = str(row.get("chat") or "")
        # 维护会话（表情 / B站 / 空间那些后台流程）和聊天会话混在一起看
        # 会误导：两边阈值差 5 倍（3w / 15w），面板上都写「上下文到 N tok 换新」，
        # 于是「今天换了四次会话」听起来像聊天断了四次。
        #
        # 新记录用 rotate-maint 区分；老的 rotate 只能看 chat 字段 ——
        # 维护会话那时的 chat 写的是 maint / activity，聊天写的是 private:/group:。
        is_maint = kind == "rotate-maint" or (
            kind == "rotate" and chat in ("maint", "activity"))
        if is_maint:
            kind = "rotate-maint"
        events.append({
            "time": time.strftime("%m-%d %H:%M:%S", time.localtime(ts)) if ts else "",
            "ts": ts,
            "kind": kind,
            "is_maint": is_maint,
            "reason": str(row.get("reason") or ""),
            "chat": chat,
            "detail": str(row.get("detail") or ""),
        })
    events.reverse()
    return {"events": events, "count": len(events)}



def body_payload() -> dict:
    """状态页：她现在的身体。

    取代原来的心情页 —— 那块读 emotion_recent（L1 抽取时给的情绪），
    那个数据源早就空了，页面一直显示「—」。

    现在给两条轴的档位 + 在干嘛。数值不给：面板上看到 0.7 会让人
    以为那是精确值，实际上它只是个内部累积。
    """
    state = cmem_get("/state") or {}
    render = state.get("render") or {}
    fatigue = float(state.get("fatigue") or 0.0)
    libido = float(state.get("arousal_d") or 0.0)

    # 档位名由服务端给，这里不再自己算 ——
    # 阈值表只该有一份，否则改一边两边就显示不同的词。
    fatigue_level = str(render.get("fatigue_level") or "")
    # 精神头：她自己填的，代码只负责衰减
    wake = float(state.get("wake") or 0.5)
    wake_level = str(render.get("wake_level") or "")
    libido_level = str(render.get("libido_level") or "")
    return {
        "ok": bool(state),
        "fatigue": round(fatigue, 3),
        "fatigue_level": fatigue_level,
        "wake": round(wake, 3),
        "wake_level": wake_level,
        "libido": round(libido, 3),
        "libido_level": libido_level,
        "body_line": str(render.get("body") or ""),
        "activity": str(state.get("activity") or ""),
        "awake_hint": str(render.get("body") or ""),
    }


def _style_block(constitution: str) -> str:
    text = str(constitution or "")
    match = re.search(re.escape(STYLE_BEGIN) + r"(.*?)" + re.escape(STYLE_END), text, re.S)
    if match:
        return match.group(1).strip()
    match = re.search(r"## 表现\s*\n(.*?)(?=\n## |\Z)", text, re.S)
    return match.group(1).strip() if match else ""


def cmem_post(path: str, body: dict) -> dict:
    try:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(CMEM_BASE + path, data=data,
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # 服务端的错误原因在响应体里，别只把「HTTP Error 400」抛给面板
        try:
            detail = json.loads(exc.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            detail = {}
        return {"ok": False, "error": str(detail.get("error") or exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}



REVIEW_LOG_DIR = HOME / "runtime" / "review"
REVIEW_TASKS = ("style", "relationship", "profile", "review")


def review_thinking(task: str = "", n: int = 1) -> dict:
    """取某个复盘任务最近一次会话的思考过程。

    它存在 runtime/review/raw-<task>-<时间>.log 里，形如

        dsh: reasoning:
        Let me look at the input. ...

    **这是排查「它为什么这么写」唯一的窗口** —— 会话文件里不存 reasoning。

    返回 {task, when, chars, text}。任务名不合格就返回最近一次任意任务的。
    """
    import glob as _glob
    import re as _re

    task = str(task or "").strip().lower()
    if task not in REVIEW_TASKS:
        task = ""
    pattern = str(REVIEW_LOG_DIR / f"raw-{task or '*'}-*.log")
    files = sorted(_glob.glob(pattern), key=os.path.getmtime)
    if n and n > 1:
        files = files[-int(n):]
    else:
        files = files[-1:]
    if not files:
        return {"ok": False, "error": "还没有复盘日志"}

    p = files[-1]
    try:
        text = io.open(p, encoding="utf-8", errors="replace").read()
    except OSError as exc:
        return {"ok": False, "error": str(exc)}

    # 切出所有 reasoning 段：从 "dsh: reasoning:" 到下一条 dsh 前缀或日志分隔
    blocks = []
    for m in _re.finditer(r"(?m)^dsh: reasoning:\s*$", text):
        start = m.end()
        nxt = _re.search(r"(?m)^(?:dsh:|---STDERR---|\[dsh-remembers)", text[start:])
        end = start + (nxt.start() if nxt else len(text) - start)
        body = text[start:end].strip()
        if body:
            blocks.append(body)

    if not blocks:
        return {"ok": False, "error": "这次没留下思考过程",
                "file": os.path.basename(p)}

    return {
        "ok": True,
        "task": task or os.path.basename(p).split("-")[1],
        "file": os.path.basename(p),
        "when": time.strftime("%m-%d %H:%M", time.localtime(os.path.getmtime(p))),
        "steps": len(blocks),
        "chars": sum(len(b) for b in blocks),
        "text": "\n\n".join(blocks),
        "files": [os.path.basename(x) for x in files],
    }

CHAT_SESS_DIR = HOME / "sessions" / "--D-QQBot-dshbot-workspace--"


def chat_session_sid() -> str:
    """当前聊天会话的 sid（从 bridge 的 runtime/state.json 读）。

    为什么不用 mtime 猜：聊天会话和 activity 会话在同一个 workspace 目录下，
    autonomy 刷完 activity 的 mtime 往往更新，按 mtime 会拿错。
    """
    import json as _json

    for cand in (BOT / "runtime" / "state.json",):
        if not os.path.exists(cand):
            continue
        try:
            d = _json.loads(io.open(cand, encoding="utf-8").read())
        except Exception:  # noqa: BLE001
            continue
        for key, val in (d or {}).items():
            if "private:" not in str(key):
                continue
            sid = val.get("sid") if isinstance(val, dict) else val
            if sid:
                return str(sid)
    return ""


def known_non_chat_sids() -> list[str]:
    """已知的非聊天会话（activity / maintenance），按 mtime 猜会话时要排掉。"""
    import json as _json

    out: list[str] = []
    for name in ("activity-session.json", "maintenance-session.json",
                 "activity-bili.json", "maint-autonomy.json"):
        p = HOME / name
        if not os.path.exists(p):
            continue
        try:
            d = _json.loads(io.open(p, encoding="utf-8").read())
        except Exception:  # noqa: BLE001
            continue
        sid = d.get("sid") if isinstance(d, dict) else ""
        if sid:
            out.append(str(sid))
    return out


def chat_thinking(turns: int = 30) -> dict:
    """最近一个聊天会话里的思考过程（默认最近 30 段）。

    思考在 assistant 消息的 content 里，是 type=="reasoning" 的那个 part ——
    和正文分开存，所以记忆里不会有它。

    2026-11-28：默认从 3 段改成 30 段。3 段看不到什么 —— 实测一个
    十几轮的会话里有 23 段、4,080 字，3 段只有 478 字。面板上看的东西
    不进任何 prompt，不占模型成本，没必要省。
    """
    import glob as _glob
    import json as _json

    try:
        import zstandard as _zstd
    except ImportError:
        return {"ok": False, "error": "面板的 python 没装 zstandard"}

    files = _glob.glob(str(CHAT_SESS_DIR / "*" / "session.v4.jsonl.zstd"))
    if not files:
        return {"ok": False, "error": "没有聊天会话"}
    # ⚠️ 不能按 mtime 取最近的那个 —— 聊天会话和 activity 会话在同一个
    # workspace 目录下（--D-QQBot-dshbot-workspace--），autonomy 刷完
    # activity 会话的 mtime 往往比聊天会话还新，取到它就会把「刷 B 站」
    # 的思考显示成「日常对话」（2026-11-28 实测：两个只差 3 秒）。
    #
    # 正确做法：用 bridge 的 state 拿当前聊天会话的 sid。
    p = ""
    want = chat_session_sid()
    if want:
        for f in files:
            if want in os.path.basename(os.path.dirname(f)):
                p = f
                break
    if not p:
        # 退路：排除掉已知的 activity / maint 会话，再按 mtime 取
        skip = known_non_chat_sids()
        cands = [f for f in files
                 if not any(x in os.path.basename(os.path.dirname(f)) for x in skip)]
        p = max(cands or files, key=os.path.getmtime)

    try:
        with io.open(p, "rb") as fh:
            raw = _zstd.ZstdDecompressor().stream_reader(fh).read()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"读不了会话文件：{exc}"}

    blocks: list[str] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if '"assistant/message"' not in line:
            continue
        try:
            dd = _json.loads(line)
        except ValueError:
            continue
        ev = dd.get("event") or dd
        data = ev.get("data") or {}
        content = (data.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        think = "".join(str(x.get("text") or "") for x in content
                        if isinstance(x, dict) and x.get("type") == "reasoning")
        think = think.strip()
        if not think:
            continue
        turn, step = data.get("turn"), data.get("step")
        blocks.append(f"【第 {turn} 轮 / 第 {step} 步】\n{think}")

    if not blocks:
        return {"ok": False, "error": "这个会话没留下思考过程"}
    want = int(turns) if turns and int(turns) > 0 else 30
    picked = blocks[-want:]
    return {
        "ok": True,
        "session": os.path.basename(os.path.dirname(p))[-12:],
        "when": time.strftime("%m-%d %H:%M", time.localtime(os.path.getmtime(p))),
        "steps": len(picked),
        # total 是"这个会话一共这么多段"，面板据此说明"还有多少没显示"
        "total": len(blocks),
        "chars": sum(len(b) for b in picked),
        "text": "\n\n".join(picked),
    }


def review_payload() -> dict:
    items = []
    for item in growth_review.pending():
        op = (item.get("ops") or [{}])[0]
        items.append({
            "id": item.get("id"),
            "target": item.get("target"),
            "op": op.get("op") or "add",
            "text": op.get("text") or "",
            "from": op.get("from") or "",
            "reason": item.get("reason") or "",
            "evidence": item.get("evidence") or [],
            "created_at": item.get("created_at") or 0,
        })
    return {"items": items, "count": len(items)}


def review_commitment(item: str, reason: str = "") -> dict:
    proposal = growth_review.add_commitment(item, reason=reason)
    return {"ok": proposal is not None, "proposal": proposal}


def review_reject(proposal_id: str) -> dict:
    return {"ok": growth_review.set_status(str(proposal_id or ""), "rejected")}


def _apply_section_ops(constitution: str, heading: str, ops: list[dict],
                       missed: list[str] | None = None) -> str:
    """按 ops 改核心设定里的一节。

    **点不到原句就跳过，不 raise** —— 和画像复盘一致。
    以前 modify 找不到旧句会 ValueError 让整轮失败，但「模型记错了原句」
    本来就不该毁掉整轮：别的 op 可能是对的。

    支持的 op：
        add     加一条
        modify  按 from 找到旧句，换成 text
        remove  按 from（或 text）删掉那条
        merge   把 from 里的几条并成 to 一条（要 why 说明为什么算同一件事）

    missed 传进来就攒进去，调用方拿去上报面板。
    """
    match = re.search(r"(" + re.escape(heading) + r"\s*\n)(.*?)(?=\n## |\Z)",
                      constitution, re.S)
    if not match:
        raise ValueError(f"核心设定里没有 {heading}")
    bullets = [line for line in match.group(2).splitlines()
               if line.strip().startswith("- ")]
    miss = missed if missed is not None else []

    def find(old: str) -> int | None:
        target = "- " + old
        return next((k for k, line in enumerate(bullets)
                     if line.strip() == target), None)

    for op in ops:
        kind = str(op.get("op") or "add")
        text = str(op.get("text") or "").strip()
        old = str(op.get("from") or "").strip()
        if kind == "add" and not text:
            continue
        if kind in ("modify", "remove") and not (old or text):
            continue

        # 关联事件：写成 【L3:123】，日常渲染时抹掉，面板/复盘才用
        src = str(op.get("source") or "").strip()
        suffix = f" 【L3:{src}】" if src.isdigit() else ""

        if kind == "add":
            bullets.append("- " + text + suffix)

        elif kind == "modify":
            hit = find(old)
            if hit is None:
                miss.append(f"改：{old[:80]}")
                continue
            bullets[hit] = "- " + text + suffix

        elif kind == "remove":
            hit = find(old or text)
            if hit is None:
                miss.append(f"删：{(old or text)[:80]}")
                continue
            bullets.pop(hit)

        elif kind == "merge":
            # 合并后的文本：画像那套字段叫 to，这里兼容 text
            merged = (str(op.get("to") or "").strip()
                      or str(op.get("text") or "").strip())
            srcs = op.get("from")
            if isinstance(srcs, str):
                srcs = [srcs]
            srcs = [str(x).strip() for x in (srcs or []) if str(x).strip()]
            if len(srcs) < 2 or not merged:
                continue
            idxs = []
            for one in srcs:
                hit = find(one)
                if hit is None:
                    miss.append(f"并：{one[:60]}")
                    continue
                idxs.append(hit)
            if len(idxs) < 2:
                continue          # 凑不齐两条就不合，原样留着
            # 合并后那条放在最靠前的位置，其余删掉
            idxs.sort()
            bullets[idxs[0]] = "- " + merged + suffix
            for hit in reversed(idxs[1:]):
                bullets.pop(hit)

        else:
            continue

    body = "\n".join(bullets)
    return constitution[:match.start(2)] + body + constitution[match.end(2):]

def review_apply(proposal_id: str) -> dict:
    # 优先找 pending 那条：老数据里有重复 id，先出现的可能已经处理过
    candidates = [x for x in growth_review.load_proposals()
                  if x.get("id") == proposal_id]
    target_item = (next((x for x in candidates if x.get("status") == "pending"), None)
                   or (candidates[0] if candidates else None))
    if not target_item or target_item.get("status") != "pending":
        return {"ok": False, "error": "候选不存在或已处理"}
    target = str(target_item.get("target") or "")
    ops = target_item.get("ops") or []
    if target == "commitment":
        text = str((ops[0] if ops else {}).get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "约定为空"}
        # 约定是「攒下来的」，进「我们之间」那一节，只增不改。
        # 以前这里写的是核心设定里的「非常重要的事」段，那段已经没了。
        line = f"{time.strftime('%Y-%m-%d')} {text}"
        result = cmem_post("/relationship/append", {"slot": "bond", "text": line})
        if not result.get("ok"):
            return {"ok": False, "error": result.get("error") or "写入失败"}
        growth_review.set_status(proposal_id, "applied")
        return {"ok": True, "target": target}
    if target == "relationship":
        # 关系两节归关系复盘（service/tasks/relationship.py）管，
        # 它每 12 小时整段重写「最近关系」。这里再写一遍就是第二份。
        return {"ok": False, "error": "「最近关系」归关系复盘管，这条候选请忽略"}
    if target not in ("preference", "judgment", "weakness"):
        return {"ok": False, "error": "未知目标"}
    persona = cmem_get("/persona")
    constitution = str(persona.get("constitution") or "")
    heading = {
        "preference": "## 偏好",
        "judgment": "## 价值取向",
        "weakness": "## 弱点",
    }[target]
    missed: list[str] = []
    try:
        new_constitution = _apply_section_ops(constitution, heading, ops, missed)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    backup = HOME / "persona-roles" / "state" / f"constitution-before-review-{time.strftime('%Y%m%d-%H%M%S')}.md"
    backup.write_text(constitution, encoding="utf-8")
    result = cmem_post("/persona", {"constitution": new_constitution})
    if not result.get("ok"):
        return {"ok": False, "error": result.get("error") or "写入失败"}
    growth_review.set_status(proposal_id, "applied")
    out = {"ok": True, "target": target, "backup": backup.name}
    if missed:
        # 点了采纳但有几条没对上原句 —— 必须说出来，不能让你以为全改了
        out["missed"] = missed
        out["warning"] = f"{len(missed)} 条没对上原句，那几条没生效"
    return out


def style_payload() -> dict:
    proposal = {}
    if STYLE_PROPOSAL.exists():
        proposal = read_json(STYLE_PROPOSAL)
    persona = cmem_get("/persona")
    constitution = str(persona.get("constitution") or "")
    current = _style_block(constitution)
    return {"proposal": proposal, "current": current}


def apply_style() -> dict:
    if not STYLE_PROPOSAL.exists():
        return {"ok": False, "error": "没有待处理的风格提议"}
    proposal = read_json(STYLE_PROPOSAL)
    style = str(proposal.get("style") or "").strip()
    if not style:
        return {"ok": False, "error": "提议为空"}
    persona = cmem_get("/persona")
    constitution = str(persona.get("constitution") or "")
    if STYLE_BEGIN in constitution and STYLE_END in constitution:
        new_constitution = re.sub(
            re.escape(STYLE_BEGIN) + r".*?" + re.escape(STYLE_END),
            lambda _: STYLE_BEGIN + "\n" + style + "\n" + STYLE_END,
            constitution, count=1, flags=re.S)
    else:
        match = re.search(r"(## 表现\s*\n)(.*?)(?=\n## |\Z)", constitution, re.S)
        if not match:
            return {"ok": False, "error": "核心设定里没有「## 表现」段"}
        new_constitution = constitution[:match.start(2)] + STYLE_BEGIN + "\n" + style + "\n" + STYLE_END + constitution[match.end(2):]
    backup = HOME / "persona-roles" / "state" / f"constitution-before-style-{time.strftime('%Y%m%d-%H%M%S')}.md"
    backup.write_text(constitution, encoding="utf-8")
    result = cmem_post("/persona", {"constitution": new_constitution})
    if result.get("ok"):
        STYLE_PROPOSAL.unlink(missing_ok=True)
        return {"ok": True, "message": "已应用新风格", "backup": backup.name}
    return {"ok": False, "error": result.get("error") or "写入失败"}


def dismiss_style() -> dict:
    STYLE_PROPOSAL.unlink(missing_ok=True)
    return {"ok": True, "message": "已忽略风格提议"}


def proactive_payload() -> dict:
    return cmem_get("/proactive") or {"enabled": False, "error": "记忆服务未连接"}


def set_proactive(body: dict) -> dict:
    try:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(CMEM_BASE + "/proactive", data=data,
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def set_body(fatigue=None, libido=None, wake=None) -> dict:
    """手动调节身体数值（0~1）。面板上的按钮走这里。

    传 None 表示「这个轴不动」。
    """
    body = {}
    try:
        if fatigue is not None:
            body["fatigue"] = max(0.0, min(1.0, float(fatigue)))
        if libido is not None:
            body["libido"] = max(0.0, min(1.0, float(libido)))
        if wake is not None:
            body["wake"] = max(0.0, min(1.0, float(wake)))
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": f"数值不合法：{exc}"}
    if not body:
        return {"ok": False, "error": "没有要改的轴"}
    # 三条轴都走 /state —— 那个 handler 会调 store.set_body(覆盖 + 挪漂移起点)
    out = cmem_post("/state", body)
    if not out:
        return {"ok": False, "error": "服务端没响应"}
    return {"ok": True, **out}


def memory_payload(per_tier: int = 150) -> dict:
    """记忆页数据。per_tier = 每层最多取多少条（前端滑条控制）。"""
    per_tier = max(20, min(500, int(per_tier or 150)))
    out = {"count": 0, "items": [], "persona_chars": 0, "per_tier": per_tier,
           "stats": {"tiers": {}, "l3_status": {}}}
    data = cmem_get(f"/memories?limit={per_tier}")
    if not data:
        return out
    out["count"] = int(data.get("total") or 0)
    seen = set()

    def add(item) -> None:
        tier = str(item.get("tier") or "")
        key = (tier, item.get("id")) if item.get("id") else (
            tier, str(item.get("text") or ""), item.get("ts"))
        if key in seen:
            return
        seen.add(key)
        out["items"].append({
            "id": item.get("id"),
            "type": tier,
            "content": str(item.get("summary") or item.get("text") or ""),
            "title": str(item.get("thread_title") or ""),
            "status": str(item.get("thread_status") or ""),
            "stale": bool(item.get("stale_at")),
            "time": item.get("ts"),
            "last_seen": (item.get("thread_last_seen_at") or item.get("ts")),
            "source_count": len(item.get("source_ids") or []),
            "confidence": item.get("confidence"),
            "expires_at": item.get("expires_at"),
            "insight_target": str(item.get("insight_target") or ""),
            # 只回标签一个词；valence / arousal 那两个不回来了（没人读）
            "emotion_label": str(item.get("emotion_label") or ""),
            # 她自己每轮报的情绪。emotion_label 是 L1 抽的标签，这个是当场写的。
            "mood_actual": str(item.get("mood_actual") or ""),
            "mood_shown": str(item.get("mood_shown") or ""),
            # 这一轮的身体变动（只有 L0 有）：原文 + 折算后的前后值。
            # 面板把变动直接显示在那一轮原话下面，不再单独列一张变动表。
            "body_text": str(item.get("body_text") or ""),
            "body_delta": str(item.get("body_delta") or ""),
            "memorability": item.get("memorability"),
            "dominant": str(item.get("dominant") or ""),
            "last_recalled_at": item.get("last_recalled_at") or "",
            "active_until": item.get("active_until") or "",
            "recall_count": int(item.get("recall_count") or 0),
            "stability_days": item.get("stability_days"),
        })
        if tier == "L3":
            st = str(item.get("thread_status") or "legacy")
            out["stats"]["l3_status"][st] = out["stats"]["l3_status"].get(st, 0) + 1

    # 每层单独按上限取：任何一层时间老了都不会被别层挤掉
    for tier in ("L0", "L1", "L2", "L3", "L4"):
        got = cmem_get(f"/memories?tier={tier}&limit={per_tier}")
        for item in (got or {}).get("items") or []:
            add(item)

    persona = cmem_get("/persona")
    out["persona_chars"] = int((persona.get("chars") or {}).get("constitution") or 0)
    counts = data.get("counts") or {}
    if counts:
        out["stats"]["tiers"] = {str(k): int(v) for k, v in counts.items()}
    return out


def guests_payload() -> dict:
    data = cmem_get("/profiles") or {}
    profiles = data.get("profiles") or []
    config = read_json(BOT / "config.json") or {}
    owners = {str(uid) for uid in (config.get("allowed_users") or [])}
    out = []
    for profile in profiles[:80]:
        uid = str(profile.get("user_id") or "")
        if uid in owners:
            continue
        score = 0
        if uid:
            aff = cmem_get("/affinity?user=" + uid)
            score = aff.get("score") or 0
        out.append({
            "user_id": uid,
            "name": str(profile.get("name") or ""),
            "msg_count": int(profile.get("msg_count") or 0),
            "profile": str(profile.get("profile") or ""),
            "manual_profile": str(profile.get("manual_profile") or ""),
            "affinity": float(score or 0),
            "updated": profile.get("updated_at") or 0,
        })
    out.sort(key=lambda item: (item["affinity"], item["msg_count"]), reverse=True)
    return {"profiles": out, "admins": data.get("admins") or []}


def notebook_payload() -> dict:
    # 小本子需要 id 才能点“结束”，不带 id 的 /threads/open 留给模型工具
    data = cmem_get("/memories?tier=L3&limit=200") or {}
    open_threads = []
    for item in data.get("items") or []:
        if str(item.get("thread_status") or "") != "open":
            continue
        open_threads.append({
            "id": item.get("id"),
            "title": str(item.get("thread_title") or ""),
            "status": "open",
            "last_seen_at": item.get("thread_last_seen_at") or item.get("ts") or 0,
        })
    open_threads.sort(key=lambda x: float(x.get("last_seen_at") or 0), reverse=True)
    return {
        "notes": cmem_get("/notes") or [],
        "diary": cmem_get("/diary") or [],
        "open_threads": open_threads[:8],
    }


def set_thread_status(thread_id, status: str) -> dict:
    """面板手动改 L3 状态。"""
    try:
        mid = int(thread_id)
    except Exception:
        return {"ok": False, "error": "invalid id"}
    if mid <= 0:
        return {"ok": False, "error": "invalid id"}
    st = str(status or "").strip().lower()
    if st not in ("open", "dormant", "closed", "standalone"):
        return {"ok": False, "error": "状态只能是 open/dormant/closed/standalone"}
    return cmem_post("/threads/status", {"id": mid, "status": st})


def close_thread(thread_id) -> dict:
    try:
        mid = int(thread_id)
    except Exception:
        return {"ok": False, "error": "invalid id"}
    if mid <= 0:
        return {"ok": False, "error": "invalid id"}
    return cmem_post("/threads/close", {"id": mid})


def delete_memory(mem_id) -> dict:
    """删一条记忆。服务端 /forget 会连带清索引和依赖边。

    面板上的「删」是硬删 —— 没有回收站。所以调用方要确认过再调。
    """
    try:
        mid = int(mem_id)
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "id 不合法"}
    if mid <= 0:
        return {"ok": False, "error": "id 不合法"}
    out = cmem_post("/forget/" + str(mid), {})
    if not out:
        return {"ok": False, "error": "服务端没响应"}
    return {"ok": True, "id": mid, **out}


def l0_candidates_payload(limit: int = 50) -> dict:
    """被门控拒掉的 L0 候选。面板上人工确认用。"""
    path = HOME / "remembers-data" / "l0-candidates.jsonl"
    if not path.exists():
        return {"items": [], "count": 0}
    items = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            at = int(r.get("at") or 0)
            items.append({
                "at": at,
                "time": time.strftime("%m-%d %H:%M:%S", time.localtime(at)) if at else "",
                "session": str(r.get("session") or ""),
                "scope": str(r.get("scope") or ""),
                "user": str(r.get("user") or ""),
                "assistant": str(r.get("assistant") or ""),
                "reason": str(r.get("reason") or ""),
                "score": r.get("score"),
                "threshold": r.get("threshold"),
            })
    except OSError:
        return {"items": [], "count": 0}
    items.sort(key=lambda x: x["at"], reverse=True)
    return {"items": items[:max(1, min(limit, 200))], "count": len(items)}


def l0_candidate_keep(at: int) -> dict:
    """把一条候选收进记忆。

    先看库里有没有同一轮的「半条」（同样 scope、user 文本相同、没有「我：」）——
    有就更新它补上她的回复，避免留一条半截对话 + 一条完整的重复。
    """
    path = HOME / "remembers-data" / "l0-candidates.jsonl"
    if not path.exists():
        return {"ok": False, "error": "没有候选文件"}
    row = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if int(r.get("at") or 0) == int(at):
            row = r
            break
    if row is None:
        return {"ok": False, "error": "这条候选不在了"}

    user = str(row.get("user") or "").strip()
    assistant = str(row.get("assistant") or "").strip()
    merged = "\n".join(p for p in (
        f"主人：{user}" if user else "",
        f"我：{assistant}" if assistant else "",
    ) if p)
    if not merged:
        return {"ok": False, "error": "这条候选是空的"}

    # 找半条：走服务端 /search（参数名是 q / tier / top_k，不是 tiers / limit）
    half_id = 0
    if user:
        try:
            probe = user[:40]
            from urllib.parse import quote as _q
            qs = (f"q={_q('主人：' + probe)}&tier=L0&top_k=8&min_fused=0.2")
            found = cmem_get(f"/search?{qs}") or {}
            hits = found.get("items") or found.get("hits") or []
            for h in hits:
                text = str(h.get("text") or "")
                hid = int(h.get("id") or 0)
                # 「我：」= 她说过的话；「（自己刷到的）」= 她自己的活动记录。
                # 两种都不算「只有主人的那半条」。
                if not hid or "我：" in text or text.startswith("（自己刷到的）"):
                    continue
                if probe and probe in text:
                    half_id = hid
                    break
        except Exception:  # noqa: BLE001
            half_id = 0

    if half_id:
        out = cmem_post("/memories/update_text", {"id": half_id, "text": merged})
        if not out or not out.get("ok"):
            return {"ok": False, "error": "补全半条失败"}
        l0_candidates_drop(at)
        return {"ok": True, "mode": "filled", "id": half_id}

    out = cmem_post("/ingest", {
        "text": merged, "tier": "L0",
        "tags": ["raw", f"session:{row.get('session') or ''}", "manual-keep"],
        "scope": str(row.get("scope") or "global"),
        "embed": True,
    })
    if not out:
        return {"ok": False, "error": "服务端没响应"}
    l0_candidates_drop(at)
    return {"ok": True, "mode": "created", "id": out.get("id")}


def l0_candidates_drop(at: int) -> dict:
    """从候选里删一条。

    直接在面板这边操作文件，不 import 服务的 l0_candidates 模块 ——
    那个在 service/ 下，面板的 sys.path 里没有它（之前就这么报过
    ModuleNotFoundError）。文件格式简单，两边各读写一次就行。
    """
    path = HOME / "remembers-data" / "l0-candidates.jsonl"
    if not path.exists():
        return {"ok": True, "removed": False}
    kept: list[str] = []
    found = False
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            row = line.strip()
            if not row:
                continue
            try:
                r = json.loads(row)
            except ValueError:
                kept.append(row)
                continue
            if not found and int(r.get("at") or 0) == int(at):
                found = True
                continue
            kept.append(row)
        path.write_text("\n".join(kept) + ("\n" if kept else ""),
                        encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": str(exc)[:120]}
    return {"ok": True, "removed": found}


def update_memory_text(mem_id, text) -> dict:
    try:
        mid = int(mem_id)
    except Exception:
        return {"ok": False, "error": "invalid id"}
    body = str(text or "").strip()
    if mid <= 0 or not body:
        return {"ok": False, "error": "id and text required"}
    return cmem_post("/memories/update_text", {"id": mid, "text": body})


def _render_links(constitution: str) -> str:
    """把 【L3:123】 换成「标题」，面板点得开。

    查不到的就抹掉，不留一串数字在界面上。
    """
    text = str(constitution or "")
    ids = sorted({int(x) for x in re.findall(r"【L3:(\d+)】", text)})
    if not ids:
        return text
    titles: dict[int, str] = {}
    # 关联既能指 L3（事件）也能指 L4（核心事件）
    for tier in ("L3", "L4"):
        try:
            data = cmem_get(f"/memories?tier={tier}&limit=200")
            for item in (data.get("items") or []):
                try:
                    mid = int(item.get("id"))
                except (TypeError, ValueError):
                    continue
                if mid in ids:
                    titles[mid] = str(item.get("thread_title") or "").strip()
        except Exception:  # noqa: BLE001
            continue
    for mid in ids:
        title = titles.get(mid) or ""
        if not title:
            # 查不到标题（迁移过的旧记录）就抹掉，不留「旧事件」这种噪音
            text = text.replace(" 【L3:%d】" % mid, "").replace("【L3:%d】" % mid, "")
        else:
            text = text.replace("【L3:%d】" % mid, f"〔{title}〕")
    return text


SELF_SECTIONS = ("我是谁", "表现", "偏好", "价值取向", "弱点")
# 面板按这两节展示「我和他」那半块。顺序：会变的在前，攒下来的在后。
OTHER_SECTIONS = ("最近关系", "我们之间")   # 已搬去 relationship 表，面板改读那边
RELATIONSHIP_SLOTS = (("recent", "最近关系"), ("bond", "我们之间"))


def _split_constitution(text: str) -> dict[str, str]:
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


def persona_payload() -> dict:
    persona = cmem_get("/persona")
    if not persona:
        return {"text": "(记忆服务未连接)", "sections": {}, "growth": "", "growth_chars": 0,
                "important": [], "proposals": {}, "history": [], "role": "大肥鱼"}
    constitution = str(persona.get("constitution") or "")
    # 面板里把 【L3:123】 换成能点开的标题
    display = _render_links(constitution)
    text = display
    # 面板按「我自己 / 我和他」两大块展示，每块里再分小节
    parts = _split_constitution(display)
    rel_nodes = persona.get("relationship") or {}
    # 三块：我自己 / 我眼中的他 / 关系。
    # 以前是「我自己 / 我和他」两块，「我眼中的他」和关系两节挤在后者里，
    # 再加上前端还留着一段读 recent_relationship 的旧渲染，同一节会显示两遍。
    blocks = {
        "self": [{"title": k, "body": parts.get(k, "")}
                 for k in SELF_SECTIONS if parts.get(k)],
        "him": [{"title": "我眼中的他",
                 "body": str(persona.get("user_profile") or "")}],
        "us": [{"title": label,
                "body": str((rel_nodes.get(slot) or {}).get("text") or "")}
               for slot, label in RELATIONSHIP_SLOTS
               if str((rel_nodes.get(slot) or {}).get("text") or "").strip()],
    }
    # other 保留成「him + us」的合并，给还没改过来的前端用
    blocks["other"] = blocks["him"] + blocks["us"]
    try:
        rel = cmem_get("/state") or {}
        rel = (rel.get("relationship") or {}) if isinstance(rel, dict) else {}
    except Exception:  # noqa: BLE001
        rel = {}
    recent_relationship = {
        "summary": str(rel.get("summary") or ""),
        "date": str(rel.get("date") or ""),
        "updated_at": float(rel.get("updated_at") or 0),
    }
    return {
        "text": text,
        "blocks": blocks,
        "recent_relationship": recent_relationship,
        "role": "大肥鱼",
        "sections": {"identity": display, "style": "", "relationship": ""},
        "important": [],
        "proposals": {},
        "history": [],
        "constitution": constitution,
        "constitution_display": display,
        "user_profile": str(persona.get("user_profile") or ""),
        "identity": str(persona.get("identity") or "大肥鱼"),
        "self_image": str(persona.get("self_image") or ""),
        "chars": persona.get("chars") or {},
    }


def save_core_setting(text: str) -> dict:
    text = str(text or "")
    if len(text) > 15000:
        return {"ok": False, "error": "核心设定最多 15000 字"}
    try:
        data = cmem_post("/persona", {"constitution": text})
        return {"ok": True, "chars": len(text), "constitution": data.get("constitution", text)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def save_persona_field(field: str, text: str) -> dict:
    """手工编辑自我认知 / 用户画像。"""
    field = str(field or "")
    text = str(text or "").strip()
    if field == "self_model":
        return {"ok": False, "error": "自我认知已退场，改用日记"}
    if field == "user_profile":
        if len(text) > 8000:
            return {"ok": False, "error": "用户画像最多 8000 字"}
        try:
            data = cmem_post("/persona/user", {"user_profile": text})
            if data.get("ok") is False:
                return {"ok": False, "error": data.get("error") or "保存失败"}
            return {"ok": True, "field": field, "chars": len(text),
                    "user_profile": text}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "未知字段"}


def sticker_payload() -> dict:
    categories = {}
    user_items = []
    items = []
    meta = read_json(STICKERS / "meta.json") or {}
    meta = {str(k).replace("\\", "/"): v for k, v in meta.items() if isinstance(v, dict)}
    hidden = 0
    if STICKERS.is_dir():
        for folder in sorted(STICKERS.iterdir()):
            if not folder.is_dir():
                continue
            files = [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in {".gif", ".png", ".jpg", ".jpeg", ".webp"}]
            stickers = []
            for f in files:
                rel = str(f.relative_to(STICKERS)).replace("\\", "/")
                if (meta.get(rel) or {}).get("sticker"):
                    stickers.append(f)
                elif f.name.startswith("u_"):
                    hidden += 1
            user = [f for f in stickers if f.name.startswith("u_")]
            if stickers:
                categories[folder.name] = {"total": len(stickers), "user": len(user)}
            for f in stickers:
                rel = str(f.relative_to(STICKERS)).replace("\\", "/")
                if f in user:
                    user_items.append({"file": rel, "category": folder.name, "size": f.stat().st_size})
                items.append({"file": rel, "category": folder.name, "size": f.stat().st_size})
    index = read_json(STICKERS / "index.json") or []
    index_map = {
        str(e.get("file") or "").replace("\\", "/"): e
        for e in index if isinstance(e, dict)
    }
    for item in items:
        entry = index_map.get(item["file"], {})
        item["caption"] = entry.get("caption", "")
        item["label"] = entry.get("label") or ""
        item["identity"] = entry.get("identity") if isinstance(entry.get("identity"), list) else []
        item["action"] = entry.get("action") if isinstance(entry.get("action"), list) else []
        item["expression"] = entry.get("expression") if isinstance(entry.get("expression"), list) else []
        item["generic"] = entry.get("generic") if isinstance(entry.get("generic"), list) else []
        item["meta_status"] = str(entry.get("meta_status") or "pending_review")
        item["meta_source"] = str(entry.get("meta_source") or "")
        item["reviewed_at"] = int(entry.get("reviewed_at") or 0)
        item["usage_count"] = int(entry.get("usage_count") or 0)
    item_map = {item["file"]: item for item in items}
    user_items = [item_map[x["file"]] for x in user_items if x["file"] in item_map]
    items.sort(key=lambda x: (x["category"], str(x.get("label") or x["file"])))
    user_items.sort(key=lambda x: x["file"], reverse=True)
    return {"categories": categories, "items": items[:200], "user_items": user_items[:60], "hidden_images": hidden}


def _sticker_file(rel: str) -> tuple[Path | None, str]:
    raw = str(rel or "").replace("\\", "/").strip()
    if not raw or raw.startswith("/") or ".." in raw.split("/"):
        return None, ""
    candidate = (STICKERS / raw).resolve()
    if STICKERS.resolve() not in candidate.parents or not candidate.is_file():
        return None, ""
    return candidate, raw


def sticker_delete(rel: str) -> dict:
    path, key = _sticker_file(rel)
    if path is None:
        return {"ok": False, "error": "文件不存在或路径不合法"}
    try:
        path.unlink()
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    index = read_json(STICKERS / "index.json") or []
    if isinstance(index, list):
        index = [e for e in index if not (isinstance(e, dict) and str(e.get("file") or "").replace("\\", "/") == key)]
        (STICKERS / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    meta = read_json(STICKERS / "meta.json") or {}
    if isinstance(meta, dict):
        for old in (key, key.replace("/", "\\")):
            meta.pop(old, None)
        (STICKERS / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "file": key}


def sticker_lookup_payload(ref: str) -> dict:
    try:
        return resolve_sticker_ref(str(ref or ""))
    except Exception as exc:  # noqa: BLE001
        return {"found": False, "error": str(exc)}


def sticker_update_semantics(rel: str, label: str = "", identity: list | None = None,
                             action: list | None = None, expression: list | None = None,
                             generic: list | None = None) -> dict:
    path, key = _sticker_file(rel)
    if path is None:
        return {"ok": False, "error": "文件不存在或路径不合法"}
    index = read_json(STICKERS / "index.json") or []
    if not isinstance(index, list):
        index = []
    entry = next((e for e in index if isinstance(e, dict) and str(e.get("file") or "").replace("\\", "/") == key), None)
    if entry is None:
        entry = {"file": key, "category": path.parent.name, "caption": ""}
        index.append(entry)
    entry["label"] = clean_label(label)
    for field, values in (("identity", identity), ("action", action), ("expression", expression), ("generic", generic)):
        entry[field] = clean_facets(values)
    entry["meta_status"] = "reviewed"
    entry["meta_source"] = "panel"
    entry["reviewed_at"] = int(time.time())
    (STICKERS / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "file": key, "label": entry["label"], **{k: entry[k] for k in ("identity", "action", "expression", "generic")}}


def interests_payload() -> dict:
    interests = []
    if AUT_INTERESTS.exists():
        try:
            interests = json.loads(AUT_INTERESTS.read_text(encoding="utf-8")) or []
        except Exception:  # noqa: BLE001
            interests = []
    state = {}
    if AUT_STATE.exists():
        try:
            state = json.loads(AUT_STATE.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            state = {}
    reports = []
    if AUT_OUT.is_dir():
        for item in sorted(AUT_OUT.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:5]:
            reports.append({"name": item.name, "size": item.stat().st_size, "time": int(item.stat().st_mtime)})
    latest = ""
    if reports:
        latest = tail(AUT_OUT / reports[0]["name"], 80)
    return {"interests": interests, "state": state, "reports": reports, "latest": latest}


def bili_feed_payload() -> dict:
    import re

    seen: list[dict] = []
    seen_file = BILI / "seen.md"
    if seen_file.exists():
        for line in seen_file.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r"\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*(BV\w+)\s*\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*(挑了|跳过)\s*\|", line)
            if match:
                seen.append(
                    {
                        "date": match.group(1),
                        "bvid": match.group(2),
                        "title": match.group(3).strip(),
                        "up": match.group(4).strip(),
                        "status": match.group(5),
                        "url": f"https://www.bilibili.com/video/{match.group(2)}",
                    }
                )
    notes: list[dict] = []
    if AUT_OUT.is_dir():
        for report in sorted(AUT_OUT.glob("*.md"), reverse=True):
            text = report.read_text(encoding="utf-8", errors="replace")
            for section in re.split(r"(?m)^## ", text):
                section = section.strip()
                if not section:
                    continue
                head, _, body = section.partition("\n")
                videos = []
                for line in body.splitlines():
                    vm = re.match(r"-\s*(.+?)\s+(https?://\S+|`?BV[0-9A-Za-z]+`?)\s*(?:—\s*(.*))?$", line.strip())
                    if not vm:
                        continue
                    raw_link = vm.group(2).strip("`")
                    url = raw_link if raw_link.startswith("http") else f"https://www.bilibili.com/video/{raw_link}"
                    videos.append({"title": vm.group(1).strip(), "url": url, "why": (vm.group(3) or "").strip()})
                thought = " ".join(line.lstrip("> ").strip() for line in body.splitlines() if line.strip().startswith(">"))
                if videos:
                    notes.append({"head": head.strip(), "videos": videos, "thought": thought})
    interests = []
    if AUT_INTERESTS.exists():
        try:
            interests = json.loads(AUT_INTERESTS.read_text(encoding="utf-8")) or []
        except Exception:  # noqa: BLE001
            interests = []
    activities = []
    data = cmem_get("/activity?kind=bili&limit=50")
    if isinstance(data, list):
        for item in data:
            activities.append({
                "id": item.get("id"),
                "time": item.get("ts") or "",
                "detail": str(item.get("detail") or ""),
                "summary": str(item.get("summary") or ""),
                "thought": str(item.get("thought") or ""),
                "insight": str(item.get("insight") or ""),
                "l3_id": item.get("l3_id"),
                "shared": bool(item.get("shared")),
            })
    return {"seen": seen[:40], "notes": notes[:20], "interests": interests[:10],
            "activities": activities, "login": bili_payload()}


def bili_payload() -> dict:
    cred = BILI / "bili_credential.json"
    logged_in = False
    uid = ""
    if cred.exists():
        try:
            data = json.loads(cred.read_text(encoding="utf-8"))
            logged_in = bool(data.get("sessdata"))
            uid = str(data.get("dedeuserid") or "")
        except Exception:  # noqa: BLE001
            pass
    return {"logged_in": logged_in, "uid": uid, "duty_tail": tail(BILI / "duty.log", 40)}


def qr_status() -> dict:
    out_file = BOT / "bili_login.out"
    state = ""
    if out_file.exists():
        text = out_file.read_text(encoding="utf-8", errors="replace")
        if "LOGIN_DONE" in text:
            state = "登录成功"
        elif "TIMEOUT" in text:
            state = "二维码已过期"
        elif "STATE_SCANNED" in text:
            state = "已扫码，等确认"
        elif "QR_SAVED" in text:
            state = "等待扫码"
    valid = False
    cred = BILI / "bili_credential.json"
    if cred.exists():
        try:
            valid = bool(json.loads(cred.read_text(encoding="utf-8")).get("sessdata"))
        except Exception:  # noqa: BLE001
            valid = False
    qr = QR_FILE
    return {
        "state": state or "未生成",
        "credential": valid,
        "qr_ready": qr.exists(),
        "mtime": int(qr.stat().st_mtime) if qr.exists() else 0,
    }


def alerts_payload() -> list[dict]:
    """系统里需要人看一眼的事。空列表 = 一切正常。

    只报异常，不报正常 —— 常驻的绿条没人看，久了连红条也一起忽略。

    阈值写在这里，前端只管显示。
    """
    out: list[dict] = []

    # ---- L3 归并 ----
    # 单点：05:40 的计划任务没产出，这一天就不归并（跳过而不是兜底，
    # 因为两套写法混着写会让库里的文风掺起来）。所以要能一眼看见漏了没。
    try:
        l3 = cmem_post("/l3/status", {}) or {}
        days = l3.get("days_since_ok")
        fails = int(l3.get("consecutive_fails") or 0)
        if fails >= 1:
            out.append({
                "level": "bad",
                "what": "L3 归并",
                "detail": f"连续失败 {fails} 次；上次成功 {l3.get('last_ok_at') or '未知'}",
                "hint": "L1 便签留 10 天，可以手动补",
            })
        elif days is not None and days > 1.5:
            out.append({
                "level": "warn",
                "what": "L3 归并",
                "detail": f"{days:.1f} 天没有成功归并；上次 {l3.get('last_ok_at') or '未知'}",
                "hint": "检查 05:40 的计划任务有没有产出",
            })
        # 最近哪天跳过了
        for rec in (l3.get("recent") or [])[-2:]:
            if rec.get("last_skipped"):
                out.append({
                    "level": "warn",
                    "what": f"L3 归并 {rec.get('date')}",
                    "detail": f"跳过：{rec.get('last_skipped')}",
                    "hint": "",
                })
    except Exception as exc:  # noqa: BLE001
        out.append({
            "level": "warn", "what": "L3 状态",
            "detail": f"读不到：{str(exc)[:80]}", "hint": "",
        })

    # ---- 桥接心跳 ----
    try:
        h = health()
        age = int(h.get("age") or 0)
        if not h.get("alive"):
            out.append({"level": "bad", "what": "桥接",
                        "detail": "没有心跳文件，进程可能没起",
                        "hint": "面板下方有「重启桥接」"})
        elif age > 120:
            out.append({"level": "bad", "what": "桥接",
                        "detail": f"心跳停在 {age} 秒前",
                        "hint": "进程可能卡住了"})
    except Exception:  # noqa: BLE001
        pass

    # ---- 端口 ----
    try:
        with ThreadPoolExecutor(max_workers=len(PORTS)) as pool:
            port_status = dict(zip(PORTS, pool.map(port_open, PORTS.values())))
        down = [k for k, v in port_status.items() if not v]
        if down:
            out.append({"level": "bad", "what": "端口",
                        "detail": "没在跑：" + "、".join(down),
                        "hint": ""})
    except Exception:  # noqa: BLE001
        pass

    # ---- 四个复盘 ----
    # 它们的错不是「崩了」，是「悄悄少改了几条」：模型给了 op，
    # 但 from 那句在原句里找不到 → 跳过。跑了、也改了东西，
    # 但那几条没生效。所以 missed 非空也要报。
    try:
        runs = cmem_get("/review/runs") or {}
        tasks = runs.get("tasks") or {}
        LABEL = {"profile": "画像复盘", "relationship": "关系复盘",
                 "style": "风格复盘", "review": "人格复盘"}
        for task, row in tasks.items():
            name = LABEL.get(task, task)
            if not row:
                continue
            if not row.get("ok"):
                out.append({
                    "level": "bad",
                    "what": name,
                    "detail": f"上次失败：{row.get('error') or '未知'}",
                    "hint": f"{row.get('age_hours', '?')} 小时前",
                })
                continue
            missed = row.get("missed") or []
            if missed:
                out.append({
                    "level": "warn",
                    "what": name,
                    "detail": f"{len(missed)} 条没对上原句：" + "、".join(
                        str(x)[:40] for x in missed[:3]),
                    "hint": "它想改但找不到那句，这几条没生效",
                })
            if int(row.get("ignored_ops") or 0) > 0:
                out.append({
                    "level": "warn",
                    "what": name,
                    "detail": f"{row.get('ignored_ops')} 条操作格式不对，已丢弃",
                    "hint": "",
                })
            # 不依赖 payload 预计算 —— 自己按 at 算，字段缺了也不会静默失效
            import time as _t
            age = (time.time() - float(row.get("at") or 0)) / 3600
            period = float(row.get("period_hours") or 72)
            if age > period * 2:
                out.append({
                    "level": "warn",
                    "what": name,
                    "detail": f"{age:.0f} 小时没跑了（周期 {period:.0f} 小时）",
                    "hint": "看 scheduler 有没有叫醒它",
                })
    except Exception as exc:  # noqa: BLE001
        out.append({
            "level": "warn", "what": "复盘状态",
            "detail": f"读不到：{str(exc)[:80]}", "hint": "",
        })

    return out


def status_payload() -> dict:
    st = read_json(STATE_FILE)
    bindings = {}
    for key, value in st.items():
        if isinstance(value, dict):
            bindings[key] = {"session": value.get("sid", ""), "seq": value.get("seq", 0)}
        else:
            bindings[key] = {"session": value, "seq": 0}
    body = body_payload()
    with ThreadPoolExecutor(max_workers=len(PORTS)) as pool:
        port_status = dict(zip(PORTS, pool.map(port_open, PORTS.values())))
    return {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "ports": port_status,
        "bridge": health(),
        "bindings": bindings,
        # 原来这里是 mood（L1 抽取的情绪），数据源空了恒显示「—」。
        # 换成身体档位 —— 那个是真的、每轮在变。
        "fatigue_level": body.get("fatigue_level", ""),
        "wake_level": body.get("wake_level", ""),
        "libido_level": body.get("libido_level", ""),
        "body_line": body.get("body_line", ""),
        "activity": body.get("activity", ""),
        "proactive": (proactive_payload() or {}).get("enabled", False),
        "stickers_user": sum(1 for _ in STICKERS.rglob("u_*")) if STICKERS.is_dir() else 0,
        "bili_logged_in": bili_payload()["logged_in"],
        "memory_count": memory_payload()["count"],
        # 需要人看一眼的事；空列表表示一切正常
        "alerts": alerts_payload(),
    }
