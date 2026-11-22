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

DELTA_AROUSAL = {
    "淡了": -0.06, "下去": -0.06, "没了": -0.06,
    "差不多": 0.0, "没变": 0.0, "还行": 0.0,
    "上来": 0.08, "有点": 0.08,
    "明显": 0.15, "上来不少": 0.15,
}

# 单次增量的上限。一句「撑不住」不该把累积拉满，
# 一句「精神了」也不该把 20 小时的账抹平。
MAX_STEP = 0.20

# 基线漂移速度：醒着每小时涨这么多。
# 0.055 对应「16 小时从 0 爬到 0.88」—— 对上一个凌晨两点睡、十一点起的人，
# 到晚上十一点左右正好「很困」。
FATIGUE_PER_HOUR = 0.055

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


def _match(axis: str, value: str) -> tuple[str, float]:
    """把「比刚才更困一点」这类话，压成 (规范key, 增量)。

    认不出就返回 ("", 0.0)，调用方跳过。
    """
    v = str(value or "").strip()
    if not v:
        return "", 0.0

    table = DELTA_FATIGUE if axis == "困" else DELTA_AROUSAL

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


def apply_state_text(fatigue: float, arousal: float, raw: str,
                     **_ignored) -> tuple[float, float, list[str]]:
    """把 [[state:困比刚才更困了,欲有点上来]] 折进数值。

    她报的是增量，所以直接累加。不需要参照上一轮报了什么 ——
    「跟刚才比」这个「刚才」是她的感觉，不是我记录的绝对值。

    认不出的项跳过，不报错：她可能写了别的词，不该因此丢整条。
    """
    seen: list[str] = []
    if not raw:
        return fatigue, arousal, seen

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

        for axis_name, is_fatigue in (("困", True), ("欲", False)):
            if not item.startswith(axis_name):
                continue
            value = item[len(axis_name):].strip()
            key, delta = _match(axis_name, value)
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
            break

    return fatigue, arousal, seen


def fatigue_level(value: float) -> str:
    """数值反查档位。注入时给这个词，不给数字。"""
    if value < 0.15:
        return "精神很好"
    if value < 0.35:
        return "还行"
    if value < 0.55:
        return "有点困"
    if value < 0.75:
        return "很困"
    if value < 0.90:
        return "困得有点睁不开眼"
    return "撑不住了"


def arousal_level(value: float) -> str:
    if value < 0.15:
        return "没什么"
    if value < 0.40:
        return "有点上来"
    return "明显上来"


def describe(fatigue: float, arousal: float, awake_hours: float = 0.0) -> str:
    """拼给模型看的那几行。只给档位和时长，不给数字。"""
    bits = []
    if awake_hours >= 12:
        bits.append(f"醒了 {awake_hours:.0f} 小时")
    bits.append(fatigue_level(fatigue))
    if arousal >= 0.15:
        bits.append("欲" + arousal_level(arousal))
    body = "，".join(bits)
    hint = ""
    if fatigue >= 0.90:
        hint = " 真到极限了，话都接不太上，别硬撑。"
    return f"身体：{body}。{hint}".strip()
