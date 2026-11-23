"""companion-memory HTTP 服务（零依赖：只用标准库 + numpy）。

为什么不用 FastAPI：这个场景 QPS 极低，而「装得上就能跑」比框架规范更重要。
一个 python:3.12-slim + numpy 就是全部运行时，没有 pydantic 版本地狱。

端点
  GET  /health                      健康 + embedding 状态 + 记忆统计
  GET  /stats                       记忆统计
  GET  /profile                     已废弃：L4 不再每轮注入
  POST /ingest                      写一条记忆（可带 embed 开关）
  POST /search                      混合检索（BM25 + 向量 + 衰减 + 诚实出口）
  POST /forget/{id}                 删除一条
  GET  /log?limit=50                最近检索日志（调阈值用）
  POST /consolidate                 整理：按 text 完全重复合并（先给个保守版）
  GET  /persona                     人格设定：宪法区 + 自我认知区
  POST /persona                     设置页保存（两半都能写）
    POST /episode                     旧路径：压一条 L3（当前由 /batch/run 取代）
  POST /batch/run                   按会话段抽 L1 / 更新 L3
  POST /core/review                 每 3 天从 closed/standalone L3 提升 L4
  GET  /threads/open                还没完的事
  GET  /threads/get?q=              按标题查事件线程
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from embedding import Embedder
from extractor import (ExtractConfig, Extractor, strip_memory_prefix,
                       _refs_to_ids, _tier_of_refs)
from evidence_match import match_evidence
from llm import LLM
from batch_index import BatchIndex, resolve_segments
from memory_core import MemoryInput, MemoryStore
from persona.api import payload as persona_payload
from persona.schema import (
    add_self_change,
    render_profile_sections,
    render_self_sections,
    validate_profile_sections,
    validate_self_sections,
)
from api.routes.persona import set_persona
from api.routes.memory import forget, ingest, read_event, search
from api.routes.read import simple_get
from api.routes.get import handle_get
from api.routes.hooks import pre_step as hook_pre_step, turn_end as hook_turn_end
from api.routes.table import post_handler
import inputs
from surprisal import SurprisalGate

DATA_DIR = os.environ.get("CMEM_DATA_DIR", "/data")
DB_PATH = os.path.join(DATA_DIR, "memories.db")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
AUTH_TOKEN = os.environ.get("CMEM_AUTH_TOKEN", "")
MAX_BODY = 1 << 20  # 1 MiB


def _mask(secret: str) -> str:
    """返回给前端时只露头尾，避免 key 明文出现在页面/日志里。"""
    if not secret:
        return ""
    if len(secret) <= 10:
        return "***"
    return f"{secret[:6]}…{secret[-4:]}"


# 主配置（bridge 那边维护）：只读，用来取 schedule / budget / segment
MAIN_CONFIG_PATH = os.environ.get("CMEM_MAIN_CONFIG") or ""


def _load_main_config() -> dict:
    if not MAIN_CONFIG_PATH:
        return {}
    try:
        with open(MAIN_CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _load_config() -> dict:
    """本地 config.json 优先；缺的键从主配置补（主配置只读）。"""
    local: dict = {}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            local = data
    except FileNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001
        print(f"[cmem] config.json unreadable, ignoring: {type(exc).__name__}: {exc}", flush=True)

    main = _load_main_config()
    if not main:
        return local
    merged = dict(main)
    merged.update(local)          # 本地覆盖主配置
    return merged


def _save_config(cfg: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)   # 原子替换：写一半断电不会留下坏文件
    try:
        os.chmod(CONFIG_PATH, 0o600)  # 里面是 key
    except OSError:
        pass


def _pick(cfg: dict, key: str, env_name: str, default: str = "") -> str:
    """config.json 优先于环境变量：界面上改过的值应该盖掉启动时的 env。

    注意：数字/布尔也要认（之前只认 str，导致 surprisal_threshold 存 0.33
    读回还是默认 0.35）。
    """
    value = cfg.get(key)
    if value is not None:
        if isinstance(value, bool):
            return "1" if value else "0"
        if isinstance(value, (int, float)):
            return str(value)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return os.environ.get(env_name, default)


def _pick_flag(cfg: dict, key: str, env_name: str, default: str = "0") -> bool:
    value = cfg.get(key)
    if isinstance(value, bool):
        return value
    return os.environ.get(env_name, default).strip().lower() in {"1", "true", "yes", "on"}

_lock = threading.Lock()
store: MemoryStore
embedder: Embedder
llm: LLM
extractor: Extractor
gate: SurprisalGate


def _flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


def _build_llm(cfg: dict) -> LLM:
    return LLM(
        base_url=_pick(cfg, "llm_base", "CMEM_LLM_BASE"),
        api_key=_pick(cfg, "llm_key", "CMEM_LLM_KEY"),
        model=_pick(cfg, "llm_model", "CMEM_LLM_MODEL"),
        timeout=float(_pick(cfg, "llm_timeout", "CMEM_LLM_TIMEOUT", "60")),
    )


def _build_embedder(cfg: dict) -> Embedder:
    return Embedder(
        base_url=_pick(cfg, "embed_base", "CMEM_EMBED_BASE"),
        api_key=_pick(cfg, "embed_key", "CMEM_EMBED_KEY"),
        model=_pick(cfg, "embed_model", "CMEM_EMBED_MODEL"),
        timeout=float(_pick(cfg, "embed_timeout", "CMEM_EMBED_TIMEOUT", "20")),
        batch_size=int(_pick(cfg, "embed_batch", "CMEM_EMBED_BATCH", "16")),
    )


def _rebuild(cfg: dict) -> dict:
    """按配置重建 LLM / Embedder / Extractor / Gate。

    设置页保存后调这里热生效，不用重启进程。
    """
    global llm, embedder, extractor, gate
    llm = _build_llm(cfg)
    embedder = _build_embedder(cfg)
    extractor = Extractor(llm, store, ExtractConfig(
        enabled=_pick_flag(cfg, "extract", "CMEM_EXTRACT"),
        max_facts=int(_pick(cfg, "extract_max_facts", "CMEM_EXTRACT_MAX_FACTS", "20")),
        neighbor_k=int(_pick(cfg, "extract_neighbors", "CMEM_EXTRACT_NEIGHBORS", "5")),
    ), embedder=embedder)
    gate = SurprisalGate(
        embedder=embedder,
        threshold=float(_pick(cfg, "surprisal_threshold", "CMEM_SURPRISAL_THRESHOLD", "0.35")),
    )
    return {
        "llm": llm.health(),
        "embedding": embedder.health(),
        "extract_enabled": extractor.enabled,
        "surprisal_threshold": gate.threshold,
    }


def _init() -> None:
    global store
    os.makedirs(DATA_DIR, exist_ok=True)
    store = MemoryStore(DB_PATH, schema_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql"))
    cfg = _load_config()
    status = _rebuild(cfg)
    print(
        f"[cmem] db={DB_PATH} config={CONFIG_PATH if os.path.exists(CONFIG_PATH) else '(env only)'} "
        f"embedding={'on:' + embedder.model if embedder.enabled else 'off'} "
        f"extract={'on:' + llm.model if extractor.enabled else 'off'} "
        f"surprisal_threshold={gate.threshold}",
        flush=True,
    )

    # 内置调度（唤醒 + B 站；环境变量 CMEM_SCHEDULER=0 可关）
    global scheduler
    try:
        from scheduler import Scheduler
        scheduler = Scheduler(store, DATA_DIR)
        scheduler.start()
    except Exception as _e:
        print(f"[cmem] scheduler disabled: {_e}", flush=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "companion-memory/1.0"

    # -- 基础 ---------------------------------------------------------------

    def log_message(self, fmt: str, *args) -> None:  # 安静一点，错误才打
        # http.server 的调用是 log_message('"%s" %s %s', requestline, code, size)
        # —— args[0] 是 requestline，不是状态码。原来判断 args[0] 开头是 4/5，
        # 永远不成立，导致所有 4xx/5xx 从来没进日志（2026-10-27 修）。
        code = ""
        for a in args:
            s = str(a)
            if len(s) == 3 and s.isdigit():
                code = s
                break
        if code.startswith(("4", "5")):
            sys.stderr.write("[cmem] %s\n" % (fmt % args))

    def _cors_headers(self) -> None:
        # 插件设置页在浏览器里跨域访问本服务（页面在 dsh 的端口，服务在 8081），
        # 缺这些头 fetch 会被浏览器拦成 "Failed to fetch"。
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers", "Content-Type, X-Auth-Token, Authorization"
        )
        self.send_header("Access-Control-Max-Age", "86400")

    def _json(self, code: int, payload: dict) -> None:
        # HTTP 一次请求只能有一个响应。已经回过就丢弃，避免「先 401 又 500」
        # 这种双写把连接搞断（浏览器只会看到 Failed to fetch）。
        if getattr(self, "_responded", False):
            return
        self._responded = True
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ValueError("body too large")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8")) if raw else {}

    def _raw_body(self, limit: int = MAX_BODY) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        if length > limit:
            raise ValueError(f"body too large ({length} > {limit})")
        return self.rfile.read(length)

    def _authorized(self) -> bool:
        if not AUTH_TOKEN:
            return True
        provided = self.headers.get("X-Auth-Token") or ""
        if provided == AUTH_TOKEN:
            return True
        auth = self.headers.get("Authorization") or ""
        return auth == f"Bearer {AUTH_TOKEN}"

    def _guard(self, fn) -> None:
        if not self._authorized():
            self._json(401, {"ok": False, "error": "unauthorized"})
            return
        try:
            fn()
        except ValueError as exc:
            self._json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})

    # -- 路由 ---------------------------------------------------------------

    def do_OPTIONS(self) -> None:
        # CORS 预检：浏览器发 POST（带自定义头）前会先探一次
        self.send_response(204)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        self._handle(self._do_GET)

    def do_POST(self) -> None:
        self._handle(self._do_POST)

    def _handle(self, fn) -> None:
        """所有路由的统一兜底。

        原来 25 个 GET + 3 个 POST 分支是裸的：store 一抛异常，BaseHTTPRequestHandler
        就在 handle_one_request 里把连接断掉，前端只看到 "Failed to fetch"，
        根本不知道为什么。现在统一包一层，异常变 500 JSON。
        """
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            if not getattr(self, "_responded", False):
                try:
                    self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                except Exception:
                    pass

    def _do_GET(self) -> None:
        parsed = urlparse(self.path)
        path, query = parsed.path.rstrip("/") or "/", parse_qs(parsed.query)
        simple = simple_get(path, query, store)
        if simple is not None:
            self._json(200, simple)
            return
        if path == "/health":
            self._guard(lambda: self._json(200, {
                "ok": True,
                "db": DB_PATH,
                "stats": store.stats(),
                "embedding": embedder.health(),
                "llm": llm.health(),
                "extract_enabled": extractor.enabled,
                "surprisal_threshold": gate.threshold,
            }))
            return
        if handle_get(self, path, query, store):
            return
        self._json(404, {"ok": False, "error": "not found"})

    def _do_POST(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/memes/packs/add":
            body = self._body()
            with _lock:
                r = store.meme_pack_add(str(body.get("id") or ""), str(body.get("name") or ""))
            self._json(200 if r.get("ok") else 400, r)
            return
        if path == "/memes/packs/update":
            body = self._body()
            with _lock:
                r = store.meme_pack_update(
                    str(body.get("id") or ""), str(body.get("name") or ""),
                    None if "cover" not in body else str(body.get("cover") or ""),
                )
            self._json(200 if r.get("ok") else 400, r)
            return
        if path == "/memes/packs/remove":
            body = self._body()
            with _lock:
                r = store.meme_pack_remove(str(body.get("id") or ""))
            self._json(200, r)
            return
        if path.startswith("/task/"):
            name = path[len("/task/"):].strip("/")
            body = self._body()
            import tasks as task_mod
            self._json(200, task_mod.run(store, extractor.llm if extractor else None,
                                         embedder, name, body))
            return
        if path.startswith("/input/"):
            name = path[len("/input/"):].strip("/")
            body = self._body()
            self._json(200, inputs.run(store, name, body, embedder))
            return
        if path.startswith("/forget/"):
            mem_id = path.rsplit("/", 1)[-1]
            self._guard(lambda: self._forget(mem_id))
            return
        method = post_handler(path)
        if method:
            self._guard(lambda: getattr(self, method)())
            return
        self._json(404, {"ok": False, "error": "not found"})

    # -- 业务 ---------------------------------------------------------------

    def _ingest(self) -> None:
        self._json(200, ingest(store, _lock, embedder, self._body()))

    def _search(self) -> None:
        self._json(200, search(store, embedder, self._body()))

    def _read_event(self) -> None:
        """按标题或 id 取一条事件的正文和全部原话。"""
        try:
            out = read_event(store, self._body())
        except Exception as exc:  # noqa: BLE001
            out = {"ok": False, "error": str(exc)[:200]}
        self._json(200, out)

    def _hook_pre_step(self) -> None:
        self._json(200, hook_pre_step(store, embedder, self._body()))

    def _hook_turn_end(self) -> None:
        self._json(200, hook_turn_end(store, _lock, gate, embedder, self._body()))

    def _forget(self, mem_id: str) -> None:
        self._json(200, forget(store, _lock, int(mem_id)))

    def _consolidate(self) -> None:
        """保守版整理：同 tier 下 text 完全相同的只留最新一条。

        不做 LLM 摘要/合并——那需要模型调用，属于下一阶段，不要在这个
        文件里偷偷引入外部依赖。
        """
        rows = store.conn.execute(
            """SELECT id, tier, text FROM memory
               ORDER BY tier, updated_at DESC, id DESC"""
        ).fetchall()
        seen: set[tuple[str, str]] = set()
        removed = 0
        for r in rows:
            key = (r["tier"], r["text"])
            if key in seen:
                store.forget(int(r["id"]))
                removed += 1
            else:
                seen.add(key)
        self._json(200, {"ok": True, "removed": removed})

    def _export(self) -> None:
        """导出成 JSONL：一行一条记忆，第一行是清单（条数 + 内容指纹）。

        这是「转移格式」，不是存储格式。直接拷 memories.db 在 WAL 模式下
        会丢最近的写入，而且 .db 是物理格式，schema 一变就不可读。
        """
        manifest = store.export_manifest()
        records = store.export_records()
        lines = [json.dumps(manifest, ensure_ascii=False)]
        lines.extend(json.dumps(r, ensure_ascii=False) for r in records)
        body = ("\n".join(lines) + "\n").encode("utf-8")
        self._responded = True
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="memories.jsonl"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _import(self) -> None:
        """导入 JSONL。?mode=merge（默认，分配新 id）或 ?mode=replace（整库替换）。"""
        qs = parse_qs(urlparse(self.path).query)
        mode = (qs.get("mode") or ["merge"])[0]
        raw = self._raw_body(limit=512 << 20)
        if not raw:
            raise ValueError("empty body")
        text = raw.decode("utf-8", "replace")

        records: list[dict] = []
        bad = 0
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                bad += 1
        if not records:
            raise ValueError("no parseable records")

        manifest = next((r for r in records if isinstance(r, dict) and r.get("type") == "manifest"), None)
        with _lock:
            res = store.import_records(records, mode=mode)

        check = "ok"
        if manifest:
            expected = manifest.get("count")
            if expected is not None and int(expected) != res["count"]:
                check = f"mismatch: 清单 {expected} 条，库内现有 {res['count']} 条"
            elif manifest.get("content_sha256") and mode == "replace":
                fp = store.fingerprint()
                if fp["sha256"] != manifest["content_sha256"]:
                    check = "content_sha256 不一致：记忆内容与导出时不同"
        self._json(200, {"ok": True, **res, "bad_lines": bad, "manifest_check": check})

    # -- 人格设定（二合一里的「人」那一半） ---------------------------------

    def _persona_payload(self, data: dict) -> dict:
        return persona_payload(store, data)

    def _get_persona(self) -> None:
        self._json(200, self._persona_payload(store.get_persona()))

    def _set_persona(self) -> None:
        data = set_persona(store, _lock, self._body())
        self._json(200, self._persona_payload(data))

    def _set_state(self) -> None:
        """运行时状态写入：心情 / 亲密度 / 日记 / 勿扰时段。"""
        body = self._body()
        kwargs = {}
        if "mood" in body:
            kwargs["mood"] = str(body.get("mood") or "normal")
        if "bump_interaction" in body or "bump" in body:
            with _lock:
                store.bump_interaction(float(body.get("bump_interaction") or body.get("bump") or 0))
        if "diary" in body:
            kwargs["diary"] = str(body.get("diary") or "")
        if "diary_date" in body:
            kwargs["diary_date"] = str(body.get("diary_date") or "")
        if body.get("bump_chat"):
            with _lock:
                store.bump_chat(int(body.get("bump_chat") or 1))
        if body.get("reset_chat"):
            with _lock:
                store.reset_chat()
        # 全局 valence/arousal 已退役：情绪跟着 L1 走，不再挂运行时状态。
        if "activity" in body:
            kwargs["activity"] = str(body.get("activity") or "")
        if "game_score" in body:
            kwargs["game_score"] = int(body.get("game_score") or 0)
        if "game_plays" in body:
            kwargs["game_plays"] = int(body.get("game_plays") or 0)
        if "dnd_start" in body:
            kwargs["dnd_start"] = int(body.get("dnd_start") or 23)
        if "dnd_end" in body:
            kwargs["dnd_end"] = int(body.get("dnd_end") or 8)
        with _lock:
            data = store.set_state(**kwargs)
        # 身体轴：面板手动调节走这里。
        # 和 apply_body 的区别是覆盖而不是累加，且顺带把漂移起点挪到现在。
        if "fatigue" in body or "libido" in body:
            try:
                with _lock:
                    data = store.set_body(body.get("fatigue"), body.get("libido"))
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"ok": False, "error": str(exc)[:200]})
                return
        self._json(200, data)

    def _append_relationship(self) -> None:
        """往关系的一节追加一条。只收 bond —— recent 由关系复盘整段重写。

        这条路径给「约定」用：面板上确认一条约定之后，它该进「我们之间」，
        那是攒下来的东西，只增不改。以前这里写的是核心设定里的
        「非常重要的事」段，那段随关系两节一起搬走了。
        """
        body = self._body()
        slot = str(body.get("slot") or "bond").strip()
        text = str(body.get("text") or "").strip()
        if not text:
            raise ValueError("text is required")
        if slot != "bond":
            raise ValueError("只能追加到 bond；recent 归关系复盘")
        with _lock:
            new_text, added = store.append_relationship(slot, [text[:300]])
        self._json(200, {"ok": True, "slot": slot, "added": added,
                         "chars": len(new_text)})

    # -- 主动消息配置：页面可改，cron 读它 -------------------------------------

    PROACTIVE_FILE = __import__("os").path.join(
        __import__("os").environ.get("CMEM_DATA_DIR", "/home/ubuntu/dsh-agentchat/_deploy/dsh-remembers/service/data"),
        "proactive.json",
    )
    PROACTIVE_DEFAULTS = {
        "enabled": True,          # 自动唤醒总开关
        "startHour": 8,           # 时间窗开始（含）
        "endHour": 23,            # 时间窗结束（不含）
        "minGapMinutes": 30,      # 两次唤醒之间的最小间隔（分钟）
        "maxGapMinutes": 180,     # 两次唤醒之间的最大间隔（分钟）
        "silentRatio": 40,        # 静默概率（%），其余允许发消息
        "talkEnabled": True,      # 允许发消息（关掉=全部静默）
        "minChatBeforeWake": 0,   # 0 = 不限制（2026-10-25 关闭这个门槛）
        "wakePreset": "normal",   # 唤醒预设：cold / normal / warm / custom
        "wakeActionCount": 3,     # 唤醒时抽几条动作给她选（1=只给一条）
        # ---- 她的主动性（可开关，勾了才注入 system prompt）----
        "autoScheduleEnabled": True,
        "autoSchedulePrompt": (
            "聊完天如果觉得过会儿还想跟他说话，用 schedule_create 给自己设个时间"
            "（比如半小时后、明天早上）。到点它会叫醒你，你再开口。"
            "不用每次都设——真的想找的时候才设。"
        ),
        "autoShareEnabled": True,
        "autoSharePrompt": (
            "刷到有意思的东西，可以主动发给主人看：链接 + 你自己的两句话，别只写便签。"
            "他觉得有意思会回你；不感兴趣也没关系，那是你自己的生活。"
        ),
        # ---- B 站刷视频（独立节奏，不跟唤醒绑）----
        "biliBrowseEnabled": True,     # 允许她按自己的节奏刷 B 站
        "biliMinGapMinutes": 60,       # 两次刷之间至少隔多久
        "biliMaxGapMinutes": 240,      # 两次刷之间最多隔多久
        "biliBrowseLimit": 3,          # 每次刷几条（存进"见闻"）
        "biliBrowsePerDay": 3,         # 每天最多刷几次
        # 刷完能做什么（前端卡片控制）
        "biliShareToOwner": True,      # 分享给 QQ 主人
        "biliShareToGroup": False,     # 分享到群里（默认关）
        "biliComment": True,           # 写评论
        "biliMentionOwner": True,      # 评论/分享时 @主人
        # 她独处时能做的事（随机抽一条作为这轮的状态提示）
        "silentActions": [
            "自己上网逛逛（B 站热门、新闻、梗），看到有意思的记下来",
            "什么都不想做，就坐着发呆，或者玩玩自己的小游戏",
            "整理一下自己的小本子（便签），想想今天的事",
            "刷会儿 B 站（bili_feed），看到好玩的就想两句",
            "刷到一个特别喜欢的视频，去评论区留一句话（bili_run comment --msg \"…\"）",
            "写点什么（记一句今天的事，或者记个想法）",
            "想发条说说，写两句现在的心情、今天想干什么（qq_napcat_api: send_qzone_msg）",
            "缩着打个盹，什么都不管",
        ],
        # 她可以主动找你做的事
        "talkActions": [
            "想跟主人说句话（问他吃了没、在干嘛）",
            "想吐槽点什么（今天遇到的事、机柜、任务潮）",
            "想给主人发张照片（用 qq_send_image 从 memes 目录挑一张发）",
            "想分享刚刷到的东西（B 站视频/新闻/梗），带链接",
            "看到一个好视频，想去评论区说两句，然后告诉主人",
            "想撒个娇（夸他一句、求夸）",
            "看到一个好视频，想去评论区说两句（bili_comment），然后告诉主人",
        ],
    }

    # ---- QQ 通道配置（只读展示 dsh-onebot 的 29 项）----------------------
    QQ_SCHEMA = [
        {"id": "connection", "title": "连接", "fields": [
            {"key": "mode", "label": "连接模式", "type": "enum",
             "options": {"reverse": "反向（NapCat 连插件）", "forward": "正向（插件连 NapCat）"},
             "default": "reverse", "hint": "reverse 时监听下方地址与端口；forward 时连接下方服务器地址。"},
            {"key": "host", "label": "反向 WS 监听地址", "type": "string", "default": "127.0.0.1",
             "hint": "仅 reverse 模式生效。"},
            {"key": "port", "label": "反向 WS 监听端口", "type": "number", "default": 8643,
             "hint": "仅 reverse 模式生效。主套 8643 / 第二套 8644。"},
            {"key": "url", "label": "正向 WS 服务器地址", "type": "string", "default": "ws://127.0.0.1:3001",
             "hint": "仅 forward 模式生效。"},
            {"key": "accessToken", "label": "访问令牌", "type": "secret", "default": "",
             "hint": "与 NapCat 侧一致的鉴权令牌（这里只显示设没设）。"},
            {"key": "botQQ", "label": "机器人 QQ 号", "type": "string", "default": "",
             "hint": "这个实例用的机器人账号。"},
            {"key": "workspacePath", "label": "QQ 会话的工作目录", "type": "dirpath", "default": "",
             "hint": "她的文件操作都在这个目录里。改了只对新会话生效（/workspace 设过的不受影响）。"},
        ]},
                {"id": "groupChat", "title": "群聊", "fields": [
            {"key": "requireMention", "label": "群聊触发方式", "type": "enum", "col": "full",
             "options": {"true": "群聊必须 @ 机器人", "false": "回复所有群聊信息"},
             "default": False, "hint": "必须 @ 才回比较安静；回复所有消息会很吵。"},
            {"key": "groupPolicy", "label": "群聊策略", "type": "enum", "col": "full",
             "options": {
               "open": "允许在所有群聊天",
               "allowlist": "在特定群聊天",
               "disabled": "禁止在群里聊天",
             },
             "default": "open", "hint": "选「在特定群聊天」时，下面会出现群号输入框。"},
            {"key": "groupAllowFrom", "label": "允许在哪些群聊天（群号）", "type": "stringArray", "col": "full", "default": [],
             "hint": "她只在这些群里说话。群聊策略选「在特定群聊天」时才生效。"},
        ]},
        {"id": "dmChat", "title": "私聊", "fields": [
            {"key": "dmPolicy", "label": "谁能私聊她", "type": "enum", "col": "full",
             "options": {
               "open": "只允许管理员私聊",
               "allowlist": "只允许特定人私聊",
               "disabled": "禁止私聊",
             },
             "default": "open", "hint": "选「只允许特定人私聊」时，下面会出现 QQ 号输入框。"},
            {"key": "adminUsers", "label": "管理员用户", "type": "stringArray", "col": "full", "default": [],
             "hint": "能用 /new /session 等斜杠命令的 QQ 号。"},
            {"key": "allowAllUsers", "label": "允许所有用户", "type": "boolean", "col": "full", "default": False,
             "hint": "关着 = 只有管理员能触发她。"},
            {"key": "allowFrom", "label": "允许和谁聊天（QQ 号）", "type": "stringArray", "col": "full", "default": [],
             "hint": "只有这些 QQ 号能私聊她。私聊策略选「白名单」时才生效。"},
        ]},
        {"id": "behavior", "title": "行为", "fields": [
            {"key": "interimMessages", "label": "中间消息", "type": "boolean", "default": False,
             "hint": "回合进行中发流式中间消息（之前为防重复已关）。"},
            {"key": "interimRecall", "label": "自动撤回中间消息", "type": "boolean", "default": False,
             "hint": "配合中间消息用。"},
            {"key": "interimRecallMs", "label": "中间消息保留（毫秒）", "type": "number", "default": 90000,
             "hint": "到时间自动撤回。"},
            {"key": "sendErrorNotice", "label": "发送错误通知", "type": "boolean", "default": True,
             "hint": "出错时在聊天里提示。"},
            {"key": "unknownCommand", "label": "未知命令处理", "type": "enum",
             "options": {"intercept": "拦截", "passthrough": "透传"},
             "default": "intercept", "hint": "不认识的 /xxx 怎么处理。"},
            {"key": "rateLimitPerMinute", "label": "每分钟消息上限", "type": "number", "default": 20,
             "hint": "防刷屏。"},
            {"key": "newMessagePolicy", "label": "任务中新消息", "type": "enum",
             "options": {"queue": "排队", "steer": "插话"},
             "default": "queue", "hint": "她正在跑任务时你又发消息：排队等她做完，还是插进去。"},
            {"key": "autoSteerPolicy", "label": "自动插话资格", "type": "enum",
             "options": {"admin": "仅管理员", "all": "所有成员"},
             "default": "admin", "hint": "插话模式下谁能插。"},
            {"key": "deferredTimeoutMs", "label": "等回复超时（毫秒）", "type": "number", "default": 180000,
             "hint": "超时提示并登记补发；0 = 关闭。"},
        ]},
        {"id": "diagnostics", "title": "诊断", "fields": [
            {"key": "actionAuditEnabled", "label": "主动写审计", "type": "boolean", "default": True,
             "hint": "每次主动发送记一行到 qq-actions.log。"},
            {"key": "traceEnabled", "label": "决策追踪", "type": "boolean", "default": False,
             "hint": "把入站/出站决策写 qq-trace.jsonl，排查用。"},
            {"key": "recordInbound", "label": "入站录制", "type": "boolean", "default": False,
             "hint": "收到的消息录到 qq-inbox.jsonl（可离线回放）。"},
            {"key": "inboxRedact", "label": "录制脱敏", "type": "boolean", "default": True,
             "hint": "录制时把号码打码。关掉会存明文，注意隐私。"},
            {"key": "injectEnabled", "label": "事件注入", "type": "boolean", "default": False,
             "hint": "轮询 qq-inject.jsonl 喂进真实管线。⚠ 面板的「开新会话」按钮依赖它。"},
            {"key": "injectDryRun", "label": "注入 dry-run", "type": "boolean", "default": True,
             "hint": "拦截注入回合的出站发送。⚠ 开着的话注入的话发不出去。"},
        ]},
    ]

    def _get_fs_list(self) -> None:
        """列目录（给工作区选择器用）。"""
        import os as _os
        import urllib.parse as _up
        qs = _up.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        raw = (qs.get("path") or [""])[0] or _os.environ.get("HOME", "/home/ubuntu")
        path = _os.path.abspath(_os.path.expanduser(raw))
        if not _os.path.isdir(path):
            self._json(400, {"ok": False, "error": "不是目录: " + path})
            return
        dirs = []
        try:
            for name in sorted(_os.listdir(path)):
                full = _os.path.join(path, name)
                if _os.path.isdir(full) and not name.startswith("."):
                    dirs.append({"name": name, "path": full})
        except PermissionError:
            self._json(403, {"ok": False, "error": "没有权限读取: " + path})
            return
        except Exception as e:
            self._json(500, {"ok": False, "error": str(e)})
            return
        parent = _os.path.dirname(path)
        self._json(200, {
            "ok": True, "path": path,
            "parent": parent if parent != path else None,
            "dirs": dirs[:200],
        })

    def _qq_workspace_dir(self) -> str:
        """从 cordis.patch.yml 读 workspacePath，推出会话目录名。"""
        import os as _os
        import re as _re
        import yaml as _yaml
        home = _os.environ.get("HOME", "/home/ubuntu")
        if home.rstrip("/") == "/home/ubuntu":
            cfg = "/home/ubuntu/.dsh/profiles/web/cordis.patch.yml"
        else:
            cfg = _os.path.join(home, "profiles/qq2/cordis.patch.yml")
        ws = ""
        try:
            data = _yaml.safe_load(open(cfg, encoding="utf-8"))
            for item in data or []:
                if isinstance(item, dict) and item.get("id") == "dsh-onebot":
                    ws = str((item.get("config") or {}).get("workspacePath") or "")
                    break
        except Exception:
            pass
        if not ws:
            ws = "/home/ubuntu/qq-workspace"
        # /home/ubuntu/qq-duan → --home-ubuntu-qq-duan--
        slug = ws.rstrip("/").replace("/", "-")
        if slug.startswith("-"):
            slug = "-" + slug          # 保留开头的单横线，前面再加一个 → --
        # DSH_HOME：主套 /home/ubuntu/.dsh，第二套 /home/ubuntu/dsh2
        dsh_home = _os.environ.get("DSH_HOME", "")
        if not dsh_home:
            dsh_home = _os.path.join(home, ".dsh") if home.rstrip("/") == "/home/ubuntu" else home
        return _os.path.join(dsh_home, "sessions/" + slug + "--")

    def _qq_sessions_root(self) -> str:
        """当前实例的 sessions 根目录。"""
        import os as _os
        home = _os.environ.get("HOME", "/home/ubuntu")
        dsh_home = _os.environ.get("DSH_HOME", "")
        if not dsh_home:
            dsh_home = _os.path.join(home, ".dsh") if home.rstrip("/") == "/home/ubuntu" else home
        return _os.path.join(dsh_home, "sessions")

    def _qq_media_dir(self) -> str:
        import os as _os
        home = _os.environ.get("HOME", "/home/ubuntu")
        if home.rstrip("/") == "/home/ubuntu":
            return "/home/ubuntu/.dsh/media/onebot"
        return _os.path.join(home, "media/onebot2")

    def _qq_session_history(self, chat: str) -> dict:
        """读文件列出某个 chat 的全部会话（不发 QQ 消息）。"""
        import json as _json
        import os as _os
        import re as _re

        kind, _, target = chat.partition(":")
        if kind not in ("private", "group") or not target.isdigit():
            return {"ok": False, "error": "chat 格式不对"}

        base = self._qq_workspace_dir()
        prefix = "onebot-" + kind + "-" + target
        items = []
        if _os.path.isdir(base):
            for name in _os.listdir(base):
                if not name.startswith(prefix):
                    continue
                # 精确匹配：prefix 或 prefix-<后缀>
                rest = name[len(prefix):]
                if rest and not _re.fullmatch(r"-[a-z0-9]+", rest):
                    continue
                path = _os.path.join(base, name)
                try:
                    mtime = _os.stat(path).st_mtime
                    size = sum(
                        _os.path.getsize(_os.path.join(path, f))
                        for f in _os.listdir(path)
                        if _os.path.isfile(_os.path.join(path, f))
                    )
                except Exception:
                    continue
                items.append({"session": name, "size": size, "mtime": mtime})

        items.sort(key=lambda x: -x["mtime"])

        # 当前绑定 + 已退役
        mdir = self._qq_media_dir()
        binding = {}
        retired = []
        try:
            with open(_os.path.join(mdir, "chat-sessions.json"), encoding="utf-8") as f:
                raw = _json.load(f) or {}
            for k, v in raw.items():
                binding[k] = str(v.get("session") or "") if isinstance(v, dict) else str(v or "")
        except Exception:
            pass
        try:
            with open(_os.path.join(mdir, "retired-sessions.json"), encoding="utf-8") as f:
                retired = _json.load(f) or []
        except Exception:
            pass

        cur = binding.get(chat, "")
        for it in items:
            it["is_current"] = (it["session"] == cur)
            it["is_retired"] = (it["session"] in retired)

        return {"ok": True, "chat": chat, "current": cur, "items": items}

    def _get_qq_session_history(self) -> None:
        import urllib.parse as _up
        qs = _up.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        chat = (qs.get("chat") or [""])[0]
        self._json(200, self._qq_session_history(chat))

    def _post_qq_bind(self) -> None:
        """把某个 chat 绑到指定会话：改 chat-sessions.json + 从 retired 移除 + 重启。"""
        import json as _json
        import os as _os
        import re as _re
        import shutil as _shutil
        import subprocess as _sp
        import threading as _th
        import time as _t2

        body = self._body()
        chat = str(body.get("chat") or "").strip()
        session = str(body.get("session") or "").strip()
        if not _re.fullmatch(r"(private|group):\d{5,15}", chat):
            self._json(400, {"ok": False, "error": "chat 格式不对"})
            return
        if not _re.fullmatch(r"onebot-(private|group)-\d+(-[a-z0-9]+)?", session):
            self._json(400, {"ok": False, "error": "session 格式不对"})
            return
        # 会话必须真的存在
        base = self._qq_workspace_dir()
        if not _os.path.isdir(_os.path.join(base, session)):
            self._json(404, {"ok": False, "error": "会话目录不存在: " + session})
            return

        mdir = self._qq_media_dir()
        map_path = _os.path.join(mdir, "chat-sessions.json")
        ret_path = _os.path.join(mdir, "retired-sessions.json")
        stamp = _t2.strftime("%Y%m%d%H%M%S")

        # 1. 改映射
        mapping = {}
        try:
            with open(map_path, encoding="utf-8") as f:
                mapping = _json.load(f) or {}
        except Exception:
            pass
        try:
            _shutil.copyfile(map_path, map_path + ".bak-" + stamp)
        except Exception:
            pass
        mapping[chat] = session
        with open(map_path, "w", encoding="utf-8") as f:
            _json.dump(mapping, f, ensure_ascii=False, indent=2)

        # 2. 从 retired 移除（否则插件不肯 resume）
        removed = False
        try:
            with open(ret_path, encoding="utf-8") as f:
                retired = _json.load(f) or []
            if session in retired:
                retired = [x for x in retired if x != session]
                with open(ret_path, "w", encoding="utf-8") as f:
                    _json.dump(retired, f, ensure_ascii=False, indent=2)
                removed = True
        except Exception:
            pass

        # 3. 重启让 registry 重新读映射
        def _later():
            _t2.sleep(1.5)
            try:
                _sp.run(["sudo", "-n", "systemctl", "restart", "dsh-web"], timeout=60, capture_output=True)
            except Exception:
                pass

        _th.Thread(target=_later, daemon=True).start()

        self._json(200, {
            "ok": True, "chat": chat, "session": session,
            "unretired": removed, "restarting": True,
            "note": "已绑定，1.5 秒后自动重启 dsh-web 生效",
        })

    def _get_qq_sessions(self) -> None:
        """列出 QQ 的所有会话（每个 chat 一条，取最新的那个）。"""
        import os as _os
        import re as _re
        home = _os.environ.get("HOME", "/home/ubuntu")
        base = self._qq_workspace_dir()
        if not _os.path.isdir(base):
            self._json(200, {"ok": True, "sessions": [], "base": base, "note": "会话目录不存在"})
            return

        best = {}   # chatKey -> info
        for name in _os.listdir(base):
            m = _re.match(r"^onebot-(private|group)-(\d+)(?:-[a-z0-9]+)?$", name)
            if not m:
                continue
            kind, target = m.group(1), m.group(2)
            key = kind + ":" + target
            path = _os.path.join(base, name)
            try:
                st = _os.stat(path)
                total = 0
                for f in _os.listdir(path):
                    fp = _os.path.join(path, f)
                    if _os.path.isfile(fp):
                        total += _os.path.getsize(fp)
                mtime = st.st_mtime
            except Exception:
                continue
            prev = best.get(key)
            if prev is None or mtime > prev["mtime"]:
                best[key] = {
                    "chat": key, "kind": kind, "target": target,
                    "dir": name, "size": total, "mtime": mtime,
                }

        items = sorted(best.values(), key=lambda x: -x["mtime"])
        self._json(200, {"ok": True, "sessions": items, "base": base})

    def _get_qq_config(self) -> None:
        """读 cordis.patch.yml 的 dsh-onebot 配置，套上 schema 返回。"""
        import os as _os
        import yaml
        home = _os.environ.get("HOME", "/home/ubuntu")
        if home.rstrip("/") == "/home/ubuntu":
            cfg_path = "/home/ubuntu/.dsh/profiles/web/cordis.patch.yml"
        else:
            cfg_path = _os.path.join(home, "profiles/qq2/cordis.patch.yml")

        cur = {}
        try:
            data = yaml.safe_load(open(cfg_path, encoding="utf-8"))
            for item in data or []:
                if isinstance(item, dict) and item.get("id") == "dsh-onebot":
                    cur = dict(item.get("config") or {})
                    break
        except Exception as e:
            self._json(500, {"ok": False, "error": "读配置失败：" + str(e), "path": cfg_path})
            return

        groups = []
        for g in self.QQ_SCHEMA:
            fields = []
            for f in g["fields"]:
                key = f["key"]
                raw = cur.get(key)
                is_set = key in cur
                val = raw if is_set else f.get("default")
                if f.get("type") == "secret":
                    display = "已设置" if (is_set and raw) else "未设置"
                elif isinstance(val, list):
                    display = "、".join(str(x) for x in val) if val else "（空）"
                elif isinstance(val, bool):
                    display = "开" if val else "关"
                elif f.get("type") == "enum":
                    display = (f.get("options") or {}).get(str(val), str(val))
                else:
                    display = str(val) if val not in (None, "") else "（空）"
                fields.append({
                    "key": key, "label": f["label"], "type": f.get("type"),
                    "display": display, "is_set": is_set, "raw": raw if f.get("type") != "secret" else None,
                    "hint": f.get("hint", ""), "options": f.get("options"),
                    "col": f.get("col"),   # left / right，前端用来分列
                })
            groups.append({"id": g["id"], "title": g["title"], "fields": fields})

        self._json(200, {
            "ok": True, "path": cfg_path,
            "configured": len(cur), "total": sum(len(g["fields"]) for g in self.QQ_SCHEMA),
            "groups": groups,
        })

    @staticmethod
    def _norm_actions(lst):
        """动作统一成 [{text, enabled}]，兼容旧的纯字符串数组。"""
        out = []
        for it in (lst or []):
            if isinstance(it, dict):
                txt = str(it.get("text") or "").strip()
                en = it.get("enabled") is not False
            else:
                txt = str(it or "").strip()
                en = True
            if txt:
                out.append({"text": txt, "enabled": en})
        return out

    def _load_proactive(self) -> dict:
        import json as _json
        data = dict(self.PROACTIVE_DEFAULTS)
        try:
            with open(self.PROACTIVE_FILE, encoding="utf-8") as f:
                data.update(_json.load(f))
        except Exception:
            pass
        # 统一动作格式（旧数据是纯字符串）
        for k in ("silentActions", "talkActions"):
            data[k] = self._norm_actions(data.get(k))
        return data

    def _get_proactive(self) -> dict:
        with _lock:
            return self._load_proactive()

    def _qq_admin_users(self) -> set:
        """谁是主人：返回 QQ 号字符串集合。

        三级兜底（2026-11-18 改）：
          1. env CMEM_OWNER_QQ
          2. 主配置 config.json 的 allowed_users —— 桥接就是按它放行的
          3. 扫 $HOME/profiles/*/cordis.patch.yml 里 dsh-onebot.adminUsers

        以前只认第 3 条，而且目录名写死成 qq2。这台机器 profile 叫 qqbot2，
        文件里也没有 dsh-onebot 段，于是永远返回空集 —— /profiles 里 is_owner
        全是 false，插件就把主人当「私聊别人」：系统提示词写「他不是主人」，
        并且不再用服务端渲染的人格文本，关系两节整个丢了。
        """
        import glob as _glob
        import os as _os

        out: set = set()
        env = (_os.environ.get("CMEM_OWNER_QQ") or "").strip()
        for token in re.split(r"[,，\s]+", env):
            if token.isdigit() and len(token) >= 5:
                out.add(token)
        if out:
            return out

        cfg_path = (_os.environ.get("CMEM_MAIN_CONFIG") or "").strip()
        if cfg_path and _os.path.isfile(cfg_path):
            try:
                cfg = json.load(open(cfg_path, encoding="utf-8"))
                for uid in (cfg.get("allowed_users") or []):
                    s = str(uid).strip()
                    if s.isdigit() and len(s) >= 5:
                        out.add(s)
            except Exception:
                pass
        if out:
            return out

        home = _os.environ.get("HOME", "/home/ubuntu")
        patterns = ["/home/ubuntu/.dsh/profiles/web/cordis.patch.yml"]
        if home.rstrip("/") != "/home/ubuntu":
            patterns = [_os.path.join(home, "profiles", "*", "cordis.patch.yml")]
        try:
            import yaml
        except Exception:
            return out
        for path in [p for pat in patterns for p in _glob.glob(pat)]:
            try:
                data = yaml.safe_load(open(path, encoding="utf-8"))
            except Exception:
                continue
            for item in data or []:
                if isinstance(item, dict) and item.get("id") == "dsh-onebot":
                    users = ((item.get("config") or {}).get("adminUsers") or [])
                    for u in users:
                        s = str(u).strip()
                        if s.isdigit() and len(s) >= 5:
                            out.add(s)
        return out

    def _set_profile(self) -> None:
        """手动改/删某个人的画像。{user_id, name?, profile?, avatar?} 或 {user_id, delete:true}"""
        body = self._body()
        uid = str(body.get("user_id") or "").strip()
        if not uid:
            self._json(400, {"ok": False, "error": "user_id required"})
            return
        if body.get("delete"):
            store.profile_delete(uid)
            self._json(200, {"ok": True, "deleted": uid})
            return
        # manual_profile：不传 = 不碰；传 "" = 清空。别用 or 兜底，那样清不空。
        manual = None
        if "manual_profile" in body:
            manual = str(body.get("manual_profile") or "")
        with _lock:
            store.profile_upsert(
                uid,
                name=str(body.get("name") or ""),
                profile=str(body.get("profile") or ""),
                avatar=str(body.get("avatar") or ""),
                manual_profile=manual,
            )
        self._json(200, {"ok": True, "profile": store.profile_get(uid)})

    def _set_proactive(self) -> None:
        import json as _json
        body = self._body()
        cur = self._load_proactive()
        for key in ("enabled", "talkEnabled", "biliShareToOwner", "biliShareToGroup", "biliComment", "biliMentionOwner"):
            if key in body:
                cur[key] = bool(body[key])
        for key in ("startHour", "endHour", "minGapMinutes", "maxGapMinutes", "silentRatio"):
            if key in body:
                cur[key] = int(body[key])
        # 表情包频率：0 = 不发，0.2 / 0.5 / 1.0 = 大约每 5 / 2 / 1 句配一张
        if "memeRate" in body:
            try:
                cur["memeRate"] = max(0.0, min(1.0, float(body["memeRate"])))
            except (TypeError, ValueError):
                pass
        # 文字颜 / emoji：一个总开关 + 各自频率。总开关关着就完全不干预。
        if "textStyleEnabled" in body:
            cur["textStyleEnabled"] = bool(body["textStyleEnabled"])
        for key in ("kaomojiRate", "emojiRate"):
            if key in body:
                try:
                    cur[key] = max(0.0, min(1.0, float(body[key])))
                except (TypeError, ValueError):
                    pass
        # 唤醒预设（cold/normal/warm/custom）
        if "wakePreset" in body:
            wp = str(body["wakePreset"] or "").strip()
            if wp in ("cold", "normal", "warm", "custom"):
                cur["wakePreset"] = wp

        # 主动性开关 + 提示词
        for key in ("autoScheduleEnabled", "autoShareEnabled"):
            if key in body:
                cur[key] = bool(body[key])
        for key in ("autoSchedulePrompt", "autoSharePrompt"):
            if key in body:
                cur[key] = str(body[key] or "")[:1000]

        # 动作清单（前端发 [{text, enabled}]）—— 之前漏了，导致动作编辑器改了不生效
        for key in ("silentActions", "talkActions"):
            if key in body and isinstance(body[key], list):
                cleaned = []
                for it in body[key]:
                    if isinstance(it, dict):
                        txt = str(it.get("text") or "").strip()
                    else:
                        txt = str(it or "").strip()
                    if not txt:
                        continue
                    cleaned.append({
                        "text": txt,
                        "enabled": (it.get("enabled") is not False) if isinstance(it, dict) else True,
                    })
                cur[key] = cleaned
        try:
            with open(self.PROACTIVE_FILE, "w", encoding="utf-8") as f:
                _json.dump(cur, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self._json(500, {"ok": False, "error": str(e)})
            return
        self._json(200, cur)

    # -- 逛 B 站（借 dsh-bili-whale 的 CLI，但人格/记忆/情绪全走我们这套） --------

    BILI_DIR = "/home/ubuntu/bili-cli"
    NODE_BIN = "/home/ubuntu/.local/node/bin/node"

    def _run_bili(self, args: list, timeout: int = 90) -> dict:
        import subprocess as _sp
        try:
            r = _sp.run(
                [self.NODE_BIN, "tools/bili.mjs"] + args,
                cwd=self.BILI_DIR, capture_output=True, text=True, timeout=timeout,
            )
            return {"ok": r.returncode == 0, "stdout": r.stdout[-4000:], "stderr": r.stderr[-500:]}
        except Exception as e:
            return {"ok": False, "error": str(e), "stdout": "", "stderr": ""}

    BILI_CFG = os.path.join(DATA_DIR, "bili.json")

    # 按 HOME 分实例：主套 /home/ubuntu/.dsh/，第二套 /home/ubuntu/dsh2/.dsh/
    BILI_WHALE_CFG = os.path.expanduser("~/.dsh/bili-whale.config.json")

    def _load_bili_whale(self) -> dict:
        import json as _json
        try:
            with open(self.BILI_WHALE_CFG, encoding="utf-8") as f:
                return _json.load(f)
        except Exception:
            return {}

    def _add_proactive_action(self) -> None:
        """她自己加一条「醒来想做的事」。"""
        import json as _json
        body = self._body()
        action = str(body.get("action") or "").strip()[:120]
        mode = str(body.get("mode") or "silent").strip()
        if not action:
            self._json(400, {"ok": False, "error": "action required"})
            return
        if mode not in ("silent", "talk"):
            mode = "silent"
        cfg = self._load_proactive()
        key = "silentActions" if mode == "silent" else "talkActions"
        items = list(cfg.get(key) or [])

        def _action_text(a):
            return str(a.get("text") or "") if isinstance(a, dict) else str(a or "")

        if any(_action_text(a).strip() == action for a in items):
            self._json(200, {"ok": True, "skipped": True, "reason": "already have it", "count": len(items)})
            return
        if len(items) >= 15:
            self._json(400, {"ok": False, "error": "太多了（先删几条再加）", "count": len(items)})
            return
        items.append({"text": action, "enabled": True})
        cfg[key] = items
        with open(self.PROACTIVE_FILE, "w", encoding="utf-8") as f:
            _json.dump(cfg, f, ensure_ascii=False, indent=2)
        self._json(200, {"ok": True, "mode": mode, "count": len(items), "action": action})

    def _post_emotion(self) -> None:
        """情绪只在 L1 抽取时写入，这个接口已停用。"""
        self._json(410, {"ok": False, "error": "emotion_log 已删除，情绪随 L1 存储"})

    # -- B 站 CLI 工具白名单 ----------------------------------------------------

    # 按实例分（主套 data/，第二套 data2/）——之前硬编码主套，两套共用一份白名单
    BILI_TOOLS_FILE = __import__("os").path.join(
        __import__("os").environ.get("CMEM_DATA_DIR", DATA_DIR), "bili_tools.json"
    )

    BILI_TOOL_DEFAULTS = {
        "feed": "刷选题：按她的口味挑视频",
        "debrief": "看懂视频（字幕+弹幕+热评+画面九宫格）",
        "comments": "看一条视频的热评",
        "subtitles": "拉视频官方字幕",
        "video-content": "不点开还原视频内容",
        "search": "搜 B 站视频",
        "likes": "收到的赞（谁赞了什么）",
        "fav": "收藏（她想留着的东西）",
        "dynamic": "看动态",
        "diary": "看她一天做了什么",
        "quota": "看发言额度",
        "traffic": "看风控状态",
        "comment-digest": "今天谁找过她",
        "comment": "发一条评论",
        "comment-del": "删自己发的评论",
        "dynamic-image": "发一条带图动态",
        "edit-dynamic": "编辑动态",
        "dm": "发私信",
        "danmaku": "发弹幕",
        "ai-share": "分享视频",
    }

    BILI_WRITE_TOOLS = {"comment", "comment-del", "dynamic-image", "edit-dynamic", "dm", "danmaku", "ai-share"}

    def _bili_tools_cfg(self) -> dict:
        import json as _json
        cfg = {}
        try:
            with open(self.BILI_TOOLS_FILE, encoding="utf-8") as f:
                cfg = _json.load(f)
        except Exception:
            pass
        return {cmd: bool(cfg.get(cmd, cmd not in self.BILI_WRITE_TOOLS)) for cmd in self.BILI_TOOL_DEFAULTS}

    def _bili_tools(self) -> dict:
        cfg = self._bili_tools_cfg()
        return {"ok": True, "tools": [
            {"cmd": c, "desc": d, "write": c in self.BILI_WRITE_TOOLS, "enabled": cfg.get(c, False)}
            for c, d in self.BILI_TOOL_DEFAULTS.items()
        ]}

    def _set_bili_tools(self) -> None:
        import json as _json
        body = self._body()
        cmd = str(body.get("cmd") or "").strip()
        if cmd not in self.BILI_TOOL_DEFAULTS:
            self._json(400, {"ok": False, "error": "unknown tool"})
            return
        raw = {}
        try:
            with open(self.BILI_TOOLS_FILE, encoding="utf-8") as f:
                raw = _json.load(f)
        except Exception:
            pass
        raw[cmd] = bool(body.get("enabled"))
        with open(self.BILI_TOOLS_FILE, "w", encoding="utf-8") as f:
            _json.dump(raw, f, ensure_ascii=False, indent=2)
        self._json(200, self._bili_tools())

    def _bili_aid_from_cache(self, bvid: str) -> str:
        """从 CLI 的 api-cache.json 里捞 aid。

        为什么不直接 recon：recon 要调一次 view API，撞上限流就是
        「HTTP 412 —— 已熔断 5 分钟」，整个 aid 查询直接失败。
        而 feed/debrief 早就把 view 的结果缓存到本地了，aid 就在里面。
        先查缓存既快又不吃限流额度。
        """
        import json as _json
        import os as _os
        home = _os.environ.get("HOME", "/home/ubuntu")
        cache_path = _os.path.join(home, ".bili-ai", "api-cache.json")
        try:
            cache = _json.load(open(cache_path, encoding="utf-8"))
        except Exception:
            return ""
        for k, v in (cache or {}).items():
            if bvid not in str(k):
                continue
            try:
                d = ((v.get("data") or {}).get("data") or {})
                aid = d.get("aid")
                if aid:
                    return str(aid)
            except Exception:
                continue
        return ""

    def _bili_failure_hint(self, code: str, stderr: str) -> tuple:
        """把 CLI 的错误码翻成她看得懂的话 + 下一步该干嘛。

        CLI 挂掉时 stderr 只剩一堆 `at ModuleJob.run(...)`，真正的错误码藏在
        里面的 `code: 'BILI_TRAFFIC_PAUSED'`。原样丢给模型只会让她瞎猜、反复重试
        （每撞一次都把熔断时间续上）。所以这里翻译成人话 + 给出「等多久」。
        """
        import json as _json
        import os as _os
        import time as _t
        if code == "BILI_TRAFFIC_PAUSED":
            home = (_os.environ.get("BILI_SHARED_HOME")
                    or ("/home/ubuntu" if _os.path.isdir("/home/ubuntu/.bili-ai")
                        else _os.environ.get("HOME", "/home/ubuntu")))
            ban = _os.path.join(home, ".bili-ai", "api-ban.json")
            left, why = 10, "风控"
            try:
                d = _json.load(open(ban, encoding="utf-8"))
                until = float(d.get("until") or 0)
                if until > 1e11:
                    until /= 1000.0
                left = max(1, int((until - _t.time()) // 60) + 1) if until else 10
                why = str(d.get("why") or "风控")
            except Exception:
                pass
            return (
                f"B站还在风控暂停里（{why}），大约还要等 {left} 分钟。现在发不出去，"
                "dry 预览也一样会被挡——不是你的内容有问题。",
                f"别重试了，等 {left} 分钟之后再说。这期间可以干别的（写便签、"
                "想好下次评论什么）；每撞一次都会把暂停时间续上。",
            )
        if "412" in (stderr or "") or code in ("BILI_BANNED", "BILI_RISK"):
            return ("B站拒绝了这次请求（412 风控），是出口 IP 被限流，不是你写错了。",
                    "等十几分钟再试，或者先去做别的。")
        if code:
            return (f"B站返回 {code}，评论没发出去。", "不是内容问题，先别重试；过一会儿再来。")
        return ("评论没发出去，CLI 没给出明确原因。",
                "把 stderr 原文告诉主人，别自己反复试。")

    def _post_bili_comment(self) -> None:
        """简化评论：只给 bvid + message，服务端自己查 aid 再发。"""
        import re as _re
        body = self._body()
        bvid = str(body.get("bvid") or "").strip()
        msg = str(body.get("message") or "").strip()
        dry = bool(body.get("dry", False))
        if not bvid or not msg:
            self._json(400, {"ok": False, "error": "bvid and message required"})
            return
        # 1. 查 aid：先看本地缓存（不吃限流额度），缓存没有才 recon
        aid = self._bili_aid_from_cache(bvid)
        aid_src = "cache" if aid else ""
        if not aid:
            recon = self._run_bili(["recon", bvid], timeout=90)
            out = (recon.get("stdout") or "") + (recon.get("stderr") or "")
            m = _re.search(r"aid\D{0,4}(\d{3,})", out)
            aid = m.group(1) if m else ""
            aid_src = "recon" if aid else ""
            if not aid:
                self._json(200, {
                    "ok": False,
                    "error": "查不到 aid",
                    "hint": "缓存里没有这条视频，recon 又被限流了。"
                            "先用 bili_watch 看一遍（会缓存 view 结果），再回来评论。",
                    "raw": out[-300:],
                })
                return
        # 2. 发（或 dry）
        args = ["comment", "--bvid", bvid, "--oid", aid, "--message", msg]
        args.append("--dry" if dry else "--go")
        res = self._run_bili(args, timeout=120)
        _stderr = res.get("stderr") or ""
        payload = {
            "ok": res.get("ok", False),
            "aid": aid,
            "aid_src": aid_src,
            "dry": dry,
            "output": (res.get("stdout") or "")[-1500:],
        }
        if not payload["ok"]:
            # 把 CLI 的错误码翻成人话，别让模型去读堆栈
            _code = ""
            _m = _re.search(r"code:\s*'([A-Z_]+)'", _stderr)
            if _m:
                _code = _m.group(1)
            _why, _next = self._bili_failure_hint(_code, _stderr)
            payload["code"] = _code
            payload["error"] = _why
            payload["next"] = _next
            payload["stderr"] = _stderr[-300:]
            self._json(200, payload)
            return
        if dry:
            # 现场踩过：只写了「可以先 dry 一次看看效果」，结果她 dry 完就停了，
            # 以为任务完成了。所以预览结果里必须把下一步写死。
            payload["next"] = (
                "这只是预览（dry），还没发出去。"
                "确认内容没问题的话，把 dry 去掉（或设成 false）再调一次 bili_comment，"
                "同样的 bvid 和 message，才会真的发出去。"
            )
        self._json(200, payload)

    def _public_toggle(self) -> None:
        """开/关公网入口（调 root 脚本）。"""
        import subprocess
        body = self._body()
        want = bool(body.get("enabled"))
        port = int(body.get("port") or 28582)
        try:
            if want:
                cmd = ["sudo", "-n", "/usr/local/bin/dsh-public-toggle", "enable", str(port)]
            else:
                cmd = ["sudo", "-n", "/usr/local/bin/dsh-public-toggle", "disable"]
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            raw = (out.stdout or "").strip()
            if not raw:
                self._json(200, {"ok": False, "error": (out.stderr or "no output")[:300]})
                return
            try:
                data = json.loads(raw.splitlines()[-1])
            except Exception:
                data = {"ok": out.returncode == 0, "raw": raw[-300:]}
            self._json(200, data)
        except Exception as exc:
            self._json(200, {"ok": False, "error": str(exc)[:300]})

    def _bili_thought(self) -> None:
        """让 LLM 用她的口气说一句刚看完的想法。"""
        body = self._body()
        items = body.get("items") or []
        if not isinstance(items, list) or not items:
            self._json(200, {"ok": False, "error": "items required"})
            return
        titles = []
        for it in items[:5]:
            if isinstance(it, dict):
                t_ = str(it.get("title") or "").strip()
            else:
                t_ = str(it).strip()
            if t_:
                titles.append(t_[:80])
        prompt = (
            "你刚在B站刷到这些：\n" + "\n".join("- " + x for x in titles) +
            "\n\n用你自己的口气说一句看完的真实想法（不超过40字，别像总结，像随口说的）。"
        )
        try:
            thought = extractor.llm.chat(
                "你是一个有自己脾气的鲸鱼娘，说话短、口语、不客套。只输出那一句。",
                prompt,
                max_tokens=80,
            )
        except Exception as exc:
            self._json(200, {"ok": False, "error": str(exc)[:200]})
            return
        text = str(thought or "").strip()[:200]
        self._json(200, {"ok": bool(text), "thought": text, "titles": titles})

    def _bili_run(self) -> None:
        body = self._body()
        cmd = str(body.get("command") or "").strip()
        args = body.get("args") or []
        if not isinstance(args, list):
            args = []
        cfg = self._bili_tools_cfg()
        if cmd not in cfg:
            self._json(400, {"ok": False, "error": "unknown command: " + cmd})
            return
        if not cfg.get(cmd):
            self._json(403, {"ok": False, "error": "该工具未启用（去设置里打开）"})
            return
        res = self._run_bili([cmd] + [str(a) for a in args], timeout=300)
        self._json(200, {
            "ok": res.get("ok", False),
            "command": cmd,
            "output": (res.get("stdout") or "")[-3000:],
            "stderr": (res.get("stderr") or "")[-500:],
        })

    # -- B 站扫码登录 ----------------------------------------------------------

    def _bili_qr(self) -> dict:
        """生成登录二维码（B 站官方 API），返回 SVG base64 + qrcode_key。"""
        import base64 as _b64
        import json as _json
        import urllib.request as _ur
        from io import BytesIO
        try:
            url = "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
            req = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"})
            with _ur.urlopen(req, timeout=10) as r:
                data = _json.loads(r.read())
            d = data.get("data") or {}
            qr_url = d.get("url") or ""
            key = d.get("qrcode_key") or ""
            if not qr_url:
                return {"ok": False, "error": "generate failed: " + str(data)[:200]}
            import qrcode
            import qrcode.image.svg
            img = qrcode.make(qr_url, image_factory=qrcode.image.svg.SvgPathImage)
            buf = BytesIO()
            img.save(buf)
            svg = "data:image/svg+xml;base64," + _b64.b64encode(buf.getvalue()).decode()
            return {"ok": True, "key": key, "svg": svg}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _bili_qr_poll(self, key: str) -> dict:
        """轮询扫码状态；成功后保存凭据。code: 0=成功 86101=未扫 86090=已扫待确认 86038=过期。"""
        import http.cookiejar as _cj
        import json as _json
        import os as _os
        import urllib.request as _ur
        if not key:
            return {"ok": False, "error": "key required"}
        try:
            url = "https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key=" + key
            jar = _cj.CookieJar()
            opener = _ur.build_opener(_ur.HTTPCookieProcessor(jar))
            req = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"})
            with opener.open(req, timeout=10) as r:
                data = _json.loads(r.read())
            d = data.get("data") or {}
            code = d.get("code")
            if code == 0:
                cookies = {c.name: c.value for c in jar}
                sessdata = cookies.get("SESSDATA", "")
                if not sessdata:
                    return {"ok": False, "code": code, "error": "no SESSDATA in cookies"}
                cred = {
                    "sessdata": sessdata,
                    "bili_jct": cookies.get("bili_jct", ""),
                    "buvid3": cookies.get("buvid3", ""),
                }
                cred_dir = _os.path.join(_os.environ.get("HOME", "/home/ubuntu"), ".bili-ai")
                cred_path = _os.path.join(cred_dir, "credentials.json")
                _os.makedirs(cred_dir, exist_ok=True)
                with open(cred_path, "w", encoding="utf-8") as f:
                    _json.dump(cred, f, ensure_ascii=False, indent=2)
                _os.chmod(cred_path, 0o600)
                # 验证
                res = self._run_bili(["session"], timeout=40)
                return {"ok": True, "code": 0, "saved": True,
                        "verify_ok": res.get("ok", False),
                        "verify_output": (res.get("stdout") or res.get("stderr") or "")[-400:]}
            return {"ok": True, "code": code, "saved": False}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _set_user_profile(self) -> None:
        body = self._body()
        if body.get("sections") is not None:
            text = render_profile_sections(validate_profile_sections(body.get("sections")))
        else:
            # 兼容两种字段名（前端发 user_profile，旧版发 text）
            raw = body.get("user_profile")
            if raw is None:
                raw = body.get("text")
            text = str(raw or "").strip()
        if not text and str(store.get_user_profile() or "").strip() and not body.get("force"):
            self._json(400, {
                "ok": False,
                "error": "拒绝清空：原画像有内容，要清空请传 force=true",
            })
            return
        store.set_user_profile(text)
        self._json(200, {"ok": True, "chars": len(text)})

    def _set_bili_cfg(self) -> None:
        """设置 bili-whale 的任意配置字段（path 数组 + value）。

        整段必须加锁：这是「读整份文件 → 改一个字段 → 写回整份」。
        前端保存时是并发发 8 个请求（like/dislike/night/persona…），
        不加锁的话它们各读各的旧副本、各写各的，互相覆盖 ——
        现场表现就是「保存完刷新，只有最后一两项还在，UID 和喜好全没了」。
        """
        import json as _json
        body = self._body()
        path = body.get("path")
        if not isinstance(path, list) or not path:
            self._json(400, {"ok": False, "error": "path (array) required"})
            return
        with _lock:
            bw = self._load_bili_whale()
            cur = bw
            for k in path[:-1]:
                if not isinstance(cur.get(k), dict):
                    cur[k] = {}
                cur = cur[k]
            cur[path[-1]] = body.get("value")
            with open(self.BILI_WHALE_CFG, "w", encoding="utf-8") as f:
                _json.dump(bw, f, ensure_ascii=False, indent=2)
        self._json(200, {"ok": True})

    def _set_bili_owner(self) -> None:
        """设置主人的 B 站 UID（她 @ 谁用）。"""
        import json as _json
        body = self._body()
        mid = str(body.get("mid") or "").strip()
        name = str(body.get("name") or "").strip()
        # 同样要加锁：不然会被并发的 /bili/cfg 写成旧副本覆盖掉
        with _lock:
            bw = self._load_bili_whale()
            bw["owner"] = {"mid": mid, "name": name}
            with open(self.BILI_WHALE_CFG, "w", encoding="utf-8") as f:
                _json.dump(bw, f, ensure_ascii=False, indent=2)
        self._json(200, self._bili_status())

    def _bili_login(self) -> None:
        """填 SESSDATA 登录：写 ~/.bili-ai/credentials.json，然后让 CLI 验一下。"""
        import json as _json
        import os as _os
        body = self._body()
        sessdata = str(body.get("sessdata") or "").strip()
        if not sessdata:
            self._json(400, {"ok": False, "error": "sessdata required"})
            return
        cred = {
            "sessdata": sessdata,
            "bili_jct": str(body.get("bili_jct") or "").strip(),
            "buvid3": str(body.get("buvid3") or "").strip(),
        }
        cred_dir = _os.path.join(_os.environ.get("HOME", "/home/ubuntu"), ".bili-ai")
        cred_path = _os.path.join(cred_dir, "credentials.json")
        _os.makedirs(cred_dir, exist_ok=True)
        try:
            with open(cred_path, "w", encoding="utf-8") as f:
                _json.dump(cred, f, ensure_ascii=False, indent=2)
            _os.chmod(cred_path, 0o600)
        except Exception as e:
            self._json(500, {"ok": False, "error": "save failed: " + str(e)})
            return
        # 验证：CLI session
        res = self._run_bili(["session"], timeout=40)
        self._json(200, {
            "ok": True,
            "saved": True,
            "verify_ok": res.get("ok", False),
            "verify_output": (res.get("stdout") or res.get("stderr") or "")[-800:],
        })

    def _bili_status(self) -> dict:
        import json as _json
        import os as _os
        cfg = {"enabled": False}
        try:
            with open(self.BILI_CFG, encoding="utf-8") as f:
                cfg.update(_json.load(f))
        except Exception:
            pass
        bw = self._load_bili_whale()
        cred = _os.path.join(_os.environ.get("HOME", "/home/ubuntu"), ".bili-ai", "credentials.json")
        logged_in = _os.path.exists(cred) and _os.path.getsize(cred) > 20
        return {
            "ok": True,
            "enabled": bool(cfg.get("enabled")),
            "logged_in": logged_in,
            "cred_path": cred,
            # 4 个「嘴」的开关
            "share": bool((bw.get("share") or {}).get("enabled", False)),
            "comment": bool((bw.get("listen") or {}).get("comment", False)),
            "dm": bool((bw.get("listen") or {}).get("dm", False)),
            "diaryPush": bool((bw.get("diary") or {}).get("push", False)),
            "owner_mid": str((bw.get("owner") or {}).get("mid") or ""),
            "owner_name": str((bw.get("owner") or {}).get("name") or ""),
            "login_hint": "扫码登录 B 站（登录后按她的偏好刷）",
        }

    def _bili_toggle(self) -> None:
        """开关：enabled（我们的总开关）/ share / comment / dm / diaryPush。"""
        import json as _json
        body = self._body()

        # 我们的总开关
        if "enabled" in body:
            cur = {"enabled": False}
            try:
                with open(self.BILI_CFG, encoding="utf-8") as f:
                    cur.update(_json.load(f))
            except Exception:
                pass
            cur["enabled"] = bool(body["enabled"])
            with open(self.BILI_CFG, "w", encoding="utf-8") as f:
                _json.dump(cur, f, ensure_ascii=False, indent=2)

        # bili-whale 的 4 个「嘴」
        key = str(body.get("key") or "")
        if key in ("share", "comment", "dm", "diaryPush"):
            bw = self._load_bili_whale()
            val = bool(body.get("value"))
            if key == "share":
                bw.setdefault("share", {})["enabled"] = val
            elif key == "diaryPush":
                bw.setdefault("diary", {})["push"] = val
            else:
                bw.setdefault("listen", {})[key] = val
            with open(self.BILI_WHALE_CFG, "w", encoding="utf-8") as f:
                _json.dump(bw, f, ensure_ascii=False, indent=2)

        self._json(200, self._bili_status())

    def _bili_feed(self, thought: str = "") -> dict:
        """她刷 B 站选题：优先用登录账号的 feed（带偏好），失败退回热门。
        会排除已经看过/记过的视频，避免每次都刷到同几个。"""
        import re as _re

        # 已看过/已记过的标题（全量，用于排除）
        try:
            history = {str(x.get("title") or "").strip() for x in store.browsed_list(500)}
        except Exception:
            history = set()

        # 先拿多一点（6 条），再从里面挑新的
        res = self._run_bili(["feed", "--n", "6"], timeout=90)
        if res.get("ok") and res.get("stdout"):
            items = []
            seen = set()
            for ln in res["stdout"].split("\n"):
                s = ln.strip()
                if "BV" not in s or s.startswith("已看过"):
                    continue
                # 只处理编号行（"1. BV1xxx 175s 弹幕 ... 播放 ... 标题 @up"），
                # 排除 "看完跑：node bili.mjs debrief ..." 这类提示行
                if not _re.match(r"^\s*\d+\.\s", s):
                    continue
                m = _re.search(r"播放\s+\d+\s+(.+?)(?:\s+@|$)", s)
                title = (m.group(1) if m else s).strip()
                if not title or title in seen:
                    continue
                seen.add(title)
                items.append(title[:120])
                if len(items) >= 12:
                    break

            fresh = [x for x in items if x not in history]
            if fresh:
                picked = fresh[:3]
                with _lock:
                    for t_ in picked:
                        store.browsed_add(t_, "")
                    try:
                        store.log_activity("bili", "刷B站：" + "、".join(x[:18] for x in picked), thought)
                    except Exception:
                        pass
                return {"ok": True, "source": "bili-feed", "items": picked}
            # 偏好池里没新的了 → 热门兜底（多样化）
        # 退回热门（翻页找新的，热门也排除已看过）
        try:
            import json as _json
            import random as _random
            import urllib.request as _ur

            def _popular_page(page: int, ps: int = 20):
                url = f"https://api.bilibili.com/x/web-interface/popular?ps={ps}&pn={page}"
                req = _ur.Request(url, headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                    "Referer": "https://www.bilibili.com/",
                })
                with _ur.urlopen(req, timeout=12) as r:
                    return _json.loads(r.read())

            picked = []
            used_pages = []
            # 随机挑 4 个页（1-8 页），大概率能翻出没看过的
            pages = _random.sample(range(1, 9), 4)
            for page in pages:
                try:
                    data = _popular_page(page)
                except Exception:
                    continue
                used_pages.append(page)
                for it in (data.get("data", {}).get("list") or []):
                    title = str(it.get("title") or "").strip()[:100]
                    bvid = str(it.get("bvid") or "")
                    if not title or not bvid or title in history:
                        continue
                    picked.append({"title": title, "url": "https://www.bilibili.com/video/" + bvid})
                    if len(picked) >= 3:
                        break
                if len(picked) >= 3:
                    break

            with _lock:
                for x in picked:
                    store.browsed_add(x["title"], x["url"])
                if picked:
                    try:
                        store.log_activity("bili", "刷B站：" + "、".join(
                            str(x["title"])[:18] for x in picked[:3]), thought)
                    except Exception:
                        pass
            if not picked:
                return {"ok": True, "source": "popular", "items": [], "note": "热门也刷完了（翻了 %d 页）" % len(used_pages)}
            return {"ok": True, "source": "popular", "items": picked, "pages": used_pages}
        except Exception as e:
            return {"ok": False, "error": str(e), "items": []}

    def _bili_debrief(self, bv: str) -> dict:
        """看懂一条视频（字幕+弹幕+热评+抽帧），返回摘要素材。

        除了截断的摘要，还把各文件的**完整路径**单独给出来：
        字幕 txt 有 187 行、九宫格图有 9 帧，全是完整内容，
        模型想细看可以直接 read / read_image，不用挤在那 3000 字摘要里。
        """
        if not bv:
            return {"ok": False, "error": "bv required"}
        res = self._run_bili(["debrief", bv], timeout=300)
        out = res.get("stdout") or ""

        import re as _re
        paths = {}
        # 字幕 txt：  "→ /home/ubuntu/.dsh/shots/subs/BVxxx-debrief.txt"
        m = _re.search(r"→\s*(/\S+?\.txt)", out)
        if m:
            paths["subs"] = m.group(1)
        # 抽帧九宫格： "SHEET: /home/ubuntu/.dsh/shots/video/BVxxx-...-3x3.jpg"
        m = _re.search(r"SHEET:\s*(/\S+?\.jpg)", out)
        if m:
            paths["sheet"] = m.group(1)
        # 字幕条截图： "SUBS:  /home/ubuntu/.dsh/shots/video/BVxxx-...-subs.jpg"
        m = _re.search(r"^SUBS:\s*(/\S+?\.jpg)", out, _re.M)
        if m:
            paths["subs_img"] = m.group(1)
        # 封面： "（交给 read_image 看）" 前面那个路径
        m = _re.search(r"(/\S+/covers/\S+?\.jpg)", out)
        if m:
            paths["cover"] = m.group(1)

        return {
            "ok": res.get("ok", False),
            "bv": bv,
            # 摘要只留尾巴：开头是元信息，尾巴是弹幕热区 + 抽帧路径
            "text": out[-3000:],
            # 完整内容的入口
            "paths": paths,
            "full_chars": len(out),
            "stderr": res.get("stderr"),
        }

    def _post_browse(self) -> None:
        """刷一下 B 站热门（公开接口，不需要登录），把看到的记下来。"""
        import json as _json
        import urllib.request as _ur
        items = []
        try:
            url = "https://api.bilibili.com/x/web-interface/popular?ps=5"
            req = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"})
            with _ur.urlopen(req, timeout=10) as r:
                data = _json.loads(r.read())
            for it in (data.get("data", {}).get("list") or [])[:5]:
                title = str(it.get("title") or "")[:80]
                bvid = str(it.get("bvid") or "")
                if title:
                    items.append({"title": title, "url": "https://www.bilibili.com/video/" + bvid})
        except Exception as e:
            self._json(200, {"ok": False, "error": str(e), "items": []})
            return
        with _lock:
            for it in items:
                store.browsed_add(it["title"], it["url"])
            if items:
                try:
                    store.log_activity("bili", "刷B站：" + "、".join(
                        str(x["title"])[:18] for x in items[:3]))
                except Exception:
                    pass
        self._json(200, {"ok": True, "items": items})

    def _scan_seen(self) -> None:
        """扫用户发来的图并计数。"""
        with _lock:
            added = store.scan_seen()
        self._json(200, {"ok": True, "added": added})

    def _upload_meme(self) -> None:
        """上传一张表情：写进 memes 目录，自动用视觉识别情绪和描述，入库。"""
        body = self._body()
        name = str(body.get("filename") or "").strip()
        data = str(body.get("data") or "")
        if not name or not data:
            self._json(400, {"ok": False, "error": "filename and data required"})
            return
        import base64 as _b64
        import os as _os
        meme_dir = _os.environ.get("CMEM_MEME_DIR", "/home/ubuntu/.dsh/media/onebot/memes")
        _os.makedirs(meme_dir, exist_ok=True)
        # 防路径穿越
        safe = _os.path.basename(name)
        path = _os.path.join(meme_dir, safe)
        try:
            raw = _b64.b64decode(data.split(",", 1)[-1])
            with open(path, "wb") as f:
                f.write(raw)
        except Exception as e:
            self._json(400, {"ok": False, "error": "save failed: " + str(e)})
            return
        # 自动标注（视觉模型，失败不阻塞）
        label = {}
        try:
            label = extractor.label_meme(path) or {}
        except Exception:
            label = {}
        with _lock:
            store.meme_upsert(
                safe,
                str(label.get("emotion") or ""),
                str(label.get("caption") or ""),
                str(label.get("keywords") or ""),
            )
        self._json(200, {"ok": True, "file": safe, **label})

    def _delete_meme(self) -> None:
        body = self._body()
        name = str(body.get("file") or "")
        import os as _os
        meme_dir = _os.environ.get("CMEM_MEME_DIR", "/home/ubuntu/.dsh/media/onebot/memes")
        path = _os.path.join(meme_dir, _os.path.basename(name))
        try:
            if _os.path.exists(path):
                _os.remove(path)
        except Exception:
            pass
        try:
            old_conn = store.conn
            old_conn.execute("DELETE FROM meme WHERE file=?", (name,))
            old_conn.commit()
        except Exception:
            pass
        self._json(200, {"ok": True})

    def _post_meme(self) -> None:
        """表情包入库/更新。

        file 可以是 memes 目录里的文件名，也可以是**绝对路径**（比如用户发来的图）——
        传路径时会把图复制进 memes 目录，用原文件名入库。
        """
        import os as _os
        import shutil as _shutil
        body = self._body()
        file = str(body.get("file") or "").strip()
        from_path = str(body.get("path") or "").strip()
        meme_dir = _os.environ.get("CMEM_MEME_DIR", "/home/ubuntu/.dsh/media/onebot/memes")
        _os.makedirs(meme_dir, exist_ok=True)

        # 传的是路径：复制进 memes 目录
        if not from_path and _os.path.isabs(file) and _os.path.exists(file):
            from_path = file
        if from_path and _os.path.exists(from_path):
            name = _os.path.basename(from_path)
            if not name:
                self._json(400, {"ok": False, "error": "bad path"})
                return
            dest = _os.path.join(meme_dir, name)
            if _os.path.abspath(from_path) != _os.path.abspath(dest):
                try:
                    _shutil.copy2(from_path, dest)
                except Exception as e:
                    self._json(400, {"ok": False, "error": "copy failed: " + str(e)})
                    return
            file = name

        if not file:
            self._json(400, {"ok": False, "error": "file required"})
            return

        # 没给描述时，自动看图标一下
        caption = str(body.get("caption") or "")
        emotion = str(body.get("emotion") or "")
        keywords = str(body.get("keywords") or "")
        if not caption:
            try:
                label = extractor.label_meme(_os.path.join(meme_dir, file)) or {}
                emotion = emotion or str(label.get("emotion") or "")
                caption = str(label.get("caption") or "")
                keywords = keywords or str(label.get("keywords") or "")
            except Exception:
                pass

        pack = str(body.get("pack") or "found")
        with _lock:
            data = store.meme_upsert(file, emotion, caption, keywords, pack)
        self._json(200, {"ok": True, **data})

    def _post_meme_used(self) -> None:
        body = self._body()
        with _lock:
            store.meme_mark_used(str(body.get("file") or ""))
        self._json(200, {"ok": True})

    # -- 学说话 / 亲和度 / 任务 / 便签 / 睡眠 --------------------------------

    def _post_slang(self) -> None:
        body = self._body()
        with _lock:
            _ph = str(body.get("phrase") or "").strip()
            _mn = str(body.get("meaning") or "").strip()
            _ex = str(body.get("example") or "").strip()
            _src = str(body.get("source") or "chat").strip()
            # 用户教的、且没给解释 → 让 LLM 生成词义和例句
            if _ph and not _mn and _src == "taught":
                try:
                    _info = extractor.label_slang(_ph, str(body.get("context") or ""))
                    _mn = str(_info.get("meaning") or "")
                    _ex = str(_info.get("example") or "")
                except Exception:
                    pass
            # 主人教的词必须带意义：LLM 也没生成出来的话，这条不算学会 ——
            # 宁可让她回头再问一次，也不要在库里留一个「认识但不懂」的词。
            if _src == "taught" and not _mn:
                self._json(400, {
                    "ok": False,
                    "error": "meaning_required",
                    "hint": "这个词还没搞懂意思。先问清主人这词什么意思，再带着 meaning 记一次。",
                })
                return
            store.slang_add(_ph, int(body.get("count") or 1), _mn, _ex, _src)
        self._json(200, {"ok": True, "phrase": _ph, "meaning": _mn})

    def _post_affinity(self) -> None:
        body = self._body()
        uid = str(body.get("user_id") or "")
        if not uid:
            self._json(400, {"ok": False, "error": "user_id required"})
            return
        with _lock:
            score = store.affinity_bump(uid, float(body.get("delta") or 1.0))
        self._json(200, {"ok": True, "user_id": uid, "score": score})

    def _post_qq_config(self) -> None:
        """改 dsh-onebot 配置：行级替换，保留原文件的注释和结构。"""
        import os as _os
        import re as _re
        import shutil as _shutil
        import time as _time

        home = _os.environ.get("HOME", "/home/ubuntu")
        if home.rstrip("/") == "/home/ubuntu":
            cfg_path = "/home/ubuntu/.dsh/profiles/web/cordis.patch.yml"
        else:
            cfg_path = _os.path.join(home, "profiles/qq2/cordis.patch.yml")

        body = self._body()
        if not isinstance(body, dict) or not body:
            self._json(400, {"ok": False, "error": "空的改动"})
            return

        try:
            with open(cfg_path, encoding="utf-8") as f:
                lines = f.read().split("\n")
        except Exception as e:
            self._json(500, {"ok": False, "error": "读文件失败：" + str(e)})
            return

        # 定位 dsh-onebot 的 config 块
        start = -1
        for i, ln in enumerate(lines):
            if _re.match(r"^-\s*id:\s*dsh-onebot\s*$", ln):
                start = i
                break
        if start < 0:
            self._json(404, {"ok": False, "error": "找不到 dsh-onebot 段"})
            return

        cfg_start = -1
        for i in range(start, min(start + 30, len(lines))):
            if _re.match(r"^\s+config:\s*$", lines[i]):
                cfg_start = i
                break
        if cfg_start < 0:
            self._json(404, {"ok": False, "error": "找不到 config 段"})
            return

        # config 块范围：缩进 > config 行 的连续行
        cfg_indent = len(lines[cfg_start]) - len(lines[cfg_start].lstrip())
        cfg_end = cfg_start + 1
        while cfg_end < len(lines):
            ln = lines[cfg_end]
            if not ln.strip():
                cfg_end += 1
                continue
            ind = len(ln) - len(ln.lstrip())
            if ind <= cfg_indent:
                break
            cfg_end += 1

        def render_val(typ, v):
            if typ == "boolean":
                return "true" if v else "false"
            if typ == "number":
                return str(int(v)) if float(v) == int(float(v)) else str(v)
            if typ == "stringArray":
                arr = v if isinstance(v, list) else [x for x in str(v).split("\n") if x.strip()]
                arr = [str(x).strip() for x in arr if str(x).strip()]
                if not arr:
                    return "[]"
                return "\n" + "\n".join(
                    " " * (cfg_indent + 4) + "- " + _json_dumps_str(str(x)) for x in arr
                )
            # string / enum / secret：单行字符串，尽量不带引号
            s = str(v)
            if _re.fullmatch(r"[A-Za-z0-9_./:\-]+", s) and s not in ("true", "false", "null"):
                return s
            return _json_dumps_str(s)

        import json as _json
        def _json_dumps_str(x):
            return _json.dumps(x, ensure_ascii=False)

        changed = []
        new_lines = list(lines)

        # 从后往前改，避免行号错乱
        for key, raw_val in body.items():
            # 找类型
            typ = "string"
            for g in self.QQ_SCHEMA:
                for f in g["fields"]:
                    if f["key"] == key:
                        typ = f.get("type") or "string"
                        break
            # secret 留空 = 不改
            if typ == "secret" and (raw_val is None or str(raw_val).strip() == ""):
                continue

            rendered = render_val(typ, raw_val)
            pat = _re.compile(r"^(\s+)" + _re.escape(key) + r":.*$")
            found = -1
            for i in range(cfg_start + 1, cfg_end):
                if pat.match(new_lines[i]):
                    found = i
                    break

            def make_block(ind):
                if rendered.startswith("\n"):
                    return (ind + key + ":" + rendered).split("\n")
                return (ind + key + ": " + rendered).split("\n")

            if found >= 0:
                indent = pat.match(new_lines[found]).group(1)
                # 多行值（列表）要删掉旧的后续行
                j = found + 1
                while j < cfg_end and new_lines[j].strip().startswith("- "):
                    j += 1
                block = make_block(indent)
                new_lines[found:j] = block
                cfg_end += len(block) - (j - found)
                changed.append(key + "(改)")
            else:
                # 追加到 cfg_end 前
                indent = " " * (cfg_indent + 2)
                block = make_block(indent)
                new_lines[cfg_end:cfg_end] = block
                cfg_end += len(block)
                changed.append(key + "(新增)")

        # 备份 + 写入
        try:
            _shutil.copyfile(cfg_path, cfg_path + ".bak-" + _time.strftime("%Y%m%d%H%M%S"))
            with open(cfg_path, "w", encoding="utf-8") as f:
                f.write("\n".join(new_lines))
        except Exception as e:
            self._json(500, {"ok": False, "error": "写文件失败：" + str(e)})
            return

        # 自动重启 dsh-web（延迟 2 秒，让响应先回）
        restart_ok = False
        try:
            import subprocess as _sp
            import threading as _th
            import time as _t2

            def _later():
                _t2.sleep(2.0)
                try:
                    _sp.run(["sudo", "-n", "systemctl", "restart", "dsh-web"],
                            timeout=60, capture_output=True)
                except Exception:
                    pass

            _th.Thread(target=_later, daemon=True).start()
            restart_ok = True
        except Exception:
            restart_ok = False

        self._json(200, {
            "ok": True,
            "changed": changed,
            "path": cfg_path,
            "restarting": restart_ok,
            "note": "已写入，2 秒后自动重启 dsh-web 生效。" if restart_ok else "已写入，需手动重启 dsh-web。",
        })

    def _post_qq_cmd(self) -> None:
        """往某个 QQ 聊天注入一条斜杠命令（/session、/session N 等）。"""
        import json as _json
        import os as _os
        import re as _re
        import time as _time

        body = self._body()
        chat = str(body.get("chat") or "").strip()
        cmd = str(body.get("cmd") or "").strip()
        if not _re.fullmatch(r"(private|group):\d{5,15}", chat):
            self._json(400, {"ok": False, "error": "chat 格式不对"})
            return
        if not cmd.startswith("/"):
            self._json(400, {"ok": False, "error": "cmd 必须以 / 开头"})
            return

        home = _os.environ.get("HOME", "/home/ubuntu")
        if home.rstrip("/") == "/home/ubuntu":
            inject = "/home/ubuntu/.dsh/media/onebot/qq-inject.jsonl"
            cfg = "/home/ubuntu/.dsh/profiles/web/cordis.patch.yml"
        else:
            inject = _os.path.join(home, "media/onebot2/qq-inject.jsonl")
            cfg = _os.path.join(home, "profiles/qq2/cordis.patch.yml")

        owner = ""
        try:
            with open(cfg, encoding="utf-8") as f:
                for ln in f:
                    m = _re.search(r'^\s*-\s*"(\d{5,15})"', ln)
                    if m:
                        owner = m.group(1)
                        break
        except Exception:
            pass
        if not owner:
            self._json(400, {"ok": False, "error": "找不到主人 QQ"})
            return

        kind, _, target = chat.partition(":")
        now = int(_time.time())
        if kind == "group":
            ev = {
                "post_type": "message", "message_type": "group", "sub_type": "normal",
                "message_id": int(_time.time() * 1000),
                "group_id": int(target), "user_id": int(owner),
                "message": cmd, "raw_message": cmd, "time": now, "self_id": 0,
                "silent": False,
                "sender": {"user_id": int(owner), "nickname": "控制台"},
            }
        else:
            ev = {
                "post_type": "message", "message_type": "private", "sub_type": "friend",
                "message_id": int(_time.time() * 1000),
                "user_id": int(target),
                "message": cmd, "raw_message": cmd, "time": now, "self_id": 0,
                "silent": False,
                "sender": {"user_id": int(target), "nickname": "控制台"},
            }

        with open(inject, "a", encoding="utf-8") as f:
            f.write(_json.dumps(ev, ensure_ascii=False) + "\n")
        self._json(200, {"ok": True, "chat": chat, "cmd": cmd, "inject": inject,
                         "note": "已排队，几秒后 QQ 那边会应答"})

    def _get_qq_chat_map(self) -> None:
        """读 chat-sessions.json + retired-sessions.json，报告绑定状态。"""
        import json as _json
        import os as _os

        home = _os.environ.get("HOME", "/home/ubuntu")
        if home.rstrip("/") == "/home/ubuntu":
            mdir = "/home/ubuntu/.dsh/media/onebot"
        else:
            mdir = _os.path.join(home, "media/onebot2")

        m = {}
        retired = []
        try:
            with open(_os.path.join(mdir, "chat-sessions.json"), encoding="utf-8") as f:
                m = _json.load(f) or {}
        except Exception:
            pass
        try:
            with open(_os.path.join(mdir, "retired-sessions.json"), encoding="utf-8") as f:
                retired = _json.load(f) or []
        except Exception:
            pass

        # 简化：value 可能是字符串或 {session:...}
        binding = {}
        for k, v in m.items():
            if isinstance(v, dict):
                binding[k] = str(v.get("session") or "")
            else:
                binding[k] = str(v or "")

        self._json(200, {"ok": True, "binding": binding, "retired": retired})

    def _post_qq_new_session(self) -> None:
        """让 QQ 那条会话开新的：往 inject 队列写一条 /new（以管理员身份）。"""
        import json as _json
        import os as _os
        import time as _time

        body = self._body()
        chat = str(body.get("chat") or "").strip()   # "private:xxx" / "group:xxx" / "all"
        # 严格校验：只接受 all / private:数字 / group:数字，拒绝一切其他值
        if chat and chat != "all":
            import re as _re_chk
            if not _re_chk.fullmatch(r"(private|group):\d{5,15}", chat):
                self._json(400, {"ok": False, "error": "chat 格式不对，应为 private:<QQ> / group:<群号> / all"})
                return

        home = _os.environ.get("HOME", "/home/ubuntu")
        # 按实例定位 inject 文件和主人 QQ
        if home.rstrip("/") == "/home/ubuntu":
            inject = "/home/ubuntu/.dsh/media/onebot/qq-inject.jsonl"
            cfg = "/home/ubuntu/.dsh/profiles/web/cordis.patch.yml"
        else:
            inject = _os.path.join(home, "media/onebot2/qq-inject.jsonl")
            cfg = _os.path.join(home, "profiles/qq2/cordis.patch.yml")

        # 主人 QQ：从 cordis.patch.yml 的 allowFrom 抓第一个
        owner = ""
        try:
            with open(cfg, encoding="utf-8") as f:
                for ln in f:
                    m = __import__("re").search(r'^\s*-\s*"(\d{5,15})"', ln)
                    if m:
                        owner = m.group(1)
                        break
        except Exception:
            pass
        if not owner:
            self._json(400, {"ok": False, "error": "找不到主人 QQ（allowFrom 为空）"})
            return

        if not _os.path.isdir(_os.path.dirname(inject)):
            self._json(400, {"ok": False, "error": "inject 目录不存在: " + _os.path.dirname(inject)})
            return

        now = int(_time.time())

        # 全部重置：遍历所有会话，每个写一条
        if chat == "all":
            import re as _re2
            base = _os.path.join(home, ".dsh/sessions/--home-ubuntu-qq-workspace--")
            seen = set()
            targets = []
            if _os.path.isdir(base):
                for name in sorted(_os.listdir(base)):
                    m = _re2.match(r"^onebot-(private|group)-(\d+)(?:-[a-z0-9]+)?$", name)
                    if m:
                        k = m.group(1) + ":" + m.group(2)
                        if k not in seen:
                            seen.add(k)
                            targets.append(k)
            written = 0
            with open(inject, "a", encoding="utf-8") as f:
                for ck in targets:
                    k2, _, tg2 = ck.partition(":")
                    if k2 == "group" and tg2.isdigit():
                        ev2 = {
                            "post_type": "message", "message_type": "group", "sub_type": "normal",
                            "message_id": int(_time.time() * 1000) + written,
                            "group_id": int(tg2), "user_id": int(owner),
                            "message": "/new", "raw_message": "/new", "time": now, "self_id": 0,
                            "silent": False,
                            "sender": {"user_id": int(owner), "nickname": "控制台"},
                        }
                    else:
                        ev2 = {
                            "post_type": "message", "message_type": "private", "sub_type": "friend",
                            "message_id": int(_time.time() * 1000) + written,
                            "user_id": int(tg2 if tg2.isdigit() else owner),
                            "message": "/new", "raw_message": "/new", "time": now, "self_id": 0,
                            "silent": False,
                            "sender": {"user_id": int(tg2 if tg2.isdigit() else owner), "nickname": "控制台"},
                        }
                    f.write(_json.dumps(ev2, ensure_ascii=False) + "\n")
                    written += 1
            self._json(200, {
                "ok": True, "chat": "all", "count": written,
                "targets": targets, "inject": inject,
                "note": "已排队 " + str(written) + " 个会话，几秒内逐个生效",
            })
            return

        kind, _, target = chat.partition(":")
        if kind == "group" and target.isdigit():
            ev = {
                "post_type": "message", "message_type": "group", "sub_type": "normal",
                "message_id": int(_time.time() * 1000),
                "group_id": int(target), "user_id": int(owner),
                "message": "/new", "raw_message": "/new", "time": now, "self_id": 0,
                "silent": False,
                "sender": {"user_id": int(owner), "nickname": "控制台"},
            }
        else:
            uid = target.isdigit() and target or owner
            ev = {
                "post_type": "message", "message_type": "private", "sub_type": "friend",
                "message_id": int(_time.time() * 1000),
                "user_id": int(uid),
                "message": "/new", "raw_message": "/new", "time": now, "self_id": 0,
                "silent": False,
                "sender": {"user_id": int(uid), "nickname": "控制台"},
            }
        with open(inject, "a", encoding="utf-8") as f:
            f.write(_json.dumps(ev, ensure_ascii=False) + "\n")
        self._json(200, {"ok": True, "inject": inject, "owner": owner,
                         "chat": chat or ("private:" + owner),
                         "note": "已排队，几秒内生效"})

    def _post_task(self) -> None:
        body = self._body()
        with _lock:
            data = store.task_add(str(body.get("text") or ""), int(body.get("points") or 1))
        self._json(200, {"ok": True, **data})

    def _complete_task(self) -> None:
        body = self._body()
        ok = False
        with _lock:
            ok = store.task_done(int(body.get("id") or 0))
        self._json(200, {"ok": ok})

    def _post_note(self) -> None:
        body = self._body()
        with _lock:
            data = store.note_add(
                str(body.get("text") or ""),
                str(body.get("author") or ""),
                str(body.get("date") or ""),
            )
        self._json(200, {"ok": True, **data})


    def _log_activity(self) -> None:
        """记一条活动日志（她真的做过什么）。"""
        body = self._body()
        kind = str(body.get("kind") or "other")
        with _lock:
            mid = store.log_activity(
                kind,
                str(body.get("detail") or ""),
                str(body.get("thought") or ""),
                summary=str(body.get("summary") or ""),
            )
        self._json(200, {"ok": True, "id": mid})

    def _mark_activity_shared(self) -> None:
        body = self._body()
        try:
            aid = int(body.get("id") or 0)
        except Exception:
            aid = 0
        if not aid:
            self._json(400, {"ok": False, "error": "id required"})
            return
        ok = store.mark_activity_shared(aid)
        self._json(200 if ok else 404, {"ok": ok, "id": aid})

    def _write_diary(self) -> None:
        """写昨天的日记：素材由 inputs 的 diary 配方给，这里只管调模型和落库。"""
        body = self._body()
        cfg = _load_config()
        diary_cfg = (cfg.get("schedule") or {}).get("diary") or {}
        if not bool(diary_cfg.get("enabled", True)):
            self._json(200, {"ok": True, "skipped": "disabled"})
            return

        data = inputs.run(store, "diary", body, embedder)
        if not data.get("ok"):
            self._json(400, data)
            return
        blocks = data.get("blocks") or {}
        date = str(data.get("date") or "")

        result = extractor.write_diary(
            str(blocks.get("notes") or ""),
            date=date,
            persona=str(blocks.get("persona") or ""),
            memories=str(blocks.get("memories") or ""),
            prev_diary=str(blocks.get("prev_diary") or ""),
        )
        if not result:
            self._json(503, {"ok": False, "error": "llm unavailable"})
            return
        if body.get("dry_run"):
            # 调模型但不落库：调提示词和素材时用
            self._json(200, {
                "ok": True, "dry_run": True, "date": date,
                "blocks": blocks, "result": result,
            })
            return
        with _lock:
            saved = store.diary_add(
                date,
                str(result.get("text") or ""),
                changes=str(result.get("changes") or ""),
                open_questions=str(result.get("open_questions") or ""),
                relationship=str(result.get("relationship") or ""),
            )
        self._json(200, {"ok": True, **saved})

    def _episode(self) -> None:
        """把一段对话压成一条 L3 事件记录（episode）。

        调用时机由插件决定（攒够 N 轮或超时），这里只负责压缩 + 落库。
        只要求配了 LLM，不看 extract 开关——逐条抽取按轮算钱，episode 按段算。
        没配 LLM 时返回 503，插件侧静默跳过：这条链路不能影响对话本身。
        """
        # 新管线：L3 统一由 /batch/run 从 L1 + L0 生成，插件侧不再直接落 L3
        self._json(200, {"ok": True, "deferred": "batch-l3"})
        return
        if not bool(cfg.get("episode_enabled", True)):
            self._json(200, {"ok": True, "skipped": "disabled"})
            return
        body = self._body()
        turns = body.get("turns")
        if not isinstance(turns, list) or not turns:
            raise ValueError("turns is required")
        res = extractor.summarize_episode(
            turns=turns[:400],
            window_hint=str(body.get("window") or ""),
        )
        self._json(200 if res.get("ok") else 503, res)

    def _get_config(self) -> None:
        """给设置页读的配置。密钥一律脱敏，只告诉前端「设了没有」。"""
        cfg = _load_config()
        llm_key = _pick(cfg, "llm_key", "CMEM_LLM_KEY")
        embed_key = _pick(cfg, "embed_key", "CMEM_EMBED_KEY")
        self._json(200, {
            "ok": True,
            "path": CONFIG_PATH,
            "current": {
                "llm_base": _pick(cfg, "llm_base", "CMEM_LLM_BASE"),
                "llm_model": _pick(cfg, "llm_model", "CMEM_LLM_MODEL"),
                "llm_key_masked": _mask(llm_key),
                "llm_key_set": bool(llm_key),
                "llm_key_env": bool(os.environ.get("CMEM_LLM_KEY")),
                "embed_base": _pick(cfg, "embed_base", "CMEM_EMBED_BASE"),
                "embed_model": _pick(cfg, "embed_model", "CMEM_EMBED_MODEL"),
                "embed_key_masked": _mask(embed_key),
                "embed_key_set": bool(embed_key),
                "embed_key_env": bool(os.environ.get("CMEM_EMBED_KEY")),
                "extract": _pick_flag(cfg, "extract", "CMEM_EXTRACT"),
                "surprisal_threshold": float(_pick(cfg, "surprisal_threshold", "CMEM_SURPRISAL_THRESHOLD", "0.35")),
                        "diary_enabled": bool(cfg.get("diary_enabled", True)),
                "evolve_enabled": bool(cfg.get("evolve_enabled", True)),
                "episode_enabled": bool(cfg.get("episode_enabled", True)),
            },
            "status": {
                "llm_enabled": llm.enabled,
                "llm_model": llm.model or None,
                "llm_calls": llm.calls,
                "llm_failures": llm.failures,
                "llm_last_error": llm.last_error,
                "embedding_enabled": embedder.enabled,
                "embedding_model": embedder.model or None,
                "extract_enabled": extractor.enabled,
            },
        })

    def _set_config(self) -> None:
        """保存配置并热生效（不重启进程）。

        前端把脱敏后的 key 原样传回来时（含 … 或 ***）不覆盖真实值——
        否则用户只改模型名也会把密钥洗成掩码。
        """
        body = self._body()
        cfg = _load_config()

        for key in ("llm_base", "llm_model", "llm_key", "embed_base", "embed_model", "embed_key"):
            if key not in body:
                continue
            value = str(body[key] or "").strip()
            if key.endswith("_key") and (not value or "…" in value or value == "***"):
                if not value:
                    cfg[key] = ""      # 明确清空
                continue           # 掩码回传：保持原值
            cfg[key] = value

        if "extract" in body:
            cfg["extract"] = bool(body["extract"])
        for _f in ("diary_enabled", "evolve_enabled", "episode_enabled"):
            if _f in body:
                cfg[_f] = bool(body[_f])
        if "surprisal_threshold" in body:
            try:
                cfg["surprisal_threshold"] = max(0.0, min(1.0, float(body["surprisal_threshold"])))
            except (TypeError, ValueError):
                pass

        _save_config(cfg)
        with _lock:
            status = _rebuild(cfg)
        self._json(200, {"ok": True, "path": CONFIG_PATH, "status": status})

    def _surprisal(self) -> None:
        """惊讶度门控：这一轮值不值得写进 L0。"""
        body = self._body()
        text = str(body.get("text") or "")
        context = str(body.get("context") or "")
        res = gate.score(text, context)
        self._json(200, {"ok": True, **res})

    def _reindex(self) -> None:
        """重建倒排索引。改了分词/权重，或者从老库升级过来之后跑一次。"""
        with _lock:
            res = store.reindex()
        self._json(200, {"ok": True, **res})

    def _extract(self) -> None:
        """LLM 抽取 + 逐条判定（ADD/UPDATE/DELETE/NONE）。

        耗时可能到几十秒（两次 LLM 调用），调用方应当 fire-and-forget。
        没配 LLM 时返回 503 和 degraded 原因，调用方退回到直接存原话。
        """
        # 新管线：逐轮抽取改为批量，L1 由 /batch/run 统一从 L0 生成
        self._json(200, {"ok": True, "deferred": "batch-l1"})
        return
        body = self._body()
        # 兼容两种命名：插件发驼峰（userText），旧客户端发下划线（user_text）
        _u = body.get("user_text") or body.get("userText") or ""
        _a = body.get("assistant_text") or body.get("assistantText") or ""
        res = extractor.process_turn(
            user_text=str(_u),
            assistant_text=str(_a),
            user_id=str(body.get("user_id") or ""),
            scope=str(body.get("scope") or "global"),
            nickname=str(body.get("nickname") or ""),
        )
        self._json(200 if res.get("ok") else 503, res)

    def _meta_get(self, key: str, default: str = "") -> str:
        try:
            row = store.conn.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
            return str(row["v"]) if row else default
        except Exception:  # noqa: BLE001
            return default

    def _meta_set(self, key: str, value: str) -> None:
        try:
            store.conn.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (key, str(value)))
            store.conn.commit()
        except Exception:  # noqa: BLE001
            pass

    def _batch_identity(self) -> str:
        persona = store.get_persona()
        parts = [
            "你是大肥鱼；主人是九歌；群友不是主人。",
            "【核心设定】\n" + str(persona.get("constitution") or "")[:1200],
            "【我眼中的主人】\n" + str(persona.get("user_profile") or "")[:500],
        ]
        return "\n\n".join(part for part in parts if part.strip())

    def _apply_lifecycle(self, items: list[dict], threads: list[dict]) -> dict:
        by_id = {int(x["id"]): x for x in threads}
        now = time.time()
        stats = {"ok": True, "updated": 0, "merged": 0, "skipped": 0}
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            try:
                tid = int(item.get("id") or 0)
            except (TypeError, ValueError):
                tid = 0
            if tid not in by_id:
                stats["skipped"] += 1
                continue
            action = str(item.get("action") or "keep_open")
            reason = str(item.get("reason") or "")[:500]
            if action == "merge_into":
                try:
                    target = int(item.get("target_id") or 0)
                except (TypeError, ValueError):
                    target = 0
                if target and target in by_id and target != tid:
                    store.merge_threads(target, [tid], summary=str(item.get("summary") or ""),
                                        status_reason=reason or "merged")
                    stats["merged"] += 1
                else:
                    stats["skipped"] += 1
                continue
            if action == "close":
                status = "closed"
                closed_at = now
            elif action == "dormant":
                status = "dormant"
                closed_at = None
            elif action == "reopen":
                status = "open"
                closed_at = None
            elif action == "keep_open":
                # 结论是「不动」，那就一个字节都别动 ——
                # 以前这里照样 UPDATE，把 20 条候选的 updated_at 全刷到当下，
                # 于是「正文没改」和「改过」再也分不出来（as_of 定格、
                # 备份比对、window-mismatch 都被骗过）。
                stats["skipped"] += 1
                continue
            else:
                stats["skipped"] += 1
                continue
            # 只写状态和复查时间。updated_at 留给「正文真的改了」。
            store.conn.execute(
                "UPDATE memory SET thread_status=?, thread_closed_at=?, status_reason=?, "
                "lifecycle_reviewed_at=? WHERE id=? AND tier='L3'",
                (status, closed_at, reason, now, tid),
            )
            stats["updated"] += 1
        store.conn.commit()
        store._invalidate_caches()
        return stats

    def _lifecycle_review(self, force: bool = False) -> dict:
        threads = store.lifecycle_candidates(20)
        if not force and len(threads) < 2:
            return {"ok": True, "skipped": "not-enough"}
        items = extractor.review_lifecycle(threads)
        if not items:
            return {"ok": True, "skipped": "no-result"}
        return self._apply_lifecycle(items, threads)

    def _l3_review(self) -> None:
        self._json(200, self._lifecycle_review(force=True))

    def _batch_run(self) -> None:
        """按会话段提取：L0 → L1；L3 事件线程续写/新建。"""
        seg = _load_config().get("segment") or {}
        idle_seconds = float(seg.get("idle_seconds", 300))
        max_minutes = float(seg.get("max_minutes", 10))
        max_messages = int(seg.get("max_messages", 80))
        lifecycle = store.mark_lifecycle(30.0, 7.0)
        # L2 到期自动标记（复查已删，只留状态流转）
        try:
            store.l2_expire()
        except Exception:  # noqa: BLE001
            pass
        stats = {"ok": True, "l1": 0, "l2": 0, "l3": 0, "waiting": "",
                 "stale": lifecycle.get("stale", 0), "dormant": lifecycle.get("dormant", 0)}

        last_l0 = int(self._meta_get("batch_l0_last", "0") or 0)
        if last_l0 <= 0:
            row = store.conn.execute("SELECT MAX(id) AS m FROM memory WHERE tier='L0'").fetchone()
            self._meta_set("batch_l0_last", str(int(row["m"] or 0)))
            last_l0 = int(row["m"] or 0)
        rows = store.conn.execute(
            "SELECT id,text,ts FROM memory WHERE tier='L0' AND id>? ORDER BY id ASC LIMIT ?",
            (last_l0, max_messages),
        ).fetchall()
        if not rows:
            self._json(200, stats)
            return

        # 按时间切段：先处理一段连续对话，不把整段积压一次塞给模型。
        batch = [rows[0]]
        cut = False
        for row in rows[1:]:
            gap = float(row["ts"] or 0) - float(batch[-1]["ts"] or 0)
            span = float(row["ts"] or 0) - float(batch[0]["ts"] or 0)
            if gap > idle_seconds or span > max_minutes * 60 or len(batch) >= max_messages:
                cut = True
                break
            batch.append(row)

        newest = max(float(r["ts"] or 0) for r in batch)
        oldest = min(float(r["ts"] or 0) for r in batch)
        idle = time.time() - newest
        span = newest - oldest
        # 被时间/条数切开，或整段已经空闲够久，就可以处理。
        ended = cut or len(batch) >= max_messages or span >= max_minutes * 60 or idle >= idle_seconds
        if not ended:
            stats["waiting"] = "segment-not-ended"
            stats["batch"] = {"count": len(batch), "oldest": int(oldest), "newest": int(newest)}
            self._json(200, stats)
            return

        source_rows = [
            {"id": int(r["id"]), "tier": "L0", "text": str(r["text"]),
             "ts": float(r["ts"] or 0)}
            for r in batch
        ]
        source_ids = [int(r["id"]) for r in batch]
        stats["batch"] = {"count": len(batch), "oldest": int(oldest), "newest": int(newest)}
        text = "\n\n".join(str(r["text"]) for r in batch)
        res = extractor.extract_batch(text, context=self._batch_identity(), source_ids=source_ids)
        if not res.get("ok"):
            reason = str(res.get("error") or res.get("degraded") or "unknown")
            stats["waiting"] = "l1-failed"
            stats["reason"] = reason
            self._meta_set("batch_last_error", reason[:500])
            self._meta_set("batch_last_error_at", str(int(time.time())))
            # 只记错因判断不了「提示词没写清还是模型抽错了」，把原样输出一起留
            raw = str(res.get("raw") or "")
            self._meta_set("batch_last_raw", raw[:2000])
            print(f"[batch] l1-failed ids={source_ids[0]}..{source_ids[-1]} "
                  f"count={len(batch)} reason={reason}", flush=True)
            if raw:
                print(f"[batch] l1-raw: {raw[:300]}", flush=True)
            self._json(200, stats)
            return
        self._meta_set("batch_l0_last", str(max(source_ids)))
        self._meta_set("batch_l1_pending", "[]")
        stats["l1"] = int(res.get("applied", {}).get("add", 0))
        # L2 停生成（猜测那一层不再用）；L3 也不在这里做 —— 它按时间窗走 /l3/digest
        self._json(200, stats)

    def _l3_digest_shadow(self, since: float, now: float,
                          ref_rows: list[dict], stats: dict) -> dict | None:
        """读计划任务 05:40 跑出来的影子 JSON，校验后由这里写库。

        不自己起 dsh —— 服务进程起不起来（EPERM 写不了 profile 的 cordis.yml）。
        找不到新鲜的 JSON 就返回 None，调用方退回 legacy。
        """
        tried = []
        out_dir = ""
        for cand in (
            os.environ.get("CMEM_SHADOW_DIR") or "",
            (os.path.join(os.environ["DSH_HOME"], "runtime", "l3-shadow")
             if os.environ.get("DSH_HOME") else ""),
            os.path.join(os.path.expanduser("~"), ".dsh-qqbot", "runtime", "l3-shadow"),
        ):
            if not cand:
                continue
            tried.append(cand)
            if os.path.isdir(cand):
                out_dir = cand
                break
        if not out_dir:
            stats["shadow"] = {"ok": False, "error": "no-dir", "tried": tried}
            return None

        import glob as _glob
        cands = []
        for path in _glob.glob(os.path.join(out_dir, "events-*-daily.json")):
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            if mtime + 60 < since:      # 比上一轮归并还老的不要
                continue
            cands.append((mtime, path))
        if not cands:
            stats["shadow"] = {"ok": False, "error": "no-fresh-json",
                               "dir": out_dir}
            return None
        cands.sort(reverse=True)
        mtime, path = cands[0]
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as exc:  # noqa: BLE001
            stats["shadow"] = {"ok": False, "error": f"bad-json:{exc}"}
            return None
        if not isinstance(data, dict) or "events" not in data:
            stats["shadow"] = {"ok": False, "error": "bad-shape"}
            return None

        events0 = data.get("events") or []
        win = data.get("_window") if isinstance(data.get("_window"), dict) else {}
        try:
            w_since = float(win.get("since") or 0)
            w_until = float(win.get("until") or 0)
        except (TypeError, ValueError):
            w_since = w_until = 0.0
        # 判据：这份 JSON 必须覆盖「我这一轮要处理的窗口」。
        #   · JSON 的末端不能早于本轮起点（比窗口还旧 = 答的不是这一题）
        #   · JSON 的末端也不能晚于本轮终点太多（不可能看见未来）
        # 不能直接比 now：now 是执行时刻，手动补跑或拖到下午都会差很远。
        if w_until and (w_until < since - 3600 or w_until > now + 3600):
            stats["shadow"] = {"ok": False, "error": "window-mismatch",
                               "json_window": [int(w_since), int(w_until)],
                               "need_window": [int(since), int(now)]}
            return None
        stats["shadow"] = {
            "ok": True,
            "source": os.path.basename(path),
            "age_min": round((time.time() - mtime) / 60),
            "events": len(events0),
            "run_status": str(data.get("run_status") or ""),
            "window": {"since": int(w_since), "until": int(w_until)} if w_until else None,
        }

        events = events0

        # ---- 校验 + 写库（复用现有写库路径）----
        # refs 可能是窗口外的（影子自己 search_events / search_quotes 捞到的），
        # 所以这里要按全库判层，不能只看本次窗口的 ref_rows。
        # 批索引：把全部 L0 按规则重放成批（几毫秒），供下面算每个事件覆盖哪些段。
        # 重放是确定性的，同样的 L0 顺序 + 同样的阈值 = 同样的切法。
        try:
            _batch_idx = BatchIndex(store.conn, _load_config())
        except Exception as exc:  # noqa: BLE001
            _log(f"batch index failed: {exc}")
            _batch_idx = None
        by_id = {int(r["id"]): str(r["tier"]) for r in ref_rows}
        l0_map: dict[int, str] = {}
        for r in store.conn.execute(
                "SELECT id, tier FROM memory WHERE tier IN ('L0','L1')"):
            tid_ = int(r["id"])
            if r["tier"] == "L0":
                l0_map[tid_] = "L0"
            elif tid_ not in by_id:
                by_id[tid_] = "L1"
        role_for = {"L0": "evidence", "L1": "fact"}
        # anchor 用「影子当时看的窗口」里的材料来核对 ——
        # 用本次归并的窗口会误杀（两边差几小时，anchor 就找不到）
        window_text = "\n".join(str(r.get("text") or "") for r in ref_rows)
        if w_since and w_until:
            try:
                extra = store.conn.execute(
                    "SELECT id, tier, text FROM memory "
                    "WHERE tier IN ('L0','L1') AND ts>=? AND ts<?",
                    (w_since, w_until)).fetchall()
                if extra:
                    window_text = "\n".join(str(r["text"] or "") for r in extra)
            except Exception:  # noqa: BLE001
                pass

        applied = {"create": 0, "update": 0, "skipped_anchor": 0, "skipped_ref": 0}
        for ev in events:
            if not isinstance(ev, dict):
                continue
            text = str(ev.get("text") or "").strip()
            title = str(ev.get("title") or "").strip()[:80]
            if not text:
                continue
            targets = ev.get("insight_target") or []
            if isinstance(targets, str):
                targets = [x.strip() for x in targets.replace("，", ",").split(",")]
            tgt = ",".join([str(x).strip().lower() for x in targets
                            if str(x).strip().lower() in ("him", "me", "us")])
            status = str(ev.get("status") or "standalone").lower()
            if status not in ("open", "closed", "standalone"):
                status = "standalone"
            try:
                memo = float(ev.get("memorability"))
            except (TypeError, ValueError):
                memo = 0.5
            memo = max(0.0, min(1.0, memo))

            # 校验 anchor：必须在窗口材料里逐字找到（去空白标点再比）
            anchor_text = str((ev.get("obligations") or {}).get("anchor") or "")
            if anchor_text:
                strip = lambda x: "".join(ch for ch in str(x)
                                          if ch not in " \n，。、；：！？,.;:!?\""
                                          "\"'“”‘’「」『』（）()《》-…—")
                probe = strip(anchor_text)
                ok = bool(probe) and probe in strip(window_text)
                if not ok:
                    # 影子可能引用窗口外的旧事件/便签，anchor 自然不在本次材料里。
                    # 退一步在它引用的 refs 里找。
                    ref_ids = [int(x) for x in (ev.get("refs") or [])
                               if int(x or 0) > 0]
                    if ref_ids:
                        m = ",".join("?" for _ in ref_ids)
                        src_text = "\n".join(
                            str(r["text"] or "") for r in store.conn.execute(
                                f"SELECT text FROM memory WHERE id IN ({m})", ref_ids))
                        ok = bool(probe) and probe in strip(src_text)
                if not ok:
                    applied["skipped_anchor"] += 1
                    continue

            refs = [int(x) for x in (ev.get("refs") or []) if int(x or 0) > 0]
            pairs = [(by_id[i], i) for i in refs if i in by_id]
            pairs += [("L0", i) for i in refs if i in l0_map and i not in by_id]
            # 事件时间 = 它引用的原话里最早的那句。
            # 正常每天归并时 ≈ now（差几小时）；补跑历史时就是那天的时间。
            event_ts = 0.0
            for _tier, _ids in (
                ("L0", [i for tier, i in pairs if tier == "L0"]),
                ("L1", [i for tier, i in pairs if tier == "L1"]),
            ):
                if not _ids:
                    continue
                _m = ",".join("?" for _ in _ids)
                _r = store.conn.execute(
                    f"SELECT MIN(ts) AS a FROM memory WHERE id IN ({_m})",
                    _ids).fetchone()
                if _r and _r["a"]:
                    event_ts = float(_r["a"])
                    break
            if not event_ts:
                event_ts = now
            if not pairs:
                # 没有一条有效来源就不写 —— 宁可漏，也不要凭空造
                applied["skipped_ref"] += 1
                continue

            # 这个事件覆盖哪些段：点名的 L0 所在批 + 点名的 L1 记的批。
            # 存下来，以后查原话时按批取，能拿到那一段完整的对话，
            # 而不是只有模型点名的零散几条。
            segs: list[int] = []
            if _batch_idx is not None:
                try:
                    segs = resolve_segments(
                        _batch_idx, store.conn,
                        [rid for tier, rid in pairs if tier == "L0"],
                        [rid for tier, rid in pairs if tier == "L1"],
                    )
                except Exception as exc:  # noqa: BLE001
                    _log(f"resolve_segments failed: {exc}")

            op = str(ev.get("op") or "create").lower()
            tid = int(ev.get("thread_id") or 0)
            if op == "update" and tid:
                ok = store.update_thread(
                    tid, text, status, source_ids=None, last_seen_at=event_ts,
                    memorability=memo, insight_target=tgt,
                    segments=segs or None,
                )
                if ok:
                    for tier, rid in pairs:
                        store.link(tid, rid, "derived_from", role_for.get(tier, "fact"))
                    _link_quotes(store, tid, [rid for tier, rid in pairs if tier == "L1"])
                    applied["update"] += 1
                    continue
                # 更新失败（thread 不存在）就退成新建
            mid = store.add(MemoryInput(
                text=text, tier="L3", summary=text,
                tags=["thread", "episode"], source_ids=None,
                source_status="unverified", thread_status=status,
                thread_title=title, thread_opened_at=event_ts,
                thread_last_seen_at=event_ts,
                thread_closed_at=now if status == "closed" else None,
                insight_target=tgt, memorability=memo,
                segment_ids=(segs if segs else None),
                ts=event_ts,
            ))
            for tier, rid in pairs:
                store.link(mid, rid, "derived_from", role_for.get(tier, "fact"))
            _link_quotes(store, mid, [rid for tier, rid in pairs if tier == "L1"])
            store.inherit_memorability(
                [rid for tier, rid in pairs if tier == "L1"], memo)
            applied["create"] += 1

        stats.update({"new": applied["create"], "updated": applied["update"]})
        stats["shadow_applied"] = applied
        return data

    def _l3_digest(self) -> None:
        """按时间窗把这几天的 L1 便签归并成 L3 事件。

        L3 的独占价值是「只在时间上才看得见的东西」—— 这件事是不是反复出现、
        有没有下文。所以它不能和 L1 同时生成：那时两边看到的材料一模一样，
        L3 除了换个语气没有别的事可做，于是要么抄 L1，要么补一句猜测。

        窗口 = 上次归并以来（meta.l3_digest_at）。不用另加「已处理」标记，
        游标自己就是不重复的保证。
        """
        body = self._body()
        cfg = ((_load_config().get("schedule") or {}).get("l3_digest") or {})
        days = float(cfg.get("days", 1) or 1)
        hour = int(cfg.get("hour", 4) or 4)
        mode = str(cfg.get("mode") or "legacy").strip().lower()
        if body.get("mode"):
            mode = str(body["mode"]).strip().lower()
        force = bool(body.get("force"))

        now = time.time()
        last = float(self._meta_get("l3_digest_at", "0") or 0)
        # 按日历天节流，不是「距上次满 N 小时」。
        # 后者会漂：今天 05:30 跑、明天 04:10 就不到 24 小时被跳过，
        # 拖到下一次唤醒才跑，一天天往后挪，最后跑到日记后面去。
        # 锚在凌晨 hour 点，窗口就是前一天整段，且稳定早于 7 点的日记。
        today_anchor = time.mktime(
            (time.localtime(now).tm_year, time.localtime(now).tm_mon,
             time.localtime(now).tm_mday, hour, 0, 0, 0, 0, -1)
        )
        if not force:
            if now < today_anchor:
                self._json(200, {"ok": True, "skipped": "too-soon",
                                 "next_in_min": int((today_anchor - now) / 60)})
                return
            if last and last >= today_anchor:
                self._json(200, {"ok": True, "skipped": "already-today"})
                return
        since = last or (now - days * 86400)

        rows = store.conn.execute(
            "SELECT id,text,ts FROM memory WHERE tier='L1' AND ts>=? AND ts<? ORDER BY ts ASC",
            (since, now),
        ).fetchall()
        if not rows:
            self._json(200, {"ok": True, "skipped": "no-material", "since": int(since)})
            return

        # 便签现在只是索引（「聊了体测，他没真动」），真正的话在 L0 里。
        # 把每条索引的来源原话一起取出来挂在下面 —— 复盘任务一直是这么做的：
        # 拿索引去找原话，而不是拿转述去转述。
        l1_ids = [int(r["id"]) for r in rows]
        quotes: dict[int, list[str]] = {}
        if l1_ids:
            marks = ",".join("?" for _ in l1_ids)
            for q in store.conn.execute(
                f"SELECT l.child_id AS l1_id, m.text AS text, m.ts AS ts "
                f"FROM memory_links l JOIN memory m ON m.id = l.parent_id "
                f"WHERE l.child_id IN ({marks}) AND m.tier = 'L0' "
                f"ORDER BY l.child_id, m.ts", l1_ids):
                bucket = quotes.setdefault(int(q["l1_id"]), [])
                if len(bucket) >= 3:
                    continue
                stamp = time.strftime("%m-%d %H:%M",
                                      time.localtime(float(q["ts"] or 0)))
                bucket.append(f"{stamp} {str(q['text'] or '').strip()[:300]}")
        ref_rows = [
            {"id": int(r["id"]), "tier": "L1", "text": str(r["text"]),
             "ts": float(r["ts"] or 0), "quotes": quotes.get(int(r["id"]), [])}
            for r in rows
        ]
        text = "\n".join(str(r["text"]) for r in ref_rows)[:4000]
        facts = [str(r["text"]) for r in ref_rows]
        role_for = {"L0": "evidence", "L1": "fact", "L2": "judgment", "L3": "core"}
        stats = {"ok": True, "l1_rows": len(ref_rows), "new": 0, "updated": 0,
                 "since": int(since)}
        if len(store.open_threads(20)) > 10:
            try:
                stats["lifecycle"] = self._lifecycle_review(force=True)
            except Exception as exc:  # noqa: BLE001
                stats["lifecycle_error"] = str(exc)

        if mode == "shadow":
            got = self._l3_digest_shadow(since, now, ref_rows, stats)
            if got is not None:
                self._meta_set("l3_digest_at", f"{now:.3f}")
                self._meta_set("l3_shadow_fails", "0")
                _keep_digest_trace({
                    "at": now, "since": since, "mode": "shadow",
                    "l1_rows": len(ref_rows),
                    "shadow": stats.get("shadow"),
                    "applied": stats.get("shadow_applied"),
                })
                self._json(200, stats)
                return
            # 影子没跑成。分两种：
            #   窗口对不上 → 说明这一轮和影子答的不是同一题，直接跳过这一天。
            #     今天的教训：为在正式库试 shadow 把游标退回旧窗口，JSON 对不上，
            #     按设计退回 legacy，而 legacy 拿着错位窗口把 29 条 L1 连同历史事件
            #     重归并了一遍，17 条老事件被顺带更新。
            #   其他原因（没 JSON、超时）→ 窗口是对的，退回 legacy 是安全的。
            err = str((stats.get("shadow") or {}).get("error") or "")

            # 连续失败计数：用来决定「偶尔失败就跳过」还是「一直失败要兜底」。
            fails = int(self._meta_get("l3_shadow_fails", "0") or 0) + 1
            self._meta_set("l3_shadow_fails", str(fails))

            if err == "window-mismatch":
                stats["skipped"] = "window-mismatch"
                stats["hint"] = "影子答的不是这一题；跳过这一天，明天窗口自然接上"
                self._json(200, stats)
                return

            # 影子没产出（没 JSON / 超时 / 格式坏）：默认跳过。
            # 不退回 legacy 的原因：两套写法和判断标准不同，同一天交替会让库里
            # 出现两种文风，以后回查「这条为什么这么写」都难分辨。
            # 少一天不归并代价很小，L1 便签留十天，随时能补。
            if fails < 2:
                stats["skipped"] = "shadow-failed"
                stats["shadow_fails"] = fails
                stats["hint"] = "这一天不归并，等下次；连续失败 2 次才退回旧流程"
                _keep_digest_trace({
                    "at": now, "since": since, "mode": "shadow",
                    "l1_rows": len(ref_rows), "skipped": "shadow-failed",
                    "shadow": stats.get("shadow"),
                })
                self._json(200, stats)
                return

            # 连续两天没东西 —— 退回旧流程保住记忆，但留明确警告。
            stats["shadow_fallback"] = True
            stats["shadow_fails"] = fails
            stats["warn"] = "影子连续失败，这一次用旧流程归并"
            self._meta_set("l3_shadow_fails", "0")

        # 候选给少一点：给十条它就想重写十条，输出必然被截断。
        # 但也只靠相似度不够 —— 这窗口里刚建的那条，按「和六十六条便签的相似度」
        # 排不进前六，模型就会把同一件事再新建一遍。所以窗口内动过的事件补进来。
        open_threads: list[dict] = []
        seen_ids: set[int] = set()
        for item in store.thread_candidates(text, open_limit=6, recall_limit=6):
            tid = int(item.get("id") or 0)
            if tid and tid not in seen_ids:
                seen_ids.add(tid)
                open_threads.append(item)
        for item in store.open_threads(12):
            tid = int(item.get("id") or 0)
            if not tid or tid in seen_ids:
                continue
            touched = float(item.get("last_seen_at") or 0)
            if touched and touched >= since:
                seen_ids.add(tid)
                open_threads.append(item)
        plan = extractor.plan_threads(text, facts, open_threads, source_rows=ref_rows)
        if not isinstance(plan, dict):
            # 解析失败时不留白：把模型原始输出带出来，否则只看到「0 条」查不出原因
            stats["error"] = extractor.last_error or "plan-failed"
            stats["raw"] = (extractor.last_raw or "")[:800]
            self._json(200, stats)
            return

        def _memo(item) -> float | None:
            try:
                return max(0.0, min(1.0, float(item.get("memorability"))))
            except (TypeError, ValueError):
                return None

        def _aliases(item) -> list[str]:
            value = item.get("aliases")
            if not isinstance(value, list):
                return []
            return [str(x).strip()[:60] for x in value if str(x).strip()][:8]

        def _insight(item) -> str:
            """这条事件关于谁：him / me / us，可以多选，存成逗号串。

            模型可能给数组也可能给字符串；'none' 当没填。
            多选是因为一条事件常常同时关于他、也关于我们。
            """
            value = item.get("insight_target")
            if isinstance(value, str):
                raw = value.replace("，", ",").replace("/", ",").split(",")
            elif isinstance(value, list):
                raw = value
            else:
                raw = []
            allowed = ("him", "me", "us")
            picked = []
            for x in raw:
                key = str(x).strip().lower()
                if key in allowed and key not in picked:
                    picked.append(key)
            return ",".join(picked)[:20]

        def _behavior_flag(item) -> int:
            """这件事和「她怎么说话」有没有关系：1 / 0。

            风格复盘拿它当注意力锚点 —— 命中的事件排前面，
            再去全量原话里找对应段落。不靠它过滤素材。
            """
            value = item.get("behavior_relevant")
            if isinstance(value, bool):
                return 1 if value else 0
            try:
                return 1 if int(value or 0) else 0
            except (TypeError, ValueError):
                return 0

        def _event_time(pairs):
            """事件的真实时间 + 它覆盖的批。

            时间 = 引用的 L0 里最早那句；只引 L1 时退到那条便签的时间。
            正常归并时 ≈ now，补跑历史时才是那天。

            批 = 点名的 L0 所在批 + 点名的 L1 记的批 —— 存下来供查原话。
            原来这条路径压根没算 event_ts（只在新建分支里算，更新的分支直接用），
            是个一直没暴露的 bug：日常走 shadow 路径，force 跑 legacy 才炸。
            """
            ts = 0.0
            for tier_name in ("L0", "L1"):
                ids = [rid for tier, rid in pairs if tier == tier_name]
                if not ids:
                    continue
                marks = ",".join("?" for _ in ids)
                row = store.conn.execute(
                    f"SELECT MIN(ts) AS a FROM memory WHERE id IN ({marks})",
                    ids).fetchone()
                if row and row["a"]:
                    ts = float(row["a"])
                    break
            if not ts:
                ts = now
            segs: list[int] = []
            l0_refs = [rid for tier, rid in pairs if tier == "L0"]
            l1_refs = [rid for tier, rid in pairs if tier == "L1"]
            try:
                idx = BatchIndex(store.conn, _load_config())
                segs = resolve_segments(idx, store.conn, l0_refs, l1_refs)
            except Exception as exc:  # noqa: BLE001
                _log(f"resolve_segments failed: {exc}")
            return ts, segs

        def _target(item):
            try:
                tid = int(item.get("thread_id") or 0)
            except (TypeError, ValueError):
                tid = 0
            if tid:
                return next((x for x in open_threads if int(x.get("id") or 0) == tid), None)
            return store.resolve_thread(str(item.get("title") or ""), open_threads)

        updates = plan.get("updates") if isinstance(plan.get("updates"), list) else []
        new_items = plan.get("new") if isinstance(plan.get("new"), list) else []
        # 模型给了几条 vs 真写进去几条。只报后者分不清「模型没写」和「写了没落地」
        stats["plan"] = {"updates": len(updates), "new": len(new_items)}

        # 更新和新建分开限额，不共用一个池子。
        # 共用时：3 条更新占掉额度，新建只剩 1 个 —— 18:34 那次计划 7 件
        # 只落 4 件，被砍的三条都是 60/97/122 字的短条目，留下的是 172/209 字的长条目。
        # 于是形成坏偏向：长的写得下，短而重要的写不下。
        MAX_UPDATES = 4     # 同一条线一天不太可能有 5 个新进展
        MAX_NEW = 6         # 一天 6 件新事是合理的
        for item in updates[:MAX_UPDATES]:
            if not isinstance(item, dict):
                continue
            target = _target(item)
            summary = str(item.get("summary") or "").strip()[:2000]
            if target is None or not summary:
                continue
            status = str(item.get("status") or "standalone").lower()
            if status not in ("open", "closed", "standalone"):
                status = "standalone"
            ref_pairs = _tier_of_refs(item.get("source_refs"), ref_rows)
            if not ref_pairs:
                ref_pairs = [("L1", x) for x in [r["id"] for r in ref_rows][:3]]
            _ev_ts, _segs = _event_time(ref_pairs)
            store.update_thread(
                int(target["id"]), summary, status, source_ids=None,
                last_seen_at=_ev_ts,
                memorability=_memo(item),
                aliases=_aliases(item),
                insight_target=_insight(item),
                behavior_relevant=_behavior_flag(item),
                segments=_segs or None,
            )
            for tier, rid in ref_pairs:
                store.link(int(target["id"]), rid, "derived_from", role_for.get(tier, "fact"))
            _link_quotes(store, int(target["id"]),
                         [rid for tier, rid in ref_pairs if tier == "L1"])
            # 被这条事件吸收的便签，继承它的难忘度（只升不降）
            store.inherit_memorability(
                [rid for tier, rid in ref_pairs if tier == "L1"], _memo(item))
            stats["updated"] += 1

        new_items = plan.get("new") if isinstance(plan.get("new"), list) else []
        # 新建走自己的额度，不受更新用掉多少影响
        for item in new_items[:MAX_NEW]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()[:120]
            summary = str(item.get("summary") or "").strip()[:2000]
            if not title or not summary:
                continue
            status = str(item.get("status") or "standalone").lower()
            if status not in ("open", "closed", "standalone"):
                status = "standalone"
            ref_pairs = _tier_of_refs(item.get("source_refs"), ref_rows)
            if not ref_pairs:
                ref_pairs = [("L1", x) for x in [r["id"] for r in ref_rows][:3]]
            event_ts, _segs = _event_time(ref_pairs)
            mid = store.add(MemoryInput(
                text=summary,
                tier="L3",
                summary=summary,
                tags=["thread", "episode"],
                source_ids=None,
                source_status="unverified",
                thread_status=status,
                thread_title=title,
                thread_aliases=_aliases(item),
                ts=event_ts,
                thread_opened_at=event_ts,
                thread_last_seen_at=event_ts,
                thread_closed_at=now if status == "closed" else None,
                insight_target=_insight(item),
                behavior_relevant=_behavior_flag(item),
                memorability=_memo(item) if _memo(item) is not None else 0.5,
                # _event_time 算出来的批号。之前算了但没传 ——
                # 于是这条路径产生的 L3 永远没有 segment_ids。
                segment_ids=_segs or None,
            ))
            for tier, rid in ref_pairs:
                store.link(mid, rid, "derived_from", role_for.get(tier, "fact"))
            _link_quotes(store, mid, [rid for tier, rid in ref_pairs if tier == "L1"])
            store.inherit_memorability(
                [rid for tier, rid in ref_pairs if tier == "L1"], _memo(item))
            stats["new"] += 1

        self._meta_set("l3_digest_at", f"{now:.3f}")
        _keep_digest_trace({
            "at": now,
            "since": since,
            "l1_rows": len(ref_rows),
            "plan": {"updates": len(updates), "new": len(new_items)},
            "written": {"updates": stats.get("updated", 0), "new": stats.get("new", 0)},
            "raw": str(getattr(extractor, "last_raw", "") or "")[:20000],
        })
        self._json(200, stats)

    def _update_memory_text(self) -> None:
        body = self._body()
        try:
            mid = int(body.get("id") or 0)
        except Exception:
            mid = 0
        text = str(body.get("text") or "").strip()
        if not mid or not text:
            self._json(400, {"ok": False, "error": "id and text required"})
            return
        with _lock:
            result = store.update_memory_text(mid, text)
        self._json(200 if result.get("ok") else 400, result)

    def _set_thread_status(self) -> None:
        """手动改 L3 状态：open / dormant / closed / standalone。"""
        body = self._body()
        try:
            mid = int(body.get("id") or 0)
        except Exception:
            mid = 0
        status = str(body.get("status") or "").strip().lower()
        if not mid:
            self._json(400, {"ok": False, "error": "id required"})
            return
        if status not in ("open", "dormant", "closed", "standalone"):
            self._json(400, {"ok": False, "error": "bad status"})
            return
        ok = store.set_thread_status(mid, status)
        self._json(200 if ok else 400, {"ok": ok, "id": mid, "status": status})

    def _close_thread(self) -> None:
        body = self._body()
        try:
            mid = int(body.get("id") or 0)
        except Exception:
            mid = 0
        if not mid:
            target = store.resolve_thread(str(body.get("title") or ""), store.open_threads(8))
            if target:
                mid = int(target["id"])
        if not mid:
            self._json(400, {"ok": False, "error": "thread not found"})
            return
        ok = store.close_thread(mid)
        self._json(200 if ok else 400, {"ok": ok, "id": mid})

    def _core_review(self) -> None:
        """每 3 天从 closed L3 里挑 0–2 条核心记忆。"""
        cfg = ((_load_config().get("schedule") or {}).get("core_review") or {})
        interval = float(cfg.get("days", 3)) * 86400
        last = float(self._meta_get("core_review_at", "0") or 0)
        if last and time.time() - last < interval:
            self._json(200, {"ok": True, "skipped": "not-due"})
            return
        rows = store.conn.execute(
            "SELECT m.* FROM memory m WHERE m.tier='L3' AND m.thread_status IN ('closed','standalone') "
            "AND NOT EXISTS (SELECT 1 FROM memory_links l WHERE l.parent_id=m.id AND l.relation='core') "
            "ORDER BY m.thread_closed_at DESC, m.id DESC LIMIT 20"
        ).fetchall()
        threads = []
        for r in rows:
            threads.append({
                "id": int(r["id"]),
                "title": r["thread_title"] or (str(r["text"]).splitlines()[0][:60] if r["text"] else ""),
                "summary": r["summary"] or r["text"],
                "closed_at": float(r["thread_closed_at"] or r["thread_last_seen_at"] or 0),
                "source_ids": json.loads(r["source_ids"] or "[]"),
                "source_status": r["source_status"],
            })
        items = extractor.plan_core(threads)
        created = 0
        for item in items:
            title = str(item.get("title") or "").strip()
            target = next((x for x in threads if x["title"] == title), None)
            if target is None:
                continue
            # L4 是重写过的版本，不是 L3 的复制
            rewritten = str(item.get("text") or "").strip() or str(target["summary"])
            mid = store.add(MemoryInput(
                text=rewritten[:4000],
                tier="L4",
                summary=rewritten[:2000],
                tags=["core", "review"],
                source_ids=target["source_ids"] or None,
                source_status=target["source_status"] if target["source_ids"] else "unverified",
                thread_title=target["title"],
                thread_status="core",
                thread_opened_at=time.time(),
                thread_last_seen_at=time.time(),
            ))
            store.link(mid, target["id"], "core", "derived")
            created += 1
        self._meta_set("core_review_at", str(int(time.time())))
        self._json(200, {"ok": True, "created": created, "candidates": len(threads)})

    def _recent_log(self, limit: int) -> list[dict]:
        rows = store.conn.execute(
            "SELECT ts, query, hits, top_score, top_bm25, top_vec, outcome "
            "FROM search_log ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 500)),),
        ).fetchall()
        return [dict(r) for r in rows]


def _weather_loop() -> None:
    """后台刷新天气，避免 /state 请求阻塞在网络超时上。"""
    time.sleep(30)
    while True:
        try:
            store.current_weather(fetch=True)
        except Exception:
            pass
        time.sleep(1800)


def _keep_digest_trace(record: dict) -> None:
    """把这次归并的原始输出追加到 runtime/l3-digest/<日期>.jsonl。

    task_session 每个任务只保留最后一次，所以不单独留底的话，
    第二天就看不清「昨天它为什么这么判断」了。
    写失败不影响主流程 —— 这是观测材料，不是记忆本身。
    """
    try:
        home = os.environ.get("DSH_HOME") or os.path.expanduser("~")
        out_dir = os.path.join(home, "runtime", "l3-digest")
        os.makedirs(out_dir, exist_ok=True)
        day = time.strftime("%Y-%m-%d", time.localtime())
        path = os.path.join(out_dir, f"{day}.jsonl")
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def _link_quotes(store, l3_id: int, l1_ids) -> None:
    """事件直接连到它引用的原话。

    link() 默认做传递约简，事件→便签→原话已经走得通，这条边会被判多余。
    但下游（复盘素材、召回）想一次取到原话：走两跳既慢，还得把中间那些
    便签一起留着才拿得到。所以这里 force 写进去。
    """
    ids = [int(x) for x in (l1_ids or []) if int(x or 0) > 0]
    if not ids:
        return
    marks = ",".join("?" for _ in ids)
    try:
        rows = store.conn.execute(
            "SELECT DISTINCT l.parent_id AS pid FROM memory_links l "
            "JOIN memory m ON m.id = l.parent_id "
            f"WHERE l.child_id IN ({marks}) AND m.tier = 'L0'", ids).fetchall()
    except Exception:  # noqa: BLE001
        return
    for row in rows:
        store.link(int(l3_id), int(row[0]), "derived_from", "quote", force=True)


def main() -> None:
    _init()
    threading.Thread(target=_weather_loop, name="cmem-weather", daemon=True).start()
    host = os.environ.get("CMEM_HOST", "0.0.0.0")
    port = int(os.environ.get("CMEM_PORT", "8080"))
    # 默认 listen backlog 只有 5。面板每 10 秒轮询、插件每轮 pre_step + turn_end，
    # 加上 scheduler 的 batch/digest，瞬时并发很容易超过 5 —— 超了就是连接被拒，
    # 客户端只看到 "fetch failed"，那一轮 L0 直接丢（今天丢了 32 轮，都是这个）。
    ThreadingHTTPServer.request_queue_size = 128
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"[cmem] listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[cmem] shutting down", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
