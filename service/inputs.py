"""取数原语：单层、原始行、去重排好序。**不渲染**。

取法就这么几种，都挂在同一层上：

    rows(store, "L1", ...)        最近 N 条 / 时间窗 / 按 id / 按标签 / 按状态
    search(store, "L3", query)    相关召回
    batches(store, "L0", ...)     按空闲切批

需要跨层就套一层：

    rows_each(store, ("L1", "L3"), ...)   同一种取法跑多层
    sources(store, rows)                  这些行引用了哪些来源（按 id 取回来）

返回一律是 dict 列表，已去重、已按时间排好。渲染交给 render.py，
配方只负责「选原语 → 给参数 → 调渲染」。
"""
from __future__ import annotations

import json
import os
import re
import time

from render import (cut_lines, render_batches, render_diary, render_diary_row,
                    render_evidence, render_l0_recent, render_memory_line,
                    render_persona, strip_persona_links)


# ---------------------------------------------------------------------------
# 单层取数
# ---------------------------------------------------------------------------

def _fetch(store, sql: str, args: list) -> list[dict]:
    try:
        return [dict(r) for r in store.conn.execute(sql, args).fetchall()]
    except Exception:  # noqa: BLE001
        return []


def _dedupe(rows: list[dict]) -> list[dict]:
    seen: set = set()
    out: list[dict] = []
    for row in rows:
        mid = row.get("id")
        if mid in seen:
            continue
        seen.add(mid)
        out.append(row)
    return out


def rows(store, tier: str, *, limit: int = 50, order: str = "desc",
         since: float | None = None, until: float | None = None,
         scope: str = "", session_id: str = "",
         tags: list[str] | None = None, exclude_tags: list[str] | None = None,
         statuses: list[str] | None = None, ids: list[int] | None = None,
         include_stale: bool = True) -> list[dict]:
    """某一层按条件取行。最近 N 条 / 时间窗 / 按 id / 按标签 / 按状态都走这里。"""
    sql = ["SELECT * FROM memory WHERE tier=?"]
    args: list = [str(tier or "").upper()]

    if ids is not None:
        want = [int(x) for x in ids if str(x).strip().lstrip("-").isdigit()]
        if not want:
            return []
        sql.append(f"AND id IN ({','.join('?' for _ in want)})")
        args.extend(want)

    if session_id:
        sql.append("AND tags LIKE ?")
        args.append(f"%session:{session_id}%")
    elif scope:
        sql.append("AND (scope=? OR scope='global')")
        args.append(scope)

    if since is not None:
        sql.append("AND ts>=?")
        args.append(float(since))
    if until is not None:
        sql.append("AND ts<?")
        args.append(float(until))

    for tag in tags or []:
        sql.append("AND tags LIKE ?")
        args.append(f"%{tag}%")
    for tag in exclude_tags or []:
        sql.append("AND tags NOT LIKE ?")
        args.append(f"%{tag}%")

    if statuses:
        marks = ",".join("?" for _ in statuses)
        sql.append(f"AND thread_status IN ({marks})")
        args.extend(list(statuses))

    if not include_stale:
        sql.append("AND stale_at IS NULL")

    sql.append("ORDER BY ts " + ("ASC" if str(order).lower() == "asc" else "DESC"))
    sql.append("LIMIT ?")
    args.append(max(1, int(limit)))
    return _dedupe(_fetch(store, " ".join(sql), args))


def rows_each(store, tiers, **kw) -> dict[str, list[dict]]:
    """同一种取法跑多层，每层各自套自己的上限。

    limits 用 {"L1": 50, "L3": 30}；不传就都用 limit。
    """
    limits = kw.pop("limits", None) or {}
    out: dict[str, list[dict]] = {}
    for tier in tiers:
        body = dict(kw)
        body["limit"] = int(limits.get(tier, kw.get("limit", 50)))
        out[str(tier).upper()] = rows(store, tier, **body)
    return out


def search(store, tier: str, query: str, *, top_k: int = 6, scope: str = "",
           before_ts: float | None = None, embedder=None,
           min_fused: float = 0.3) -> list[dict]:
    """某一层里按 query 召回，返回带 score 的行。"""
    query = str(query or "").strip()
    if not query:
        return []
    qvec = None
    if embedder is not None and getattr(embedder, "enabled", False):
        try:
            qvec = embedder.embed_one(query)
        except Exception:  # noqa: BLE001
            qvec = None
    hits = store.search(
        query=query, query_vec=qvec, top_k=max(1, int(top_k)),
        tiers=[str(tier or "").upper()],
        scopes=[scope, "global"] if scope else None,
        before_ts=before_ts, min_fused=min_fused,
    )
    out: list[dict] = []
    for hit in hits or []:
        row = {"id": int(hit.id), "tier": str(hit.tier), "text": str(hit.text),
               "ts": float(hit.ts), "score": float(getattr(hit, "score", 0.0) or 0.0)}
        full = rows(store, row["tier"], ids=[row["id"]], limit=1)
        if full:
            full[0]["score"] = row["score"]
            out.append(full[0])
    return _dedupe(out)


def batches(store, tier: str, *, idle_seconds: float = 300, want: int = 2,
            **kw) -> list[list[dict]]:
    """按空闲间隔把某一层的行切成批，取最近 want 批（旧的在前）。"""
    flat = rows(store, tier, **kw)
    out: list[list[dict]] = []
    cur: list[dict] = []
    prev = None
    for row in flat:
        ts = float(row.get("ts") or 0)
        if prev is not None and prev - ts > max(60.0, float(idle_seconds)):
            if cur:
                out.append(cur)
            cur = []
            if len(out) >= max(1, int(want)):
                break
        cur.append(row)
        prev = ts
    if cur and len(out) < max(1, int(want)):
        out.append(cur)
    # rows() 给的是新→旧，所以每批内部也是新→旧；外层同样。
    # 两头都翻一次才是「按时间从早到晚」。
    # 之前只翻了外层，于是回灌出来是 22:27、22:26、23:27、23:25 这种乱序。
    return [list(reversed(batch)) for batch in reversed(out)]


def linked_originals(store, items, *, limit: int = 40) -> list[dict]:
    """顺着 memory_links 把这些行的来源 L0 取回来。

    为什么不用 source_ids：L1/L3 写入时那张表基本是空的（L3 一直是 None），
    真正的层级关系存在 memory_links 里，derived_from 边。

    取法按「显示的先后」挑，不是按时间挑最早的 —— 原来一句
    ORDER BY m.ts ASC LIMIT ? 会把最老的几十条原话捡回来，
    和上面摆着的事件完全对不上。现在的素材一次只能带四五十条，
    那就该优先带前面那些事件的原话。
    """
    ids: list[int] = []
    order: dict[int, int] = {}
    for idx, item in enumerate(items or []):
        try:
            mid = int(item.get("id") or 0)
        except (TypeError, ValueError):
            mid = 0
        if mid and mid not in order:
            order[mid] = idx
            ids.append(mid)
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    try:
        rows = store.conn.execute(
            "SELECT DISTINCT l.child_id AS cid, m.* FROM memory_links l "
            "JOIN memory m ON m.id = l.parent_id "
            f"WHERE l.child_id IN ({marks}) AND m.tier = 'L0'",
            ids).fetchall()
    except Exception:  # noqa: BLE001
        return []
    seen: set[int] = set()
    picked: list[tuple[int, float, dict]] = []
    for row in rows:
        pid = int(row["id"])
        if pid in seen:
            continue
        seen.add(pid)
        picked.append((order.get(int(row["cid"]), 999), float(row["ts"] or 0),
                       {k: row[k] for k in row.keys()}))
    picked.sort(key=lambda x: (x[0], x[1]))
    return [item for _, _, item in picked[:max(1, int(limit))]]


def sources(store, items, *, limit: int = 60) -> list[dict]:
    """这些行引用了哪些来源。给 L3 就能取回它的 L1/L0。

    其实就是「按一批 id 取」，跨层。
    """
    ids: set[int] = set()
    for item in items or []:
        try:
            ids.update(int(x) for x in json.loads(item.get("source_ids") or "[]"))
        except Exception:  # noqa: BLE001
            continue
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    found = _fetch(store,
                   f"SELECT * FROM memory WHERE id IN ({marks}) ORDER BY ts ASC LIMIT ?",
                   [*ids, max(1, int(limit))])
    return _dedupe(found)


def diary_days(store, *, days: int = 7, before_date: str | None = None) -> list[dict]:
    """最近几天的日记，旧的在前。"""
    fetched = store.diary_list(max(1, int(days)) + 3)
    rows_out = [r for r in fetched if str(r.get("date") or "")]
    if before_date:
        rows_out = [r for r in rows_out if str(r.get("date")) < str(before_date)]
    return list(reversed(rows_out[:max(1, int(days))]))


# ---------------------------------------------------------------------------
# 人格
# ---------------------------------------------------------------------------

def persona_raw(store) -> tuple[str, str]:
    """核心设定 + 用户画像。

    画像不在 get_persona() 的返回里，要单独读 —— 之前取错源，画像一直是空串。
    """
    data = store.get_persona()
    return (str(data.get("constitution") or ""),
            str(store.get_user_profile() or ""))


def expand_persona_links(store, constitution: str) -> str:
    """把 【L3:123】 展开成「标题 · 状态 + 正文 + 当时的话」，给复盘看。"""
    import re as _re

    text = str(constitution or "")
    ids = sorted({int(x) for x in _re.findall(r"【L3:(\d+)】", text)})
    if not ids:
        return text

    found = _fetch(store,
                   f"SELECT * FROM memory WHERE tier IN ('L3','L4') "
                   f"AND id IN ({','.join('?' for _ in ids)})", list(ids))
    info = {int(r["id"]): r for r in found}
    quotes: dict[int, list[str]] = {}
    for src in sources(store, found):
        for mid, row in info.items():
            try:
                mine = [int(x) for x in json.loads(row.get("source_ids") or "[]")]
            except Exception:  # noqa: BLE001
                continue
            if int(src["id"]) in mine:
                quotes.setdefault(mid, []).append(str(src.get("text") or "")[:200])

    for mid in ids:
        token = f"【L3:{mid}】"
        row = info.get(mid)
        if row is None:
            text = text.replace(" " + token, "").replace(token, "")
            continue
        title = str(row.get("thread_title") or "").strip() or "（无标题）"
        status = str(row.get("thread_status") or "").strip() or "?"
        body = str(row.get("summary") or row.get("text") or "").strip().replace("\n", " ")[:200]
        lines = [f"〔{title} · {status}〕{body}"]
        got = quotes.get(mid) or []
        if got:
            lines.append("当时的话：" + " / ".join(got[:3]))
        text = text.replace(token, "\n    ".join(lines))
    return text


def persona_block(store, *, expand: bool = False) -> dict[str, str]:
    """人格三个视图：原文、拼接好的文本、展开来源的版本。

    关系两节从 relationship 表单独取，拼在人格后面 —— 它们不算人格，
    但说话时要看得到。
    """
    constitution, profile = persona_raw(store)
    expanded = expand_persona_links(store, constitution) if expand else constitution
    try:
        relationships = store.get_relationships()
    except Exception:  # noqa: BLE001
        relationships = {}
    return {
        "constitution": expanded,
        "profile": profile,
        "relationship": relationships,
        "persona": render_persona(
            strip_persona_links(expanded) if not expand else expanded, profile,
            relationships),
    }


# ---------------------------------------------------------------------------
# 配方
# ---------------------------------------------------------------------------

# 默认值：config.json 的 budget 段会覆盖这里。改预算去改配置，不用动代码。
FALLBACK_LIMITS = {
    "evidence":  {"L1": 15, "L3": 10, "recent": 0, "quotes": False, "max_chars": 8000},
    "diary":     {"L1": 40, "L3": 5, "recent": 0, "quotes": False, "max_chars": 8000},
    "review":    {"L1": 300, "L3": 200, "recent": 30, "quotes": False, "max_chars": 24000},
    "style":     {"L1": 30, "L3": 20, "recent": 60, "quotes": True, "max_chars": 12000},
    "profile":   {"L1": 90, "L3": 50, "recent": 20, "quotes": False, "max_chars": 18000},
    "relationship": {"L1": 30, "L3": 20, "recent": 80, "quotes": False, "max_chars": 10000},
}


def _load_budget() -> dict:
    """从 config.json 读 budget 段（只读）。"""
    path = os.environ.get("CMEM_MAIN_CONFIG") or ""
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:  # noqa: BLE001
        return {}
    node = data.get("budget") if isinstance(data, dict) else None
    return node if isinstance(node, dict) else {}


_BUDGET_CACHE: dict | None = None


def _configured(name: str) -> dict:
    """config.json 的 budget.<name>；读不到就用代码里的兜底。"""
    global _BUDGET_CACHE
    if _BUDGET_CACHE is None:
        _BUDGET_CACHE = _load_budget()
    got = _BUDGET_CACHE.get(name)
    return dict(got) if isinstance(got, dict) else {}


def _limits(name: str, body: dict) -> dict:
    """代码兜底 → 配置文件 → 调用方 body，后者覆盖前者。"""
    merged = dict(FALLBACK_LIMITS.get(name) or {})
    merged.update(_configured(name))
    given = body.get("limits")
    if isinstance(given, dict):
        for k, v in given.items():
            key = str(k)
            if key in ("quotes",):
                merged[key] = bool(v)
            elif key == "max_chars":
                merged[key] = int(v)
            elif key == "target":
                # 不是数字：him / me / us，按事件主体筛
                merged[key] = str(v or "").strip().lower()
            else:
                merged[key.upper() if len(key) <= 2 else key] = int(v)
    for key in ("quotes", "max_chars"):
        if key in body and key not in (given or {}):
            merged[key] = body[key]
    return merged


def _evidence_blocks(store, body: dict, limits: dict) -> tuple[str, list[str]]:
    """L1/L3 各取一批，按需带上它们引用的原话。返回（渲染文本, refs）。"""
    tiers = [t for t in ("L1", "L3") if limits.get(t)]
    picked = rows_each(store, tiers, limits=limits,
                       scope=str(body.get("scope") or ""),
                       since=body.get("since") or None,
                       until=body.get("until") or None)
    items: list[dict] = []
    for tier in ("L3", "L1"):
        items.extend(picked.get(tier) or [])

    # 被这次选中的 L3 吸收过的便签：索引行不重复显示，
    # 但原话照样从它身上取（L3 只链到便签，不直接链原话）。
    display_items = items
    l3_ids = [int(it["id"]) for it in items
              if str(it.get("tier")) == "L3" and it.get("id")]
    if l3_ids:
        try:
            marks = ",".join("?" for _ in l3_ids)
            covered = {int(r[0]) for r in store.conn.execute(
                f"SELECT parent_id FROM memory_links WHERE child_id IN ({marks}) "
                f"AND relation='derived_from'", l3_ids)}
        except Exception:  # noqa: BLE001
            covered = set()
        if covered:
            display_items = [
                it for it in items
                if not (str(it.get("tier")) == "L1" and int(it.get("id") or 0) in covered)
            ]
    # 按「这件事关于谁」筛：画像只要 him、人格复盘只要 me、关系复盘只要 us。
    # 判据是事件的主体，标签靠 insight_target（归并时由模型打）。
    target = str(limits.get("target") or "").strip().lower()
    if target:
        def _is_target(item) -> bool:
            raw = str(item.get("insight_target") or "")
            keys = {x.strip() for x in raw.replace("，", ",").split(",") if x.strip()}
            return target in keys

        display_items = [it for it in display_items
                         if str(it.get("tier")) != "L3" or _is_target(it)]

    quotes = bool(limits.get("quotes"))
    # 原话从「要显示的那些行」顺着边取：事件已经直连它的原话（role=quote），
    # 没被事件收走的便签自己也有原话边。被收走的便签不再参与 ——
    # 它们的原话已经在那条事件下面了，再取一遍只是重复。
    sources_rows = []
    if quotes:
        sources_rows = linked_originals(
            store, display_items, limit=int(limits.get("L0") or 50))
    refs = [f"{r['tier']}:{r['id']}" for r in items][:8]
    refs += [f"L0:{r['id']}" for r in sources_rows][:4]
    return render_evidence(display_items, sources_rows or None,
                           max_chars=int(limits.get("max_chars") or 16000)), refs[:8]


def recipe_evidence(store, body: dict, embedder=None) -> dict:
    text, refs = _evidence_blocks(store, body, _limits("evidence", body))
    return {"ok": True, "blocks": {"evidence": text, "memories": text},
            "text": text, "refs": refs}


def _persona_with_evidence(store, body: dict, name: str, *, expand: bool) -> dict:
    limits = _limits(name, body)
    blocks = persona_block(store, expand=expand)
    text, refs = _evidence_blocks(store, body, limits)
    blocks["evidence"] = text
    blocks["memories"] = text
    if limits.get("recent"):
        blocks["recent"] = render_l0_recent(rows(
            store, "L0", scope=str(body.get("scope") or ""),
            session_id=str(body.get("session_id") or ""),
            limit=int(limits["recent"]),
            exclude_tags=['"bili"']))
    return {"blocks": blocks, "refs": refs}


def _finish(payload: dict) -> dict:
    """拼 text 时按内容去重：constitution/profile 已经在 persona 里了。"""
    blocks = payload.get("blocks") or {}
    # persona 已经把 constitution/profile 包含进去了，拼正文时跳过这两块
    skip = {"constitution", "profile"} if blocks.get("persona") else set()
    seen: set[str] = set()
    parts: list[str] = []
    for key, value in blocks.items():
        if key in skip:
            continue
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        parts.append(text)
    return {"ok": True, "blocks": blocks, "refs": payload.get("refs") or [],
            "text": "\n\n".join(parts)}


def recipe_review(store, body: dict, embedder=None) -> dict:
    # 不再带日记。日记停写之后，这一段只会反复读同一批旧内容；
    # 而且它和 L3 是同一批事件的两种篇幅（11-15 那天 7 段里 6 段能和 L3 对上）。
    payload = _persona_with_evidence(store, body, "review", expand=True)
    return _finish(payload)


def recipe_style(store, body: dict, embedder=None) -> dict:
    """风格复盘的素材。

    不用 L1/L3 当背景 —— 那块 1.2 万字讲的是「发生过什么事」，
    而判断「她打算怎么说话」要看原话。改成两块：

        窗口      meta.style_review_at 以来（上次复盘的这三天）
        锚点      这段时间里标了 behavior_relevant 的 L3，链出它的 L0 摘要
                  放最前面，模型看到就知道去哪几段找，再看全量
    """
    import time as _time

    payload = _persona_with_evidence(store, body, "style", expand=False)
    blocks = payload["blocks"]
    # 共享构建器顺手带的 L1/L3 证据块这里用不上（风格看原话，不看提炼过的摘要）。
    # 留着就是白发一次检索、白占内存，也会让 block 清单骗人 —— 收掉。
    blocks.pop("evidence", None)
    blocks.pop("memories", None)

    # 当前风格段（constitution 里 <!-- style:begin --> 到 end 之间）
    blocks["style"] = _style_block(str(blocks.get("constitution") or ""))

    # 窗口：上次跑到现在。第一次跑（没游标）退 3 天。
    now = _time.time()
    since = float(body.get("since") or 0) or store.meta_get_float("style.last_run", 0.0)
    if not since:
        since = now - 3 * 86400
    scope = str(body.get("scope") or "")
    until = float(body.get("until") or 0) or now

    # 这几天全部原话。三天也就两万来字，花钱有限，采样会漏掉表态。
    quotes = rows(store, "L0", since=since, until=until, scope=scope,
                  order="asc", limit=int(body.get("l0_limit") or 400),
                  exclude_tags=['"bili"'])
    blocks["recent"] = render_l0_recent(quotes)

    # 锚点：标了 behavior_relevant 的事件，把它链到的 L0 摘句带出来
    blocks["anchors"] = _behavior_anchors(store, since, until, scope)
    return _finish(payload)


def _behavior_anchors(store, since: float, until: float, scope: str) -> str:
    """这段时间里和「说话方式」有关的事件，每条带几句原话。"""
    try:
        hit = store.conn.execute(
            "SELECT id, thread_title, summary, text FROM memory "
            "WHERE tier='L3' AND behavior_relevant=1 AND ts>=? AND ts<? "
            "ORDER BY ts DESC LIMIT 12",
            (float(since), float(until)),
        ).fetchall()
    except Exception:  # noqa: BLE001
        return ""

    out: list[str] = []
    for row in hit:
        title = str(row["thread_title"] or "").strip()
        body = str(row["summary"] or row["text"] or "").strip()
        if not title and not body:
            continue
        head = f"- 「{title}」" if title else "- "
        out.append(head + body[:400])
        # 只摘 2 句原话，多了会把注意力从全量那部分拽回来
        try:
            quotes = store.conn.execute(
                "SELECT m.text FROM memory_links l JOIN memory m ON m.id=l.parent_id "
                "WHERE l.child_id=? AND m.tier='L0' ORDER BY m.ts ASC LIMIT 2",
                (int(row["id"]),),
            ).fetchall()
        except Exception:  # noqa: BLE001
            quotes = []
        for q in quotes:
            line = str(q["text"] or "").replace("\n", " ").strip()
            if line:
                out.append("    原话：" + line[:200])
    return "\n".join(out)



def _style_block(constitution: str) -> str:
    """从核心设定里取出风格段。没有标记就返回空。"""
    import re
    match = re.search(r"<!-- style:begin -->(.*?)<!-- style:end -->",
                      constitution or "", re.S)
    return match.group(1).strip() if match else ""


def recipe_profile(store, body: dict, embedder=None) -> dict:
    return _finish(_persona_with_evidence(store, body, "profile", expand=False))


def recipe_relationship(store, body: dict, embedder=None) -> dict:
    """关系复盘的素材：人格（含关系两节）+ 按「关于谁」分好的事件 + 便签 + 原话。

    名字原来是 important —— 那时候它喂的是「重要的事」那条线。
    那条线改成关系复盘之后，预算键和配方名一起改了，
    不然 config 里的 budget.relationship 找不到人读。

    事件按 insight_target 分成两块：含 us 的写「我们之间」，其余写「他自己」。
    不分开的话，复盘只能写「聊了什么事」，写不出「他这两天是什么样」。
    """
    payload = _persona_with_evidence(store, body, "relationship", expand=False)
    blocks = payload.get("blocks") or {}
    evidence = str(blocks.pop("evidence", "") or "").strip()
    blocks.pop("memories", None)
    # 上游已经按 target=us 筛过事件，这里不用再分「关于他」和「关于我们」。
    if evidence:
        blocks["about_us"] = evidence
    payload["blocks"] = blocks
    return _finish(payload)


def recipe_diary(store, body: dict, embedder=None) -> dict:
    """昨天的日记素材：人格 + 昨天的便签 + 相关的旧事 + 前几天的日记。"""
    import datetime as _dt

    day = None
    target = str(body.get("date") or "").strip()
    if target:
        try:
            day = _dt.date.fromisoformat(target)
        except ValueError:
            day = None
    if day is None:
        day = _dt.date.today() - _dt.timedelta(days=1)
    start = _dt.datetime.combine(day, _dt.time.min).timestamp()
    end = start + 86400
    limits = _limits("diary", body)
    scope = str(body.get("scope") or "")

    blocks = persona_block(store, expand=False)

    # 昨天记下的便签：情绪只做附注
    notes = rows(store, "L1", since=start, until=end, scope=scope, order="asc",
                 limit=int(limits.get("L1") or 40))
    lines = []
    for row in notes:
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        # 情绪标签一个词，给日记当提示；正文里那句情绪照旧才是主体
        label = str(row.get("emotion_label") or "").strip()
        lines.append(f"- （{label}）{text}" if label else f"- {text}")
    blocks["notes"] = "\n".join(lines)

    # 相关旧事：拿昨天最后几条便签去召回，再取它们的来源
    query = " ".join(str(r.get("text") or "") for r in notes[-5:])[:400]
    hits = search(store, "L3", query, top_k=int(limits.get("L3") or 5),
                  scope=scope, before_ts=start, embedder=embedder)
    lines = [render_memory_line(h) for h in hits[:int(limits.get("L3") or 5)]]
    blocks["memories"] = "\n".join(x for x in lines if x)

    blocks["prev_diary"] = render_diary(
        diary_days(store, days=int(body.get("diary_days") or 7),
                   before_date=day.isoformat()))

    text = "\n\n".join(v for v in blocks.values() if v)
    return {"ok": True, "date": day.isoformat(), "blocks": blocks, "text": text}


TIER_ORDER = {"L3": 0, "L4": 0, "L2": 1, "L1": 2, "L0": 3}
_TIERS = {"L0", "L1", "L2", "L3", "L4"}
RECALL_HEADER = ("以下是你记得的事（不是刚听到的话）。\n"
                 "用第一人称理解；主人就是主人，不要把他/她的事说成你自己的。\n"
                 "记忆是背景，不是事实数据库。如果和现在听到的对不上，以现在听到的为准，\n"
                 "自然地按新信息更新，不要拿记忆跟主人争。")
RECENT_HEADER = "以下是最近的对话原话（按时间从早到晚）："


def _l3_quotes(store, l3_id: int, l3_text: str = "", *,
               max_lines: int = 3, max_chars: int = 240) -> list[str]:
    """取一条 L3 底下最值得看的几句原话。

    挑法不是「取前几条」——那些常常是开场寒暄。也不是「首尾 + 最长」——
    实测那样会挑到收尾的「结束了，抱着你躺着」，而叙事里最重的
    「害羞不是不敢，是不好意思」挑不到。

    真正该挑的是「被这条叙事采纳过的原话」：把那句原话切成人话片段，
    看有多少片段出现在 L3 正文里。命中多的说明 L3 就是靠它写的，
    附上去她才能想起当时怎么说出口的。

    兜底（一句都没命中）：她说的最长那句 + 第一条，保证不为空。
    """
    try:
        rows = store.conn.execute(
            "SELECT m.text AS text, m.ts AS ts "
            "FROM memory_links l JOIN memory m ON m.id = l.parent_id "
            "WHERE l.child_id = ? AND m.tier = 'L0' ORDER BY m.ts",
            (int(l3_id),),
        ).fetchall()
    except Exception:  # noqa: BLE001
        return []
    if not rows:
        return []

    def one(raw) -> str:
        return " ".join(str(raw or "").split())

    body = one(l3_text)

    def score(raw: str) -> int:
        """这句原话有多少片段被写进了叙事。"""
        if not body:
            return 0
        # 按标点切片段，只留 4 字以上的 —— 太短的（「嗯」「好」）到处都命中
        parts = [p for p in re.split(r"[，。！？；、,.!?;\s]+", raw) if len(p) >= 4]
        return sum(1 for p in parts if p in body)

    scored = []
    for r in rows:
        t = one(r["text"])
        if t:
            scored.append((score(t), len(t), t))

    picked: list[str] = []
    seen: set[str] = set()

    def take(t: str) -> None:
        if not t or t in seen or len(picked) >= max_lines:
            return
        seen.add(t)
        picked.append(t)

    # 一、按「被叙事采纳的程度」挑
    for sc, _ln, t in sorted(scored, key=lambda x: (-x[0], -x[1])):
        if sc <= 0:
            break
        take(t)

    # 二、兜底：她说的最长那句 + 第一条
    if not picked:
        mine = [t[2:].strip() for _sc, _ln, t in scored if t.startswith("我：")]
        if mine:
            take(max(mine, key=len))
        take(scored[0][2])

    # 三、压字数
    out: list[str] = []
    used = 0
    for t in picked:
        room = max_chars - used
        if room <= 20:
            break
        out.append(t[:room])
        used += min(len(t), room)
    return out


def recipe_recall(store, body: dict, embedder=None) -> dict:
    """对话/主动说用的召回。

    跨层一次检索，再按层配额截断；
    没有 query 时退回「各层最近几条」。命中 L1/L2/L3 要记一次 recall。
    """
    # ---- 层级与配额 ----
    tiers = body.get("tiers")
    limits: dict[str, int] = {}
    if isinstance(tiers, dict):
        limits = {str(k).upper(): int(v) for k, v in tiers.items()}
        tiers = list(limits)
    elif isinstance(tiers, list):
        tiers = [str(t).upper() for t in tiers]
        each = max(1, int(body.get("limit") or 40))
        limits = {t: each for t in tiers}
    else:
        tiers = ["L1", "L3"]
        limits = {"L1": 80, "L3": 40}
    if isinstance(body.get("limits"), dict):
        limits.update({str(k).upper(): int(v) for k, v in body["limits"].items()})
    tiers = [t for t in tiers if t in _TIERS]
    if not tiers:
        return {"ok": True, "blocks": {"recall": ""}, "text": "", "count": 0, "counts": {}}

    max_chars = max(500, min(30000, int(body.get("max_chars") or 16000)))
    scope = str(body.get("scope") or "")
    session_id = str(body.get("session_id") or "")
    purpose = str(body.get("purpose") or "review")
    query = str(body.get("query") or "").strip()
    focus = str(body.get("focus") or "").strip()

    # ---- 取行 ----
    items: list[dict] = []
    if query or focus:
        qvec = None
        if embedder is not None and getattr(embedder, "enabled", False) and body.get("embed_query", True):
            try:
                qvec = embedder.embed_one(query or focus)
            except Exception:  # noqa: BLE001
                qvec = None
        hits = store.search(
            query=query, query_vec=qvec,
            top_k=max(1, min(40, int(body.get("top_k") or sum(limits.values()) or 8))),
            tiers=tiers, focus=focus or None,
            scopes=body.get("scopes") or ([scope, "global"] if scope else None),
            before_ts=body.get("before_ts"),
        )
        taken: dict[str, int] = {}
        for hit in hits or []:
            tier = str(hit.tier)
            cap = max(1, int(limits.get(tier, 10)))
            if taken.get(tier, 0) >= cap:
                continue
            taken[tier] = taken.get(tier, 0) + 1
            items.append({"id": int(hit.id), "tier": tier,
                          "text": str(hit.text), "ts": float(hit.ts or 0),
                          # 标题后面统一补（Hit 不带 title 字段）
                          "thread_title": ""})
    else:
        for tier in tiers:
            cap = max(1, min(200, int(limits.get(tier, 10))))
            exclude = ['"bili"'] if tier == "L0" else None
            got = rows(store, tier, scope=scope,
                       session_id=session_id if tier == "L0" else "",
                       limit=cap, exclude_tags=exclude)
            for row in got:
                items.append({"id": int(row.get("id") or 0), "tier": tier,
                              "text": str(row.get("text") or ""),
                              "ts": float(row.get("ts") or 0),
                              "thread_title": str(row.get("thread_title") or "")})

    if not items:
        return {"ok": True, "blocks": {"recall": ""}, "text": "", "count": 0, "counts": {}}

    # ---- 补标题 ----
    # L3 的标题是她的索引把手，渲染时要带上。
    # 有 query 的分支里 Hit 不带 title，这里一次性查回来。
    need = [it["id"] for it in items
            if it.get("tier") == "L3" and it.get("id") and not it.get("thread_title")]
    if need:
        try:
            marks = ",".join("?" for _ in need)
            got_titles = {
                int(r["id"]): str(r["thread_title"] or "")
                for r in store.conn.execute(
                    f"SELECT id, thread_title FROM memory WHERE id IN ({marks})", need)
            }
            for it in items:
                if not it.get("thread_title"):
                    it["thread_title"] = got_titles.get(int(it.get("id") or 0), "")
        except Exception:  # noqa: BLE001
            pass

    # ---- 跨层去重：同一件事只占一个位置 ----
    # L3 已经在结果里时，把它讲过的来源便签去掉 —— 否则那条便签会以
    # 「L3 的摘要」和「L1 的原句」两种身份各出现一次，白占一行上下文。
    dropped = 0
    l3_ids = [it["id"] for it in items if it["tier"] == "L3" and it["id"]]
    if l3_ids:
        try:
            marks = ",".join("?" for _ in l3_ids)
            covered = {
                int(r[0]) for r in store.conn.execute(
                    f"SELECT parent_id FROM memory_links WHERE child_id IN ({marks}) "
                    f"AND relation='derived_from'", l3_ids)
            }
        except Exception:  # noqa: BLE001
            covered = set()
        if covered:
            kept = [it for it in items
                    if not (it["tier"] == "L1" and it["id"] in covered)]
            dropped = len(items) - len(kept)
            items = kept
            if not items:
                return {"ok": True, "blocks": {"recall": ""}, "text": "",
                        "count": 0, "counts": {}, "cross_tier_dropped": dropped}

    # ---- 排序 ----
    if purpose == "recent":
        items.sort(key=lambda x: float(x["ts"] or 0))
    else:
        items.sort(key=lambda x: (TIER_ORDER.get(x["tier"], 9), -float(x["ts"] or 0)))

    # ---- 渲染 ----
    # L1 现在是索引（「聊了体测，他没真动」），命中时把它下面的 1–2 句原话带上。
    # 不然她只知道聊过什么，不知道当时说了什么 —— 索引本身不是内容。
    quotes_by: dict[int, list[str]] = {}
    l1_hit = [int(it["id"]) for it in items
              if it.get("tier") == "L1" and it.get("id")]
    if l1_hit:
        try:
            marks = ",".join("?" for _ in l1_hit)
            for q in store.conn.execute(
                f"SELECT l.child_id AS l1_id, m.text AS text "
                f"FROM memory_links l JOIN memory m ON m.id = l.parent_id "
                f"WHERE l.child_id IN ({marks}) AND m.tier = 'L0' "
                f"ORDER BY l.child_id, m.ts", l1_hit):
                bucket = quotes_by.setdefault(int(q["l1_id"]), [])
                if len(bucket) >= 2:
                    continue
                one = " ".join(str(q["text"] or "").split())
                if one:
                    bucket.append(one[:120])
        except Exception:  # noqa: BLE001
            quotes_by = {}

    lines: list[str] = []
    counts: dict[str, int] = {}
    recalled: list[int] = []
    # 每条记忆单独一份（含它的「当时：…」行）。
    # 插件按 id 去重后只注入本会话没出现过的 —— 否则同一件事会在历史里
    # 被重复注入几十遍，把上下文吃掉（实测召回注入占会话 81%）。
    entries: list[dict] = []
    for item in items:
        text = str(item["text"]).strip()
        if not text:
            continue
        tier = str(item["tier"])
        counts[tier] = counts.get(tier, 0) + 1
        mid = int(item.get("id") or 0)
        if tier in ("L1", "L2", "L3") and mid:
            recalled.append(mid)
        one_lines = [render_memory_line(
            {**item, "text": text}, collapse=False,
            # L3 带标题：她靠标题指认是哪件事，想细看时按标题精确取。
            # L1/L0 不带 —— 那边标题是空的，加了也没用。
            with_title=(tier == "L3"),
        )]
        # 只有「短索引」才补原话。老的便签本身就是一段转述（六七十字往上），
        # 再补一遍原话等于同一条内容出现两次。
        if tier == "L1" and len(text) <= 60:
            got = quotes_by.get(mid) or []
            if got:
                one_lines.append("    当时：" + " ／ ".join(got))
        # L3 也补原话。原来只有 L1 会带，而 L3 才是叙事主体 ——
        # 不带原话的话，她只知道「那晚聊了恋人这件事」，不知道当时怎么说出口的。
        elif tier == "L3" and mid:
            got = _l3_quotes(store, mid, text)
            if got:
                one_lines.append("    当时：" + " ／ ".join(got))
        lines.extend(one_lines)
        entries.append({
            "id": mid,
            "tier": tier,
            "title": str(item.get("thread_title") or ""),
            "text": "\n".join(one_lines),
        })

    # 加固只算「她在对话里真的想起来了」。
    # 复盘/调试/后台任务也会走这条配方，它们不是回忆 —— 以前不分，
    # 一次后台检索就能把十几条老事件加固一轮（#2237 已经涨到 254 天）。
    if recalled and body.get("mark_recall", True):
        try:
            store.note_recall(recalled)
        except Exception:  # noqa: BLE001
            pass

    header = RECENT_HEADER if purpose == "recent" else RECALL_HEADER
    body_text = cut_lines(lines, max(1, max_chars - len(header) - 1))
    text = header + "\n" + body_text if body_text else ""
    kept = len([x for x in body_text.splitlines() if x]) if body_text else 0
    # 注意 entries 是按被截断前的顺序给的；插件可以按自己的去重规则重新拼。
    return {"ok": True, "blocks": {"recall": text}, "text": text,
            "count": kept, "counts": counts, "cross_tier_dropped": dropped,
            "entries": entries}


def recipe_recent(store, body: dict, embedder=None) -> dict:
    session_id = str(body.get("session_id") or "")
    scope = str(body.get("scope") or "")
    if not session_id and not scope:
        return {"ok": True, "blocks": {"recent": ""}, "text": ""}
    got = rows(store, "L0", session_id=session_id, scope=scope,
               since=float(body.get("since") or 0) or None,
               limit=int(body.get("limit") or 80), exclude_tags=['"bili"'])
    text = render_l0_recent(got, chars=int(body.get("chars") or 400))
    return {"ok": True, "blocks": {"recent": text}, "text": text}


def recipe_batches(store, body: dict, embedder=None) -> dict:
    scope = str(body.get("scope") or "")
    got = batches(store, "L0", idle_seconds=float(body.get("idle_seconds") or 300),
                  want=int(body.get("batches") or 2), scope=scope,
                  limit=int(body.get("limit") or 300), exclude_tags=['"bili"'])
    text = render_batches(got, max_chars=int(body.get("max_chars") or 8000))
    return {"ok": True, "blocks": {"recent": text}, "text": text,
            "batches": len(got), "count": sum(len(b) for b in got)}


RECIPES = {
    "diary": recipe_diary,
    "review": recipe_review,
    "style": recipe_style,
    "profile": recipe_profile,
    "relationship": recipe_relationship,
    "evidence": recipe_evidence,
    "recall": recipe_recall,
    "recent": recipe_recent,
    "batches": recipe_batches,
}



def events_in_window(store, since: float, until: float,
                     max_chars: int = 8000) -> str:
    """渲染窗口内的 L3 事件，给复盘会话当骨架。

    为什么是 L3 不是 L0：L0 是原话（三天三万多字），L3 是提炼过的事件
    （三天约 2,772 字）。复盘要的是「发生了什么」，原话留到它自己要查证时
    再用 read_window / read_event 去取。

    带 id：出现要看细节的，可以拿 id 去 read_event。
    """
    import time as _time

    rows = store.conn.execute(
        "SELECT id, ts, thread_title, text FROM memory "
        "WHERE tier='L3' AND ts>=? AND ts<? ORDER BY ts ASC",
        (float(since), float(until))).fetchall()

    out: list[str] = []
    used = 0
    for r in rows:
        stamp = _time.strftime("%m-%d %H:%M", _time.localtime(float(r["ts"])))
        title = str(r["thread_title"] or "").strip()
        body = " ".join(str(r["text"] or "").split())
        line = f"- [{stamp}] {title}：{body}（id:{r['id']}）"
        if used + len(line) > max_chars:
            out.append(f"- （还有 {len(rows) - len(out)} 条没放下，需要就看 search_events）")
            break
        out.append(line)
        used += len(line)
    return "\n".join(out)

def run(store, name: str, body: dict, embedder=None) -> dict:
    fn = RECIPES.get(str(name or "").strip().lower())
    if fn is None:
        return {"ok": False, "error": f"unknown recipe: {name}",
                "available": sorted(RECIPES)}
    return fn(store, body or {}, embedder)
