"""看换视角之后的新产出：还有多少「我猜」、多少「他说…我说…」骨架。"""
import re
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
SINCE = time.mktime(time.strptime("2026-11-16 01:00:00", "%Y-%m-%d %H:%M:%S"))

SKELETON = re.compile(r"(他说|她又说|我说|他问)")


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    cut = SINCE

    for tier in ("L1", "L3"):
        rows = conn.execute(
            f"SELECT id,text,ts FROM memory WHERE tier=? AND ts>=? ORDER BY ts",
            (tier, cut),
        ).fetchall()
        n = len(rows)
        guess = [r["id"] for r in rows if "我猜" in str(r["text"])]
        pairs = [
            r["id"] for r in rows
            if str(r["text"]).count("他说") >= 1 and str(r["text"]).count("我说") >= 1
        ]
        print(f"=== {tier}  {n} 条")
        print(f"    带「我猜」      {len(guess)}  ({len(guess) / max(1, n):.0%})  {guess}")
        print(f"    「他说+我说」有  {len(pairs)}  ({len(pairs) / max(1, n):.0%})  {pairs}")
        print(f"    平均长度        {sum(len(str(r['text'])) for r in rows) / max(1, n):.0f} 字")
        print()

    print("=== L3 最近 6 条全文 ===")
    for r in conn.execute(
        "SELECT id,text FROM memory WHERE tier='L3' AND ts>=? ORDER BY ts DESC LIMIT 6", (cut,)
    ):
        print(f"\n[{r['id']}] {r['text']}")

    print("\n=== L1 最近 4 条 ===")
    for r in conn.execute(
        "SELECT id,text FROM memory WHERE tier='L1' AND ts>=? ORDER BY ts DESC LIMIT 4", (cut,)
    ):
        print(f"[{r['id']}] {r['text']}")


if __name__ == "__main__":
    main()
