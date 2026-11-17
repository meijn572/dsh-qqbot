"""关系从人格里拆出来：新增 relationship 表的读写，替换 get_relationship。

原来「最近的关系」读 diary 表最后一条有 relationship 的日记，
日记停了之后就冻在 11-15。改成读 relationship 表。
"""
import io
import sys

sys.stdout.reconfigure(encoding="utf-8")
TARGET = r"D:\QQBot\dshbot\service\memory_core.py"

OLD = '''    def get_relationship(self) -> dict:
        """最近的关系状态：取最近一条写了 relationship 的日记。

        以前单独存 relationship_state，现在并进中间层——
        这样每天的关系状态留下一条历史，而不是被覆盖。
        """
        try:
            row = self.conn.execute(
                "SELECT date,relationship,created_at FROM diary "
                "WHERE relationship!='' ORDER BY date DESC LIMIT 1"
            ).fetchone()
        except Exception:
            row = None
        if row is not None:
            return {
                "summary": str(row["relationship"] or ""),
                "date": str(row["date"] or ""),
                "evidence_ids": [],
                "updated_at": float(row["created_at"] or 0),
            }
        return {"summary": "", "date": "", "evidence_ids": [], "updated_at": 0.0}
'''

NEW = '''    # ---------- 关系 ----------
    # 两节：recent（最近关系，会变）/ bond（我们之间，攒下来的）。
    # 原来写在 persona.constitution 里，跟着人格段走；但它们讲的是
    # 「我和他之间」，不是「我是谁」，而且变化速度差得远，混在一起互相干扰。

    RELATIONSHIP_SLOTS = ("recent", "bond")

    def get_relationship(self) -> dict:
        """最近的关系状态。给 /state 用，summary 取 recent 那节。

        原来读 diary 表最后一条有 relationship 的日记 —— 日记停写之后就冻住了。
        现在读独立的 relationship 表。
        """
        row = None
        try:
            row = self.conn.execute(
                "SELECT text,updated_at FROM relationship WHERE slot='recent'"
            ).fetchone()
        except Exception:  # noqa: BLE001
            row = None
        if row is None:
            return {"summary": "", "date": "", "evidence_ids": [], "updated_at": 0.0}
        updated = float(row["updated_at"] or 0)
        return {
            "summary": str(row["text"] or ""),
            "date": time.strftime("%Y-%m-%d", time.localtime(updated)) if updated else "",
            "evidence_ids": [],
            "updated_at": updated,
        }

    def get_relationship_slot(self, slot: str) -> dict:
        """取一节关系正文。slot: recent / bond。"""
        slot = str(slot or "").strip()
        if slot not in self.RELATIONSHIP_SLOTS:
            return {"slot": slot, "text": "", "updated_at": 0.0}
        try:
            row = self.conn.execute(
                "SELECT text,updated_at FROM relationship WHERE slot=?", (slot,)
            ).fetchone()
        except Exception:  # noqa: BLE001
            row = None
        if row is None:
            return {"slot": slot, "text": "", "updated_at": 0.0}
        return {"slot": slot, "text": str(row["text"] or ""),
                "updated_at": float(row["updated_at"] or 0)}

    def get_relationships(self) -> dict[str, dict]:
        """两节一起取。拼人格段时用。"""
        return {s: self.get_relationship_slot(s) for s in self.RELATIONSHIP_SLOTS}

    def set_relationship_slot(self, slot: str, text: str) -> dict:
        """写一节。没传过就插入，传过就覆盖。"""
        slot = str(slot or "").strip()
        if slot not in self.RELATIONSHIP_SLOTS:
            raise ValueError(f"未知的关系槽位：{slot}")
        now = time.time()
        self.conn.execute(
            "INSERT INTO relationship(slot, text, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(slot) DO UPDATE SET text=excluded.text, updated_at=excluded.updated_at",
            (slot, str(text or ""), now),
        )
        self.conn.commit()
        return {"slot": slot, "text": str(text or ""), "updated_at": now}
'''

src = io.open(TARGET, encoding="utf-8-sig").read()
if src.count(OLD) != 1:
    print("次数不对:", src.count(OLD))
    raise SystemExit(1)
src = src.replace(OLD, NEW)
io.open(TARGET, "w", encoding="utf-8").write(src)
print("已替换 get_relationship，并加了三个关系读写方法")
