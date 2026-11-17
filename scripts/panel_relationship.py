"""面板改成从 relationship 表读那两节。

    /persona 返回里带 relationship 两节（服务端要加）
    面板 other 块：我眼中的他 + 最近关系 + 我们之间
"""
import io
import sys

sys.stdout.reconfigure(encoding="utf-8")

# ---------- 一、服务端 /persona 返回带 relationship ----------
GET = r"D:\QQBot\dshbot\service\api\routes\get.py"
src = io.open(GET, encoding="utf-8-sig").read()
if "relationship" not in src:
    old = '"chars": {"constitution": len(constitution), "self_model": len(self_model)},'
    new = ('"chars": {"constitution": len(constitution), "self_model": len(self_model)},\n'
           '            "relationship": store.get_relationships(),')
    if src.count(old) == 1:
        src = src.replace(old, new)
        io.open(GET, "w", encoding="utf-8").write(src)
        print("get.py: /persona 带上 relationship")
    else:
        print("get.py 没找到 chars 那行，需手查")
else:
    print("get.py 已有 relationship")

# ---------- 二、面板从 persona 响应里取 ----------
PANEL = r"D:\QQBot\dshbot\panel_readers.py"
src = io.open(PANEL, encoding="utf-8-sig").read()

OLD = '''        "other": ([{"title": "我眼中的他", "body": str(persona.get("user_profile") or "")}]
                  + [{"title": k, "body": parts.get(k, "")}
                     for k in OTHER_SECTIONS if parts.get(k)]),'''

NEW = '''        # 关系两节不在 constitution 里了，从 /persona 的 relationship 字段取
        "other": ([{"title": "我眼中的他", "body": str(persona.get("user_profile") or "")}]
                  + [{"title": label, "body": str((rel_nodes.get(slot) or {}).get("text") or "")}
                     for slot, label in RELATIONSHIP_SLOTS
                     if str((rel_nodes.get(slot) or {}).get("text") or "").strip()]),'''

if src.count(OLD) == 1:
    src = src.replace(OLD, NEW)
    # 在 blocks 之前取出两节
    anchor = '    parts = _split_constitution(display)\n'
    src = src.replace(anchor, anchor + '    rel_nodes = persona.get("relationship") or {}\n', 1)
    # 常量
    src = src.replace(
        'OTHER_SECTIONS = ("最近关系", "我们之间")',
        'OTHER_SECTIONS = ("最近关系", "我们之间")   # 已搬去 relationship 表，面板改读那边\n'
        'RELATIONSHIP_SLOTS = (("recent", "最近关系"), ("bond", "我们之间"))',
    )
    io.open(PANEL, "w", encoding="utf-8").write(src)
    print("panel_readers.py: other 块改读 relationship")
else:
    print("panel_readers.py 次数不对:", src.count(OLD))
