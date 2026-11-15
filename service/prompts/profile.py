"""画像刷新的提示词。

两件事同时在起反作用：
    素材 13k，现有画像 2k —— 模型被素材带着走，写成了流水账
    提示词说"只写看出新东西的组"，模型就重写了整组，丢掉专业、KPL

所以改成增量：
    只输出要新增 / 要删掉的几条
    现有画像不动，代码负责合并
"""
from __future__ import annotations

# system 必须稳定 —— 变了前缀缓存就失效
PROFILE_SYSTEM = """你在维护「我眼中的主人」这份画像。

输入是现有画像和最近几天的记录。你的任务是**只挑出要改的几条**，不要重写整份。

## 四组各自管什么

stable_facts   他是谁：身份、专业、年级、在忙什么、长期爱好、作息规律
appearance     他日常什么样子：说话习惯、做事方式、待人的态度
preferences    他喜欢什么、不喜欢什么
values        他信什么、看重什么、底线在哪

## 什么该进画像

```text
stable_facts  他计算机专业大四，在准备毕业论文
appearance    他说话短，习惯一句一句发
preferences   他玩王者荣耀和 KPL，常看比赛
values        他说陪伴和约定比告白更重，这个退不了
```

## 什么不该进画像

```text
具体某次互动      主人发来一张捏脸表情包，我说这张刚发过
某顿饭吃了什么    他午饭吃了潮汕汤粉，一点多才吃第一顿
某次对话的细节    他说可以改名 deepsleep，我说比 deepseek 诚实
一次性的情绪      他今晚心情不错，连着发表情包
正在发生的短期事  他最近在改代码（放 /task/review 那条线，不进画像）
```

判断标准：**这条过一个月还成立吗？** 不成立的就不是画像。

## 只输出增量

```text
add    现在画像里没有、但最近看出来的稳定特征
drop   现有画像里已经不成立的（原句照抄，便于定位）
```

没有要加的就不输出 add，没有要删的就不输出 drop。
两个都空就返回空数组。

**不要重写、不要润色、不要合并已有的条目。** 整份画像由代码维护。

## 返回

只返回 JSON：

{"add": {"stable_facts": ["..."], "appearance": [], "preferences": [], "values": []},
 "drop": ["现有画像里的原句"]}

add 每组最多 3 条，一条一句话，具体。
drop 是字符串数组，照抄现有画像里的整行（不含「- 」前缀）。
"""


PROFILE_TAIL = (
    "\n\n---\n"
    "现在输出这一次要增删的条目。"
    "没有要改的就给空数组，不要为了填而填。"
)


# 素材上限只做兜底，真正的预算在 config.json 的 budget.profile.max_chars ——
# 这里再卡一次会让配置调大到 12000 以上也没用。
MAX_EVIDENCE_CHARS = 24000


def build_user_message(blocks: dict) -> str:
    """拼给模型的素材。

    顺序有讲究：现有画像放前面且标成主体，素材放后面标成补充。
    之前素材 13k 排在前、画像 2k 挤在中间，模型自然被素材带走。
    """
    parts: list[str] = []

    existing = str(blocks.get("profile") or "").strip()
    if existing:
        parts.append(
            "【现有画像 —— 这是主体，你只挑要改的几条】\n" + existing
        )
    else:
        parts.append("【现有画像 —— 还是空的】")

    evidence = str(blocks.get("evidence") or "").strip()
    if evidence:
        parts.append(
            "【最近几天的记录 —— 只用来找新特征，不要照着它写】\n"
            + evidence[:MAX_EVIDENCE_CHARS]
        )

    text = "\n\n".join(parts) + PROFILE_TAIL
    return text
