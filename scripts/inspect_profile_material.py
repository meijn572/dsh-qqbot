"""看一眼 profile 素材到底是什么：有多少是表情包互动，有多少是稳定特征。

不是线上流程，只是给「素材要不要改」这个讨论准备数据。
"""
import collections
import re
import sqlite3

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"

IMG = re.compile(r"表情包|一张图|图片|发来一张|甩图|配图|贴图|梗图")
TRAIT = re.compile(r"常|总是|习惯|喜欢|不喜欢|每次都|一般|向来|从不|离不开")


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id, tier, text, tags FROM memory "
        "WHERE tier IN ('L1','L3') ORDER BY ts DESC LIMIT 140"
    ).fetchall()

    buckets = collections.Counter()
    traits = []
    for r in rows:
        text = r["text"] or ""
        has_img = bool(IMG.search(text))
        has_trait = bool(TRAIT.search(text))
        buckets[(r["tier"], has_img, has_trait)] += 1
        if has_trait and not has_img:
            traits.append((r["tier"], r["id"], text[:110].replace("\n", " ")))

    print(f"最近 {len(rows)} 条 L1/L3")
    for key, count in sorted(buckets.items()):
        tier, has_img, has_trait = key
        print(f"  {tier}  含图={str(has_img):5}  含特征词={str(has_trait):5}  {count}")
    print()
    print(f"像稳定特征的：{len(traits)} 条")
    for tier, mid, text in traits[:15]:
        print(f"  [{tier}:{mid}] {text}")


if __name__ == "__main__":
    main()
