"""画像刷新：按时间窗读增量，一条条改，不重写整份。

以前的写法是「给旧画像 + 15k 素材 → 模型输出全新四组」，
结果是 972 字的画像被重写成 780 字的流水账，专业、KPL 全丢了。

现在三件事：
    按窗口取素材   上次跑完以来，不按条数。窗口大小由频率决定（1 天约 1400 字，
                   按「最近 90 条」是 11000 字，而且同一批会被反复读）
    只让它挑增删   代码负责合并，现有画像不动
    跑完记 last_run 存 meta，任务自己管节流，调用方只管叫醒它
"""
from __future__ import annotations

import json
import os
import re
import time

from prompts.profile import PROFILE_SYSTEM, build_user_message
from session import TaskSession

# 上次成功跑完的时间。窗口从这里开始，所以它只在前进的路上。
META_LAST_RUN = "profile.last_run"


def run(store, llm, embedder, body: dict) -> dict:
    import inputs

    now = time.time()
    last_run = store.meta_get_float(META_LAST_RUN, 0.0)
    hours = _interval_hours()
    # dry_run 和 force 都不受节流限制，否则没法手工验证
    bypass = bool(body.get("force") or body.get("dry_run"))
    if not bypass and hours > 0 and last_run and now - last_run < hours * 3600:
        return {"ok": True, "task": "profile", "skipped": "too-soon",
                "next_in_min": int((hours * 3600 - (now - last_run)) / 60)}

    req_body = dict(body)
    if last_run and "since" not in req_body:
        req_body["since"] = last_run
    data = inputs.run(store, "profile", req_body, embedder)
    blocks = data.get("blocks") or {}
    if not str(blocks.get("evidence") or "").strip():
        # 这段时间确实没素材。不推进 last_run —— 等有了再一起看。
        return {"ok": True, "task": "profile", "skipped": "no-material",
                "since": last_run or None}

    old_text = str(store.get_user_profile() or "").strip()
    user = build_user_message(blocks)

    sess = TaskSession(store, "profile")
    result = sess.turn(llm, PROFILE_SYSTEM, user, max_tokens=1200, json_mode=True)
    if not result.get("ok"):
        return {"ok": False, "error": result.get("error"), "task": "profile",
                "usage": result.get("usage")}

    payload = result.get("data")
    if not isinstance(payload, dict):
        return {"ok": False, "error": "bad-json", "task": "profile",
                "usage": result.get("usage"),
                "raw": str(result.get("text"))[:300]}

    added = _clean_add(payload.get("add"))
    dropped = _clean_drop(payload.get("drop"))
    # 模型跑通了就算处理过这一窗素材，哪怕它说没东西要改。
    # 不推进的话，同一窗会被反复读、反复问。
    if not body.get("dry_run"):
        store.meta_set(META_LAST_RUN, f"{now:.3f}")

    if not added and not dropped:
        return {"ok": True, "task": "profile", "changed": False,
                "reason": "nothing-to-change", "usage": result.get("usage"),
                "turns": sess.turns(), "prompt_chars": len(user)}

    if body.get("dry_run"):
        return {"ok": True, "task": "profile", "dry_run": True,
                "changed": True, "add": added, "drop": dropped,
                "usage": result.get("usage"), "turns": sess.turns(),
                "prompt_chars": len(user)}

    merged = merge_profile(old_text, added, dropped)
    if merged == old_text:
        return {"ok": True, "task": "profile", "changed": False,
                "reason": "merge-noop", "usage": result.get("usage"),
                "turns": sess.turns()}

    try:
        store.set_user_profile(merged)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"write-failed: {exc}", "task": "profile"}

    return {"ok": True, "task": "profile", "changed": True,
            "added": sum(len(v) for v in added.values()),
            "dropped": len(dropped),
            "usage": result.get("usage"), "turns": sess.turns()}


def _interval_hours() -> float:
    """多久跑一次。config 的 schedule.profile_refresh 优先 hours，其次 days。"""
    node: dict = {}
    path = os.environ.get("CMEM_MAIN_CONFIG") or ""
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                schedule = (json.load(f) or {}).get("schedule") or {}
            node = schedule.get("profile_refresh") or {}
        except Exception:  # noqa: BLE001
            node = {}
    if not isinstance(node, dict):
        return 24.0
    for key, scale in (("hours", 1.0), ("days", 24.0)):
        if key in node:
            try:
                return max(0.0, float(node[key]) * scale)
            except (TypeError, ValueError):
                continue
    return 24.0


# ---------------------------------------------------------------------------
# 增量合并
# ---------------------------------------------------------------------------

TITLES = {
    "stable_facts": "他是谁",
    "appearance": "他平时什么样子",
    "preferences": "他的偏好",
    "values": "他的价值取向",
}

# 标题认不认得出来，决定这一组能不能被增删。认不出的组整块原样保留。
# 一份画像写过好几种标题，别因为字面不同就把整组丢了。
ALIASES = {
    "他是谁": "stable_facts",
    "他是什么样的人": "stable_facts",
    "他平时什么样子": "appearance",
    "他平时什么样": "appearance",
    "他的偏好": "preferences",
    "他喜欢什么": "preferences",
    "他的价值取向": "values",
    "他看重什么": "values",
}


def _clean_add(raw) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not isinstance(raw, dict):
        return out
    for key in TITLES:
        items = raw.get(key)
        if not isinstance(items, list):
            continue
        clean = []
        for x in items:
            s = str(x).strip().lstrip("-").strip()
            if s and s not in clean:
                clean.append(s[:200])
        if clean:
            out[key] = clean[:3]
    return out


def _clean_drop(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    out = []
    for x in raw:
        s = str(x).strip().lstrip("-").strip()
        if s:
            out.append(s[:200])
    return out


def split_profile(text: str) -> dict[str, list[str]]:
    """把现有画像拆成 {组名: [条目]}。认不出的组不出现在结果里。"""
    out: dict[str, list[str]] = {}
    for block in _parse_blocks(text):
        if block["key"] and block["items"]:
            out.setdefault(block["key"], []).extend(block["items"])
    return out


def _parse_blocks(text: str) -> list[dict]:
    """按顺序拆成 [{title, key, items}]。

    key 为 None 表示标题没认出来 —— 这种块原样保留，不允许丢。
    条目支持 "- " / "· " / "• " 开头；既不是标题也不是条目的行当成上一行的续行。
    """
    blocks: list[dict] = []
    cur: dict | None = None
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^\*\*(.+?)\*\*$", line)
        if m:
            title = m.group(1).strip()
            cur = {"title": title, "key": ALIASES.get(title), "items": []}
            blocks.append(cur)
            continue
        bullet = line[:2] in ("- ", "· ", "• ")
        if bullet:
            item = line[2:].strip()
            if not item:
                continue
            if cur is None:
                cur = {"title": "", "key": None, "items": []}
                blocks.append(cur)
            cur["items"].append(item)
            continue
        # 续行：拼回上一行，别让它单独成一个假条目
        if cur and cur["items"]:
            cur["items"][-1] = (cur["items"][-1] + line).strip()
        else:
            if cur is None:
                cur = {"title": "", "key": None, "items": []}
                blocks.append(cur)
            cur["items"].append(line)
    return blocks


def merge_profile(old_text: str, added: dict[str, list[str]],
                  dropped: list[str]) -> str:
    """旧画像 + 新增 - 删除。

    组顺序沿用旧画像；旧画像没有的组按 TITLES 顺序补在末尾。
    组空了就整组不输出；标题认不出的组只要还有条目就原样留着。
    """
    blocks = _parse_blocks(old_text)
    drop_set = {d.strip() for d in dropped if str(d).strip()}

    present: set[str] = set()
    for block in blocks:
        block["items"] = [x for x in block["items"] if x.strip() not in drop_set]
        if block["key"]:
            present.add(block["key"])
    # 现有画像里已经有的条目（任何一组），新加的不再重复
    known = {x.strip() for b in blocks for x in b["items"]}

    for block in blocks:
        key = block["key"]
        if not key:
            continue
        for new in added.get(key) or []:
            item = str(new).strip()
            if item and item not in known:
                block["items"].append(item)
                known.add(item)

    for key, title in TITLES.items():
        if key in present:
            continue
        items = []
        for new in added.get(key) or []:
            item = str(new).strip()
            if item and item not in known and item not in drop_set:
                items.append(item)
                known.add(item)
        if items:
            blocks.append({"title": title, "key": key, "items": items})

    lines: list[str] = []
    for block in blocks:
        items = block["items"]
        if not items:
            continue
        if block["title"]:
            lines.append(f"**{block['title']}**")
        lines.extend(f"- {x}" for x in items)
        if block["title"]:
            lines.append("")
    return "\n".join(lines).strip()
