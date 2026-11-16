"""把其他插件里日常向的提示词抽出来，汇总成一个文件方便看。"""
import io
import os
import re

OUT = r"D:\QQBot\dshbot\docs\reference-daily-prompts.md"
A = r"D:\QQBot\AstrBot\data\plugins"

# (标题, 插件说明, 文件, 备注)
TXT_FILES = [
    ("livingmemory · 私聊记忆总结", "astrbot_plugin_livingmemory",
     A + r"\astrbot_plugin_livingmemory\core\prompts\private_chat_prompt.txt"),
    ("livingmemory · 群聊记忆总结", "astrbot_plugin_livingmemory",
     A + r"\astrbot_plugin_livingmemory\core\prompts\group_chat_prompt.txt"),
    ("livingmemory · 记忆系统提示（无人格）", "astrbot_plugin_livingmemory",
     A + r"\astrbot_plugin_livingmemory\core\prompts\memory_system_prompt_base.txt"),
    ("livingmemory · 记忆系统提示（带人格）", "astrbot_plugin_livingmemory",
     A + r"\astrbot_plugin_livingmemory\core\prompts\memory_system_prompt_with_persona.txt"),
    ("livingmemory · 召回决策", "astrbot_plugin_livingmemory",
     A + r"\astrbot_plugin_livingmemory\core\prompts\agent_recall_policy.txt"),
]

# 从 py 文件里按变量名抽 """..."""
PY_CONSTS = [
    ("memory_diary · 完整日记", "astrbot_plugin_memory_diary",
     A + r"\astrbot_plugin_memory_diary\memory_diary\constants.py", "DIARY_SYSTEM_PROMPT"),
    ("memory_diary · 当天简记", "astrbot_plugin_memory_diary",
     A + r"\astrbot_plugin_memory_diary\memory_diary\constants.py", "BRIEF_SYSTEM_PROMPT"),
    ("memory_diary · 没有新对话时的日常", "astrbot_plugin_memory_diary",
     A + r"\astrbot_plugin_memory_diary\memory_diary\constants.py", "LIFE_SYSTEM_PROMPT"),
    ("memory_diary · 注入给未来自己", "astrbot_plugin_memory_diary",
     A + r"\astrbot_plugin_memory_diary\memory_diary\constants.py", "INJECT_TEMPLATE"),
    ("bilibili_arona · 看完视频去评论区说话", "astrbot_plugin_bilibili_arona",
     A + r"\astrbot_plugin_bilibili_arona\main.py", "SUMMARY_SYSTEM"),
    ("bilibili_arona · 回评论", "astrbot_plugin_bilibili_arona",
     A + r"\astrbot_plugin_bilibili_arona\main.py", "REPLY_SYSTEM"),
    ("group_chat_plus · 判断要不要接话", "astrbot_plugin_group_chat_plus",
     A + r"\astrbot_plugin_group_chat_plus\utils\decision_ai.py", "SYSTEM_DECISION_PROMPT"),
    ("group_chat_plus · 私聊回复", "astrbot_plugin_group_chat_plus",
     A + r"\astrbot_plugin_group_chat_plus\private_chat\private_chat_utils"
     r"\private_chat_reply_handler.py", "SYSTEM_REPLY_PROMPT"),
]

# 每个只写一句「可以拿哪一点」，方便挑
NOTES = {
    "livingmemory · 私聊记忆总结": "第一人称 +「不要写成第三人称事件报告」+ 两种人格的对照写法",
    "livingmemory · 群聊记忆总结": "同上；另外它把 summary / topics / key_facts 分开收",
    "livingmemory · 记忆系统提示（无人格）": "注入记忆时的框架话术",
    "livingmemory · 记忆系统提示（带人格）": "同上，加了人格版本",
    "livingmemory · 召回决策": "什么时候该把记忆捞出来",
    "memory_diary · 完整日记": "四段式（时间/画像/看法/叮嘱）+ 允许写「私人生活片段」",
    "memory_diary · 当天简记": "一天里补记一笔，只写新增",
    "memory_diary · 没有新对话时的日常": "没素材时不硬写，改写她自己的状态",
    "memory_diary · 注入给未来自己": "「日记是背景不是事实库，冲突以当前对话为准，别争辩」",
    "bilibili_arona · 看完视频去评论区说话": "风格用编号条目写死 + 两条「我写过的」定味道",
    "bilibili_arona · 回评论": "短回复的口吻约束",
    "group_chat_plus · 判断要不要接话": "判断类提示词怎么防止「每次都说要」",
    "group_chat_plus · 私聊回复": "私聊回复的系统提示",
}


def read_const(path: str, name: str) -> str:
    src = io.open(path, encoding="utf-8", errors="replace").read()
    m = re.search(name + r'\s*=\s*(?:"""(.*?)"""|\'\'\'(.*?)\'\'\')', src, re.S)
    if not m:
        return ""
    return (m.group(1) or m.group(2) or "").strip()


def main() -> None:
    parts = [
        "# 其他插件的日常向提示词（摘录）",
        "",
        "给对照用的：都是「陪伴 / 日常」方向的记忆、日记、说话风格提示词。",
        "原始文件没改过，出处写在每节下面。每个标题下有一句「可以拿哪一点」。",
        "",
    ]
    for title, plugin, path in TXT_FILES:
        if not os.path.exists(path):
            continue
        body = io.open(path, encoding="utf-8", errors="replace").read().strip()
        parts += [f"## {title}", "", f"> {NOTES.get(title, '')}", "",
                  f"来源：`{plugin}` · `{os.path.basename(path)}`", "",
                  "````text", body, "````", ""]
    for title, plugin, path, name in PY_CONSTS:
        if not os.path.exists(path):
            continue
        body = read_const(path, name)
        if not body:
            continue
        parts += [f"## {title}", "", f"> {NOTES.get(title, '')}", "",
                  f"来源：`{plugin}` · `{os.path.basename(path)}` 的 `{name}`", "",
                  "````text", body, "````", ""]
    io.open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(parts))
    print("写到", OUT, os.path.getsize(OUT), "字节")
    print("共", len(parts), "行")


if __name__ == "__main__":
    main()
