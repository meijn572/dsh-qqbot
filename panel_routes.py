"""面板 API 路由：只做请求解析和响应。"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from panel_readers import (
    BILI,
    BOT,
    HOME,
    STICKERS,
    apply_style,
    bili_feed_payload,
    bili_payload,
    dismiss_style,
    groupslang_payload,
    guests_payload,
    health,
    interests_payload,
    lexicon_add,
    lexicon_delete,
    lexicon_payload,
    lexicon_lookup_payload,
    lexicon_search_payload,
    close_thread,
    set_thread_status,
    body_payload,
    set_body,
    memory_payload,
    update_memory_text,
    delete_memory,
    l0_candidates_payload,
    l0_candidate_keep,
    l0_candidates_drop,
    notebook_payload,
    persona_payload,
    proactive_payload,
    qr_status,
    review_apply,
    review_commitment,
    chat_thinking,
    review_payload,
    review_thinking,
    review_reject,
    save_core_setting,
    save_persona_field,
    session_events_payload,
    set_proactive,
    status_payload,
    sticker_payload,
    sticker_lookup_payload,
    sticker_delete,
    sticker_update_semantics,
    style_payload,
    tail,
)
from settings import CONFIG, LOGIN_OUT, QR_FILE, SCRIPTS_DIR


def _body(handler) -> dict:
    try:
        length = int(handler.headers.get("Content-Length") or 0)
        return json.loads(handler.rfile.read(length).decode("utf-8") or "{}")
    except Exception:  # noqa: BLE001
        return {}


def handle_get(handler, path: str, parsed) -> None:
    query = parse_qs(parsed.query)
    if path == "/api/status":
        handler._json(status_payload())
    elif path == "/api/body":
        handler._json(body_payload())
    elif path == "/api/session-events":
        try:
            limit = int((query.get("limit") or ["20"])[0])
        except (TypeError, ValueError):
            limit = 20
        handler._json(session_events_payload(limit))
    elif path == "/api/l0-candidates":
        try:
            limit = int((query.get("limit") or ["50"])[0])
        except (TypeError, ValueError):
            limit = 50
        handler._json(l0_candidates_payload(limit))
    elif path == "/api/memory":
        # 前端滑条控制每层取多少
        try:
            per_tier = int((query.get("per_tier") or ["150"])[0])
        except (TypeError, ValueError):
            per_tier = 150
        handler._json(memory_payload(per_tier))
    elif path == "/api/proactive":
        handler._json(proactive_payload())
    elif path == "/api/style":
        handler._json(style_payload())
    elif path == "/api/persona":
        handler._json(persona_payload())
    elif path == "/api/guests":
        handler._json(guests_payload())
    elif path == "/api/notebook":
        handler._json(notebook_payload())
    elif path == "/api/review":
        handler._json(review_payload())
    elif path == "/api/chat/thinking":
        # 默认 30 段（原来是 3，太少了，一个会话就有 20 多段）
        handler._json(chat_thinking(
            int((query.get("turns") or ["30"])[0] or 30)))
    elif path == "/api/review/thinking":
        handler._json(review_thinking(
            str((query.get("task") or [""])[0]),
            int((query.get("n") or ["1"])[0] or 1)))
    elif path == "/api/interests":
        handler._json(interests_payload())
    elif path == "/api/groupslang":
        handler._json(groupslang_payload())
    elif path == "/api/lexicon":
        handler._json(lexicon_payload())
    elif path == "/api/lexicon/lookup":
        handler._json(lexicon_lookup_payload(
            (query.get("q") or [""])[0],
            (query.get("scope") or [""])[0],
            (query.get("kind") or [""])[0],
            (query.get("status") or [""])[0],
        ))
    elif path == "/api/lexicon/search":
        handler._json(lexicon_search_payload((query.get("q") or [""])[0]))
    elif path == "/api/stickers":
        handler._json(sticker_payload())
    elif path == "/api/stickers/lookup":
        ref = (query.get("ref") or [""])[0]
        handler._json(sticker_lookup_payload(ref))
    elif path == "/api/logs":
        name = (query.get("name") or ["bridge"])[0]
        files = {
            "bridge": BOT / "bridge.log",
            "bili": BILI / "duty.log",
            "dsh": Path(CONFIG.get("dsh_log_file") or (BOT.parent / "logs" / "qqbot-boot19.err")),
        }
        handler._json({"text": tail(files.get(name, BOT / "bridge.log"), 150)})
    elif path == "/api/bili":
        handler._json(bili_payload())
    elif path == "/api/bili/feed":
        handler._json(bili_feed_payload())
    elif path == "/api/bili/qr/status":
        handler._json(qr_status())
    elif path == "/api/bili/qr.png":
        handler._file(QR_FILE)
    elif path == "/api/sticker":
        rel = (query.get("file") or [""])[0]
        candidate = (STICKERS / rel).resolve()
        if STICKERS.resolve() in candidate.parents:
            handler._file(candidate)
        else:
            handler.send_error(403)
    else:
        handler.send_error(404)


def start_qr() -> dict:
    out_file = LOGIN_OUT
    vpy = HOME / "bili-duty" / ".venv" / "Scripts" / "python.exe"
    if not vpy.exists():
        return {"ok": False, "error": "找不到 bili-duty 的 venv"}
    subprocess.Popen(
        [str(vpy), str(SCRIPTS_DIR / "bili_login2.py")],
        cwd=str(BOT),
        stdout=open(out_file, "w", encoding="utf-8"),
        stderr=subprocess.DEVNULL,
        creationflags=0x08000000,
    )
    time.sleep(4)
    return {"ok": True, "status": qr_status()}


def _bridge_pids() -> list[int]:
    """所有在跑的 bridge.py 进程。

    不能只用 health.json 里的 pid：一个桥会拉起两层 python（venv 的启动器
    + 真正的解释器），而重启时新进程会覆盖 health.json，旧的那份就再也
    匹配不上，于是每点一次「重启桥接」就多留一份，最后几份桥一起抢消息。
    """
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" "
        "| Where-Object { $_.CommandLine -like '*bridge.py*' } "
        "| ForEach-Object { $_.ProcessId }"
    )
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=30,
        ).stdout
    except Exception:  # noqa: BLE001
        out = ""
    pids: list[int] = []
    for line in out.splitlines():
        line = line.strip()
        if line.isdigit():
            pids.append(int(line))
    return sorted(set(pids))


def restart_bridge() -> dict:
    killed: list[int] = []
    for _ in range(3):
        pids = _bridge_pids()
        if not pids:
            break
        for pid in pids:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, timeout=15)
            killed.append(pid)
        time.sleep(2)
    time.sleep(1)
    py = CONFIG.get("bridge_python") or "python"
    subprocess.Popen(
        [str(py), str(BOT / "bridge.py")],
        cwd=str(BOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=0x08000000,
    )
    time.sleep(6)
    return {"ok": True, "killed": killed, "running": _bridge_pids(), "status": health()}


def handle_post(handler, path: str, parsed) -> None:
    if path == "/api/bili/qr/start":
        handler._json(start_qr())
    elif path == "/api/body":
        body = _body(handler)
        handler._json(set_body(body.get("fatigue"), body.get("libido"),
                               body.get("wake")))
    elif path == "/api/proactive":
        handler._json(set_proactive(_body(handler)))
    elif path == "/api/style/apply":
        handler._json(apply_style())
    elif path == "/api/style/dismiss":
        handler._json(dismiss_style())
    elif path == "/api/persona/save":
        handler._json(save_core_setting(str(_body(handler).get("constitution") or "")))
    elif path == "/api/persona/field":
        body = _body(handler)
        handler._json(save_persona_field(
            str(body.get("field") or ""), str(body.get("text") or "")))
    elif path == "/api/threads/close":
        handler._json(close_thread(_body(handler).get("id")))
    elif path == "/api/threads/status":
        body = _body(handler)
        handler._json(set_thread_status(body.get("id"), str(body.get("status") or "")))
    elif path == "/api/memory/update_text":
        body = _body(handler)
        handler._json(update_memory_text(body.get("id"), str(body.get("text") or "")))
    elif path == "/api/l0-candidates/keep":
        body = _body(handler)
        handler._json(l0_candidate_keep(int(body.get("at") or 0)))
    elif path == "/api/l0-candidates/drop":
        body = _body(handler)
        handler._json(l0_candidates_drop(int(body.get("at") or 0)))
    elif path == "/api/memory/delete":
        body = _body(handler)
        handler._json(delete_memory(body.get("id")))
    elif path == "/api/stickers/semantics":
        body = _body(handler)
        handler._json(sticker_update_semantics(
            str(body.get("file") or ""),
            str(body.get("label") or ""),
            body.get("identity") or [],
            body.get("action") or [],
            body.get("expression") or [],
            body.get("generic") or [],
        ))
    elif path == "/api/stickers/delete":
        body = _body(handler)
        handler._json(sticker_delete(str(body.get("file") or "")))
    elif path in ("/api/lexicon/add", "/api/lexicon/delete"):
        body = _body(handler)
        if path.endswith("/add"):
            handler._json(lexicon_add(
                str(body.get("kind") or body.get("category") or "meme"),
                str(body.get("term") or ""),
                str(body.get("meaning") or ""),
                str(body.get("example") or ""),
                body.get("aliases") or "",
                str(body.get("status") or "stable"),
                str(body.get("scope") or ""),
            ))
        else:
            handler._json(lexicon_delete(
                str(body.get("id") or ""),
                str(body.get("category") or ""),
                str(body.get("term") or ""),
            ))
    elif path == "/api/review/apply":
        handler._json(review_apply(str(_body(handler).get("id") or "")))
    elif path == "/api/review/reject":
        handler._json(review_reject(str(_body(handler).get("id") or "")))
    elif path == "/api/review/commitment":
        body = _body(handler)
        handler._json(review_commitment(str(body.get("item") or ""), str(body.get("reason") or "")))
    elif path == "/api/bridge/restart":
        handler._json(restart_bridge())
    else:
        handler.send_error(404)
