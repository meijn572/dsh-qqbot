"""两条 L1 之间没有 L0 —— 是一次 batch 产了两条，还是别的？"""
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id,tier,ts,text FROM memory WHERE tier IN ('L0','L1') ORDER BY id"
    ).fetchall()

    prev_l1 = None
    zero_pairs = []
    for r in rows:
        if r["tier"] == "L1":
            if prev_l1 is not None:
                zero_pairs.append((prev_l1, r))
            prev_l1 = r
        else:
            prev_l1 = None

    print(f"相邻 L1 之间没有 L0 的对数：{len(zero_pairs)}\n")
    for a, b in zero_pairs[:6]:
        print(f"[{a['id']}] {time.strftime('%m-%d %H:%M:%S', time.localtime(a['ts']))} {str(a['text'])[:80]}")
        print(f"[{b['id']}] {time.strftime('%m-%d %H:%M:%S', time.localtime(b['ts']))} {str(b['text'])[:80]}")
        print()


if __name__ == "__main__":
    main()
