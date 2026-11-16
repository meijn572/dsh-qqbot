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
