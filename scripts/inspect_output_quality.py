"""看 18:12 之后的产出质量：L3 数量/形态、L3 与 L1 重不重复、L0 有没有漏。"""
import collections
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
SINCE = time.mktime(time.strptime("2026-11-15 18:12:00", "%Y-%m-%d %H:%M:%S"))
HOURS = max(0.1, (time.time() - SINCE) / 3600)


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    print(f"=== 18:12 之后，共 {HOURS:.1f} 小时 ===")
    for tier in ("L0", "L1", "L2", "L3"):
        n = conn.execute(
            "SELECT COUNT(*) n FROM memory WHERE tier=? AND ts>=?", (tier, SINCE)
        ).fetchone()["n"]
        print(f"  {tier}  {n:4} 条   日均 {n / HOURS * 24:.1f}")

    print("\n=== L3 全部（按时间）===")
    l3 = conn.execute(
        "SELECT id,thread_status,thread_title,summary,source_ids FROM memory "
        "WHERE tier='L3' AND ts>=? ORDER BY ts", (SINCE,)
    ).fetchall()
    stat = collections.Counter(str(r["thread_status"]) for r in l3)
    print("  形态:", dict(stat))
    l3_texts = []
    for r in l3:
        body = str(r["summary"] or "")
        l3_texts.append((r["id"], body))
        print(f"\n  [{r['id']}/{r['thread_status']}] {r['thread_title']}")
        print(f"    {body[:150]}")

    # 和 L1 的重合：L3 与某条 L1 用同一批来源，就算重复
    print("\n=== L3 与 L1 是否重复（同一批来源）===")
    l1 = conn.execute(
        "SELECT id,source_ids,text FROM memory WHERE tier='L1' AND ts>=? ORDER BY ts", (SINCE,)
    ).fetchall()
    l1_src = {}
    for r in l1:
        try:
            ids = frozenset(int(x) for x in __import__("json").loads(r["source_ids"] or "[]"))
        except Exception:
            continue
        l1_src[ids] = int(r["id"])
    dup = 0
    for r in l3:
        try:
            ids = frozenset(int(x) for x in __import__("json").loads(r["source_ids"] or "[]"))
        except Exception:
            continue
        hit = l1_src.get(ids)
        if hit:
            dup += 1
            print(f"  L3 {r['id']} 与 L1 {hit} 来源完全相同")
    print(f"  重复 {dup} / {len(l3)}")

    print("\n=== L1 抽样（最近 5 条）===")
    for r in conn.execute(
        "SELECT id,text FROM memory WHERE tier='L1' AND ts>=? ORDER BY ts DESC LIMIT 5", (SINCE,)
    ):
        print(f"  [{r['id']}] {str(r['text'])[:110]}")


if __name__ == "__main__":
    main()
