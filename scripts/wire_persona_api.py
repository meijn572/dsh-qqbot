"""persona/api.py: 把 relationship 两节接进渲染和返回。

这个文件才是真正的渲染入口（server.py 只是转发）。
不接的话，/persona 的 text 里没有那两节 —— 她当场就忘了「我陪你，你等我」。
"""
import io
import sys

sys.stdout.reconfigure(encoding="utf-8")
TARGET = r"D:\QQBot\dshbot\service\persona\api.py"

OLD = '''def payload(store, data: dict) -> dict:
    data = dict(data or {})
    data["user_profile"] = store.get_user_profile()

    # 渲染收到服务端：人格怎么组织由这里定一次，
    # 消费方（persona.mjs / 复盘 / 面板）直接用 text 或 blocks
    from render import render_persona, render_persona_blocks
    rendered = render_persona(data.get("constitution") or "",
                              data.get("user_profile") or "")

    return {
        "ok": True,
        **data,
        "text": rendered,
        "blocks": render_persona_blocks(data.get("constitution") or "",
                                        data.get("user_profile") or ""),
        "chars": {
            "constitution": len(data["constitution"]),
            "self_model": len(data["self_model"]),
        },'''

NEW = '''def payload(store, data: dict) -> dict:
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
        },'''

src = io.open(TARGET, encoding="utf-8-sig").read()
if src.count(OLD) != 1:
    print("次数不对:", src.count(OLD))
    raise SystemExit(1)
src = src.replace(OLD, NEW)
io.open(TARGET, "w", encoding="utf-8").write(src)
print("persona/api.py: 接上 relationship")
