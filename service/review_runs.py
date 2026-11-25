"""复盘运行记录：谁跑了、成没成、哪几句没对上。

## 为什么要单独记

四个复盘（画像 / 人格 / 关系 / 风格）跑完，结果只留在返回值里 ——
出了错外面看不见，除非去翻 runtime/review 的 raw 日志。

而它们的错不是「崩了」这种明显的错，是**悄悄少改了几条**：

    missed       模型给了 op，但 from 那句子在原文里找不到 → 跳过
    ignored_ops  模型给的操作格式不对 → 丢弃
    ok=false     解析失败 / 超时 / 退出码非零

第一种最危险：看起来跑了、也改了东西，但有几条悄悄没生效。

## 存哪

    meta 表   review_run.<task>   只留最新一条（面板读这个）
    jsonl     review-runs.jsonl   留 200 条历史（出事回溯）

## 不做什么

不改任务的行为 —— 这个模块只记录。行为改动在后面的步骤里做。
"""
from __future__ import annotations

import json
import os
import time

META_PREFIX = "review_run."
JSONL_LIMIT = 200

# 每个任务的实际周期（小时），面板按这个判断「太久没跑」
PERIOD_HOURS = {
    "profile": 72,
    "relationship": 72,
    "style": 72,
    "review": 120,
}


def _jsonl_path() -> str:
    data_dir = os.environ.get("CMEM_DATA_DIR") or ""
    if data_dir:
        return os.path.join(data_dir, "review-runs.jsonl")
    return ""


def record(store, task: str, result: dict) -> dict:
    """记一条。返回记下来的那条（方便调用方直接用）。

    result 是任务 run() 的返回值，字段各家不一样，这里只挑通用的：
        ok / changed / error / reason / seconds
    外加可选的 missed / ignored_ops。
    """
    task = str(task or "").strip().lower()
    if not task:
        return {}

    missed = result.get("missed")
    if isinstance(missed, dict):
        # 画像那套是 {"ops": {...}, "missed": [...]}，嵌了一层
        missed = missed.get("missed")
    if not isinstance(missed, list):
        missed = []

    row = {
        "task": task,
        "at": int(time.time()),
        "ok": bool(result.get("ok")),
        "changed": bool(result.get("changed")),
        "skipped": str(result.get("skipped") or ""),
        "error": str(result.get("error") or "")[:200],
        "reason": str(result.get("reason") or "")[:300],
        "seconds": round(float(result.get("seconds") or 0), 1),
        # 这两项是「看起来跑了但其实没生效」的信号
        "missed": [str(x)[:160] for x in missed][:10],
        "ignored_ops": int(result.get("ignored_ops") or 0),
        "applied": _applied_count(result),
    }

    try:
        store.meta_set(META_PREFIX + task, json.dumps(row, ensure_ascii=False))
    except Exception:  # noqa: BLE001
        pass

    path = _jsonl_path()
    if path:
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            _trim(path)
        except OSError:
            pass
    return row


def _applied_count(result: dict) -> int:
    """大致记一下改了几条 —— 各任务字段不同，能取到就取。"""
    for key in ("added", "bond_added"):
        v = result.get(key)
        if isinstance(v, int):
            return v
    ops = result.get("ops")
    if isinstance(ops, dict):
        inner = ops.get("ops") if isinstance(ops.get("ops"), dict) else ops
        if isinstance(inner, dict):
            return sum(int(v or 0) for v in inner.values()
                       if isinstance(v, int))
    if result.get("changed"):
        return 1
    return 0


def _trim(path: str) -> None:
    """只留最后 JSONL_LIMIT 行。文件不大，全读全写就行。"""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
        if len(lines) <= JSONL_LIMIT:
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.writelines(lines[-JSONL_LIMIT:])
    except OSError:
        pass


def payload(store) -> dict:
    """给面板看的：每个任务最新一条 + 按周期算「多久没跑」。"""
    out: dict = {"tasks": {}, "now": int(time.time())}
    for task in PERIOD_HOURS:
        row = {}
        try:
            raw = store.meta_get(META_PREFIX + task) or ""
            if raw:
                row = json.loads(raw)
        except Exception:  # noqa: BLE001
            row = {}
        if row:
            age_h = (time.time() - float(row.get("at") or 0)) / 3600
            row["age_hours"] = round(age_h, 1)
            row["period_hours"] = PERIOD_HOURS[task]
        out["tasks"][task] = row
    return out
