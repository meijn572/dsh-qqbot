"""刚发的三轮：L0 有没有都进来、批次跑了没、L1 抽成什么样。"""
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row


def fmt(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts)) if ts else "-"


now = time.time()
since = now - 3600

print("=== 最近一小时的 L0 ===")
rows = conn.execute(
    "SELECT id, text, ts, tags FROM memory WHERE tier='L0' AND ts>=? ORDER BY ts ASC",
    (since,),
).fetchall()
print(f"共 {len(rows)} 条")
for r in rows:
    print(f"  [{r['id']}] {fmt(r['ts'])} {str(r['text'])[:70]!r} tags={r['tags']}")

print("\n=== 最近一小时的 L1 ===")
rows = conn.execute(
    "SELECT id, text, ts, source_ids FROM memory WHERE tier='L1' AND ts>=? ORDER BY ts ASC",
    (since,),
).fetchall()
print(f"共 {len(rows)} 条")
for r in rows:
    print(f"  [{r['id']}] {str(r['text'])[:70]!r} src={r['source_ids']}")

print("\n=== 批次游标与错误 ===")
for k in ("batch_l0_last", "batch_last_error", "batch_last_error_at", "batch_last_raw"):
    row = conn.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    val = (row["v"] if row else None) or ""
    print(f"  {k} = {str(val)[:200]!r}")

print("\n=== 最后一条 L0 的 id 与游标对比 ===")
m = conn.execute("SELECT MAX(id) m FROM memory WHERE tier='L0'").fetchone()["m"]
print(f"  最大 L0 id = {m}")

print("\n=== task_session ===")
for r in conn.execute("SELECT task,turns,pressure,updated_at FROM task_session ORDER BY task"):
    print(f"  {r['task']:12} turns={r['turns']} pressure={r['pressure']} at={fmt(r['updated_at'])}")
