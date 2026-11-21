"""每天 05:40 跑一次影子归并（在生产 06:00 归并之前）。

为什么必须先跑：影子只读库，生产会写库。先跑，影子看到的是「生产还没动过」
的库，和生产当时看到的一样；后跑就会看见生产刚写的事件，判成「已记过」。

窗口固定在 06:00 收口（昨天 06:00 → 今天 06:00），和生产对齐。
05:40 起跑、06:00 收口这个差是故意的：19 天数据里 05 时一条原话都没有
（他三点多睡、十一点起），所以那 20 分钟漏不掉东西。
真被拖到 06:00 之后，as_of 会把生产刚写的挡在外面，宁可窗口短也不拿答案对答案。
"""
from __future__ import annotations

import importlib.util
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ANCHOR_HOUR = 6


def today_anchor() -> float:
    now = time.localtime()
    return time.mktime((now.tm_year, now.tm_mon, now.tm_mday,
                        ANCHOR_HOUR, 0, 0, 0, 0, -1))


def main() -> int:
    until = today_anchor()
    if time.time() > until:
        # 被拖到 06:00 之后了。窗口仍按 06:00 收口 —— as_of 会挡住生产这一轮写的东西。
        print(f"[daily] 起跑时已过 {ANCHOR_HOUR}:00，仍按 {ANCHOR_HOUR}:00 定格")
    delayed = time.time() - until
    if delayed > 0:
        print(f"[daily] 比计划晚了 {delayed / 60:.0f} 分钟")

    spec = importlib.util.spec_from_file_location("l3_shadow_run", HERE / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    sys.argv = ["run.py", "--hours", "24", "--until", str(int(until)),
                "--tag", "daily"]
    return int(mod.main())


if __name__ == "__main__":
    sys.exit(main())
