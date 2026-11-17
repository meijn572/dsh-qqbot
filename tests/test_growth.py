"""Phase 3 growth 测试：只测纯格式/解析，不调 LLM。"""
from __future__ import annotations

import unittest

from qqbot.domains.growth.proposals import load_proposals, set_status
from qqbot.domains.growth.style import _similar, style_block


class GrowthTest(unittest.TestCase):
    def test_style_block(self) -> None:
        text = "前面\n<!-- style:begin -->\n- 短句\n<!-- style:end -->\n后面"
        self.assertEqual(style_block(text), "- 短句")

    def test_style_block_missing(self) -> None:
        self.assertEqual(style_block("没有标记"), "")

    def test_similar(self) -> None:
        self.assertTrue(_similar("- 短句，结论在前", "- 短句，结论在前"))
        self.assertFalse(_similar("完全不一样", "另一段内容"))

    def test_proposals_file_shape(self) -> None:
        """候选文件是后端和面板共读的那一份，形状必须稳定。

        人格复盘搬去后端之后，写文件的是 service/tasks/review.py；
        面板这边只读、只改状态。两边认的是同一个 {version, items} 结构。
        """
        items = load_proposals()
        self.assertIsInstance(items, list)
        for item in items:
            self.assertIn("id", item)
            self.assertIn("target", item)
            self.assertIn("status", item)

    def test_set_status_unknown_id(self) -> None:
        self.assertFalse(set_status("不存在的-id", "applied"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
