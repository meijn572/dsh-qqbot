"""把关系两节拼回人格段，行为不变 —— 只是来源从 constitution 换成 relationship 表。

拆出去之后如果没人拼回来，她会突然忘记「我陪你，你等我」这些。所以：
    render_persona 多接一个 relationships 参数，把它接在 constitution 之后
    persona_block 从 store 取两节，一起传进去
"""
import io
import sys

sys.stdout.reconfigure(encoding="utf-8")

# ---------- 1. render.py：多接两节 ----------
RENDER = r"D:\QQBot\dshbot\service\render.py"
OLD_RENDER = '''def render_persona(constitution: str, user_profile: str = "") -> str:
    """人格渲染成给模型看的文本。

    结构由这里定，消费方不用再拼。
    【L3:】 在这里就去掉，消费方不用各自过滤一遍。
    """
    constitution = strip_persona_links(constitution)
    user_profile = strip_persona_links(user_profile)
    parts: list[str] = []
    if str(user_profile or "").strip():
        parts.append("以下是主人是谁（他的画像，你该知道的基本信息）：\\n\\n"
                     + str(user_profile).strip())
    if str(constitution or "").strip():
        parts.append(
            "以下是你固定的身份与约定。按它来：不要反驳，不要重新确认，"
            "也不要说「我记得你告诉过我」。\\n\\n" + str(constitution).strip()
        )
    return "\\n\\n".join(parts)'''

NEW_RENDER = '''def render_persona(constitution: str, user_profile: str = "",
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
        parts.append("以下是主人是谁（他的画像，你该知道的基本信息）：\\n\\n"
                     + str(user_profile).strip())
    if str(constitution or "").strip():
        parts.append(
            "以下是你固定的身份与约定。按它来：不要反驳，不要重新确认，"
            "也不要说「我记得你告诉过我」。\\n\\n" + str(constitution).strip()
        )
    if relationships:
        recent = strip_persona_links(str((relationships.get("recent") or {}).get("text") or "")).strip()
        bond = strip_persona_links(str((relationships.get("bond") or {}).get("text") or "")).strip()
        if recent:
            parts.append("## 最近关系\\n\\n" + recent)
        if bond:
            parts.append("## 我们之间\\n\\n" + bond)
    return "\\n\\n".join(parts)'''

src = io.open(RENDER, encoding="utf-8-sig").read()
if src.count(OLD_RENDER) != 1:
    print("render.py 次数不对:", src.count(OLD_RENDER))
else:
    src = src.replace(OLD_RENDER, NEW_RENDER)
    io.open(RENDER, "w", encoding="utf-8").write(src)
    print("render.py: render_persona 多接 relationships")

# ---------- 2. inputs.py：从 store 取两节传给渲染 ----------
INPUTS = r"D:\QQBot\dshbot\service\inputs.py"
OLD_INPUTS = '''def persona_block(store, *, expand: bool = False) -> dict[str, str]:
    """人格三个视图：原文、拼接好的文本、展开来源的版本。"""
    constitution, profile = persona_raw(store)
    expanded = expand_persona_links(store, constitution) if expand else constitution
    return {
        "constitution": expanded,
        "profile": profile,
        "persona": render_persona(
            strip_persona_links(expanded) if not expand else expanded, profile),
    }'''

NEW_INPUTS = '''def persona_block(store, *, expand: bool = False) -> dict[str, str]:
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
    }'''

src = io.open(INPUTS, encoding="utf-8-sig").read()
if src.count(OLD_INPUTS) != 1:
    print("inputs.py 次数不对:", src.count(OLD_INPUTS))
else:
    src = src.replace(OLD_INPUTS, NEW_INPUTS)
    io.open(INPUTS, "w", encoding="utf-8").write(src)
    print("inputs.py: persona_block 拼回两节")
