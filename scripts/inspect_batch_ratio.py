"""一次 batch 里有多少条 L0、产出几条 L1 —— 看是不是近似 1:1 映射。"""
import collections
import json
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id,tier,ts,source_ids FROM memory WHERE tier IN ('L0','L1') ORDER BY id"
    ).fetchall()

    # 两次 L1 之间夹了多少条 L0 —— 就是那一批的材料量
    sizes = []
    pending = 0
    for r in rows:
        if r["tier"] == "L0":
            pending += 1
        else:
            sizes.append(pending)
            pending = 0

    dist = collections.Counter(sizes)
    print(f"每批材料量（两次 L1 之间的 L0 条数），共 {len(sizes)} 批")
    for n in sorted(dist):
        print(f"   批里有 {n:2} 条 L0：{dist[n]:3} 次")

    used = collections.Counter()
    for r in conn.execute("SELECT source_ids FROM memory WHERE tier='L1'"):
        try:
            used[len(json.loads(r["source_ids"] or "[]"))] += 1
        except Exception:
            used[0] += 1

    print("\n合并率（引用的来源数 / 批里的材料量）：")
    pairs = list(zip(sizes, [k for k in used.elements()]))
    # 上面配不准，直接分别看中位数
    import statistics
    print(f"   每批平均材料 {statistics.mean(sizes):.1f} 条 L0")
    print(f"   每条 L1 平均引用 {statistics.mean([k for k in used.elements()]):.1f} 条 L0")


if __name__ == "__main__":
    main()
