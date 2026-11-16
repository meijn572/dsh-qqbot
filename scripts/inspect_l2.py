"""L2 现在装的是什么、活多久、有没有被用。"""
import collections
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    n = conn.execute("SELECT COUNT(*) n FROM memory WHERE tier='L2'").fetchone()["n"]
    print("L2 共", n, "条")

    st = collections.Counter()
    for r in conn.execute("SELECT l2_status, COUNT(*) n FROM memory WHERE tier='L2' GROUP BY l2_status"):
        st[str(r["l2_status"])] = r["n"]
    print("状态分布:", dict(st))

    alive = conn.execute(
        "SELECT COUNT(*) n FROM memory WHERE tier='L2' AND expires_at > ?", (time.time(),)
    ).fetchone()["n"]
    print("还没过期的:", alive)

    print("\n最近 6 条：")
    for r in conn.execute(
        "SELECT id,text,expires_at,l2_status FROM memory WHERE tier='L2' ORDER BY ts DESC LIMIT 6"
    ):
        days = (float(r["expires_at"] or 0) - time.time()) / 86400
        print(f"  [{r['id']}/{r['l2_status']}] 还剩 {days:.1f} 天 · {str(r['text'])[:70]}")

    print("\n晋升过的（promoted_to 非空）:")
    for r in conn.execute(
        "SELECT id,promoted_to,text FROM memory WHERE tier='L2' AND promoted_to IS NOT NULL LIMIT 5"
    ):
        print(f"  [{r['id']}] -> L{r['promoted_to']} {str(r['text'])[:50]}")


if __name__ == "__main__":
    main()
