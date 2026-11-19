"""只读路由：简单查询直接返回 payload。"""
from __future__ import annotations

import time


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
    if path == "/search":
        # 工具和面板都能用：按语义相关性召回某一层的记忆。
        # 不用 LIKE —— 中文整串匹配召回率只有 12%，BM25 是 95%。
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
        items = []
        for h in hits or []:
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
        since = float((query.get("since") or ["0"])[0] or 0)
        until = float((query.get("until") or [str(time.time())])[0] or time.time())
        tiers = [t.strip().upper() for t in
                 str((query.get("tiers") or ["L0,L1"])[0]).split(",") if t.strip()]
        limit = int((query.get("limit") or ["400"])[0])
        rows = []
        for tier in tiers:
            if tier not in ("L0", "L1", "L3"):
                continue
            for r in store.conn.execute(
                    "SELECT id, tier, ts, text FROM memory WHERE tier=? AND ts>=? AND ts<? "
                    "ORDER BY ts ASC LIMIT ?", (tier, since, until, limit)):
                rows.append({"id": int(r["id"]), "tier": str(r["tier"]),
                             "ts": float(r["ts"]), "text": str(r["text"] or "")})
        rows.sort(key=lambda x: x["ts"])
        return {"ok": True, "since": since, "until": until,
                "count": len(rows), "rows": rows}
    if path == "/browse":
        return store.browsed_list()
    if path == "/tasks":
        return store.task_list()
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
