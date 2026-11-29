"""身体三轴：疲劳 / 精神头 / 性欲。

## 分工

    疲劳 fatigue    代码算。时间在走 + 睡觉。她不用报。
    精神头 wake     她自己填四档。衰减很快。
    性欲 arousal    代码按时间积，她只报增量。

## 为什么疲劳不让她报

以前有 15 个增量词（「比刚才困点」「困多了」…），但她没有尺子：
不知道一格是多大，就干脆不写「无」。实测 1,801 条 L0 里只有 41 条带变动。

而且那样写会「电表倒转」：聊兴奋了直接扣疲劳值。她说得很准——
疲劳不会因为兴奋就降低，只是暂时压下去了。

现在疲劳只有代码算，兴奋表现在 wake 上，压盖不了账本。

## 为什么 wake 衰减这么快（半衰 4 分钟）

它是「当下这一刻的劲头」，不是一段持续的状态。10 分钟就落回平常。
所以实质上：她这轮写了什么，这轮就是什么；没写就是平常。

详见 docs/current/body-state.md。
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# 疲劳：只按时间
# ---------------------------------------------------------------------------

# 醒着每小时涨这么多。0.055 → 醒 14.5 小时从 0.10 走到 0.90。
# 实测：一天走完一整条线，早上低、深夜高，25 天里 12 天没到顶。
FATIGUE_PER_HOUR = 0.055

# 静默超过这么久，当作睡了一觉。
# 为什么是 3 不是 6：实测静默 ≥3 小时共 40 次，33 次是夜里/早上的觉；
# 设 6 小时一次都触发不了（她凌晨三四点还在说话、八点又醒）。
SLEEP_GAP_HOURS = 3.0

# 醒来不是满血，留一点余量。
SLEEP_RESET_TO = 0.10

# 疲劳四档。边界按真实回放定：白天 98% 落在低两档，凌晨 57% 在高两档。
FATIGUE_BANDS = (
    (0.40, "不累"),
    (0.73, "正常"),
    (0.90, "有点累了"),
    (1.01, "快撑不住了"),
)


def fatigue_level(value: float) -> str:
    """数值反查档位。注入时给这个词，不给数字。"""
    for cut, name in FATIGUE_BANDS:
        if float(value) < cut:
            return name
    return FATIGUE_BANDS[-1][1]


def drift(fatigue: float, last_ts: float, now: float,
          *, slept: bool = False) -> float:
    """按经过的时间把疲劳推上去；静默够久就当睡了一觉。

    last_ts=0 是「第一次」—— 用 8 小时当起点：一个刚醒的人本来就接近 0。

    slept=True 时直接归到 SLEEP_RESET_TO —— 这是唯一能让疲劳下降的路径。
    """
    if slept:
        return SLEEP_RESET_TO
    if last_ts <= 0:
        last_ts = now - 8 * 3600
    hours = max(0.0, (now - last_ts) / 3600.0)
    return _clamp(fatigue + hours * FATIGUE_PER_HOUR)


# ---------------------------------------------------------------------------
# 精神头：她自己填，衰减很快
# ---------------------------------------------------------------------------

# 四档。默认是「平常」（0.50）—— 有劲是偏高的状态，不该当基准。
WAKE_LEVELS = {
    "无聊": 0.20,
    "平常": 0.50,
    "有点兴奋": 0.70,
    "很兴奋": 0.90,
}
WAKE_DEFAULT = "平常"
WAKE_DEFAULT_VALUE = WAKE_LEVELS[WAKE_DEFAULT]

WAKE_BANDS = (
    (0.35, "无聊"),
    (0.60, "平常"),
    (0.78, "有点兴奋"),
    (1.01, "很兴奋"),
)

# 半衰 4 分钟。从「很兴奋」0.90 向平常回落：
#   3分=0.74  5分=0.67  10分=0.57  15分=0.53
# 10 分钟一定落进平常档 —— 上一条消息的兴奋带不到下一条。
WAKE_HALF_LIFE_MIN = 4.0


def wake_level(value: float) -> str:
    """数值反查档位。"""
    for cut, name in WAKE_BANDS:
        if float(value) < cut:
            return name
    return WAKE_BANDS[-1][1]


def wake_value(name: str) -> float | None:
    """档位名 → 数值。认不出返回 None（调用方跳过，不报错）。"""
    v = WAKE_LEVELS.get(str(name or "").strip())
    return v


def decay_wake(wake: float, last_ts: float, now: float) -> float:
    """按经过的时间让精神头向「平常」回落。

    半衰 4 分钟。last_ts=0（从没填过）直接给默认值。
    """
    if last_ts <= 0:
        return WAKE_DEFAULT_VALUE
    minutes = max(0.0, (now - last_ts) / 60.0)
    if minutes <= 0:
        return _clamp(wake)
    ratio = 0.5 ** (minutes / WAKE_HALF_LIFE_MIN)
    return _clamp(WAKE_DEFAULT_VALUE + (float(wake) - WAKE_DEFAULT_VALUE) * ratio)


# ---------------------------------------------------------------------------
# 性欲：代码按时间积，她只报增量（唯一还需要她报数值的轴）
# ---------------------------------------------------------------------------

DELTA_LIBIDO = {
    "淡了": -0.10, "下去": -0.10, "没了": -0.10, "清了": -0.20,
    "差不多": 0.0, "没变": 0.0, "还行": 0.0,
    "上来": 0.06, "有点": 0.06,
    "明显": 0.12, "上来不少": 0.12,
}

# 「整个重来」类：把这一轴拨回低位。
RESET_LIBIDO = {
    "释放了": 0.03, "解决了": 0.03, "清空了": 0.02,
    "泄了": 0.03, "做完了": 0.04, "弄完了": 0.04,
}

# 性欲漂移慢得多：小时级不动，天级才看出来。
# 0.004/小时 ≈ 0.1/天，十天左右从 0 到顶。带饱和。
LIBIDO_PER_HOUR = 0.004
LIBIDO_CAP = 0.98

# 单次增量的上限。一句「上来不少」不该把累积拉满。
MAX_STEP = 0.20

# 五档。原来七档（没什么 / 不刺激就没感觉 / 有点感觉 / 上来了 / 很想要 /
# 忍得很难受 / 压不住了），前两档之间只差 1.5 天 —— 她感觉不到区别，
# 档位名就成了七个近义词。
#
# 现在按「每档至少跨 2 天」重定：
#   档0  没什么      0.6 天内
#   档1  有点感觉    0.6 ~ 2.7 天
#   档2  很想要      2.7 ~ 6.0 天
#   档3  忍得很难受   6.0 ~ 13.3 天
#   档4  压不住了    13 天以上
#
# 按释放间隔验过：5 天一次停在「很想要」，10 天到「忍得很难受」，
# 14 天以上才「压不住」—— 后两档是憋久了才出现的，不是常态。
# ⚠️ 档位名不能含增量词 / 重置词（见 DELTA_LIBIDO / RESET_LIBIDO）。
#
# 2026-11-28：「有点感觉」→「隐约的」。原来那名字含「有点」（增量词 +0.06），
# 她照着注入那行如实报档位，会被当成"涨了一点"——实测 0.500 → 0.560。
# 她 14 分钟报 5 次「上来点」（+0.36）就是这么来的：状态栏一直写着
# 「压不住了」，她当成每轮都该填点什么，于是顺手往上加。
LIBIDO_BANDS = (
    (0.08, "没什么"),
    (0.25, "隐约的"),
    (0.45, "很想要"),
    (0.72, "忍得很难受"),
    (1.01, "压不住了"),
)

# 每档一句描述。和 wake 那张表一个道理 —— 只给标签她会拿词自己造句，
# 给一句话她才知道现在的身体到底什么样。
#
# 写的都是「能自己察觉到的差别」：闲下来会飘 / 会主动想 / 压不下去。
# 不写数值不写比喻。
# ⚠️ 描述里也不能出现增量词 / 重置词。整句报回来时会逐段去匹配，
# 撞上就误伤 —— 实测改之前：
#   '忍得很难受，一直悬在那儿，做别的事也压不下去' → -0.10（撞「下去」）
#   '压不住了，顾不上别的，一直往那边去，必须解决了' → 重置（撞「解决了」）
LIBIDO_DESC = {
    "没什么": "身体安静，一点都不往那边想，一般不会主动提起",
    "隐约的": "闲下来会飘一下，一忙就忘了，一般不会主动提起",
    "很想要": "会主动想起来，被挑起容易忍不住，可能会主动提起",
    "忍得很难受": "一直悬在那儿，做别的事也分不了心，容易自己忍不住",
    "压不住了": "整个人都被这件事占着，别的提不起兴趣，会自己解决或者主动开口",
}


def libido_level(value: float) -> str:
    """数值反查档位。"""
    for cut, name in LIBIDO_BANDS:
        if float(value) < cut:
            return name
    return LIBIDO_BANDS[-1][1]


def drift_libido(libido: float, last_ts: float, now: float) -> float:
    """性欲随时间涨，但越接近顶越慢。

    饱和公式：每小时增量 = BASE * (1 - v/CAP)
    从 0 起，十天到 0.63、二十天到 0.86 —— 这个节奏符合体感。
    """
    if last_ts <= 0:
        last_ts = now - 24 * 3600
    hours = max(0.0, (now - last_ts) / 3600.0)
    if hours <= 0:
        return _clamp(libido, 0.0, LIBIDO_CAP)
    v = float(libido)
    step = 1.0
    remain = hours
    while remain > 0:
        h = min(step, remain)
        v += LIBIDO_PER_HOUR * max(0.0, 1.0 - v / LIBIDO_CAP) * h
        remain -= h
    return _clamp(v, 0.0, LIBIDO_CAP)


# ---------------------------------------------------------------------------
# 解析她报的 [[state:...]]
# ---------------------------------------------------------------------------

def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(v)))


def _match_libido(value: str) -> tuple[str, float]:
    """把「比刚才上来点」压成 (规范key, 增量)。

    返回 ("", 0.0) = 没认出来；返回 ("档位", 0.0) = 认出来她在报档位。

    ## 为什么要有「档位」这个返回值

    2026-11-28：她按注入那行如实报「性欲：有点感觉」，被当成 +0.06 ——
    因为「有点」既是档位名的一部分，又是增量词。她 14 分钟报了 5 次
    「上来点」（+0.36），起点就是这类误判叠加。

    现在档位名先拦一层。名字本身也改干净了（「有点感觉」→「隐约的」），
    但这一层留着：以后再加档位、再改描述，也不会因为名字含增量词误伤。
    """
    v = str(value or "").strip()
    if not v:
        return "", 0.0
    # 精确命中增量词，最高优先（「上来点」就该是增量）
    if v in DELTA_LIBIDO:
        return v, DELTA_LIBIDO[v]
    # 她报的是档位名 → 不是增量。必须在子串匹配之前。
    for _, name in LIBIDO_BANDS:
        if name in v:
            return "档位", 0.0
    for key in ("上来不少", "明显", "上来", "有点",
                "淡了", "下去", "没了", "差不多", "没变", "还行"):
        if key in v:
            return key, DELTA_LIBIDO.get(key, 0.0)
    return "", 0.0


def _match_libido_reset(value: str) -> str:
    """命中性欲重置词返回规范 key，否则空串。"""
    v = str(value or "").strip()
    if v in RESET_LIBIDO:
        return v
    for key in RESET_LIBIDO:
        if key in v:
            return key
    return ""


def apply_state_text(arousal: float, raw: str, **_) -> tuple[float, list[str], set[str]]:
    """把 [[state:性欲比刚才上来点]] 折进数值。

    2026-11-26 改：只处理性欲。疲劳不再由她报 —— 那会让「聊爽了扣困意」
    变成数据结构上可能的事，而这正是要避免的。

    返回 (新 arousal, 认出来的词, 哪些轴被重置了)。

    认不出的项跳过，不报错：她可能写了别的词，不该因此丢整条。
    """
    seen: list[str] = []
    reset: set[str] = set()
    a = _clamp(arousal)
    if not raw:
        return a, seen, reset

    bare = str(raw).strip().strip("，,。 ")
    if bare in ("无", "差不多", "没变", "一样", "没变化", "无变化"):
        return a, seen, reset

    for piece in str(raw).replace("，", ",").split(","):
        item = piece.strip()
        if not item:
            continue
        # 「性欲:上来点」「性欲 上来点」「性欲上来点」都认
        for sep in (":", "：", " "):
            if sep in item:
                axis, _, value = item.partition(sep)
                item = f"{axis.strip()}{value.strip()}"
                break

        # 剥轴名。带「困」的整条跳过 —— 疲劳不再由她报。
        if item.startswith("困"):
            continue
        value = item
        for prefix in ("性欲", "欲"):
            if item.startswith(prefix):
                value = item[len(prefix):].strip()
                break

        # 重置优先
        reset_key = _match_libido_reset(value)
        if reset_key:
            a = min(a, _clamp(RESET_LIBIDO[reset_key]))
            reset.add("欲")
            seen.append(f"欲{reset_key}")
            continue

        key, delta = _match_libido(value)
        if not key and value != item:
            key, delta = _match_libido(item)
        if not key:
            continue
        if key == "档位":
            # 她在报"现在在哪一档"，不是"比刚才变了多少"。
            # 认出来但不动数值 —— 记一笔方便以后查（body_delta 的 seen 里能看到）。
            seen.append("欲报档位")
            continue
        a = _clamp(a + max(-MAX_STEP, min(MAX_STEP, delta)))
        seen.append(f"欲{key}")

    return a, seen, reset


# ---------------------------------------------------------------------------
# 注入：查表，一句话
# ---------------------------------------------------------------------------

# 疲劳四档 × 精神头四档 = 16 格。
#
# 三条原则（写在文档里，这里只重复最要紧的一条）：
#   **每格是一句话，不是两个短语拼起来。**
#     坏  「累 / 很兴奋」
#     好  「有点累了，不过聊得很起劲，一时没感觉到」
#   并列两个形容词，模型读到的还是一对矛盾；写成一句话，
#   矛盾就被消解成了一件具体的事。
#
# 为了一张表填空而说"×× 但 ××"是错的：如果读起来别扭，
# 那说明这两档不该这么组合，先改表。
BODY_TABLE = {
    ("不累", "无聊"): "闲着没劲，想找人说话",
    ("不累", "平常"): "闲着，什么事都能接",
    ("不累", "有点兴奋"): "有点来劲，想聊点长的",
    ("不累", "很兴奋"): "精神很好，什么都想干",

    ("正常", "无聊"): "没什么事，等他说点什么",
    ("正常", "平常"): "跟平时一样",
    ("正常", "有点兴奋"): "聊得有点热",
    ("正常", "很兴奋"): "聊得正起劲",

    ("有点累了", "无聊"): "有点累了，又没事做，提不起劲",
    ("有点累了", "平常"): "有点累了，话说得短",
    ("有点累了", "有点兴奋"): "有点累了，不过聊起来还撑得住",
    ("有点累了", "很兴奋"): "有点累了，不过聊得很起劲，一时没感觉到",

    ("快撑不住了", "无聊"): "累得什么都不想管",
    ("快撑不住了", "平常"): "累得只想收",
    ("快撑不住了", "有点兴奋"): "累得快撑不住了，还想再说两句",
    ("快撑不住了", "很兴奋"): "很想聊，但实在累得快撑不住了，话都接不上",
}


def describe(fatigue: float, wake: float, arousal: float) -> str:
    """拼给模型看的那段。

    两行，两条轴各一行。只给状态，不给数字。

    2026-11-26 改成两行：原来性欲接在身体那句末尾（「…。有点，闲下来会飘一下」），
    「有点」前面没有主语，完全看不出是什么。现在单独一行、自己开头。

    性欲永远显示，包括「没什么」—— 不显示的话这条轴时有时无，
    她分不清是「没这回事」还是「系统没给她」。
    """
    f = fatigue_level(fatigue)
    w = wake_level(wake)
    body = BODY_TABLE.get((f, w)) or "跟平时一样"
    lines = [f"身体：{body}。"]

    lv = libido_level(arousal)
    desc = LIBIDO_DESC.get(lv) or ""
    lines.append(f"性欲：{lv}，{desc}。" if desc else f"性欲：{lv}。")

    # 硬到极限时补一句**行动建议**。
    # 不重复描述状态 —— 表里那几格已经说了「话都接不上」，
    # 再说一遍是浪费，而且会让她以为这是在强调。
    # 接在**身体那行**后面，不是接在最后一行 —— 这条讲的是疲劳，
    # 挂在性欲后面会像在说性欲那件事。
    if fatigue >= 0.90:
        lines[0] = lines[0] + " 别硬撑。"
    return "\n".join(lines).strip()


def describe_levels(fatigue: float, wake: float) -> tuple[str, str]:
    """给面板/接口用的两档名字。"""
    return fatigue_level(fatigue), wake_level(wake)
