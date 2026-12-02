"""只读路由：简单查询直接返回 payload。"""
from __future__ import annotations

import json
import time


def _frozen(store, as_of: float):
    """返回一个 (ids -> 可见子集) 的过滤器；as_of<=0 表示不定格。"""
    if not as_of:
        return lambda rows: rows

    def visible(ids):
        ids = [int(x) for x in ids]
        if not ids:
            return set()
        marks = ",".join("?" for _ in ids)
        rows = store.conn.execute(
            f"SELECT id FROM memory WHERE id IN ({marks}) "
            f"AND created_at <= ? AND updated_at <= ?", (*ids, as_of, as_of)).fetchall()
        return {int(r[0]) for r in rows}

    return visible


def simple_get(path: str, query: dict, store):
    if path == "/stats":
        return {"ok": True, "stats": store.stats()}
    if path == "/activity":
        unshared = str((query.get("unshared") or ["0"])[0]).lower() in ("1", "true", "yes")
        if unshared:
            kind = str((query.get("kind") or ["bili"])[0])
            limit = int((query.get("limit") or ["5"])[0])
            return store.unshared_activities(kind=kind, limit=limit)
        date = (query.get("date") or [None])[0] or None
        kind = str((query.get("kind") or [""])[0])
        limit = int((query.get("limit") or ["100"])[0])
        return store.list_activities(date, limit=limit, kind=kind)
    if path == "/bili/insights":
        kind = str((query.get("kind") or [""])[0])
        limit = int((query.get("limit") or ["20"])[0])
        days = int((query.get("days") or ["90"])[0])
        return store.bili_insights(kind=kind, limit=limit, days=days)
    if path == "/ask-him":
        # 「想问他的」已经并进便签正文，不再单独走字段。
        # 接口留着返回空数组：老客户端调到它也不会炸，但不会再注入任何东西。
        return []

    if path == "/emotion":
        # 情绪已并进便签正文，不再单独存字段。接口留着返回空数组，
        # 老客户端（插件里那段已注释掉的 auto emotion）调到它也不会炸。
        return []
    if path == "/persona/user":
        return {"user_profile": store.get_user_profile()}
    if path == "/memories":
        tier = (query.get("tier") or ["all"])[0]
        q = (query.get("q") or [""])[0]
        limit = int((query.get("limit") or ["100"])[0])
        offset = int((query.get("offset") or ["0"])[0])
        return store.list_memories(tier=tier, q=q, limit=limit, offset=offset)
    if path == "/segments":
        # 搜便签 → 返回它对应的整段原话。判断「变了没有」要的就是这一段。
        as_of = float((query.get("as_of") or ["0"])[0] or 0)
        q = str((query.get("q") or [""])[0]).strip()
        limit = int((query.get("limit") or ["2"])[0])
        if not q:
            return {"ok": False, "error": "q is required", "items": []}
        limit = max(1, min(4, limit))
        try:
            import inputs
            notes = inputs.search(store, "L1", q, top_k=limit, min_fused=0.2)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc), "items": []}
        vis = _frozen(store, as_of)
        items = []
        for note in notes:
            nid = int(note.get("id") or 0)
            if as_of and nid not in vis([nid]):
                continue
            row = store.conn.execute(
                "SELECT segment_ids, source_ids, ts FROM memory WHERE id=?",
                (nid,)).fetchone()
            ids: list[int] = []
            if row:
                for col in ("segment_ids", "source_ids"):
                    try:
                        ids = [int(x) for x in json.loads(row[col] or "[]")]
                    except Exception:  # noqa: BLE001
                        ids = []
                    if ids:
                        break
            quotes = []
            if ids:
                marks = ",".join("?" for _ in ids)
                for q_row in store.conn.execute(
                        f"SELECT id, ts, text FROM memory WHERE id IN ({marks}) "
                        f"AND tier='L0' ORDER BY ts", ids):
                    text = str(q_row["text"] or "")
                    who = ""
                    first = text.splitlines()[0] if text else ""
                    if first.startswith("主人："):
                        who = "主人"
                    elif first.startswith("我："):
                        who = "我"
                    quotes.append({"id": int(q_row["id"]), "ts": float(q_row["ts"]),
                                   "speaker": who, "text": text})
            items.append({
                "id": nid,
                "score": round(float(note.get("score") or 0), 3),
                "text": str(note.get("text") or ""),
                "when": float(row["ts"]) if row else 0.0,
                "quote_count": len(quotes),
                "quotes": quotes,
            })
        return {"ok": True, "query": q, "count": len(items), "items": items}
    if path == "/quotes":
        # 搜原话。search_events 找事件，这个找「当时那句话」。
        # L0 从不删除，所以天数只用来限定考察范围，不是保留期。
        as_of = float((query.get("as_of") or ["0"])[0] or 0)
        q = str((query.get("q") or [""])[0]).strip()
        days = float((query.get("days") or ["30"])[0] or 30)
        top_k = int((query.get("top_k") or ["6"])[0])
        speaker = str((query.get("speaker") or [""])[0]).strip()
        if not q:
            return {"ok": False, "error": "q is required", "items": []}
        since = time.time() - days * 86400
        try:
            import inputs
            hits = inputs.search(store, "L0", q, top_k=max(top_k * 3, 12),
                                 min_fused=0.2, before_ts=None)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc), "items": []}
        vis = _frozen(store, as_of)
        keep_q = vis([h.get("id") for h in (hits or [])]) if as_of else set()
        items = []
        for h in hits or []:
            if as_of and int(h.get("id") or 0) not in keep_q:
                continue
            ts = float(h.get("ts") or 0)
            if ts < since:
                continue
            text = str(h.get("text") or "")
            who = ""
            first = text.splitlines()[0] if text else ""
            if first.startswith("主人："):
                who = "主人"
            elif first.startswith("我："):
                who = "我"
            if speaker and who != speaker:
                continue
            items.append({"id": int(h.get("id") or 0), "ts": ts, "speaker": who,
                          "text": text, "score": round(float(h.get("score") or 0), 3)})
            if len(items) >= top_k:
                break
        return {"ok": True, "query": q, "days": days, "count": len(items),
                "items": items}
    if path == "/search":
        # 工具和面板都能用：按语义相关性召回某一层的记忆。
        # 不用 LIKE —— 中文整串匹配召回率只有 12%，BM25 是 95%。
        as_of = float((query.get("as_of") or ["0"])[0] or 0)
        q = str((query.get("q") or [""])[0]).strip()
        tier = str((query.get("tier") or ["L3"])[0]).upper()
        top_k = int((query.get("top_k") or ["5"])[0])
        min_fused = float((query.get("min_fused") or ["0.25"])[0])
        if not q:
            return {"ok": False, "error": "q is required", "items": []}
        try:
            import inputs
            hits = inputs.search(store, tier, q, top_k=top_k,
                                 min_fused=min_fused)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc), "items": []}
        vis = _frozen(store, as_of)
        keep = vis([h.get("id") for h in (hits or [])]) if as_of else set()
        items = []
        for h in hits or []:
            if as_of and int(h.get("id") or 0) not in keep:
                continue
            items.append({
                "id": int(h.get("id") or 0),
                "tier": str(h.get("tier") or tier),
                "title": str(h.get("thread_title") or ""),
                "status": str(h.get("thread_status") or ""),
                "text": str(h.get("text") or ""),
                "ts": float(h.get("ts") or 0),
                "score": round(float(h.get("score") or 0.0), 3),
            })
        return {"ok": True, "query": q, "tier": tier, "count": len(items),
                "items": items}
    if path == "/window":
        # 按时间范围读原话和便签。给「影子归并」那个一次性 dsh 会话用：
        # 它自己决定读哪段，而不是等我们把材料塞进提示词。
        #
        # 2026-12-02：带上情绪/身体三列。L3 的提示词明确要求写
        # 「情绪怎么走：开头什么调子，最重的是哪一句，收在什么状态」，
        # 而这三列以前不返回 —— 它只能从散文里猜情绪，而库里躺着
        # 她自己当时用 [[mood:…]] 写的原话（实测 2,348 条 L0 有 808 条带）。
        # 这是「提示词要一个源数据里没有的维度」，补齐就完了，和搬不搬无关。
        as_of = float((query.get("as_of") or ["0"])[0] or 0)
        since = float((query.get("since") or ["0"])[0] or 0)
        until = float((query.get("until") or [str(time.time())])[0] or time.time())
        tiers = [t.strip().upper() for t in
                 str((query.get("tiers") or ["L0,L1"])[0]).split(",") if t.strip()]
        limit = int((query.get("limit") or ["400"])[0])
        cols = ("id, tier, ts, text, mood_actual, mood_shown, "
                "body_text, body_delta")
        rows = []
        for tier in tiers:
            if tier not in ("L0", "L1", "L3"):
                continue
            sql = (f"SELECT {cols} FROM memory WHERE tier=? AND ts>=? AND ts<? "
                   + ("AND created_at <= ? AND updated_at <= ? " if as_of else "")
                   + "ORDER BY ts ASC LIMIT ?")
            args = ((tier, since, until, as_of, as_of, limit) if as_of
                    else (tier, since, until, limit))
            for r in store.conn.execute(sql, args):
                row = {"id": int(r["id"]), "tier": str(r["tier"]),
                       "ts": float(r["ts"]), "text": str(r["text"] or "")}
                # 空的不带上 —— 大部分 L0 没有身体记录，一串空字段纯噪音
                for key in ("mood_actual", "mood_shown",
                            "body_text", "body_delta"):
                    value = str(r[key] or "").strip()
                    if value:
                        row[key] = value
                rows.append(row)
        rows.sort(key=lambda x: x["ts"])
        return {"ok": True, "since": since, "until": until,
                "count": len(rows), "rows": rows}
    if path == "/review/runs":
        # 四个复盘的最新运行记录。面板异常栏读这个。
        try:
            import review_runs
            return review_runs.payload(store)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)[:200], "tasks": {}}
    if path == "/browse":
        return store.browsed_list()
    if path == "/notes":
        return store.note_list()
    if path == "/outbound":
        scope = str((query.get("scope") or [""])[0])
        limit = int((query.get("limit") or ["5"])[0])
        return store.outbound_recent(scope=scope, limit=limit)
    if path == "/diary":
        rows = store.diary_list()
        # 渲染收到服务端：消费方拿 text 直接用，结构化字段仍保留
        try:
            from render import render_diary
            for r in rows:
                r["line"] = render_diary([r])
        except Exception:  # noqa: BLE001
            pass
        return rows
    return None
