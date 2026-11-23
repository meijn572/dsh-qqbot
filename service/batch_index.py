"""批索引：只存指针，不存内容。

## 设计

批 = 按 idle / span / 条数 把 L0 切成的连续段。它是**确定性可重放的** ——
同样的 L0 顺序 + 同样的规则，一定切出同样的批。所以「批包含哪些 L0」
不需要存，随时能算。

要存的只有「这条记录属于第几批」：

  memory.segment_ids   从「L0 id 列表」改成「批号列表」，如 [3, 7]

## 为什么比存 L0 列表好

一、没有冗余。现在 502 条 L1 各自存了一份完整的 L0 id 列表
   （中位 6 个 id，约 40 字节），加起来是重复数据。
   存批号只要几个数字。

二、没有第二真相源。批由规则决定，不存也能量出来；
   存了 L0 列表就变成「规则说一批、数据说另一批」的可能。

三、改规则不用迁移。重放结果自然不同，指针语义不变。

## 开销

重放一次要读全部 L0。实测 1570 条约几毫秒，每轮调几次没问题。
以后 L0 涨到几万条再加缓存。
"""
from __future__ import annotations

import sqlite3
import time


# 默认值只用于「调用方明确说可以退回」的场景。
# 注意它和线上实际配置（idle=1200 / span=40）差很多 ——
# 一旦静默退回，同一个批号指向的就是完全不同的段，
# 存下来的 segment_ids 全成了错指针。
_FALLBACK = (300.0, 10.0, 80)


def batch_config(cfg: dict, *, strict: bool = True) -> tuple[float, float, int]:
    """从配置读切批规则。

    和 server._batch_run 用的必须是同一份 —— 它决定「批」怎么切，
    规则不同批号语义就不同。

    strict=True（默认）：配置里没有 segment 段就抛错。
    宁可这次不返回原话，也不要按错误规则算出一个看起来正常、实际指错的批号。
    """
    seg = (cfg or {}).get("segment")
    if not isinstance(seg, dict) or not seg:
        if strict:
            raise ValueError("配置里没有 segment 段，无法确定切批规则")
        return _FALLBACK
    return (
        float(seg.get("idle_seconds", _FALLBACK[0])),
        float(seg.get("max_minutes", _FALLBACK[1])),
        int(seg.get("max_messages", _FALLBACK[2])),
    )


def replay_batches(conn: sqlite3.Connection, idle: float, max_minutes: float,
                   max_messages: int) -> list[list[int]]:
    """重放：把全部 L0 按规则切成批，返回每批的 L0 id 列表。

    规则和 server._batch_run 里的切段完全一致 —— 那边是「攒够一段就处理」，
    这里是「把已存的全部重切一遍」，同一套阈值，结果可对齐。
    """
    rows = conn.execute(
        "SELECT id, ts FROM memory WHERE tier='L0' ORDER BY id").fetchall()
    if not rows:
        return []

    batches: list[list[int]] = []
    cur = [int(rows[0]["id"])]
    first_ts = last_ts = float(rows[0]["ts"] or 0)
    for r in rows[1:]:
        ts = float(r["ts"] or 0)
        gap = ts - last_ts
        span = ts - first_ts
        if gap > idle or span > max_minutes * 60 or len(cur) >= max_messages:
            batches.append(cur)
            cur = [int(r["id"])]
            first_ts = ts
        else:
            cur.append(int(r["id"]))
        last_ts = ts
    batches.append(cur)
    return batches


class BatchIndex:
    """一次重放，供本轮所有查询复用。"""

    def __init__(self, conn: sqlite3.Connection, cfg: dict | None = None,
                 *, strict: bool = True):
        idle, mx_min, mx_msg = batch_config(cfg or {}, strict=strict)
        self.batches = replay_batches(conn, idle, mx_min, mx_msg)
        # L0 id → 批号
        self.of_l0: dict[int, int] = {}
        for idx, ids in enumerate(self.batches):
            for i in ids:
                self.of_l0[i] = idx

    def batch_of(self, l0_id: int) -> int | None:
        return self.of_l0.get(int(l0_id))

    def l0_of(self, batch_ids) -> list[int]:
        """批号列表 → 这些批里全部 L0 的 id（去重、按时间序）。"""
        out: list[int] = []
        seen: set[int] = set()
        for b in sorted({int(x) for x in batch_ids or []}):
            if 0 <= b < len(self.batches):
                for i in self.batches[b]:
                    if i not in seen:
                        seen.add(i)
                        out.append(i)
        return out

    def batches_of_l0s(self, l0_ids) -> list[int]:
        """几条 L0 → 它们所在的批号（去重）。"""
        return sorted({b for b in (self.batch_of(i) for i in l0_ids or [])
                       if b is not None})


def resolve_segments(index: BatchIndex, conn: sqlite3.Connection,
                     ref_l0: list[int], ref_l1: list[int]) -> list[int]:
    """从一次归并的引用，算出它覆盖哪些批。

    两个来源都要：
      · 点名的 L0        → 它所在的那一批（不是只挂这一条）
      · 点名的 L1        → 它 segment_ids 里记的批；L1 没记就退回按它的 L0 反查

    L1 没记批是当前常态（正常写入流程从来没填过 segment_ids），
    所以第二类一定要有反查兜底，否则会漏掉一大片。
    """
    segs: set[int] = set(index.batches_of_l0s(ref_l0))

    l1_ids = [int(x) for x in ref_l1 or [] if int(x or 0) > 0]
    if l1_ids:
        marks = ",".join("?" for _ in l1_ids)
        # L1 自己记的批（可能是旧格式的 L0 id 列表，需要区分）
        rows = conn.execute(
            f"SELECT id, segment_ids FROM memory WHERE id IN ({marks})", l1_ids
        ).fetchall()
        need_fallback: list[int] = []
        for r in rows:
            raw = str(r["segment_ids"] or "").strip()
            nums = []
            if raw and raw not in ("[]", ""):
                try:
                    import json
                    nums = [int(x) for x in json.loads(raw)]
                except Exception:  # noqa: BLE001
                    nums = []
            if nums:
                # 旧格式存的是 L0 id，新格式存的是批号 —— 用「是不是合法批号」区分
                if all(0 <= n < len(index.batches) for n in nums) and \
                        not all(n in index.of_l0 for n in nums):
                    segs |= set(nums)
                else:
                    segs |= set(index.batches_of_l0s(nums))
            else:
                need_fallback.append(int(r["id"]))

        # 没记批的 L1：按它挂的 L0 反查
        if need_fallback:
            marks2 = ",".join("?" for _ in need_fallback)
            for r in conn.execute(
                f"SELECT l.parent_id AS pid FROM memory_links l "
                f"WHERE l.child_id IN ({marks2}) "
                f"AND l.parent_id IN (SELECT id FROM memory WHERE tier='L0')",
                need_fallback,
            ):
                b = index.batch_of(int(r["pid"]))
                if b is not None:
                    segs.add(b)

    return sorted(segs)
