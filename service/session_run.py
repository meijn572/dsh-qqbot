"""起一个一次性会话跑任务书，把它输出的 JSON 拿回来。

和 `experiments/l3_shadow/run.py` 是同一套做法，区别只有：
  · profile 固定用 `review`
  · 结果不落业务文件，只把原始输出和最终 JSON 留下来备查
  · 起会话偶发 EPERM（写 profile 的 cordis.yml 被短暂占用），重试一次

## 为什么不用 dsh.cmd

它是 cmd 批处理，多行参数会在第一个换行处截断 —— 2026-11-20 第一次跑
L3 影子时就栽在这儿（提示词只送进去标题那一行，userLen=13）。
这里直接起 Electron exe + cli.js，用 CreateProcess 传参。

## 为什么提示词要落盘

四个复盘的任务书都是几千字，出了问题第一件事是看「到底让它干了什么」。
落一份到 runtime/review/，比翻日志快。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

DSH_EXE = r"D:\ds_harness\DeepSeek Harness.exe"
DSH_CLI = (r"D:\ds_harness\resources\app.asar\dsh\node_modules"
           r"\@deepseek-ai\dsh-desktop-host\lib\cli.js")
DSH_HOME = os.environ.get("DSH_HOME") or r"C:\Users\12152\.dsh-qqbot"
PROFILE = "review"
SECRET = r"D:\QQBot\secret\deepseek.key"

OUT_DIR = Path(DSH_HOME) / "runtime" / "review"


def _env(as_of: float | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["DSH_HOME"] = DSH_HOME
    env["ELECTRON_RUN_AS_NODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if as_of:
        # 定格：让记忆服务只返回「这个时刻之前就存在」的记忆。
        # L3 归并必须带，否则会话会看见这一轮刚写进去的事件。
        env["CMEM_AS_OF"] = str(int(as_of))
    if not env.get("DEEPSEEK_API_KEY"):
        try:
            env["DEEPSEEK_API_KEY"] = Path(SECRET).read_text(
                encoding="utf-8").strip()
        except OSError:
            pass
    return env


_QUOTE_MAP = str.maketrans({
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
    "\u2018": "'", "\u2019": "'",
})


def extract_json(text: str, key: str | None = None) -> dict | None:
    """从模型最后那段输出里挖出 JSON。

    两条规矩，缺一条都会拿错东西：

    一、**必须吃到结尾**。从尾往前扫 `{` 时，数组里最后一个元素的
       `{"op": "add", ...}` 也能解析成功 —— 不要求「后面没有别的内容」
       就会把最后一个元素当成结果（画像复盘第一版就是这么错的：
       7 条 ops 被读成 1 条，然后判成「没变化」）。
    二、**中文引号**。它经常把 JSON 写成 `“recent”: “…”`，
       合法 JSON 不认，原样解析失败时换成半角再试一次。

    `key` 给了就要求对象里有这个键，能再挡掉一类误取。
    """
    s = (text or "").strip()
    if not s:
        return None
    variants = (s, s.translate(_QUOTE_MAP))
    strict = None      # 吃到结尾的候选
    loose = None       # 退路：不要求吃到结尾
    for start in range(len(s) - 1, -1, -1):
        if s[start] != "{":
            continue
        for variant in variants:
            if start >= len(variant):
                continue
            try:
                obj, end = json.JSONDecoder().raw_decode(variant, start)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            if key and key not in obj:
                continue
            if variant[end:].strip():
                if loose is None:
                    loose = obj
                continue
            strict = obj
            break
        if strict is not None:
            return strict
    return loose


def run(task: str, prompt: str, *, timeout: int = 600,
        expect: str | None = None, as_of: float | None = None) -> dict:
    """跑一个任务书，返回 {ok, data, raw, seconds, error?}。

    `expect` 是结果 JSON 里必须有的键。
    失败不抛异常 —— 调用方要么跳过这一轮、要么报错，不该把
    「跑坏了」伪装成「没有变化」。
    """
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    prompt_path = OUT_DIR / f"prompt-{task}-{stamp}.txt"
    try:
        prompt_path.write_text(prompt, encoding="utf-8")
    except OSError:
        pass

    # 起会话时偶发 EPERM：prepareProfile 每次启动都要重写 profile 的
    # cordis.yml，而这个文件刚被上一个进程写过时，会被杀毒/索引短暂独占，
    # 于是下一次启动写不进去。实测十来次里三次，间隔越短越容易踩。
    # 等两秒重来就好 —— 所以这里重试三次，不是「出错就放弃」。
    last = ""
    err_text = ""
    for attempt in range(3):
        started = time.time()
        try:
            proc = subprocess.run(
                [DSH_EXE, "--expose-internals", DSH_CLI,
                 "--profile", PROFILE, prompt],
                cwd=DSH_HOME, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout,
                env=_env(as_of))
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"timeout {timeout}s", "task": task}
        except OSError as exc:
            return {"ok": False, "error": f"spawn-failed: {exc}", "task": task}

        seconds = time.time() - started
        raw = (proc.stdout or "") + "\n---STDERR---\n" + (proc.stderr or "")
        try:
            (OUT_DIR / f"raw-{task}-{stamp}.log").write_text(raw, encoding="utf-8")
        except OSError:
            pass

        if proc.returncode == 0:
            data = extract_json(proc.stdout or "", expect)
            if data is None:
                return {"ok": False, "task": task, "seconds": seconds,
                        "error": "no-json",
                        "raw_tail": (proc.stdout or "")[-600:]}
            return {"ok": True, "task": task, "data": data,
                    "seconds": seconds}

        err_text = (proc.stderr or "")
        last = (err_text + (proc.stdout or ""))[-400:]
        # EPERM 在整段 stderr 里，不能只看尾部（尾部是 Node 的版本号）
        if "EPERM" in err_text and attempt < 2:
            time.sleep(3.0)
            continue
        return {"ok": False, "task": task, "seconds": seconds,
                "error": f"exit-{proc.returncode}", "raw_tail": last}

    return {"ok": False, "task": task, "error": "retry-exhausted",
            "raw_tail": last}
