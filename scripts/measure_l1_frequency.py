"""L1 每天跑多少次 —— 用于算提示词长度带来的重复成本。"""
import collections
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
CUT = time.mktime(time.strptime("2026-11-14 00:00:00", "%Y-%m-%d %H:%M:%S"))


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT ts FROM memory WHERE tier='L1' AND ts>=? ORDER BY ts", (CUT,)
    ).fetchall()
    byday = collections.Counter(
        time.strftime("%m-%d", time.localtime(r["ts"])) for r in rows
    )
    days = len(byday)
    total = sum(byday.values())
    print("每天 L1 批次数：", dict(sorted(byday.items())))
    print(f"共 {days} 天 {total} 次，日均 {total / max(1, days):.1f} 次")
    # 粗略：中文约 1 字 ≈ 1.4 token
    for chars in (1808, 4062):
        per_day = total / max(1, days) * chars * 1.4
        print(f"  提示词 {chars} 字 → 日均 {per_day:,.0f} token 花在系统提示上")


if __name__ == "__main__":
    main()
