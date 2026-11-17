"""清掉历史遗留的悬空依赖边（一端指向已删除的记忆）。"""
import sys

sys.path.insert(0, ".")
from memory_core import MemoryStore  # noqa: E402

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"

COUNT_SQL = (
    "SELECT COUNT(*) FROM memory_links "
    "WHERE NOT EXISTS (SELECT 1 FROM memory m WHERE m.id = memory_links.child_id) "
    "   OR NOT EXISTS (SELECT 1 FROM memory m WHERE m.id = memory_links.parent_id)"
)
DELETE_SQL = (
    "DELETE FROM memory_links "
    "WHERE NOT EXISTS (SELECT 1 FROM memory m WHERE m.id = memory_links.child_id) "
    "   OR NOT EXISTS (SELECT 1 FROM memory m WHERE m.id = memory_links.parent_id)"
)


def main() -> None:
    store = MemoryStore(DB)
    before = store.conn.execute("SELECT COUNT(*) FROM memory_links").fetchone()[0]
    bad = store.conn.execute(COUNT_SQL).fetchone()[0]
    print(f"链接 {before} 条，悬空 {bad} 条")
    if not bad:
        store.close()
        return

    store.conn.execute(DELETE_SQL)
    store.conn.commit()

    after = store.conn.execute("SELECT COUNT(*) FROM memory_links").fetchone()[0]
    left = store.conn.execute(COUNT_SQL).fetchone()[0]
    print(f"清理后：链接 {after} 条，悬空 {left} 条")
    store.close()


if __name__ == "__main__":
    main()
