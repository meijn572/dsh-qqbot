"""身体轴：困倦 + 欲望。

两条来源：
  基线漂移   时间在走，每小时涨一点。代码算，因为模型看不到累积。
  她报的增量  [[state:困比刚才更困一点]]。只有她知道刚聊了什么、看到了什么。

关键：她报的是「跟刚才比」，不是「我现在是什么程度」。
  连报「差不多」不该有变化；说「更困了」才真的往上走。
"""

from __future__ import annotations

# 她报的是增量 ——「比刚才更困一点」，不是「我现在有点困」。
# 值是「这次比上次多/少多少」，直接加到累积上。
DELTA_FATIGUE = {
    "精神了": -0.06, "精神点": -0.06, "好点": -0.06, "清醒点": -0.06,
    "差不多": 0.0, "没变": 0.0, "还行": 0.0, "一样": 0.0,
    "困点": 0.06, "更困": 0.06, "困了": 0.06,
    "困多": 0.12, "困很": 0.12,
    "撑不住": 0.18, "顶不住": 0.18,
}

# 性欲。她自己身体的，不是对他某句话的反应 —— 那个是情绪。
# 这里的增量是「刚刚发生了什么让它变了多少」。
DELTA_LIBIDO = {
    "淡了": -0.10, "下去": -0.10, "没了": -0.10, "清了": -0.20,
    "差不多": 0.0, "没变": 0.0, "还行": 0.0,
    "上来": 0.06, "有点": 0.06,
    "明显": 0.12, "上来不少": 0.12,
}

# 「整个重来」类：不是变化量，是把这一轴直接拨回低位。
# 这些事不适用增量模型 —— 睡一觉醒来不该是「比刚才精神了 0.06」。
#
# 目标值不是 0：刚醒也不是满血，留一点余量更接近真实。
# 释放完同理，留一点点底，不是彻底空。
RESET_FATIGUE = {
    "睡饱了": 0.08, "睡醒了": 0.10, "睡了一觉": 0.12,
    "睡够了": 0.08, "刚睡醒": 0.12, "睡回来了": 0.12,
}
RESET_LIBIDO = {
    "释放了": 0.03, "解决了": 0.03, "清空了": 0.02,
    "泄了": 0.03, "做完了": 0.04, "弄完了": 0.04,
}

# 单次增量的上限。一句「撑不住」不该把累积拉满，
# 一句「精神了」也不该把 20 小时的账抹平。
MAX_STEP = 0.20

# 基线漂移速度：醒着每小时涨这么多。
# 0.055 对应「16 小时从 0 爬到 0.88」—— 对上一个凌晨两点睡、十一点起的人，
# 到晚上十一点左右正好「很困」。
FATIGUE_PER_HOUR = 0.055

# 性欲漂移慢得多：小时级不动，天级才看出来。
# 0.004/小时 ≈ 0.1/天，十天左右从 0 到顶。
# 而且带饱和：越高涨得越慢 —— 一天一两次和一周一次，体感差别很大，
# 线性漂移表达不出来。
LIBIDO_PER_HOUR = 0.004
LIBIDO_CAP = 0.98

# 生理上限：到这里就不再听「精神了」
HARD_CAP = 0.95


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(v)))


def drift(fatigue: float, last_ts: float, now: float) -> float:
    """按经过的时间把基线推上去。

    last_ts=0 是「第一次」—— 不能直接返回，否则永远不漂。
    用 8 小时当起点：一个刚醒的人本来就接近 0。
    """
    if last_ts <= 0:
        last_ts = now - 8 * 3600
    hours = max(0.0, (now - last_ts) / 3600.0)
    return _clamp(fatigue + hours * FATIGUE_PER_HOUR)


def drift_libido(libido: float, last_ts: float, now: float) -> float:
    """性欲随时间涨，但越接近顶越慢。

    和困倦一样，last_ts=0 时按「一天前」算 —— 不然第一次永远不漂。

    饱和公式：每小时增量 = BASE * (1 - v/CAP)
    从 0 起，t 小时后 v = CAP * (1 - e^(-BASE*t/CAP))
    十天到 0.63，二十天到 0.86 —— 这个节奏符合体感。
    """
    if last_ts <= 0:
        last_ts = now - 24 * 3600
    hours = max(0.0, (now - last_ts) / 3600.0)
    if hours <= 0:
        return _clamp(libido)
    v = float(libido)
    # 分步积分，避免大时间跨度时饱和算不准
    step = 1.0
    remain = hours
    while remain > 0:
        h = min(step, remain)
        v += LIBIDO_PER_HOUR * max(0.0, 1.0 - v / LIBIDO_CAP) * h
        remain -= h
    return _clamp(v, 0.0, LIBIDO_CAP)


def _match(axis: str, value: str) -> tuple[str, float]:
    """把「比刚才更困一点」这类话，压成 (规范key, 增量)。

    认不出就返回 ("", 0.0)，调用方跳过。
    """
    v = str(value or "").strip()
    if not v:
        return "", 0.0

    table = DELTA_FATIGUE if axis == "困" else DELTA_LIBIDO

    if v in table:
        return v, table[v]

    # 按关键字猜 —— 从强到弱找
    order = (["撑不住", "顶不住", "困多", "困很", "更困", "困点", "困了",
              "精神了", "精神点", "好点", "清醒点",
              "差不多", "没变", "还行", "一样"]
             if axis == "困" else
             ["上来不少", "明显", "上来", "有点",
              "淡了", "下去", "没了", "差不多", "没变", "还行"])
    for key in order:
        if key in v:
            return key, table.get(key, 0.0)
    return "", 0.0


def _match_reset(axis: str, value: str) -> str:
    """命中重置词返回规范 key，否则返回空串。"""
    table = RESET_FATIGUE if axis == "困" else RESET_LIBIDO
    v = str(value or "").strip()
    if v in table:
        return v
    # 「已经睡饱了」「刚释放了」这类带前缀的说法
    for key in table:
        if key in v:
            return key
    return ""


def apply_state_text(fatigue: float, arousal: float, raw: str,
                     **_ignored) -> tuple[float, float, list[str], set[str]]:
    """把 [[state:困比刚才更困了,欲有点上来]] 折进数值。

    她报的是增量，所以直接累加。不需要参照上一轮报了什么 ——
    「跟刚才比」这个「刚才」是她的感觉，不是我记录的绝对值。

    认不出的项跳过，不报错：她可能写了别的词，不该因此丢整条。
    """
    seen: list[str] = []
    reset: set[str] = set()
    if not raw:
        return fatigue, arousal, seen, reset

    # 整条只是「无 / 差不多 / 没变」= 明确说没变化，两个轴都不动。
    # 她常写 [[state:差不多]]（不带轴名）—— 协议里两个轴都列了这个词。
    bare = str(raw).strip().strip("，,。 ")
    if bare in ("无", "差不多", "没变", "一样", "没变化", "无变化"):
        return fatigue, arousal, seen, reset

    for piece in str(raw).replace("，", ",").split(","):
        item = piece.strip()
        if not item:
            continue
        # 「困:更困了」「困 更困了」「困更困了」都认
        for sep in (":", "：", " "):
            if sep in item:
                axis, _, value = item.partition(sep)
                item = f"{axis.strip()}{value.strip()}"
                break

        # 轴名有两种写法：协议里是「性欲」，她可能简写成「欲」。
        # 也允许整个不带轴名（[[state:上来不少]]）—— 测下来她经常这么写，
        # 而这些词本身已经能判断属于哪个轴。
        matched_axis = None
        for axis_name, prefixes, is_fatigue in (
            ("困", ("困",), True),
            ("欲", ("性欲", "欲"), False),
        ):
            hit = next((p for p in prefixes if item.startswith(p)), None)
            if not hit:
                continue
            matched_axis = (axis_name, item[len(hit):].strip(), is_fatigue)
            break
        if matched_axis is None:
            # 没轴名：先看能不能整条当重置词/增量词认出来
            for axis_name, is_fatigue in (("困", True), ("欲", False)):
                value = item
                if _match_reset(axis_name, value) or _match(axis_name, value)[0]:
                    matched_axis = (axis_name, value, is_fatigue)
                    break
        if matched_axis is None:
            continue
        axis_name, value, is_fatigue = matched_axis

        # 先看是不是「整个重来」的词
        reset_key = _match_reset(axis_name, value)
        if reset_key:
            table = RESET_FATIGUE if is_fatigue else RESET_LIBIDO
            target = table[reset_key]
            # 只往下拨：本来就更低的不要抬起来
            if is_fatigue:
                fatigue = min(fatigue, _clamp(target))
            else:
                arousal = min(arousal, _clamp(target))
            reset.add(axis_name)
            seen.append(f"{axis_name}{reset_key}")
            continue

        key, delta = _match(axis_name, value)
        if not key:
            # 「困点」这种：轴名被剥掉后只剩「点」，但整条「困点」是表里的词
            key2, delta2 = _match(axis_name, item)
            if key2:
                key, delta = key2, delta2
        if not key:
            continue

        delta = max(-MAX_STEP, min(MAX_STEP, delta))

        if is_fatigue:
            cur = fatigue
            # 生理上限之上不许再降 —— 硬门槛，不是感觉
            if cur > HARD_CAP and delta < 0:
                continue
            fatigue = _clamp(cur + delta)
        else:
            arousal = _clamp(arousal + delta)

        seen.append(f"{axis_name}{key}")

    return fatigue, arousal, seen, reset


# 困倦档位。五档，和协议里那五个增量词一一对应：
#   精神（↔ 比刚才精神了） / 还行（↔ 差不多） / 有点困（↔ 比刚才困点）
#   很困（↔ 比刚才困多了） / 撑不住（↔ 撑不住）
# 两边共用一个词根，她不用在脑子里换算。
FATIGUE_BANDS = (
    (0.15, "精神很好"),
    (0.35, "还行"),
    (0.55, "有点困"),
    (0.75, "很困"),
    (0.90, "困得有点睁不开眼"),
    (1.01, "撑不住了"),
)


def fatigue_level(value: float) -> str:
    """数值反查档位。注入时给这个词，不给数字。"""
    for cut, name in FATIGUE_BANDS:
        if value < cut:
            return name
    return FATIGUE_BANDS[-1][1]


# 性欲的档位。
# 它跨 0~0.98、走十几天，档太少表达不出中间那段的差别
# （原来 0.15 和 0.68 都叫「挺明显」）。
# 分七档，按「身体的反应」写，不按数值写 ——
# 她读到的是「有点想了」，不是一个百分比。
# 性欲档位。和协议的增量词共用词根：
#   没什么（↔ 淡了 / 清下去了） / 有点感觉（↔ 比刚才上来点）
#   上来了 / 很想要（↔ 上来不少） / 忍得很难受 / 压不住了
LIBIDO_BANDS = (
    (0.08, "没什么"),
    (0.20, "不刺激就没感觉"),
    (0.35, "有点感觉"),
    (0.50, "上来了"),
    (0.65, "很想要"),
    (0.82, "忍得很难受"),
    (1.01, "压不住了"),
)


def libido_level(value: float) -> str:
    """数值反查档位。"""
    for cut, name in LIBIDO_BANDS:
        if value < cut:
            return name
    return LIBIDO_BANDS[-1][1]


def describe(fatigue: float, arousal: float) -> str:
    """拼给模型看的那一行：她现在的**状态**。只给档位，不给数字。

    这一行和协议里要她报的增量词不是一回事 ——
    这里说「现在在第几档」，协议要的是「往哪边动了」。
    硬做成同一套词会让两件事糊在一起。

    原来还带「醒了 N 小时」，但那个值算的是「上次说话到现在」，
    不是醒来多久 —— 说假话比不说更糟，先删掉。
    """
    bits = [fatigue_level(fatigue)]
    if arousal >= 0.08:
        bits.append("性欲" + libido_level(arousal))
    body = "，".join(bits)
    # 硬到极限时补一句，否则她可能硬撑着措辞
    hint = " 真到极限了，话都接不太上，别硬撑。" if fatigue >= 0.90 else ""
    return f"身体：{body}。{hint}".strip()
