"""增量合并的回归测试。不联网，不碰数据库。

为什么单独测这个：merge_profile 是「画像不许丢内容」的唯一防线。
之前标题写成「他的价值取向」而代码只认「他看重什么」，
整组 8 条在第一次合并时就没了 —— 这种错不会报错，只会安静地少一半。

跑法：python test_profile_merge.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tasks.profile import _parse_blocks, merge_profile, split_profile  # noqa: E402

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


def test_不改就一字不差() -> None:
    assert merge_profile(SAMPLE, {}, []) == SAMPLE.strip()


def test_新增只追加不重写() -> None:
    merged = merge_profile(SAMPLE, {"preferences": ["主人爱白饭梗"]}, [])
    parts = split_profile(merged)
    assert parts["preferences"] == ["主人喜欢许嵩的歌", "主人爱白饭梗"]
    assert "主人是计算机专业的大四学生" in merged
    assert len(merged) > len(SAMPLE)


def test_删除只删那一行() -> None:
    merged = merge_profile(SAMPLE, {}, ["主人说话短，习惯一句一句发"])
    assert "主人说话短" not in merged
    assert "主人喜欢许嵩的歌" in merged


def test_重复的不再追加() -> None:
    merged = merge_profile(SAMPLE, {"preferences": ["主人喜欢许嵩的歌"]}, [])
    assert merged == SAMPLE.strip()


def test_新组补在末尾() -> None:
    only_two = "**他是谁**\n- 主人是计算机专业的大四学生\n"
    merged = merge_profile(only_two, {"values": ["主人认为让人变强靠鼓励"]}, [])
    assert "**他的价值取向**" in merged
    assert merged.index("他是谁") < merged.index("他的价值取向")


def test_认不出的组必须留下() -> None:
    weird = SAMPLE + "\n**他随口说过的话**\n- 这句不能丢\n"
    merged = merge_profile(weird, {"appearance": ["他做事会先停半拍"]}, [])
    assert "这句不能丢" in merged
    assert "他做事会先停半拍" in merged


def test_组被删空就整组不输出() -> None:
    merged = merge_profile(SAMPLE, {}, ["主人喜欢许嵩的歌"])
    assert "**他的偏好**" not in merged
    assert "**他是谁**" in merged


def test_解析保留顺序和未知标题() -> None:
    blocks = _parse_blocks(SAMPLE + "\n**别的**\n- x\n")
    assert [b["title"] for b in blocks][-1] == "别的"
    assert blocks[-1]["key"] is None
    assert blocks[0]["key"] == "stable_facts"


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
