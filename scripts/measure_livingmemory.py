"""拆 livingmemory 私聊提示词的每一节，标出哪段是群聊专用。"""
import io
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
P = (r"D:\QQBot\AstrBot\data\plugins\astrbot_plugin_livingmemory"
     r"\core\prompts\private_chat_prompt.txt")
GROUP = ("昵称", "参与者", "用户", "群", "泛化词汇", "张三", "李四", "王五")


def main() -> None:
    body = io.open(P, encoding="utf-8").read()
    parts = re.split(r"\n(?=#)", body)
    total = 0
    print(f"{'字数':>5}  群聊专用?  节")
    for p in parts:
        title = p.splitlines()[0][:46] if p.strip() else "(空)"
        n = len(p)
        total += n
        is_group = any(g in p for g in GROUP)
        print(f"{n:>5}  {'是' if is_group else '  '}        {title}")
    print(f"\n总长 {total}")


if __name__ == "__main__":
    main()
