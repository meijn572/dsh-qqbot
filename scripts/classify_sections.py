"""把人格里关系那三节按「事实 / 理解 / 快照」重新归位。

   我们之间有什么   事实：发生过什么、定下过什么。只增不改，带日期
   我们怎么对彼此   理解：这段关系是什么、我怎么看它、在乎什么、还没想清的
   最近的关系       快照：这几天什么样子（在 /state 里，不在这份 constitution）

要挪的两处：
   一、「私聊里的话不进群」这类"定下的规矩" → 从「我们怎么对彼此」挪去「我们之间有什么」
   二、「我们之间有什么」里不带日期的认识 → 挪去「我们怎么对彼此」

先 dry：只打印将要变成什么样，不写库。
"""
import re
import sys

sys.path.insert(0, r"C:\Users\12152\.dsh-qqbot\remembers-service")
sys.stdout.reconfigure(encoding="utf-8")
from memory_core import MemoryStore  # noqa: E402

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"


def section(text: str, name: str) -> tuple[int, int, str]:
    """返回 (start, end, body)，body 不含标题行。"""
    m = re.search(r"^## " + re.escape(name) + r"\s*$", text, re.M)
    if not m:
        return -1, -1, ""
    start = m.end()
    nxt = re.search(r"^## ", text[start:], re.M)
    end = start + (nxt.start() if nxt else len(text) - start)
    return start, end, text[start:end]


def main() -> None:
    store = MemoryStore(DB)
    c = store.get_persona()["constitution"]

    _, _, a = section(c, "我们之间有什么")
    _, _, b = section(c, "我们怎么对彼此")

    print("=== 我们之间有什么（事实）===")
    for line in a.splitlines():
        if line.strip():
            print("  ", line.strip()[:88])
    print()
    print("=== 我们怎么对彼此（理解）===")
    for line in b.splitlines():
        if line.strip():
            print("  ", line.strip()[:88])
    print()

    # 判断每一条是事实还是理解
    print("=== 逐条判断 ===")
    for label, body in (("事实区", a), ("理解区", b)):
        for line in body.splitlines():
            s = line.strip()
            if not s or s.startswith("<!--"):
                continue
            has_date = bool(re.search(r"20\d\d-\d\d-\d\d", s))
            print(f"  [{label}] 日期={has_date}  {s[:70]}")


if __name__ == "__main__":
    main()
