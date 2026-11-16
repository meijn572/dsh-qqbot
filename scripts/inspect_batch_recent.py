"""只看 batch 上线之后的数据（11-14 起），避开 11-01 那批逐轮产出的老数据。"""
import collections
import json
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
CUT = time.mktime(time.strptime("2026-11-14 00:00:00", "%Y-%m-%d %H:%M:%S"))


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id,tier,ts,text,source_ids FROM memory WHERE tier IN ('L0','L1') AND ts>=? ORDER BY id",
        (CUT,),
    ).fetchall()

    # 两次 L1 之间的 L0 = 那一批的材料量
    sizes = []
    pending = 0
    for r in rows:
        if r["tier"] == "L0":
            pending += 1
        elif pending:
            sizes.append(pending)
            pending = 0

    n_l1 = sum(1 for r in rows if r["tier"] == "L1")
    n_l0 = sum(1 for r in rows if r["tier"] == "L0")
    print(f"11-14 之后：L0 {n_l0} 条，L1 {n_l1} 条")
    if sizes:
        print(f"有材料的批 {len(sizes)} 次，每批平均 {sum(sizes)/len(sizes):.1f} 条 L0")
        dist = collections.Counter(sizes)
        print("材料量分布：", {k: dist[k] for k in sorted(dist)})

    cited = collections.Counter()
    for r in rows:
        if r["tier"] != "L1":
            continue
        try:
            cited[len(json.loads(r["source_ids"] or "[]"))] += 1
        except Exception:
            cited[0] += 1
    print("\n每条 L1 引用几条 L0：", {k: cited[k] for k in sorted(cited)})


if __name__ == "__main__":
    main()
