"""人格 API 投影：只做返回结构，不碰存储。"""
from __future__ import annotations

from memory_core import MemoryStore


def payload(store, data: dict) -> dict:
    data = dict(data or {})
    data["user_profile"] = store.get_user_profile()

    # 关系两节不在 constitution 里了，单独从 relationship 表取。
    # 它们不算人格（讲的是我和他之间，不是我是谁），但注入时接在人格后面 ——
    # 不然她会突然不记得「我陪你，你等我」这类事。
    try:
        relationships = store.get_relationships()
    except Exception:  # noqa: BLE001
        relationships = {}

    # 渲染收到服务端：人格怎么组织由这里定一次，
    # 消费方（persona.mjs / 复盘 / 面板）直接用 text 或 blocks
    from render import render_persona, render_persona_blocks
    rendered = render_persona(data.get("constitution") or "",
                              data.get("user_profile") or "",
                              relationships)

    return {
        "ok": True,
        **data,
        "relationship": relationships,
        "text": rendered,
        "blocks": render_persona_blocks(data.get("constitution") or "",
                                        data.get("user_profile") or ""),
        "chars": {
            "constitution": len(data["constitution"]),
            "self_model": len(data["self_model"]),
        },
        "limits": {
            "constitution": MemoryStore.CONSTITUTION_MAX,
            "self_model": MemoryStore.SELF_MODEL_MAX,
        },
    }
