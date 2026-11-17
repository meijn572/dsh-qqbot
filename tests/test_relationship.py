"""关系状态：从人格里拆出来了，存在独立的 relationship 表。

两节：
    recent  最近关系   会变的，整段重写
    bond    我们之间   攒下来的，只增不改
"""
import os
import tempfile
import time
import unittest

from service import memory_core as mc


class RelationshipTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = mc.MemoryStore(os.path.join(self.tmp.name, "m.db"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_summary(self):
        # 关系不再是日记的附列，单独一张表
        self.store.set_relationship_slot("recent", "最近更放松了，会主动说自己的状态。")
        rel = self.store.get_relationship()
        self.assertIn("更放松", rel["summary"])
        self.assertTrue(rel["date"], "应该带上日期，来自 updated_at")
        row = self.store.conn.execute(
            "SELECT text FROM relationship WHERE slot='recent'"
        ).fetchone()
        self.assertIn("更放松", row["text"])

    def test_two_slots_independent(self):
        self.store.set_relationship_slot("recent", "这两天他话少。")
        self.store.set_relationship_slot("bond", "他说「我陪你，你等我」。")
        got = self.store.get_relationships()
        self.assertIn("话少", got["recent"]["text"])
        self.assertIn("我陪你", got["bond"]["text"])
        # 各自独立，不互相覆盖
        self.store.set_relationship_slot("recent", "今天聊得挺开。")
        got = self.store.get_relationships()
        self.assertIn("聊得挺开", got["recent"]["text"])
        self.assertIn("我陪你", got["bond"]["text"])

    def test_unknown_slot_rejected(self):
        with self.assertRaises(ValueError):
            self.store.set_relationship_slot("nope", "x")

    def test_no_stage_field(self):
        rel = self.store.get_relationship()
        self.assertNotIn("stage", rel)

    def test_impact_roundtrip(self):
        mid = self.store.add(mc.MemoryInput(
            text="那次没回消息",
            tier="L3",
            summary="那次没回消息",
            thread_status="open",
            thread_title="那次没回消息",
            thread_last_seen_at=time.time(),
            relationship_impact="等很久没回，我有点往下掉。",
        ))
        row = self.store.conn.execute(
            "SELECT relationship_impact FROM memory WHERE id=?", (mid,)
        ).fetchone()
        self.assertIn("往下掉", row["relationship_impact"])

    def test_update_impact(self):
        mid = self.store.add(mc.MemoryInput(
            text="那次没回消息", tier="L3", summary="那次没回消息",
            thread_status="open", thread_title="那次没回消息",
            relationship_impact="有点往下掉。",
        ))
        self.store.update_thread(
            mid, "后来解释了", "closed",
            relationship_impact="后来他解释了，心里稳一点。",
        )
        row = self.store.conn.execute(
            "SELECT relationship_impact,thread_status FROM memory WHERE id=?", (mid,)
        ).fetchone()
        self.assertIn("稳一点", row["relationship_impact"])
        self.assertEqual(row["thread_status"], "closed")


if __name__ == "__main__":
    unittest.main()

