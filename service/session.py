"""任务调用：每轮独立，不读上一次的输出。

## 为什么不累积历史

**不是缓存的原因，是它会把模型带偏。** 模型看到自己上次已经输出过，
就判断「没变化」，回空对象：

    第 1 轮    正常输出四组
    第 2 轮    {"sections":{}}
    第 3 轮    {"sections":{}}

顺带说清缓存那块（别再读错一遍）：命中率高低取决于「这次和上次开头
重合多少」，跟有没有历史无关 —— 缓存按字节算，不分会话。

    零历史、连跑同一份素材    prompt 10287 / cached 9472 = 92%
    零历史、素材每天变        prompt 2391  / cached 1024 = 43%   ← 命中的是 system

所以带历史是**纯支出**：新内容该付多少还付多少，多出来的是把上次读过的
东西再发一遍。想省 token 该把不变的说明写进 system。

## 跨次状态放哪

上一次的结论已经写进数据了：画像本身、人格各节、proposals 文件、
meta 里的 last_run。再给模型看一遍原始 JSON，等于把「结论」和
「得出结论的文本」同时摆出来，容易混。

## 真要分步怎么办

同一次运行内拼一个 messages 数组直接调 `llm.chat_messages` 就行 ——
中间产物还没落库，本来就该留在内存里。不需要落表、不需要轮换。
跨次的多步目前没有这样的任务。

## task_session 表留着干什么

只当「上一次模型原样输出了什么」的调试窗：每轮覆盖写一条，下一轮不读。
查模型到底吐了什么（比如那次空对象）就看它，比翻日志快。
`turns` 是累计调用次数，`pressure` 是上一次的 prompt token 数。
"""
from __future__ import annotations

import json
import threading
import time


class TaskSession:
    """一个任务的调用入口。同一 task 并发时加锁。"""

    _locks: dict[str, threading.Lock] = {}
    _guard = threading.Lock()

    def __init__(self, store, task: str):
        self.store = store
        self.task = str(task or "default")
        with self._guard:
            self._lock = self._locks.setdefault(self.task, threading.Lock())

    def turns(self) -> int:
        """这个任务累计被调用过几次。"""
        row = self._row()
        return int(row["turns"] or 0) if row else 0

    def _row(self):
        try:
            return self.store.conn.execute(
                "SELECT messages,turns,pressure FROM task_session WHERE task=?",
                (self.task,),
            ).fetchone()
        except Exception:  # noqa: BLE001
            return None

    def _save(self, user: str, assistant: str, pressure: int) -> None:
        """覆盖写：存这一次的输入和输出，并累加调用次数。"""
        messages = [
            {"role": "user", "content": str(user)},
            {"role": "assistant", "content": str(assistant)},
        ]
        row = self._row()
        turns = (int(row["turns"] or 0) if row else 0) + 1
        try:
            self.store.conn.execute(
                "INSERT INTO task_session(task,messages,turns,pressure,updated_at) "
                "VALUES (?,?,?,?,?) "
                "ON CONFLICT(task) DO UPDATE SET "
                "messages=excluded.messages, turns=excluded.turns, "
                "pressure=excluded.pressure, updated_at=excluded.updated_at",
                (self.task, json.dumps(messages, ensure_ascii=False),
                 turns, int(pressure), time.time()),
            )
            self.store.conn.commit()
        except Exception:  # noqa: BLE001
            pass

    def turn(self, llm, system: str, user: str, *, max_tokens: int = 1200,
             json_mode: bool = False) -> dict:
        """调一次模型：system + 本轮素材，不带任何历史。

        返回 {"ok", "text"|"data", "usage", "error", "raw"}

        `raw` 是模型原样输出的文本。失败时也带回来 —— 出问题的时候，
        「模型到底回了什么」比「错误码是什么」有用得多。
        """
        with self._lock:
            # system 永远在最前，且内容必须稳定 —— 变了缓存全失效
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": str(user)},
            ]

            if json_mode:
                result = llm.chat_json_messages(messages, max_tokens=max_tokens)
                payload = result.get("data")
            else:
                result = llm.chat_messages(messages, max_tokens=max_tokens)
                payload = result.get("text")

            usage = result.get("usage") or {}
            error = result.get("error")
            raw = str(result.get("text") or "")
            pressure = int(usage.get("prompt") or 0)

            # 成功失败都留一条。失败时 raw 可能是空的，那本身就是信息。
            self._save(str(user), raw, pressure)

            if error or not raw:
                return {"ok": False, "error": error or "empty", "usage": usage,
                        "raw": raw}

            # 有文本但挖不出 JSON。形状对不对由调用方判 —— 有的任务要 dict，
            # 有的要数组，这里只管「解析成功了吗」。
            if json_mode and payload is None:
                return {"ok": False, "error": "no-json", "usage": usage, "raw": raw}

            return {"ok": True, "text": raw, "data": payload,
                    "usage": usage, "error": None, "raw": raw}
