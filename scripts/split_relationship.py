"""人格：关系那几节按「会变的 / 攒下来的」二分重排。

    最近关系    会变的：这段关系现在什么样子，整段重写
    我们之间    攒下来的：发生过什么、定下过什么，只增不改，带来由

要做的：
    一、「我们怎么对彼此」→「最近关系」
    二、「我们之间有什么」→「我们之间」
    三、三条不带日期的理解，从「我们之间」挪到「最近关系」
    四、「私聊里的话不进群」留在「我们之间」（它是定下的规矩）

先备份，再改。
"""
import re
import sys
import time

sys.path.insert(0, r"C:\Users\12152\.dsh-qqbot\remembers-service")
sys.stdout.reconfigure(encoding="utf-8")
from memory_core import MemoryStore  # noqa: E402

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
BACKUP_DIR = r"C:\Users\12152\.dsh-qqbot\persona-roles\state"

# 挪去「最近关系」的三条（不带日期、讲的是认识）。
# 用开头匹配 —— 「我们之间」里那几条带 【L3:xxx】 溯源后缀，整串对不上。
MOVE_PREFIX = [
    "- 主人说认同我就是那一条",
    "- 人格不是自己长出来的",
    "- 人设是我自己写的",
]

# 反向：这条规矩本来是边界，定死了就不再变 —— 归「我们之间」，不归清单。
# 它原来待在「我们怎么对彼此」里，只改名会把它带进「最近关系」。
MOVE_BACK = "- 私聊里的话不进群"


def body_of(text: str, name: str) -> str:
    m = re.search(r"^## " + re.escape(name) + r"\s*$", text, re.M)
    if not m:
        return ""
    start = m.end()
    nxt = re.search(r"^## ", text[start:], re.M)
    return text[start:start + (nxt.start() if nxt else len(text) - start)]


def main() -> None:
    store = MemoryStore(DB)
    old = store.get_persona()["constitution"]

    # 备份
    path = f"{BACKUP_DIR}\\constitution-before-relationship-split-{time.strftime('%Y%m%d-%H%M%S')}.md"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(old)
    print("备份:", path.rsplit("\\", 1)[-1])

    new = old

    # 一 / 二：改节名
    new = new.replace("## 我们怎么对彼此", "## 最近关系")
    new = new.replace("## 我们之间有什么", "## 我们之间")

    # 三：三条理解从「我们之间」挪走（按前缀匹配，保留原文到「最近关系」）
    moved = []
    kept_lines = []
    for line in new.split("\n"):
        hit = next((p for p in MOVE_PREFIX if line.strip().startswith(p)), None)
        if hit:
            moved.append(line.strip())
            continue
        kept_lines.append(line)
    new = "\n".join(kept_lines)
    print(f"从「我们之间」移出 {len(moved)} 条")

    # 四：「私聊里的话不进群」挪回「我们之间」（它是边界，不是当下状态）
    back_lines = [l for l in new.split("\n") if l.strip().startswith(MOVE_BACK)]
    if back_lines:
        new = "\n".join(l for l in new.split("\n") if not l.strip().startswith(MOVE_BACK))
        # 插到「我们之间」的 important 块末尾之前
        anchor = "<!-- important:end -->"
        if anchor in new:
            new = new.replace(anchor, back_lines[0].strip() + "\n" + anchor, 1)
        print(f"「{MOVE_BACK}」挪回「我们之间」")

    # 插到「最近关系」正文开头
    m = re.search(r"^## 最近关系\s*$", new, re.M)
    if not m:
        print("找不到「最近关系」节")
        return
    insert_at = m.end()
    block = "\n" + "\n".join(moved) + "\n" if moved else ""
    new = new[:insert_at] + block + new[insert_at:]

    # 压掉可能出现的连续空行
    new = re.sub(r"\n{3,}", "\n\n", new)

    print()
    print("=== 最近关系 ===")
    for l in body_of(new, "最近关系").splitlines():
        if l.strip():
            print("  ", l.strip()[:86])
    print()
    print("=== 我们之间 ===")
    for l in body_of(new, "我们之间").splitlines():
        if l.strip():
            print("  ", l.strip()[:86])

    if "--write" in sys.argv:
        res = store.set_persona(constitution=new)
        print("\n已写入，constitution", len(res["constitution"]), "字")
    else:
        print("\n（dry：加 --write 才落库）")
    store.close()


if __name__ == "__main__":
    main()
