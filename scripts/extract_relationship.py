"""把「最近关系」和「我们之间」两节从 constitution 搬进 relationship 表。

搬完 constitution 只剩「我是她」那五节：
    我是谁 / 表现 / 偏好 / 价值取向 / 弱点

先干跑看结果，加 --write 才落库。
"""
import re
import sys
import time

sys.path.insert(0, r"C:\Users\12152\.dsh-qqbot\remembers-service")
sys.stdout.reconfigure(encoding="utf-8")
from memory_core import MemoryStore  # noqa: E402

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
BACKUP_DIR = r"C:\Users\12152\.dsh-qqbot\persona-roles\state"

SLOTS = (("最近关系", "recent"), ("我们之间", "bond"))


def cut_section(text: str, name: str) -> tuple[str, str]:
    """切掉某一节，返回 (剩下的, 那一节正文)。"""
    m = re.search(r"^## " + re.escape(name) + r"\s*\n", text, re.M)
    if not m:
        return text, ""
    start = m.start()
    body_start = m.end()
    nxt = re.search(r"^## ", text[body_start:], re.M)
    end = body_start + nxt.start() if nxt else len(text)
    body = text[body_start:end].strip()
    return text[:start] + text[end:], body


def main() -> None:
    store = MemoryStore(DB)
    old = store.get_persona()["constitution"]

    path = f"{BACKUP_DIR}\\constitution-before-relationship-extract-{time.strftime('%Y%m%d-%H%M%S')}.md"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(old)
    print("备份:", path.rsplit("\\", 1)[-1])

    new = old
    extracted = {}
    for name, slot in SLOTS:
        new, body = cut_section(new, name)
        # 清掉残留的 important 标记（它包的内容已经整节搬走了）
        body = body.replace("<!-- important:begin -->", "").replace("<!-- important:end -->", "")
        body = "\n".join(l for l in body.splitlines() if l.strip()).strip()
        extracted[slot] = body
        print(f"抽出「{name}」→ slot={slot}  {len(body)} 字，{len(body.splitlines())} 行")

    # 去重：recent 里的条目如果也在 bond 里，从 bond 删掉（上一次拆分留下的）
    recent_lines = {l.strip() for l in extracted["recent"].splitlines() if l.strip()}
    bond_lines = [l for l in extracted["bond"].splitlines() if l.strip()]
    kept = [l for l in bond_lines if l.strip() not in recent_lines]
    dropped = len(bond_lines) - len(kept)
    extracted["bond"] = "\n".join(kept)
    if dropped:
        print(f"  bond 去重：删掉 {dropped} 条（和 recent 重复）")

    # 清掉可能残留的 important 标记
    new = new.replace("<!-- important:begin -->", "").replace("<!-- important:end -->", "")
    new = re.sub(r"\n{3,}", "\n\n", new).strip() + "\n"

    print()
    print("=== 搬走后的 constitution（小节）===")
    for m in re.finditer(r"^## (.+)$", new, re.M):
        print("  ", m.group(1))
    print(f"  共 {len(new)} 字")

    print()
    for slot, body in extracted.items():
        print(f"=== relationship.{slot}（{len(body)} 字）===")
        for line in body.splitlines()[:4]:
            print("   ", line.strip()[:80])
        print()

    if "--write" in sys.argv:
        for slot, body in extracted.items():
            store.set_relationship_slot(slot, body)
        store.set_persona(constitution=new)
        print("已写入")
        got = store.get_relationships()
        for slot in ("recent", "bond"):
            print(f"  复查 {slot}: {len(got[slot]['text'])} 字")
    else:
        print("（dry：加 --write 才落库）")
    store.close()


if __name__ == "__main__":
    main()
