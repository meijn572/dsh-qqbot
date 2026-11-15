"""画像增量的回归测试。不联网，不碰数据库。

为什么单独测这个：apply_ops 是「画像不许丢内容」的唯一防线。
之前标题写成「他的价值取向」而代码只认「他看重什么」，
整组 8 条在第一次合并时就没了 —— 这种错不会报错，只会安静地少一半。

跑法：python test_profile_merge.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tasks.profile import (  # noqa: E402
    _clean_ops,
    _parse_blocks,
    apply_ops,
    split_profile,
)

SAMPLE = """**他是谁**
- 主人是计算机专业的大四学生
- 主人最近在准备毕业论文

**他平时什么样子**
- 主人说话短，习惯一句一句发

**他的偏好**
- 主人喜欢许嵩的歌

**他的价值取向**
- 主人认为优秀和吃苦只是换甜的手段
"""


def test_四组都认得出来() -> None:
    parts = split_profile(SAMPLE)
    assert set(parts) == {"stable_facts", "appearance", "preferences", "values"}, parts
    assert sum(len(v) for v in parts.values()) == 5


def test_换个标题也认得() -> None:
    alt = SAMPLE.replace("他的价值取向", "他看重什么").replace("他是谁", "他是什么样的人")
    parts = split_profile(alt)
    assert set(parts) == {"stable_facts", "appearance", "preferences", "values"}, parts


def test_没有操作就一字不差() -> None:
    text, stats = apply_ops(SAMPLE, [])
    assert text == SAMPLE.strip()
    assert sum(stats["ops"].values()) == 0


def test_add_只追加到组末尾() -> None:
    text, stats = apply_ops(SAMPLE, [
        {"op": "add", "group": "preferences", "text": "主人爱白饭梗"},
    ])
    parts = split_profile(text)
    assert parts["preferences"] == ["主人喜欢许嵩的歌", "主人爱白饭梗"]
    assert stats["ops"]["add"] == 1
    assert "主人是计算机专业的大四学生" in text


def test_add_重复的不加() -> None:
    text, stats = apply_ops(SAMPLE, [
        {"op": "add", "group": "preferences", "text": "主人喜欢许嵩的歌"},
    ])
    assert text == SAMPLE.strip()
    assert stats["ops"]["add"] == 0


def test_add_到没有的组会新建() -> None:
    only_two = "**他是谁**\n- 主人是计算机专业的大四学生\n"
    text, _ = apply_ops(only_two, [
        {"op": "add", "group": "values", "text": "主人认为让人变强靠鼓励"},
    ])
    assert "**他的价值取向**" in text
    assert text.index("他是谁") < text.index("他的价值取向")


def test_edit_就地替换位置不变() -> None:
    text, stats = apply_ops(SAMPLE, [
        {"op": "edit", "from": "主人喜欢许嵩的歌",
         "to": "主人喜欢许嵩的歌，尤其《如果当时》的戏腔"},
    ])
    parts = split_profile(text)
    assert parts["preferences"] == ["主人喜欢许嵩的歌，尤其《如果当时》的戏腔"]
    assert stats["ops"]["edit"] == 1
    # 位置没动：还在原来的组里、原来那条的位置
    assert split_profile(text)["stable_facts"][0] == "主人是计算机专业的大四学生"


def test_drop_只删那一行() -> None:
    text, stats = apply_ops(SAMPLE, [{"op": "drop", "from": "主人说话短，习惯一句一句发"}])
    assert "主人说话短" not in text
    assert "主人喜欢许嵩的歌" in text
    assert stats["ops"]["drop"] == 1


def test_merge_合起来放回第一条的位置() -> None:
    text, stats = apply_ops(SAMPLE, [{
        "op": "merge",
        "from": ["主人是计算机专业的大四学生", "主人最近在准备毕业论文"],
        "to": "主人是计算机专业的大四学生，正在准备毕业论文",
    }])
    parts = split_profile(text)
    assert parts["stable_facts"] == ["主人是计算机专业的大四学生，正在准备毕业论文"]
    assert stats["ops"]["merge"] == 1


def test_from_对不上就跳过并记下来() -> None:
    text, stats = apply_ops(SAMPLE, [
        {"op": "drop", "from": "这条画像里根本没有"},
        {"op": "add", "group": "appearance", "text": "他做事会先停半拍"},
    ])
    assert text.count("他做事会先停半拍") == 1
    assert "这条画像里根本没有" in stats["missed"]
    assert stats["ops"]["drop"] == 0


def test_认不出的组必须留下() -> None:
    weird = SAMPLE + "\n**他随口说过的话**\n- 这句不能丢\n"
    text, _ = apply_ops(weird, [
        {"op": "add", "group": "appearance", "text": "他做事会先停半拍"},
    ])
    assert "这句不能丢" in text
    assert "他做事会先停半拍" in text


def test_组被删空就整组不输出() -> None:
    text, _ = apply_ops(SAMPLE, [{"op": "drop", "from": "主人喜欢许嵩的歌"}])
    assert "**他的偏好**" not in text
    assert "**他是谁**" in text


def test_解析保留顺序和未知标题() -> None:
    blocks = _parse_blocks(SAMPLE + "\n**别的**\n- x\n")
    assert [b["title"] for b in blocks][-1] == "别的"
    assert blocks[-1]["key"] is None
    assert blocks[0]["key"] == "stable_facts"


def test_洗掉脏操作() -> None:
    ops, junk = _clean_ops([
        {"op": "add", "group": "preferences", "text": "- 主人爱白饭梗"},
        {"op": "add", "group": "不存在的组", "text": "x"},
        {"op": "add", "group": "values"},
        {"op": "drop"},
        {"op": "edit", "from": "a"},
        {"op": "merge", "from": ["只有一条"], "to": "合不了"},
        {"op": "rewrite", "text": "整份重写"},
        "不是字典",
    ])
    assert len(ops) == 1, ops
    assert ops[0]["text"] == "主人爱白饭梗"      # 前缀被剥掉了
    assert junk == 7


def test_中文标题当组名也认() -> None:
    ops, junk = _clean_ops([{"op": "add", "group": "他的偏好", "text": "主人爱白饭梗"}])
    assert junk == 0
    assert ops[0]["group"] == "preferences"


def main() -> None:
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_")]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  ok   {name}")
        except AssertionError as exc:
            failed += 1
            print(f"  FAIL {name}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} 通过")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
