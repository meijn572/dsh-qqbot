"""检查人格分层有没有串味。

只读，不改数据。输出 warning 列表；有 warning 时退出码 1。

2026-11-17 之后的样子：核心设定五节，关系两节住在 relationship 表。
所以这里除了查五节齐全，还要查「关系两节没有又跑回核心设定里」——
拆出去之后再写回去，等于两份各说各的。
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from settings import AGENTS, CMEM_BASE

CORE_HEADINGS = ("## 我是谁", "## 表现", "## 偏好", "## 价值取向", "## 弱点")
# 这两节已经搬到 relationship 表，核心设定里再出现就是重复源
MOVED_OUT = ("## 最近关系", "## 我们之间")
RELATIONSHIP_SLOTS = ("recent", "bond")
CORE_FORBIDDEN = re.compile(r"(回答时|默认|你必须|工具名|主人喜欢|主人是|消息条数|\[\[meme)")
AGENTS_FORBIDDEN = re.compile(r"(傲娇|口癖|不确定先查|来源|人格|情绪记录)")
SELF_FORBIDDEN = re.compile(r"(回答时|默认|必须|不要|每次|主人喜欢|主人是)")
PROFILE_FORBIDDEN = re.compile(r"(回答时|默认|你应该|你应当|口癖|人格设定)")


def persona() -> dict:
    with urllib.request.urlopen(CMEM_BASE + "/persona", timeout=10) as resp:
        return json.loads(resp.read())


def warnings() -> list[str]:
    data = persona()
    out: list[str] = []
    core = str(data.get("constitution") or "")
    self_model = str(data.get("self_model") or "")
    profile = str(data.get("user_profile") or "")

    for heading in CORE_HEADINGS:
        if heading not in core:
            out.append(f"core: 缺少 {heading}")
    for heading in MOVED_OUT:
        if heading in core:
            out.append(f"core: 多出 {heading}（已搬到 relationship 表）")

    rel = data.get("relationship") or {}
    for slot in RELATIONSHIP_SLOTS:
        if slot not in rel:
            out.append(f"relationship: 缺少 {slot}")
        elif not str((rel.get(slot) or {}).get("text") or "").strip():
            out.append(f"relationship: {slot} 是空的")

    for match in CORE_FORBIDDEN.finditer(core):
        out.append(f"core: 出现越界内容 {match.group(0)!r}")
    for match in SELF_FORBIDDEN.finditer(self_model):
        out.append(f"self_model: 出现规则/事实 {match.group(0)!r}")
    for match in PROFILE_FORBIDDEN.finditer(profile):
        out.append(f"profile: 出现指令/人格 {match.group(0)!r}")

    if AGENTS.exists():
        text = AGENTS.read_text(encoding="utf-8")
        for match in AGENTS_FORBIDDEN.finditer(text):
            out.append(f"AGENTS: 出现人格/行为政策 {match.group(0)!r}")
    else:
        out.append("AGENTS: 文件不存在")
    return out


def main() -> int:
    items = warnings()
    if not items:
        print("persona boundaries OK")
        return 0
    for item in items:
        print("[WARN]", item)
    return 1


if __name__ == "__main__":
    sys.exit(main())
