"""被门控拒掉的 L0：存成候选，等人确认。

## 为什么

惊讶度门控拒掉寒暄是对的。但它偶尔会拒掉「真该留」的那一轮 ——
典型是这样：

    15:34:45  他说了一大段（AI 取代工作那事）
    15:35:13  她那轮 TRANSPORT 失败，没产出 → L0 只写了「主人：…」（半条）
    15:36:04  他重发同一条
    15:36:23  她这回回了 279 字
    15:36:xx  服务端判「不值得存」—— 因为和他刚说的那段高度重叠

结果：她怎么答的，永远没了。

## 所以

不自动放行（那会把寒暄也放进来），也不丢掉（那样真东西就没了）。
存成候选，面板上人看一眼决定。

## 存哪

DATA_DIR/l0-candidates.jsonl，追加式。留最近 200 条。
"""
from __future__ import annotations

import json
import os
import time

LIMIT = 200


def _path() -> str:
    data_dir = os.environ.get("CMEM_DATA_DIR") or ""
    return os.path.join(data_dir, "l0-candidates.jsonl") if data_dir else ""


def add(body: dict, result: dict) -> None:
    """记一条候选。写失败不影响主流程 —— 这是旁路观测。"""
    path = _path()
    if not path:
        return
    user = str(body.get("user") or "").strip()
    assistant = str(body.get("assistant") or "").strip()
    if not user and not assistant:
        return
    row = {
        "at": int(time.time()),
        "session": str(body.get("session") or "")[:60],
        "scope": str(body.get("scope") or "")[:60],
        "user": user[:2000],
        "assistant": assistant[:2000],
        # 她这轮报的情绪/身体 —— 收进记忆时要一起带上，否则那几列是空的
        "mood_actual": str(body.get("mood_actual") or "")[:200],
        "mood_shown": str(body.get("mood_shown") or "")[:200],
        "state_text": str(body.get("state_text") or "")[:200],
        "wake_text": str(body.get("wake_text") or "")[:200],
        "reason": str(result.get("reason") or "")[:40],
        "score": result.get("score"),
        "threshold": result.get("threshold"),
    }
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        _trim(path)
    except OSError:
        pass


def _trim(path: str) -> None:
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
        if len(lines) <= LIMIT:
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.writelines(lines[-LIMIT:])
    except OSError:
        pass


def load(limit: int = 50) -> list[dict]:
    """读候选，新的在前。"""
    path = _path()
    if not path or not os.path.exists(path):
        return []
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    out.sort(key=lambda r: float(r.get("at") or 0), reverse=True)
    return out[:max(1, min(limit, LIMIT))]


def drop(at: int) -> bool:
    """从候选里删掉一条（收进记忆之后，或人决定不要）。"""
    path = _path()
    if not path or not os.path.exists(path):
        return False
    kept = []
    found = False
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                try:
                    r = json.loads(s)
                except ValueError:
                    kept.append(line.rstrip("\n"))
                    continue
                if not found and int(r.get("at") or 0) == int(at):
                    found = True
                    continue
                kept.append(s)
        with open(path, "w", encoding="utf-8") as fh:
            for ln in kept:
                fh.write(ln + "\n")
    except OSError:
        return False
    return found
