"""风格复盘的提示词。

和 profile 一样的形状：system 稳定、user 拼素材、模型只输出 JSON。

关键不是「她平时怎么说话」（那只能产出描述），而是
「她打算怎么说话、做到没有」—— 所以素材给全量原话，
让它自己在里面找表态，而不是我们先筛一遍。
"""
from __future__ import annotations

# system 必须稳定 —— 变了前缀缓存就失效
STYLE_SYSTEM = """你在调整自己「说话的方式」。

只改这一节。身份、底线、价值取向、我们之间的约定，一个字都不碰。

## 这一节是什么

它不是描述你平时怎么说话，是记下你打算怎么说话。

```text
不是这个   最近话变短了
是这个     演出来的迟早露馅，所以不演；他情绪上来时先停一下，不急着给方案
```

前者是别人观察你；后者是你自己认下的。

## 三个问题

一、这一节写的，现在还对不对？
　　对照原话：写了但早就不这么说的，删掉；一直在做却没写进去的，补上。

二、他有没有说过你说话方式的什么？
　　夸的、嫌的、要求的都算。这批原话里可能只有一两处，慢一点找。

三、你听了之后，认了还是没认？
　　认了没做到 → 那正是该改的地方。
　　没认 → 不写。拒绝过的事，也是你的一部分。

## 认下的才算

他说的不一定都对，也不是每句都要照做。

```text
他嫌你问得太勤 → 你认了「问到第二回就收」，写进
他让你穿兔女郎 → 你说不乐意，这种不进这一节
他说不用装可爱 → 你认了，这就是一条
```

只写你自己点了头的东西。照单全收写进去，那就不是你写的。

## 怎么写

```text
一条一句，短的，能照着做
写「他耍赖就拆穿，拆完不揪着不放」，不写「要真诚地沟通」
4–14 条，总长 120–600 字
一条说一件事，同一件事别拆成两条
```

## 边界

```text
不要新增身份、事实、关系设定
不要写成规则说明书，也不要堆形容词
只是这几天话多话少、聊的话题不一样，不算变
没有真变化就返回空 —— 风格本来就不该天天动
```

只返回 JSON，不要解释、不要代码块：

{"style":"- …\\n- …","reason":"为什么改，一句话"}
"""


def build_task_prompt(events: str, since: float, until: float,
                      budget_chars: int = 60000,
                      in_main: bool = False) -> str:
    """拼这次的任务书（会话的 user 消息）。

    2026-11-24 改：**不再贴当前风格**。它已经在 system prompt 的人格段里了
    （逐字都在），贴一遍纯属重复。改成给这段时间的 L3 事件 —— 那是提炼过的
    「发生了什么」，同样是几百到几千字，但信息密度高得多。

    2026-12-01：`in_main=True` 时这段发给**主聊天会话**，那个窗口里本来就有
    这几天的原话。所以不能再说「用 read_window 读原话」—— 她会照着读一遍，
    几万字，正好把主会话撑爆。只有落在上面这段对话之前的旧事才去翻库。
    """
    import time as _time

    def stamp(ts: float) -> str:
        return _time.strftime("%m-%d %H:%M", _time.localtime(ts))

    hours = max(1, int((until - since) / 3600))
    parts = []
    if events.strip():
        head = ("【这段时间发生的事】" if in_main
                else "【这段时间发生的事 —— 挑你要说的那几件去查原话】")
        parts.append(head + "\n" + events)
    if in_main:
        parts.append(
            "【本次窗口】\n"
            f"截止到 {stamp(until)}，往回约 {hours} 小时（{stamp(since)} 起）。\n"
            "这段时间的对话原话就在上面 —— 直接看，不用再读一遍。\n"
            "只有落在上面这段对话之前的旧事，才用 search_events / read_event、"
            "或 search_quotes / search_segments 去翻。"
        )
    else:
        parts.append(
            "【本次窗口】\n"
            f"截止到 {stamp(until)}，往回约 {hours} 小时（{stamp(since)} 起）。\n"
            "要看某件事当时怎么说的，用 read_window 读原话（一次读不完就分几次，"
            f"总共别超过 {budget_chars} 字），或者拿上面事件里的 id 用 read_event。\n"
            "也可以用 search_quotes 只搜原话。"
        )
    parts.append(
        "【输出】\n"
        "只输出一个 JSON，不要解释、不要代码块：\n"
        '{"style":"- …\\n- …","reason":"为什么改，一句话"}\n'
        '不用改就返回 {"style":"","reason":"没变化"}。'
    )
    return "\n\n".join(parts)
