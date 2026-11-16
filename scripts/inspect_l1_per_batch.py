"""一次 batch 到底产出几条 L1？有多少次是一批产三条？"""
import collections
import json
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id,text,ts,source_ids FROM memory WHERE tier='L1' ORDER BY ts"
    ).fetchall()

    # 同一次 batch 的 L1 时间戳几乎相同，按秒归组
    groups = collections.defaultdict(list)
    for r in rows:
        groups[int(r["ts"])].append(r)

    dist = collections.Counter(len(v) for v in groups.values())
    print(f"一共 {len(groups)} 次 batch，{len(rows)} 条 L1")
    print("每次产出条数分布：")
    for n in sorted(dist):
        print(f"   {n} 条：{dist[n]} 次")

    # 每条 L1 引用了几条 L0
    counts = []
    for r in rows:
        try:
            counts.append(len(json.loads(r["source_ids"] or "[]")))
        except Exception:
            counts.append(0)
    src = collections.Counter(counts)
    print("\n每条 L1 引用几条 L0：")
    for n in sorted(src):
        print(f"   {n} 条来源：{src[n]} 条 L1")

    # 只看产出 3 条的那几次，看它们引用了多少来源
    print("\n产出 3 条的批：")
    for ts, items in groups.items():
        if len(items) != 3:
            continue
        total_src = 0
        for r in items:
            try:
                total_src += len(json.loads(r["source_ids"] or "[]"))
            except Exception:
                pass
        print(f"   {time.strftime('%m-%d %H:%M:%S', time.localtime(ts))}  "
              f"3 条便签共引用 {total_src} 条原话")


if __name__ == "__main__":
    main()
