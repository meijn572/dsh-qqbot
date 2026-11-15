"""主动说完，下次接话要记得自己刚说过什么。

主动消息是在 activity 会话里生成的，聊天会话里没有那句；
不回灌一句提醒，她接话时就不知道在接什么，表现为「刚说完就忘」。
"""
from __future__ import annotations

import time
import unittest

import bridge
from bridge import note_last_said, take_last_said


class LastSaidTest(unittest.TestCase):
    def setUp(self) -> None:
        bridge.LAST_SAID.clear()

    def test_note_then_take(self) -> None:
        note_last_said("private:1", "刚刷到一个讲海底热泉的视频")
        got = take_last_said("private:1")
        self.assertIn("刚刷到一个讲海底热泉的视频", got)
        self.assertIn("主动", got)

    def test_only_once(self) -> None:
        note_last_said("private:1", "在吗")
        self.assertTrue(take_last_said("private:1"))
        self.assertEqual(take_last_said("private:1"), "")

    def test_按会话分开(self) -> None:
        note_last_said("private:1", "给他说的")
        note_last_said("group:9", "给群里说的")
        self.assertIn("给他说的", take_last_said("private:1"))
        self.assertIn("给群里说的", take_last_said("group:9"))

    def test_太久的不再提醒(self) -> None:
        note_last_said("private:1", "很久以前说的")
        bridge.LAST_SAID["private:1"]["ts"] = time.time() - 7 * 3600
        self.assertEqual(take_last_said("private:1"), "")

    def test_空文本不记(self) -> None:
        note_last_said("private:1", "   ")
        self.assertEqual(take_last_said("private:1"), "")

    def test_没有记录时不给空话(self) -> None:
        self.assertEqual(take_last_said("private:404"), "")


if __name__ == "__main__":
    unittest.main()
