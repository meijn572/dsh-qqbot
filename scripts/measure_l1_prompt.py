"""量一下 L1 提示词每一节占多少字，看哪些可以砍。"""
import io
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
src = io.open(r"D:\QQBot\dshbot\service\extractor.py", encoding="utf-8-sig").read()
i = src.find("EXTRACT_SYSTEM = ")
j = src.find("L1_COMPRESS_SYSTEM = ")
body = src[i:j]
body = body[body.find('"""') + 3: body.rfind('"""')]

parts = re.split(r"\n(?=## )", body)
total = len(body)
print(f"总长 {total} 字\n")
print(f"{'字数':>6}  节")
print(f"{len(parts[0]):>6}  （开头，无标题）")
for p in parts[1:]:
    title = p.splitlines()[0]
    print(f"{len(p):>6}  {title}")
