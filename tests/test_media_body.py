"""纯表情/纯图片轮次：正文补一行可读标记，不带路径。

只放在 bridge-note 里的话，插件写记忆前会把整段剥掉 ——
剥完 keptUser 为空，直接 return，连 /hook/turn-end 都不调。
表现就是：她明明回了话，但 L0 里查不到这一轮。

正文只放 `[表情包]` / `[图片]`：
    路径只对这台机器有意义，进 L1/L3 素材就是噪声
    溯源靠 L0 的 img:sha256 标签
    表情叫什么由插件补 [[sticker:label]]，这边写会重复
"""
from __future__ import annotations

import unittest

from bridge import promote_media_body


class PromoteMediaBodyTest(unittest.TestCase):
    def test_纯表情写成可读标记(self) -> None:
        notes = ["[表情包：D:/inbox/a.jpg]", "（库里已有：label=捏脸肥鱼）"]
        self.assertEqual(promote_media_body("", notes), "[表情包]")

    def test_不带路径(self) -> None:
        notes = ["[表情包：D:/inbox/a.jpg]"]
        out = promote_media_body("", notes)
        self.assertNotIn("inbox", out)
        self.assertNotIn(".jpg", out)

    def test_纯图片(self) -> None:
        self.assertEqual(promote_media_body("  ", ["[图片：D:/inbox/b.jpg]"]), "[图片]")

    def test_有文字时不动(self) -> None:
        notes = ["[表情包：D:/inbox/a.jpg]"]
        self.assertEqual(promote_media_body("脖子有点僵", notes), "脖子有点僵")

    def test_库内说明不算媒体(self) -> None:
        self.assertEqual(promote_media_body("", ["（库里已有：label=无）"]), "")

    def test_两种都有就都写上(self) -> None:
        out = promote_media_body("", ["[图片：a.jpg]", "[表情包：b.jpg]"])
        self.assertEqual(out, "[图片]\n[表情包]")

    def test_同类多张只写一次(self) -> None:
        out = promote_media_body("", ["[表情包：a.jpg]", "[表情包：b.jpg]"])
        self.assertEqual(out, "[表情包]")


if __name__ == "__main__":
    unittest.main()
