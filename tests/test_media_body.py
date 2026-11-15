"""纯表情/纯图片轮次：媒体行要进正文，否则这一轮在记忆里是空的。

只放在 bridge-note 里的话，插件写记忆前会把整段剥掉 ——
剥完 keptUser 为空，直接 return，连 /hook/turn-end 都不调。
表现就是：她明明看见那张图、也回了话，但 L0 里查不到这一轮。
"""
from __future__ import annotations

import unittest

from bridge import promote_media_body


class PromoteMediaBodyTest(unittest.TestCase):
    def test_纯表情进正文(self) -> None:
        notes = ["[表情包：D:/inbox/a.jpg]", "（库里已有：label=捏脸肥鱼）"]
        out = promote_media_body("", notes)
        self.assertEqual(out, "[表情包：D:/inbox/a.jpg]")

    def test_纯图片进正文(self) -> None:
        out = promote_media_body("   ", ["[图片：D:/inbox/b.jpg]"])
        self.assertEqual(out, "[图片：D:/inbox/b.jpg]")

    def test_有文字时不动(self) -> None:
        notes = ["[表情包：D:/inbox/a.jpg]"]
        self.assertEqual(promote_media_body("脖子有点僵", notes), "脖子有点僵")

    def test_表情库说明不进正文(self) -> None:
        notes = [
            "[表情包：D:/inbox/a.jpg]",
            "（库里已有：label=无；caption=黄色蛋形）",
        ]
        out = promote_media_body("", notes)
        self.assertNotIn("库里已有", out)

    def test_多张都带上(self) -> None:
        notes = ["[图片：a.jpg]", "[表情包：b.jpg]", "（库里已有：x）"]
        out = promote_media_body("", notes)
        self.assertIn("a.jpg", out)
        self.assertIn("b.jpg", out)

    def test_没有媒体就还是空(self) -> None:
        self.assertEqual(promote_media_body("", ["（库里已有：x）"]), "")


if __name__ == "__main__":
    unittest.main()
