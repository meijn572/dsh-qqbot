"""看 11-16 13:56 前后那一批 L1：几条、各自来源是什么。"""
import json
import sqlite3
import time

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
START = time.mktime(time.strptime("2026-11-16 13:50:00", "%Y-%m-%d %H:%M:%S"))
END = time.mktime(time.strptime("2026-11-16 14:05:00", "%Y-%m-%d %H:%M:%S"))


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    rows = conn.execute(
        "SELECT id,text,ts,source_ids FROM memory WHERE tier='L1' AND ts BETWEEN ? AND ? ORDER BY ts",
        (START, END),
    ).fetchall()
    print(f"13:50–14:05 的 L1 共 {len(rows)} 条\n")

    for r in rows:
        stamp = time.strftime("%H:%M:%S", time.localtime(r["ts"]))
        print(f"[{r['id']}] {stamp}  {r['text']}")
        try:
            ids = [int(x) for x in json.loads(r["source_ids"] or "[]")]
        except Exception:
            ids = []
        if ids:
            marks = ",".join("?" for _ in ids)
            for s in conn.execute(
                f"SELECT id,text FROM memory WHERE id IN ({marks}) ORDER BY id", ids
            ):
                body = str(s["text"]).replace("\n", " / ")[:150]
                print(f"      L0 {s['id']}: {body}")
        print()


if __name__ == "__main__":
    main()
