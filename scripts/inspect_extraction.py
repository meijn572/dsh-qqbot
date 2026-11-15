"""提取侧体检：L1/L3 的结构性问题，只看能自动判的部分。

不看忠实度（那个只能人工核对）。看的是：
    一条一条复写     一段对话切出多少条
    来源缺失         source_ids 空的比例
    分层失衡         L1 和 L3 的条数比
    自我重复         文本重复
"""
import collections
import json
import sqlite3

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    for tier in ("L1", "L2", "L3"):
        rows = conn.execute(
            "SELECT id, text, source_ids, tags, ts FROM memory WHERE tier=?", (tier,)
        ).fetchall()
        n = len(rows)
        no_src = sum(1 for r in rows if not (r["source_ids"] or "[]").strip("[] \t\n"))
        short = sum(1 for r in rows if len(str(r["text"] or "")) < 20)
        seen = collections.Counter(str(r["text"] or "").strip() for r in rows)
        dup = sum(1 for _, c in seen.items() if c > 1)
        print(f"{tier}  {n} 条   来源空 {no_src} ({no_src / n:.0%})   "
              f"短于20字 {short}   重复文本 {dup}")

    print("\n每段对话切出几条 L1（按 tags 里的 session 分组，取前 10 段）：")
    groups: dict[str, int] = {}
    for r in conn.execute("SELECT text, tags FROM memory WHERE tier='L1'"):
        try:
            tags = json.loads(r["tags"] or "[]")
        except Exception:
            continue
        for t in tags:
            if str(t).startswith("session:"):
                groups[str(t)] = groups.get(str(t), 0) + 1
    for key, count in sorted(groups.items(), key=lambda kv: -kv[1])[:10]:
        print(f"   {key[:42]}  {count} 条")

    print("\nL3 的状态分布：")
    for r in conn.execute(
        "SELECT thread_status, COUNT(*) n FROM memory WHERE tier='L3' GROUP BY thread_status"
    ):
        print(f"   {r['thread_status']!r}  {r['n']}")

    print("\nL1 短于 20 字的（最近 12 条）：")
    for r in conn.execute(
        "SELECT id, text FROM memory WHERE tier='L1' AND length(text)<20 "
        "ORDER BY ts DESC LIMIT 12"
    ):
        print(f"   [{r['id']}] {r['text']}")

    print("\nL1 没有来源的（最近 8 条）：")
    for r in conn.execute(
        "SELECT id, text FROM memory WHERE tier='L1' "
        "AND (source_ids IS NULL OR source_ids='[]') ORDER BY ts DESC LIMIT 8"
    ):
        print(f"   [{r['id']}] {str(r['text'])[:60]}")

    print("\nL3 是 standalone 的（最近 6 条）：")
    for r in conn.execute(
        "SELECT id, thread_title, summary FROM memory "
        "WHERE tier='L3' AND thread_status='standalone' ORDER BY ts DESC LIMIT 6"
    ):
        title = str(r["thread_title"] or "")[:20]
        body = str(r["summary"] or "")[:70]
        print(f"   [{r['id']}] {title} · {body}")


if __name__ == "__main__":
    main()
