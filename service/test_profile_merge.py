"""画像增量的回归测试。不联网，不碰数据库。

为什么单独测这个：apply_ops 是「画像不许丢内容」的唯一防线。
之前标题写成「他的价值取向」而代码只认「他看重什么」，
整组 8 条在第一次合并时就没了 —— 这种错不会报错，只会安静地少一半。

现在画像分十组，标题长得像小作文（「价值观、动机与意义感」），
比四个字的短标题更容易写错一个字就整组失联，所以这里逐个核对十组。

跑法：python test_profile_merge.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tasks.profile import (  # noqa: E402
    GROUPS,
    _clean_ops,
    _parse_blocks,
    apply_ops,
    split_profile,
)

# 用真实标题写：测试里的标题和 GROUPS 里不一致，这条测试就没有意义
SAMPLE = """**身份角色与社会关系图谱**
- 主人是计算机专业的大四学生
- 主人最近在准备毕业论文

**习惯、仪式与生活节律**
- 主人说话短，习惯一句一句发

**兴趣、能力与审美偏好**
- 主人喜欢许嵩的歌

**价值观、动机与意义感**
- 主人认为优秀和吃苦只是换甜的手段
"""

HERE = {"identity", "rhythm", "interest", "values"}


def test_十组标题都认得出来() -> None:
    """每个 GROUPS 里的标题都必须能被认回去，否则那组永远改不动。"""
    for key, title in GROUPS.items():
        blocks = _parse_blocks(f"**{title}**\n- x\n")
        assert blocks[0]["key"] == key, (title, blocks[0]["key"])


def test_四组样本认得出来() -> None:
    parts = split_profile(SAMPLE)
    assert set(parts) == HERE, parts
    assert sum(len(v) for v in parts.values()) == 5


def test_换个标题也认得() -> None:
    alt = SAMPLE.replace("价值观、动机与意义感", "他看重什么").replace(
        "身份角色与社会关系图谱", "他是谁")
    parts = split_profile(alt)
    assert set(parts) == HERE, parts


def test_短标题是别名() -> None:
    """十组标题的后半截被当成简称写下来了，也得认。"""
    alt = SAMPLE.replace("价值观、动机与意义感", "价值观与动机").replace(
        "习惯、仪式与生活节律", "习惯与生活节律")
    parts = split_profile(alt)
    assert set(parts) == HERE, parts


def test_没有操作就一字不差() -> None:
    text, stats = apply_ops(SAMPLE, [])
    assert text == SAMPLE.strip()
    assert sum(stats["ops"].values()) == 0


def test_add_只追加到组末尾() -> None:
    text, stats = apply_ops(SAMPLE, [
        {"op": "add", "group": "interest", "text": "主人爱白饭梗"},
    ])
    parts = split_profile(text)
    assert parts["interest"] == ["主人喜欢许嵩的歌", "主人爱白饭梗"]
    assert stats["ops"]["add"] == 1
    assert "主人是计算机专业的大四学生" in text


def test_add_重复的不加() -> None:
    text, stats = apply_ops(SAMPLE, [
        {"op": "add", "group": "interest", "text": "主人喜欢许嵩的歌"},
    ])
    assert text == SAMPLE.strip()
    assert stats["ops"]["add"] == 0


def test_add_到没有的组会新建() -> None:
    only_one = "**身份角色与社会关系图谱**\n- 主人是计算机专业的大四学生\n"
    text, _ = apply_ops(only_one, [
        {"op": "add", "group": "boundary", "text": "主人不喜欢被追问私事"},
    ])
    assert "**边界、敏感点与防御机制**" in text
    assert text.index("身份角色") < text.index("边界、敏感点")


def test_edit_就地替换位置不变() -> None:
    text, stats = apply_ops(SAMPLE, [
        {"op": "edit", "from": "主人喜欢许嵩的歌",
         "to": "主人喜欢许嵩的歌，尤其《如果当时》的戏腔"},
    ])
    parts = split_profile(text)
    assert parts["interest"] == ["主人喜欢许嵩的歌，尤其《如果当时》的戏腔"]
    assert stats["ops"]["edit"] == 1
    # 位置没动：还在原来的组里、原来那条的位置
    assert split_profile(text)["identity"][0] == "主人是计算机专业的大四学生"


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
    assert parts["identity"] == ["主人是计算机专业的大四学生，正在准备毕业论文"]
    assert stats["ops"]["merge"] == 1


def test_from_对不上就跳过并记下来() -> None:
    text, stats = apply_ops(SAMPLE, [
        {"op": "drop", "from": "这条画像里根本没有"},
        {"op": "add", "group": "cognition", "text": "他做事会先停半拍"},
    ])
    assert text.count("他做事会先停半拍") == 1
    assert "这条画像里根本没有" in stats["missed"]
    assert stats["ops"]["drop"] == 0


def test_认不出的组必须留下() -> None:
    weird = SAMPLE + "\n**他随口说过的话**\n- 这句不能丢\n"
    text, _ = apply_ops(weird, [
        {"op": "add", "group": "cognition", "text": "他做事会先停半拍"},
    ])
    assert "这句不能丢" in text
    assert "他做事会先停半拍" in text


def test_组被删空就整组不输出() -> None:
    text, _ = apply_ops(SAMPLE, [{"op": "drop", "from": "主人喜欢许嵩的歌"}])
    assert "**兴趣、能力与审美偏好**" not in text
    assert "**身份角色与社会关系图谱**" in text


def test_解析保留顺序和未知标题() -> None:
    blocks = _parse_blocks(SAMPLE + "\n**别的**\n- x\n")
    assert [b["title"] for b in blocks][-1] == "别的"
    assert blocks[-1]["key"] is None
    assert blocks[0]["key"] == "identity"


def test_洗掉脏操作() -> None:
    ops, junk = _clean_ops([
        {"op": "add", "group": "interest", "text": "- 主人爱白饭梗"},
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
    ops, junk = _clean_ops([{"op": "add", "group": "兴趣、能力与审美偏好",
                             "text": "主人爱白饭梗"}])
    assert junk == 0
    assert ops[0]["group"] == "interest"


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
