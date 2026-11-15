"""现有 open / closed / dormant 的 L3 长什么样，用来检验新判据会不会太窄。"""
import sqlite3

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"

SQL = (
    "SELECT id,thread_status,thread_title,summary,memorability FROM memory "
    "WHERE tier='L3' AND thread_status IN ('open','closed','dormant') ORDER BY ts DESC"
)


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(SQL).fetchall()
    print(f"open/closed/dormant 共 {len(rows)} 条\n")
    for r in rows:
        title = str(r["thread_title"] or "")[:20]
        body = str(r["summary"] or "")[:64].replace("\n", " ")
        print(f"[{r['id']}/{r['thread_status']}/{float(r['memorability'] or 0):.1f}] {title} | {body}")


if __name__ == "__main__":
    main()
