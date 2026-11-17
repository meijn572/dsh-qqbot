"""看人格里那两节现在有什么、以及 important 是怎么写进去的。"""
import re
import sys

sys.path.insert(0, r"C:\Users\12152\.dsh-qqbot\remembers-service")
sys.stdout.reconfigure(encoding="utf-8")
from memory_core import MemoryStore  # noqa: E402

store = MemoryStore(r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db")
c = store.get_persona()["constitution"]

for name in ("我们怎么对彼此", "我们之间有什么"):
    m = re.search(r"^## " + re.escape(name) + r"\s*$(.*?)(?=^## |\Z)", c, re.S | re.M)
    body = m.group(1).strip() if m else ""
    print(f"--- {name}  ({len([l for l in body.splitlines() if l.strip()])} 行有内容)")
    for line in body.splitlines():
        if line.strip():
            print("   ", line.strip()[:88])
    print()
