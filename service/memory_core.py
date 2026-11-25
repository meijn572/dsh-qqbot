"""companion-memory 核心：SQLite 三路索引（结构化 / BM25 / 向量）+ 融合 + 诚实出口。

设计要点（都有实测依据，见 README）：
1. 中文 BM25 用 bigram 自建分词，不用 SQLite FTS 默认分词（中文会整段当一个词）。
2. 向量只做补充召回。无相关内容时向量也会给出 0.6+ 的假分数，所以
   「只有向量命中」必须有更高的放行门槛，且没有关键词命中时宁可返回空。
3. 分层衰减：L4/L0 永不衰减，L3 90 天、L2 退役、L1 30 天半衰期。
4. 最新输入加权（focus boost）：短句（"嗯"、"想你"）没有语义可检索，
   靠给最新用户输入提高权重把当前话题顶上来，不依赖 embedding。
"""

from __future__ import annotations

import base64
import difflib
import hashlib
import json
import math
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

BM25_K1 = 1.2
BM25_B = 0.75

# 融合权重：精确查找占主导（情感场景里关键词命中的可信度高于向量）
W_BM25 = 0.55
W_VEC = 0.25
W_RECENCY = 0.20

# 诚实出口阈值
MIN_FUSED = 0.30          # 融合分低于此值不返回
MIN_BM25_ABS = 0.5        # BM25 绝对分低于此值视为「没有关键词命中」（滤掉单字噪声）
VEC_ONLY_MIN_COS = 0.55   # 没有任何关键词命中时，向量单独活命所需的余弦下限
CHAR_WEIGHT = 0.5         # 单字词相对 bigram 的权重
TAG_WEIGHT = 1.5          # 标签词在倒排里的权重（换个说法主要靠它）
FOCUS_BOOST = 4.0         # 最新用户输入的额外倍数（合计 5 倍）
BM25_SATURATION = 3.0     # BM25 绝对分 → [0,1) 的饱和常数，不依赖同批最大值

# 难忘度：0–1，换了半衰期。两层的「中性点」不一样：
#   L3   0.5 = 判了个中等（模型的尺子上 0.5 就是中间）
#   L1   没判定时是 NULL，按 0.2 算 —— 碎片本来就是最低那档
# 这样「被某条 L3 吸收」一定比「没人要的碎片」活得久（0.3 的 L3 → 24 天 > 21 天）。
MEMO_UNDECIDED_L1 = 0.2

# 召回之后的「回温」，两层：
#
#   永久层  锚点往前挪一点 —— 想起过的东西没那么生。单次 +0.15，上限 0.70。
#   临时层  4 小时高亮，窗口内新近度取 max(正常值, 0.85) —— 「正在聊这件事」。
#
# 两层必须错开档位：永久上限（0.70）低于窗口值（0.85），低 0.15。
# 早先两层的上限都是 0.85，结果一条记忆被间隔召回两三次后就永久顶到窗口值，
# 「正在聊」和「聊过几次」在排序里变得一模一样，窗口等于白给。
#
# 窗口不会自充能：只有间隔 ≥12h 的召回才算一次「有效回忆」，才会给窗口；
# 窗口只有 4h，所以窗口期内不可能再拿到一次。
RECALL_SPACED_MIN = 12 * 3600   # 间隔不足半天不算一次回忆：什么都不动
RECALL_GAIN_K = 1.6             # 加固幅度 = 1 + K×(1-R)：越接近忘记涨得越多
RECALL_SPAN_MAX_RATIO = 4.0     # 半衰期最多涨到初始值的几倍
RECALL_WINDOW = 4 * 3600        # 临时高亮持续多久
RECALL_WINDOW_VALUE = 0.85      # 窗口内的新近度下限

# L1 过期：新近度掉到这里就标 stale。2^-1.5 ≈ 0.354，
# 也就是「年龄过了自己 1.5 个半衰期」和「新近度低于 0.35」是同一件事。
L1_STALE_RECENCY = 2.0 ** -1.5

# 层默认半衰期（天）。None = 永不衰减。
TIER_HALF_LIFE: dict[str, float | None] = {
    "L4": None,    # 核心记忆：忘不掉的事件
    "L3": 90.0,    # 普通经历
    "L2": None,    # 退役：不再写新数据
    "L1": 10.0,    # 短期记忆：索引只活十天，久了靠 L3
    "L0": None,    # 原话（不参与衰减，主表只做检索源）
}

STOP_CHARS = set("的了是在和就都也吗呢吧啊呀哦嗯么与及或把被给对从向这那我你他她它们个一二三四五")
STOP_WORDS = {"the", "a", "an", "and", "or", "is", "are", "was", "were", "to", "of", "in", "on"}

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_ASCII_WORD = re.compile(r"[a-z0-9_]+")
_TOKEN_SPLIT = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+|[a-z0-9_]+")


# ---------------------------------------------------------------------------
# 分词
# ---------------------------------------------------------------------------

def tokenize(text: str) -> list[tuple[str, float]]:
    """返回 (term, weight) 列表。

    中文段 → bigram（权重 1.0）+ 单字（权重 0.5）；ASCII → 整词（权重 1.0）。
    bigram 的两端都是停用字时丢弃（避免「的了」「们的」这类噪声）。
    """
    if not text:
        return []
    lowered = text.lower()
    out: list[tuple[str, float]] = []
    for match in _TOKEN_SPLIT.finditer(lowered):
        chunk = match.group(0)
        if _ASCII_WORD.fullmatch(chunk):
            if chunk not in STOP_WORDS:
                out.append((chunk, 1.0))
            continue
        # 中文段
        if len(chunk) == 1:
            if chunk not in STOP_CHARS:
                out.append((chunk, CHAR_WEIGHT))
            continue
        for i in range(len(chunk) - 1):
            a, b = chunk[i], chunk[i + 1]
            if a in STOP_CHARS and b in STOP_CHARS:
                continue
            out.append((a + b, 1.0))
        for ch in chunk:
            if ch not in STOP_CHARS:
                out.append((ch, CHAR_WEIGHT))
    return out


def _tf_map(tokens: Iterable[tuple[str, float]]) -> dict[str, float]:
    tf: dict[str, float] = {}
    for term, weight in tokens:
        tf[term] = tf.get(term, 0.0) + weight
    return tf


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

def _norm_for_dedupe(text) -> str:
    """去重用的归一化：去掉标点/空白/常见修饰，只比语义骨架。"""
    import re as _re
    s = str(text or "")
    s = _re.sub(r"<[^>]+>", "", s)
    s = _re.sub(r"[\s，。！？、,.!?;；:：\"'“”‘’（）()\[\]【】…—\-]+", "", s)
    return s


@dataclass
class MemoryInput:
    text: str
    tier: str = "L1"
    summary: str | None = None
    source_ids: Sequence[int] | None = None
    source_status: str = "legacy"
    thread_status: str = "legacy"
    thread_title: str = ""
    thread_aliases: Sequence[str] | None = None
    thread_opened_at: float | None = None
    thread_last_seen_at: float | None = None
    thread_closed_at: float | None = None
    stale_at: float | None = None
    relationship_impact: str = ""
    insight_target: str = ""
    behavior_relevant: int = 0
    emotion_label: str = ""
    segment_ids: Sequence[int] | None = None   # 这条覆盖了哪几批（批号列表）
    mood_actual: str | None = None    # L0：她自己报的实际情绪（[[mood:...]] 前半）
    mood_shown: str | None = None     # L0：她打算怎么表现（后半）
    keywords: Sequence[str] | None = None   # L1 索引的名词/专名，进倒排权重 1.5
    emotion_valence: float | None = None
    emotion_arousal: float | None = None
    ask_him: str = ""
    source_activity_id: int | None = None
    memorability: float | None = None   # None = 没判定过（L1 按底 0.2 算半衰期）
    dominant: str = ""
    last_recalled_at: float | None = None
    anchor_at: float | None = None
    active_until: float | None = None
    recall_count: int = 0
    stability_days: float | None = None
    confidence: float | None = None
    expires_at: float | None = None
    l2_status: str = ""
    promoted_to: int | None = None
    tags: Sequence[str] | None = None
    ts: float | None = None
    half_life_days: float | None = field(default=None)
    vec: Sequence[float] | None = None
    vec_model: str | None = None
    user_id: str = ""       # 谁说的（QQ 号），空 = 主人/系统
    scope: str = "global"   # private:<qq> | group:<gid> | global
    nickname: str = ""      # 这个 QQ 的昵称。之前完全没传，profiles.name 一直是空的


@dataclass
class Hit:
    id: int
    tier: str
    text: str
    summary: str | None
    ts: float
    score: float
    bm25: float
    vec: float
    recency: float
    tags: list[str]
    # L3 的标题。不是检索依据，是给她指认用的把手 ——
    # 拿到标题就能 read_event(title=…) 精确取原话。
    title: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tier": self.tier,
            "text": self.text,
            "summary": self.summary,
            "ts": self.ts,
            "score": round(self.score, 4),
            "components": {
                "bm25": round(self.bm25, 4),
                "vec": round(self.vec, 4),
                "recency": round(self.recency, 4),
            },
            "tags": self.tags,
            "title": self.title,
        }


# ---------------------------------------------------------------------------
# 存储
# ---------------------------------------------------------------------------

# 注入事件 / 系统消息用的假昵称，一律不当作真人昵称入库。
_NON_PERSON_NICKS = {"", "系统", "系统消息", "System", "system", "SYSTEM"}


def _norm_title(text: str) -> str:
    s = str(text or "").lower().strip()
    return re.sub(r"[\s\W_]+", "", s, flags=re.UNICODE)


def _title_score(query: str, title: str) -> float:
    q, t = _norm_title(query), _norm_title(title)
    if not q or not t:
        return 0.0
    if q == t:
        return 1.0
    if q in t or t in q:
        return 0.9
    return float(difflib.SequenceMatcher(None, q, t).ratio())


_BOND_DATE = re.compile(r"^-\s*\d{4}-\d{2}-\d{2}\s+")


def _clamp_memo(value) -> float | None:
    """难忘度：None 就是「没判定过」，不要偷偷变成 0.5。"""
    if value is None:
        return None
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return None


def _memo_or_default(tier: str, value) -> float:
    """算半衰期时用的难忘度：没判定时按各层的底算。

    L1 的底是 0.2（碎片），L3 的底是 0.5（它那把尺子的中间）。
    """
    memo = _clamp_memo(value)
    if memo is not None:
        return memo
    return MEMO_UNDECIDED_L1 if str(tier).upper() == "L1" else 0.5


def _bond_key(line: str) -> str:
    """去重用的键：剥掉「- 2026-11-17 」这个日期前缀。

    同一条约定隔几天又被提一次，日期不同但说的是同一件事 ——
    带着日期比就永远比不重，bond 会一条条堆起来。
    """
    return _BOND_DATE.sub("- ", str(line or "").strip()).strip()


class MemoryStore:
    def __init__(self, db_path: str | Path, schema_path: str | Path | None = None):
        self.path = str(db_path)
        self._schema_path = Path(schema_path) if schema_path else Path(__file__).with_name("schema.sql")
        # 每个线程一个连接。sqlite3 的连接对象不是线程安全的：共享一个连接、
        # 只在写操作加锁，实测读+写并发会炸出 308 次错误（TypeError /
        # InterfaceError / IntegrityError 各种都有）。WAL 模式本来就支持
        # 多读 + 单写，前提是每线程用自己的连接。
        self._local = threading.local()
        # 缓存跨线程共享，读写都过这把锁
        self._cache_lock = threading.RLock()
        self._vec_cache: tuple[np.ndarray, np.ndarray] | None = None
        self._light_cache: dict[int, tuple] | None = None

        conn = self._get_conn()
        conn.executescript(self._schema_path.read_text(encoding="utf-8"))
        conn.commit()

        # ---------- 迁移：多用户隔离字段（2026-10-26）----------
        # memory.user_id  谁说的（QQ 号）
        # memory.scope    private:<qq> | group:<gid> | global
        # emotion_log.target_user / target_group  情绪对谁/对哪个群
        self._migrate_multi_user()

    def _migrate_multi_user(self) -> None:
        """幂等地给老库补多用户隔离字段。"""
        def cols(table: str) -> set:
            try:
                return {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()}
            except Exception:
                return set()

        mem_cols = cols("memory")
        if "user_id" not in mem_cols:
            try:
                self.conn.execute("ALTER TABLE memory ADD COLUMN user_id TEXT DEFAULT ''")
            except Exception:
                pass
        if "scope" not in mem_cols:
            try:
                self.conn.execute("ALTER TABLE memory ADD COLUMN scope TEXT DEFAULT 'global'")
            except Exception:
                pass
        if "source_status" not in mem_cols:
            try:
                self.conn.execute("ALTER TABLE memory ADD COLUMN source_status TEXT NOT NULL DEFAULT 'legacy'")
            except Exception:
                pass
        for col, decl in (
            ("thread_status", "TEXT NOT NULL DEFAULT 'legacy'"),
            ("thread_title", "TEXT DEFAULT ''"),
            ("thread_aliases", "TEXT DEFAULT '[]'"),
            ("thread_opened_at", "REAL DEFAULT NULL"),
            ("thread_last_seen_at", "REAL DEFAULT NULL"),
            ("thread_closed_at", "REAL DEFAULT NULL"),
            ("stale_at", "REAL DEFAULT NULL"),
            ("relationship_impact", "TEXT DEFAULT ''"),
            ("confidence", "REAL DEFAULT NULL"),
            ("expires_at", "REAL DEFAULT NULL"),
            ("l2_status", "TEXT DEFAULT ''"),
            ("promoted_to", "INTEGER DEFAULT NULL"),
            # 这一轮她报的身体变动（[[state:...]]）：原文 + 折算后的前后值。
            # 放 L0 行上而不是单独一张表 —— 面板要看的是「那句话当时把身体
            # 推到哪儿」，脱离那一轮就没有意义了。
            ("body_text", "TEXT DEFAULT ''"),
            ("body_delta", "TEXT DEFAULT ''"),
        ):
            if col not in mem_cols:
                try:
                    self.conn.execute(f"ALTER TABLE memory ADD COLUMN {col} {decl}")
                except Exception:
                    pass

        # profiles.manual_profile：你手编的画像。
        # 自动累积的 profile 每抽到 L2 就变，不能进系统提示词；手编这份才行。
        prof_cols = cols("profiles")
        if "manual_profile" not in prof_cols:
            try:
                self.conn.execute("ALTER TABLE profiles ADD COLUMN manual_profile TEXT DEFAULT ''")
            except Exception:
                pass

        # ---------- 迁移：补齐「代码在用但 schema 没写」的旧列 ----------
        # 线上老库可能有历史手工 ALTER 的列；这里只补仍然需要的。
        # self_image / identity 已废弃，不再补。
        for table, specs in [
            ("persona", [("user_profile", "TEXT DEFAULT ''")]),
            ("state", [("game_score", "INTEGER DEFAULT 0"),
                       ("game_plays", "INTEGER DEFAULT 0"),
                       ("chat_since_wake", "INTEGER DEFAULT 0"),
                       ("interaction_count", "REAL DEFAULT 0"),
                       ("activity_ts", "REAL DEFAULT 0"),
                       # 精神头：她自己填的四档，衰减很快（半衰 4 分钟）。
                       # 和 fatigue 分开两条轴 —— 兴奋压不住账本，只是盖住。
                       ("wake", "REAL DEFAULT 0.5"),
                       ("wake_ts", "REAL DEFAULT 0")]),
            ("activity_log", [("thought", "TEXT DEFAULT ''"),
                              ("summary", "TEXT DEFAULT ''"),
                              ("insight", "TEXT DEFAULT ''"),
                              ("insight_kind", "TEXT DEFAULT ''"),
                              ("l3_id", "INTEGER"),
                              ("shared", "INTEGER DEFAULT 0"),
                              ("shared_at", "REAL DEFAULT NULL")]),
            ("memory", [
                        ("source_activity_id", "INTEGER"),
                        ("memorability", "REAL DEFAULT 0.5"),
                        ("dominant", "TEXT DEFAULT ''"),
                        ("last_recalled_at", "REAL"),
                        # 记忆锚点：新近度从它起算。召回时只把它往前挪一点，
                        # 不重置成「现在」——否则想起了旧事就等于旧事变新。
                        ("anchor_at", "REAL"),
        ("keywords", "TEXT DEFAULT '[]'"),
                        # 这条便签对应的整批原话（提取时那一批的全部 L0 id）。
                        # source_ids 只记模型引用过的；这个记整段，
                        # 目的是让「同一场里没被引用的那几句」也找得回来。
                        ("segment_ids", "TEXT DEFAULT '[]'"),
                        ("active_until", "REAL"),
                        ("recall_count", "INTEGER DEFAULT 0"),
                        ("stability_days", "REAL"),
                        ("lifecycle_reviewed_at", "REAL"),
                        ("status_reason", "TEXT DEFAULT ''"),
                        ("merged_into", "INTEGER"),
                        # 情绪跟着 L1 走：抽取时整批写，不再只挑一条进 emotion_log
                        ("emotion_label", "TEXT DEFAULT ''"),
                        ("emotion_valence", "REAL"),
                        ("emotion_arousal", "REAL"),
                        # 这段留下的未完成：想自己弄明白的 / 想问他的
                                    ("ask_him", "TEXT DEFAULT ''"),
                                    # 这句问出去的时间。非空就不再注入 ——
                                    # 没有它的时候同一句会在之后每条消息里重复好几天
                                    ("asked_at", "REAL DEFAULT NULL"),
                                    # insight_kind 的替代：me / us / none
                        ("insight_target", "TEXT DEFAULT ''"),
        ("behavior_relevant", "INTEGER DEFAULT 0")]),
            ("diary", [("changes", "TEXT DEFAULT ''"),
                       ("open_questions", "TEXT DEFAULT ''"),
                       ("tasks", "TEXT DEFAULT ''"),
                       ("relationship", "TEXT DEFAULT ''")]),
            ("slang", [("meaning", "TEXT DEFAULT ''"),
                       ("example", "TEXT DEFAULT ''"),
                       ("source", "TEXT DEFAULT 'chat'"),
                       ("memory_id", "INTEGER")]),
        ]:
            have = cols(table)
            if not have:
                continue          # 表还不存在（老版本库），schema 建完再看
            for col, decl in specs:
                if col in have:
                    continue
                try:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                except Exception:
                    pass

        # 索引：按 scope 查是最热的路径
        for idx, table, col in [
            ("idx_memory_scope", "memory", "scope"),
            ("idx_memory_user", "memory", "user_id"),
        ]:
            try:
                self.conn.execute(f"CREATE INDEX IF NOT EXISTS {idx} ON {table}({col})")
            except Exception:
                pass

        try:
            self.conn.commit()
        except Exception:
            pass

    def _get_conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            # 写冲突时等待而不是立刻抛 "database is locked"
            conn.execute("PRAGMA busy_timeout = 10000")
            conn.execute("PRAGMA journal_mode = WAL")
            self._local.conn = conn
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        """当前线程的连接。所有 `self.conn.execute(...)` 都自动走到这里。"""
        return self._get_conn()

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    def _invalidate_caches(self) -> None:
        with self._cache_lock:
            self._vec_cache = None
            self._light_cache = None

    # -- 写入 ---------------------------------------------------------------


    def list_memories(self, tier: str | None = None, q: str = "", limit: int = 100,
                      offset: int = 0) -> dict:
        """管理用：列出记忆（按时间倒序），带 tier 过滤和关键词搜索。"""
        sql = ("SELECT id, tier, text, summary, tags, source_ids, source_status, "
               "thread_status, thread_title, thread_aliases, thread_opened_at, thread_last_seen_at, thread_closed_at, "
               "stale_at, relationship_impact, insight_target, behavior_relevant, "
               "emotion_label, mood_actual, mood_shown, body_text, body_delta, "
               "emotion_valence, emotion_arousal, ask_him, "
               "source_activity_id, "
               "memorability, dominant, last_recalled_at, active_until, recall_count, stability_days, "
               "confidence, expires_at, l2_status, promoted_to, ts, half_life_days FROM memory")
        conds = []
        args: list = []
        if tier and tier != "all":
            conds.append("tier = ?")
            args.append(tier)
        if q:
            conds.append("(text LIKE ? OR summary LIKE ?)")
            args.extend([f"%{q}%", f"%{q}%"])
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        total = self.conn.execute(
            "SELECT COUNT(*) FROM memory" + ((" WHERE " + " AND ".join(conds)) if conds else ""),
            args,
        ).fetchone()[0]
        sql += " ORDER BY ts DESC LIMIT ? OFFSET ?"
        rows = self.conn.execute(sql, [*args, max(1, min(int(limit), 500)), max(0, int(offset))]).fetchall()
        items = []
        for r in rows:
            try:
                tags = json.loads(r["tags"] or "[]")
            except Exception:
                tags = []
            items.append({
                "id": int(r["id"]),
                "tier": r["tier"],
                "text": r["text"],
                "summary": r["summary"],
                "tags": tags,
                "source_ids": json.loads(r["source_ids"] or "[]"),
                "source_status": r["source_status"],
                "thread_status": r["thread_status"],
                "thread_title": r["thread_title"],
                "thread_aliases": json.loads(r["thread_aliases"] or "[]"),
                "thread_opened_at": float(r["thread_opened_at"]) if r["thread_opened_at"] else None,
                "thread_last_seen_at": float(r["thread_last_seen_at"]) if r["thread_last_seen_at"] else None,
                "thread_closed_at": float(r["thread_closed_at"]) if r["thread_closed_at"] else None,
                "stale_at": float(r["stale_at"]) if r["stale_at"] else None,
                "relationship_impact": str(r["relationship_impact"] or ""),
                "insight_target": str(r["insight_target"] or ""),
            "behavior_relevant": int(r["behavior_relevant"] or 0),
                "emotion_label": str(r["emotion_label"] or ""),
                # 她自己每轮报的情绪（只有 L0 有）。
                # emotion_label 是 L1 抽的标签，这两个是当场写的 —— 面板要分开显示。
                "mood_actual": str(r["mood_actual"] or ""),
                "mood_shown": str(r["mood_shown"] or ""),
                # 这一轮的身体变动（只有 L0 有）：原文 + 折算后的前后值
                "body_text": str(r["body_text"] or ""),
                "body_delta": str(r["body_delta"] or ""),
                "emotion_valence": float(r["emotion_valence"]) if r["emotion_valence"] is not None else None,
                "emotion_arousal": float(r["emotion_arousal"]) if r["emotion_arousal"] is not None else None,
                "ask_him": str(r["ask_him"] or ""),
                "source_activity_id": int(r["source_activity_id"]) if r["source_activity_id"] else None,
                "memorability": float(r["memorability"] or 0.5),
                "dominant": str(r["dominant"] or ""),
                "last_recalled_at": float(r["last_recalled_at"]) if r["last_recalled_at"] else None,
                "active_until": float(r["active_until"]) if r["active_until"] else None,
                "recall_count": int(r["recall_count"] or 0),
                "stability_days": float(r["stability_days"]) if r["stability_days"] is not None else None,
                "confidence": float(r["confidence"]) if r["confidence"] is not None else None,
                "expires_at": float(r["expires_at"]) if r["expires_at"] is not None else None,
                "l2_status": str(r["l2_status"] or ""),
                "promoted_to": int(r["promoted_to"]) if r["promoted_to"] else None,
                "ts": float(r["ts"] or 0),
                "half_life_days": r["half_life_days"],
            })
        counts = {row["tier"]: int(row["n"]) for row in self.conn.execute(
            "SELECT tier, COUNT(*) AS n FROM memory GROUP BY tier").fetchall()}
        return {"total": int(total), "counts": counts, "items": items}

    def update_memory_text(self, mem_id: int, text: str) -> dict:
        """手动修改一条记忆的正文。

        2026-11-26 放开：原来只允许 L3（面板上只有它带编辑入口）。
        但 L0 原话记错了也该能改，L4 核心写偏了更该能改 ——
        不给的话它们就是只有直接动数据库才能碰的黑洞。

        只动正文，不碰标签/时间/状态/感悟：
        那些是"这条记忆是怎么来的"的元信息，改了会把证据链弄断。
        """
        body = str(text or "").strip()
        if not body:
            return {"ok": False, "error": "text required"}
        row = self.conn.execute(
            "SELECT tier FROM memory WHERE id=?", (int(mem_id),)
        ).fetchone()
        if row is None:
            return {"ok": False, "error": "not found"}
        tier = str(row["tier"])
        if tier == "L3":
            # L3 的 summary 和 text 是同一份（检索和展示都靠它）
            self.conn.execute(
                "UPDATE memory SET summary=?, text=?, updated_at=? WHERE id=?",
                (body[:4000], body[:4000], time.time(), int(mem_id)),
            )
        else:
            self.conn.execute(
                "UPDATE memory SET text=?, updated_at=? WHERE id=?",
                (body[:4000], time.time(), int(mem_id)),
            )
        # 正文改了倒排就得重建 —— 不重建的话这条从此按词搜不到（2026-11-20 查到
        # 60 条 L3 索引落后于正文，全是重写后没重建造成的）
        self._reindex(int(mem_id))
        self.conn.commit()
        self._invalidate_caches()
        return {"ok": True, "id": int(mem_id), "tier": tier, "text": body[:4000]}

    def add(self, item: MemoryInput) -> int:
        # 幂等：同 tier 里已有同义文本（忽略标点/空白）就复用，不重复存
        _norm = _norm_for_dedupe(item.text)
        if _norm:
            for _mid, _txt in self.conn.execute(
                "SELECT id, text FROM memory WHERE tier=?", (item.tier,)
            ).fetchall():
                if _norm_for_dedupe(_txt) == _norm:
                    return int(_mid)
        self._invalidate_caches()
        now = time.time()
        ts = float(item.ts if item.ts is not None else now)
        half = item.half_life_days if item.half_life_days is not None else TIER_HALF_LIFE.get(item.tier, 30.0)
        vec_blob, vec_dim = _pack_vec(item.vec)
        cur = self.conn.execute(
            """
            INSERT INTO memory
              (tier, text, summary, source_ids, source_status,
               thread_status, thread_title, thread_aliases,
               thread_opened_at, thread_last_seen_at, thread_closed_at,
               stale_at,
               relationship_impact,
               insight_target, behavior_relevant, source_activity_id,
               emotion_label, mood_actual, mood_shown,
               keywords, emotion_valence, emotion_arousal,
               ask_him,
               memorability, dominant, last_recalled_at, anchor_at, active_until,
               recall_count, stability_days,
               confidence, expires_at, l2_status, promoted_to,
               tags, ts, half_life_days, segment_ids,
               vec, vec_dim, vec_model, created_at, updated_at, user_id, scope)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                item.tier,
                item.text,
                item.summary,
                json.dumps(list(item.source_ids or []), ensure_ascii=False),
                str(item.source_status or "legacy")[:20],
                str(item.thread_status or "legacy")[:20],
                str(item.thread_title or "")[:120],
                json.dumps(list(item.thread_aliases or []), ensure_ascii=False),
                item.thread_opened_at,
                item.thread_last_seen_at,
                item.thread_closed_at,
                item.stale_at,
                str(item.relationship_impact or "")[:2000],
                str(item.insight_target or "")[:20],
                int(item.behavior_relevant or 0),
                item.source_activity_id,
                str(item.emotion_label or "")[:40],
                (str(item.mood_actual)[:200] if item.mood_actual else None),
                (str(item.mood_shown)[:200] if item.mood_shown else None),
                json.dumps(list(item.keywords or []), ensure_ascii=False),
                item.emotion_valence,
                item.emotion_arousal,
                str(item.ask_him or "")[:500],
                _clamp_memo(item.memorability),
                str(item.dominant or "")[:40],
                item.last_recalled_at,
                item.anchor_at,
                item.active_until,
                int(item.recall_count or 0),
                item.stability_days if item.stability_days is not None else (
                    (TIER_HALF_LIFE.get(item.tier) or 0) *
                    (0.5 + _memo_or_default(item.tier, item.memorability)) *
                    (2.0 if item.tier == "L3" and str(item.thread_status or "") == "open" else 1.0)
                    if item.tier in ("L1", "L3") else None
                ),
                item.confidence,
                item.expires_at,
                str(item.l2_status or ""),
                item.promoted_to,
                json.dumps(list(item.tags or []), ensure_ascii=False),
                ts,
                half,
                # 批号列表：这条记录覆盖了哪几批。归并时算好传进来；
                # 其它调用方不传就是空列表。
                json.dumps(list(item.segment_ids or []), ensure_ascii=False),
                vec_blob,
                vec_dim,
                item.vec_model,
                now,
                now,
                item.user_id,
                item.scope,
            ),
        )
        mem_id = int(cur.lastrowid)
        self._index_terms(mem_id, item.text, item.summary, item.tags, item.keywords)
        self.conn.commit()

        # ---- 系统来源（唤醒/自我反省）的 user_id 是 0，不该占一个人的位置 ----
        if not self._normalize_user(item.user_id):
            item.user_id = ""
            item.scope = "global"

        # ---- 多用户画像：把「关于某个人的事实」顺手写进 profiles ----
        try:
            self._touch_profile(item)
        except Exception:
            pass

        return mem_id

    @staticmethod
    def _normalize_user(uid: str) -> str:
        """合法 QQ 号才算「某个人」。其余一律当系统来源（空串 + global）。

        唤醒脚本 proactive-inject.sh 注入系统提醒时用的是 user_id=0，
        之前被原样收下，于是 profiles 里长出一个 user_id='0' name='系统' 的
        假用户，还会出现在「其他用户画像」里。真正的 QQ 号至少 5 位数字。
        """
        u = str(uid or "").strip()
        if u.isdigit() and len(u) >= 5:
            return u
        return ""

    def _touch_profile(self, item) -> None:
        """从一条记忆里提取「这个人是谁」，更新 profiles 表。

        - L2 已退役，不再追加到 profile 字段
        - 其他层只涨 msg_count
        """
        uid = self._normalize_user(getattr(item, "user_id", ""))
        scope = str(getattr(item, "scope", "") or "global")
        if not uid:
            return
        if not (scope.startswith("private:") or scope.startswith("group:")):
            return

        tier = str(getattr(item, "tier", "") or "").upper()
        text = str(getattr(item, "text", "") or "").strip()
        if not text:
            return

        add_text = ""

        # 顺手把昵称落库：不然 profiles.name 永远是空，群聊里只能显示「QQ 123456」，
        # 跟消息里的 nickname 对不上，她会把人认错。
        nick = str(getattr(item, "nickname", "") or "").strip()
        # QQ 有时不给昵称，直接把号码当昵称发下来。这种"昵称"没有信息量，
        # 存进去还会把群聊里学到的好名字覆盖掉（profile_upsert 的 name 是非空即覆盖）。
        # 「系统」这类是注入事件的假昵称，不是真人；存进去会把真实昵称覆盖掉
        # （profile_upsert 的 name 是非空即覆盖）。2026-10-27 线上实测：owner 的
        # profiles.name 被写成了「系统」。
        if nick in _NON_PERSON_NICKS or nick == uid:
            nick = ""

        row = self.conn.execute("SELECT profile FROM profiles WHERE user_id=?", (uid,)).fetchone()
        cur_profile = str(row["profile"] or "") if row else ""
        lines = [x.strip() for x in cur_profile.split(chr(10)) if x.strip()]
        if add_text:
            dup = any(
                add_text in x or x in add_text
                or _norm_for_dedupe(add_text) == _norm_for_dedupe(x)
                for x in lines
            )
            if not dup:
                lines.append(add_text)
        new_profile = chr(10).join(lines[-20:])

        self.profile_upsert(uid, name=nick, profile=new_profile)

    def update_vec(self, mem_id: int, vec: Sequence[float], model: str | None = None) -> None:
        self._invalidate_caches()
        blob, dim = _pack_vec(vec)
        self.conn.execute(
            "UPDATE memory SET vec=?, vec_dim=?, vec_model=?, updated_at=? WHERE id=?",
            (blob, dim, model, time.time(), mem_id),
        )
        self.conn.commit()

    def note_recall(self, mem_ids: Sequence[int], now: float | None = None) -> int:
        """记录一次「被放进上下文」：按新鲜度加固半衰期。

            闸门   距上次有效回忆 ≥12h 才算一次。只有这一处看时间 ——
                   新鲜度是我们自己抬上去的，拿它当闸门会自己给自己开门。
            加固   半衰期 ×= 1 + 1.6×(1-R)。R 越低（越接近忘记）涨得越多；
                   刚想起过 R≈0.99，涨约 1.00 倍，等于不动。
            上限   涨到初始半衰期的 4 倍为止；已经超过的不往回缩。
            高亮   给 4 小时窗口，期间新近度不低于 0.85。

        加固本身就抬高新近度（R = 2^(-年龄/半衰期)，半衰期涨 R 就涨），
        所以不需要另设「永久层」去挪锚点 —— 那是同一件事做了两遍，
        而且锚点往前挪会和半衰期增长打架（半衰期越大，要求的锚点越早）。
        """
        now = float(now if now is not None else time.time())
        ids = [int(x) for x in dict.fromkeys(mem_ids or []) if int(x or 0) > 0]
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT id,tier,ts,half_life_days,last_recalled_at,recall_count,"
            f"stability_days,memorability,thread_status FROM memory WHERE id IN ({marks})",
            ids,
        ).fetchall()
        changed = 0
        for row in rows:
            tier = str(row["tier"])
            if tier not in ("L1", "L3"):
                continue
            last = float(row["last_recalled_at"] or 0)
            created = float(row["ts"] or 0)
            elapsed = now - (last or created)
            if last and elapsed < RECALL_SPACED_MIN:
                continue
            span_days = float(row["stability_days"] or row["half_life_days"] or 30.0)
            if span_days <= 0:
                span_days = 30.0
            age_days = max(0.0, (now - created) / 86400.0)
            r_old = 2.0 ** (-age_days / span_days)

            base_span = float(TIER_HALF_LIFE.get(tier) or row["half_life_days"] or 30.0)
            base_span *= 0.5 + _memo_or_default(tier, row["memorability"])
            if tier == "L3" and str(row["thread_status"] or "") == "open":
                base_span *= 2.0
            span_new = min(span_days * (1.0 + RECALL_GAIN_K * (1.0 - r_old)),
                           max(span_days, base_span * RECALL_SPAN_MAX_RATIO))
            self.conn.execute(
                "UPDATE memory SET last_recalled_at=?, active_until=?, "
                "recall_count=?, stability_days=? WHERE id=?",
                (now, now + RECALL_WINDOW,
                 int(row["recall_count"] or 0) + 1, span_new, int(row["id"])),
            )
            changed += 1
        if changed:
            self.conn.commit()
            self._invalidate_caches()
        return changed

    def inherit_memorability(self, mem_ids: Sequence[int], memo,
                             now: float | None = None) -> int:
        """被 L3 事件吸收的 L1，继承那条事件的难忘度。只升不降。

        为什么是继承而不是自己判：一条便签只看得到一段对话，它判断不了
        「这件事后来还记不记得住」；L3 是在事件层面判的，那个数才靠谱。

        L1 没判定过（NULL）按 0.2 的底起算，所以哪怕事件只给了 0.3，
        这条便签也会比「没人要的碎片」活得久一点（24 天 vs 21 天）。
        """
        memo = _clamp_memo(memo)
        if memo is None or not mem_ids:
            return 0
        ids = [int(x) for x in dict.fromkeys(mem_ids or []) if int(x or 0) > 0]
        if not ids:
            return 0
        base = float(TIER_HALF_LIFE.get("L1") or 30.0)
        want = base * (0.5 + memo)
        marks = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT id,tier,memorability,stability_days,recall_count "
            f"FROM memory WHERE id IN ({marks})", ids).fetchall()
        changed = 0
        for row in rows:
            if str(row["tier"]) != "L1":
                continue
            cur = _clamp_memo(row["memorability"])
            if cur is not None and memo <= cur:
                continue      # 只升不降：已经被更难忘的事件定过
            span = max(float(row["stability_days"] or 0.0), want)
            self.conn.execute(
                "UPDATE memory SET memorability=?, stability_days=? WHERE id=?",
                (memo, span, int(row["id"])),
            )
            changed += 1
        if changed:
            self.conn.commit()
            self._invalidate_caches()
        return changed

    def mark_lifecycle(self, l1_days: float = 30.0, thread_days: float = 7.0) -> dict:
        """只打标记，不删除。

        L1：新近度掉到 2^-1.5（约 0.35）就标 stale_at，默认检索不再召回。
            也就是年龄过了自己半个半衰期以后再一半 —— 判据和新近度同源，
            不再按固定 30 天硬切：没被吸收的碎片 21 天半衰期 → 31 天过期，
            被难忘事件吸收的 36 天 → 54 天，被反复加固的能到 126 天。
            窗口内的条目新近度是 0.85，天然不会在这一步被误杀。
        L3：open 超过 thread_days 没续写，标 dormant。
        """
        now = time.time()
        # 归并游标：便签要被 L3 归并过才允许过期。
        # 某天归并失败（模型超时、输出截断）时游标不动，那天的便签就留着，
        # 不会出现「还没进长期记忆就被忘掉」。游标为 0（从没跑过）则一条都不标。
        try:
            cursor = float(self.meta_get_float("l3_digest_at", 0.0))
        except Exception:  # noqa: BLE001
            cursor = 0.0
        stale = 0
        rows = self.conn.execute(
            "SELECT id, ts, half_life_days, stability_days, active_until "
            "FROM memory WHERE tier='L1' AND stale_at IS NULL").fetchall()
        doomed: list[int] = []
        for row in rows:
            if cursor and float(row["ts"] or 0) > cursor:
                continue      # 归并还没扫到它，先留着
            span = float(row["stability_days"] or row["half_life_days"]
                         or l1_days or 30.0)
            if span <= 0:
                span = float(l1_days or 30.0)
            rec = _recency(row["ts"], row["half_life_days"], now,
                           stability_days=span, active_until=row["active_until"])
            if rec < L1_STALE_RECENCY:
                doomed.append(int(row["id"]))
        if doomed:
            marks = ",".join("?" for _ in doomed)
            cur = self.conn.execute(
                f"UPDATE memory SET stale_at=? WHERE id IN ({marks})",
                (now, *doomed),
            )
            stale = int(cur.rowcount or 0)
        # L3 的 dormant 状态不再在这里按时间机械标。
        #
        # 原来：open 超过 thread_days（7 天）没续写就标 dormant。
        # 问题：模型每天归并时会重判一次（server._l3_digest 里调 _lifecycle_review），
        # 两套规则打架 —— 机械规则把还在进行的长线话题误标成 dormant
        # （「一月开题」这种显然没结束），模型再 reopen，状态来回翻。
        #
        # 现在 L3 状态只由模型判断。L1 的 stale 判定留着 ——
        # 那是纯衰减（新近度掉到阈值就过期），没有模型参与，机械规则是对的。
        self.conn.commit()
        if stale:
            self._invalidate_caches()
        return {"stale": stale, "dormant": 0}

    def l2_expire(self) -> int:
        cur = self.conn.execute(
            "UPDATE memory SET l2_status='expired' "
            "WHERE tier='L2' AND l2_status='hypothesis' "
            "AND expires_at IS NOT NULL AND expires_at <= ?",
            (time.time(),),
        )
        self.conn.commit()
        return int(cur.rowcount or 0)

    def open_threads(self, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id,tier,text,summary,thread_title,thread_aliases,thread_status,"
            "thread_opened_at,thread_last_seen_at,thread_closed_at,source_ids,insight_target,behavior_relevant "
            "FROM memory WHERE tier='L3' AND thread_status='open' "
            "AND (merged_into IS NULL OR merged_into=0) "
            "ORDER BY thread_last_seen_at DESC, id DESC LIMIT ?",
            (max(1, min(int(limit), 30)),),
        ).fetchall()
        out = []
        for r in rows:
            out.append({
                "id": int(r["id"]),
                "text": r["text"],
                "summary": r["summary"] or r["text"],
                "title": r["thread_title"] or (str(r["text"]).splitlines()[0][:60] if r["text"] else ""),
                "aliases": json.loads(r["thread_aliases"] or "[]"),
                "status": r["thread_status"],
                "opened_at": float(r["thread_opened_at"] or 0),
                "last_seen_at": float(r["thread_last_seen_at"] or 0),
                "closed_at": float(r["thread_closed_at"] or 0),
                "source_ids": json.loads(r["source_ids"] or "[]"),
            })
        return out

    def thread_candidates(self, query: str = "", open_limit: int = 10,
                          recall_limit: int = 8) -> list[dict]:
        """提取时候选：全部 open（按上限）+ 召回的其他状态 L3。"""
        open_items = self.open_threads(max(open_limit, 10))
        out = []
        seen = set()
        for item in open_items[:max(1, int(open_limit))]:
            out.append(item)
            seen.add(int(item["id"]))
        if query:
            try:
                hits = self.search(query, tiers=["L3"], top_k=max(1, int(recall_limit)),
                                   log=False)
            except Exception:
                hits = []
            ids = [int(h.id) for h in hits if int(h.id) not in seen]
            if ids:
                marks = ",".join("?" for _ in ids)
                rows = self.conn.execute(
                    f"SELECT id,text,summary,thread_title,thread_aliases,thread_status,"
                    f"thread_opened_at,thread_last_seen_at,thread_closed_at,source_ids,insight_target,behavior_relevant "
                    f"FROM memory WHERE id IN ({marks}) AND tier='L3' "
                    f"AND (merged_into IS NULL OR merged_into=0)",
                    ids,
                ).fetchall()
                for r in rows:
                    if int(r["id"]) in seen:
                        continue
                    seen.add(int(r["id"]))
                    out.append({
                        "id": int(r["id"]),
                        "text": r["text"],
                        "summary": r["summary"] or r["text"],
                        "title": r["thread_title"] or (str(r["text"]).splitlines()[0][:60] if r["text"] else ""),
                        "aliases": json.loads(r["thread_aliases"] or "[]"),
                        "status": r["thread_status"],
                        "opened_at": float(r["thread_opened_at"] or 0),
                        "last_seen_at": float(r["thread_last_seen_at"] or 0),
                        "closed_at": float(r["thread_closed_at"] or 0),
                        "source_ids": json.loads(r["source_ids"] or "[]"),
                                    })
        return out

    def lifecycle_candidates(self, limit: int = 20) -> list[dict]:
        now = time.time()
        rows = self.conn.execute(
            "SELECT id,text,summary,thread_title,thread_status,thread_opened_at,"
            "thread_last_seen_at,thread_closed_at FROM memory "
            "WHERE tier='L3' AND thread_status IN ('open','dormant') "
            "AND (merged_into IS NULL OR merged_into=0) "
            "ORDER BY thread_last_seen_at ASC, id ASC LIMIT ?",
            (max(1, min(int(limit), 50)),),
        ).fetchall()
        out = []
        for r in rows:
            last = float(r["thread_last_seen_at"] or r["thread_opened_at"] or 0)
            out.append({
                "id": int(r["id"]),
                "title": r["thread_title"] or (str(r["text"]).splitlines()[0][:60] if r["text"] else ""),
                "summary": r["summary"] or r["text"],
                "status": r["thread_status"],
                "opened_at": float(r["thread_opened_at"] or 0),
                "last_seen_at": last,
                "silence_days": round(max(0.0, (now - last) / 86400.0), 1) if last else 9999,
            })
        return out
        q = str(query or "").strip()
        if not q:
            return None
        items = threads if threads is not None else self.open_threads(8)
        best, best_score = None, 0.0
        for item in items:
            names = [str(item.get("title") or "")] + [str(a) for a in (item.get("aliases") or [])]
            score = max((_title_score(q, name) for name in names), default=0.0)
            if score > best_score:
                best, best_score = item, score
        return best if best_score >= 0.6 else None

    def resolve_thread(self, query: str, threads: list[dict] | None = None) -> dict | None:
        q = str(query or "").strip()
        if not q:
            return None
        items = threads if threads is not None else self.find_threads(q, 8)
        best, best_score = None, 0.0
        for item in items:
            names = [str(item.get("title") or "")] + [str(a) for a in (item.get("aliases") or [])]
            score = max((_title_score(q, name) for name in names), default=0.0)
            if score > best_score:
                best, best_score = item, score
        return best if best_score >= 0.6 else None

    def find_threads(self, query: str, limit: int = 8) -> list[dict]:
        q = str(query or "").strip()
        if not q:
            return []
        rows = self.conn.execute(
            "SELECT id,text,summary,thread_title,thread_aliases,thread_status,"
            "thread_last_seen_at,source_ids FROM memory "
            "WHERE tier='L3' AND thread_status IN ('open','closed','standalone','dormant') "
            "AND (merged_into IS NULL OR merged_into=0) "
            "ORDER BY CASE thread_status WHEN 'open' THEN 0 ELSE 1 END, "
            "thread_last_seen_at DESC LIMIT 200"
        ).fetchall()
        scored = []
        for r in rows:
            names = [r["thread_title"] or ""]
            try:
                names += [str(x) for x in json.loads(r["thread_aliases"] or "[]")]
            except Exception:  # noqa: BLE001
                pass
            score = max((_title_score(q, name) for name in names), default=0.0)
            if score >= 0.45:
                scored.append((score, r))
        scored.sort(key=lambda x: (-x[0], 0 if x[1]["thread_status"] == "open" else 1,
                                   -float(x[1]["thread_last_seen_at"] or 0)))
        out = []
        for _, r in scored[:max(1, min(int(limit), 8))]:
            out.append({
                "id": int(r["id"]),
                "title": r["thread_title"] or "",
                "status": r["thread_status"],
                "summary": r["summary"] or r["text"],
                "last_seen_at": float(r["thread_last_seen_at"] or 0),
                "source_count": len(json.loads(r["source_ids"] or "[]")),
            })
        return out

    def set_thread_status(self, mem_id: int, status: str) -> bool:
        """手动改一条 L3 的状态。只在这几个值里选，不接受乱填。"""
        st = str(status or "").strip().lower()
        if st not in ("open", "dormant", "closed", "standalone"):
            return False
        now = time.time()
        closed = now if st == "closed" else None
        cur = self.conn.execute(
            "UPDATE memory SET thread_status=?, thread_closed_at=?, updated_at=? "
            "WHERE id=? AND tier='L3'",
            (st, closed, now, int(mem_id)),
        )
        self.conn.commit()
        return bool(cur.rowcount)

    def close_thread(self, mem_id: int) -> bool:
        """手动结束一条 open L3；不删除。"""
        now = time.time()
        cur = self.conn.execute(
            "UPDATE memory SET thread_status='closed', thread_closed_at=?, updated_at=? "
            "WHERE id=? AND tier='L3' AND thread_status='open'",
            (now, now, int(mem_id)),
        )
        self.conn.commit()
        return bool(cur.rowcount)

    def update_thread(self, mem_id: int, summary: str, status: str,
                      source_ids: Sequence[int] | None = None,
                      last_seen_at: float | None = None,
                      relationship_impact: str | None = None,
                      memorability: float | None = None,
                      dominant: str | None = None,
                      aliases: Sequence[str] | None = None,
                      status_reason: str | None = None,
                      insight_target: str | None = None,
                      behavior_relevant: int | None = None,
                      segments: Sequence[int] | None = None) -> bool:
        now = time.time()
        row = self.conn.execute(
            "SELECT source_ids,source_status,thread_status,thread_opened_at,thread_aliases,"
            "insight_target "
            "FROM memory WHERE id=? AND tier='L3'",
            (int(mem_id),),
        ).fetchone()
        if row is None:
            return False
        old = []
        try:
            old = [int(x) for x in json.loads(row["source_ids"] or "[]")]
        except Exception:  # noqa: BLE001
            old = []
        old_aliases = []
        try:
            old_aliases = [str(x) for x in json.loads(row["thread_aliases"] or "[]")]
        except Exception:  # noqa: BLE001
            old_aliases = []
        for name in aliases or []:
            name = str(name).strip()[:60]
            if name and name not in old_aliases:
                old_aliases.append(name)
        for sid in source_ids or []:
            if int(sid) not in old:
                old.append(int(sid))
        closed = now if status == "closed" else None
        source_status = "verified" if source_ids else str(row["source_status"] or "legacy")
        current_target = str(row["insight_target"] or "")
        new_target = str(insight_target or "").strip()
        if new_target:
            current_target = new_target[:20]
        # behavior_relevant 只有明确传 1/0 才覆盖 —— 没传就保持原值，
        # 免得一次不带这个字段的更新把已经标好的清掉。
        if behavior_relevant is None:
            style_sql = "behavior_relevant=behavior_relevant, "
            style_args: tuple = ()
        else:
            style_sql = "behavior_relevant=?, "
            style_args = (1 if int(behavior_relevant) else 0,)
        self.conn.execute(
            "UPDATE memory SET summary=?, text=?, source_ids=?, thread_aliases=?, source_status=?, "
            "thread_status=?, thread_last_seen_at=?, thread_closed_at=?, "
            "relationship_impact=COALESCE(?, relationship_impact), "
            "memorability=COALESCE(?, memorability), dominant=COALESCE(?, dominant), "
            "insight_target=?, " + style_sql +
            "segment_ids=COALESCE(?, segment_ids), "
            "status_reason=COALESCE(?, status_reason), "
            "stability_days=CASE WHEN ? IS NULL THEN stability_days "
            "ELSE (? + 0.5) * COALESCE(half_life_days, 90.0) END, "
            "updated_at=? WHERE id=?",
            (
                str(summary)[:2000], str(summary)[:4000],
                json.dumps(old, ensure_ascii=False), json.dumps(old_aliases, ensure_ascii=False),
                source_status, str(status),
                float(last_seen_at or now), closed,
                relationship_impact,
                memorability, dominant,
                current_target,
                *style_args,
                # segments=批号列表。不传就保持原值（COALESCE）——
                # 归并时算好传进来；其它调用方不带这个参数，不会把已有的清掉。
                # 注意位置：SQL 里 style_sql 在 insight_target 之后、
                # segment_ids 之前，所以这里必须放在 *style_args 后面。
                (json.dumps(sorted({int(x) for x in segments}), ensure_ascii=False)
                 if segments is not None else None),
                status_reason,
                memorability, memorability,
                now, int(mem_id),
            ),
        )
        self._reindex(int(mem_id))
        self.conn.commit()
        return True

    def merge_threads(self, primary_id: int, duplicate_ids: Sequence[int],
                      summary: str = "", status_reason: str = "merged") -> bool:
        primary = self.conn.execute(
            "SELECT id,source_ids,thread_aliases FROM memory WHERE id=? AND tier='L3'",
            (int(primary_id),),
        ).fetchone()
        if primary is None:
            return False
        sources = []
        aliases = []
        for value in (primary["source_ids"], primary["thread_aliases"]):
            try:
                data = json.loads(value or "[]")
            except Exception:  # noqa: BLE001
                data = []
            if value == primary["source_ids"]:
                sources = [int(x) for x in data]
            else:
                aliases = [str(x) for x in data]
        for did in duplicate_ids:
            if int(did) == int(primary_id):
                continue
            row = self.conn.execute(
                "SELECT source_ids,thread_title FROM memory WHERE id=? AND tier='L3'",
                (int(did),),
            ).fetchone()
            if row is None:
                continue
            try:
                sources.extend(int(x) for x in json.loads(row["source_ids"] or "[]"))
            except Exception:  # noqa: BLE001
                pass
            title = str(row["thread_title"] or "").strip()
            if title and title not in aliases:
                aliases.append(title)
            self.conn.execute(
                "UPDATE memory SET merged_into=?, thread_status='closed', status_reason=?, updated_at=? "
                "WHERE id=?",
                (int(primary_id), status_reason[:200], time.time(), int(did)),
            )
        sources = list(dict.fromkeys(sources))
        if summary:
            self.conn.execute(
                "UPDATE memory SET summary=?, text=?, source_ids=?, thread_aliases=?, "
                "status_reason=?, updated_at=? WHERE id=?",
                (summary[:2000], summary[:4000], json.dumps(sources, ensure_ascii=False),
                 json.dumps(aliases, ensure_ascii=False), status_reason[:200],
                 time.time(), int(primary_id)),
            )
        if summary:
            self._reindex(int(primary_id))
        self.conn.commit()
        self._invalidate_caches()
        return True

    def link(self, child_id: int, parent_id: int, relation: str = "derived_from",
             role: str = "", force: bool = False) -> None:
        """记录一条直接依赖边。

        写入时做传递约简：如果已经有一条路径能到 parent，这条边就是多余的，
        不写。实测能省掉约四分之一的边。

        force=True 跳过约简。只有「事件直连它引用的原话」这种场合用：
        那条边在图上确实多余（事件→便签→原话走得通），但下游要一次取到
        原话，走两跳既慢、又得把中间那些便签一并留着才拿得到。
        """
        try:
            if not force and relation != "core" and self._reaches(child_id, int(parent_id)):
                return
            self.conn.execute(
                "INSERT OR IGNORE INTO memory_links(child_id, parent_id, relation, role, created_at) "
                "VALUES (?,?,?,?,?)",
                (int(child_id), int(parent_id), str(relation)[:30], str(role)[:30], time.time()),
            )
            self.conn.commit()
        except Exception:  # noqa: BLE001
            pass

    def _reaches(self, start: int, target: int, depth: int = 6) -> bool:
        """start 顺着已有的边能不能到 target（沿 parent 方向走）。

        深度有上限，避免脏数据成环时死循环。
        """
        if start == target:
            return True
        if depth <= 0:
            return False
        try:
            rows = self.conn.execute(
                "SELECT parent_id FROM memory_links WHERE child_id=?", (int(start),)
            ).fetchall()
        except Exception:  # noqa: BLE001
            return False
        for r in rows:
            nxt = int(r["parent_id"])
            if nxt == target:
                return True
            if self._reaches(nxt, target, depth - 1):
                return True
        return False

    def links_from(self, child_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT parent_id, relation, role FROM memory_links WHERE child_id=? ORDER BY parent_id",
            (int(child_id),),
        ).fetchall()
        return [dict(r) for r in rows]

    def links_to(self, parent_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT child_id, relation, role FROM memory_links WHERE parent_id=? ORDER BY child_id",
            (int(parent_id),),
        ).fetchall()
        return [dict(r) for r in rows]

    def update_text(self, mem_id: int, text: str, summary: str | None = None,
                    source_ids: Sequence[int] | None = None,
                    source_status: str | None = None,
                    keywords: Sequence[str] | None = None) -> bool:
        """改一条记忆的正文，并重建它的倒排索引。

        UPDATE 操作走这里：保留 id 和 created_at，只换内容和索引。
        """
        self._invalidate_caches()
        row = self.conn.execute(
            "SELECT text, summary, tags, keywords, source_ids, source_status "
            "FROM memory WHERE id=?", (mem_id,)
        ).fetchone()
        if row is None:
            return False
        old_sources = []
        try:
            old_sources = [int(x) for x in json.loads(row["source_ids"] or "[]")]
        except Exception:  # noqa: BLE001
            old_sources = []
        new_sources = list(old_sources)
        for sid in source_ids or []:
            if int(sid) not in new_sources:
                new_sources.append(int(sid))
        old_status = str(row["source_status"] or "legacy")
        if source_status == "verified":
            new_status = "verified"
        elif source_status == "unverified":
            new_status = old_status if old_status in ("verified", "batch") else "unverified"
        else:
            new_status = old_status

        # 撤掉旧词的 df 计数（_index_terms 会加新的）
        old_terms = [r["term"] for r in self.conn.execute(
            "SELECT term FROM doc_term WHERE mem_id=?", (mem_id,))]
        self.conn.execute("DELETE FROM doc_term WHERE mem_id=?", (mem_id,))
        for t in old_terms:
            self.conn.execute("UPDATE term_stat SET df = df - 1 WHERE term=?", (t,))
        self.conn.execute("DELETE FROM term_stat WHERE df <= 0")

        effective_summary = summary if summary is not None else row["summary"]
        # keywords：新事实带了就换掉（索引重写后旧的关键词已经不适用），
        # 没带就保留原来的
        stored_keywords = row["keywords"] or "[]"
        if keywords is not None:
            stored_keywords = json.dumps(list(keywords)[:8], ensure_ascii=False)
        self.conn.execute(
            "UPDATE memory SET text=?, summary=?, source_ids=?, source_status=?, "
            "keywords=?, updated_at=? WHERE id=?",
            (
                text, effective_summary,
                json.dumps(new_sources, ensure_ascii=False),
                new_status,
                stored_keywords,
                time.time(), mem_id,
            ),
        )
        self._index_terms(mem_id, text, effective_summary, json.loads(row["tags"] or "[]"),
                           json.loads(stored_keywords))
        self.conn.commit()
        return True

    def reindex(self) -> dict:
        """重建全部倒排索引。

        改了分词规则、权重、或者给老库补上 tags 索引之后跑一次。
        只重建派生索引，不动 memory 表里的正文和向量。
        """
        self._invalidate_caches()
        self.conn.execute("DELETE FROM doc_term")
        self.conn.execute("DELETE FROM term_stat")
        self.conn.execute("DELETE FROM doc_len")
        rows = self.conn.execute("SELECT id, text, summary, tags FROM memory").fetchall()
        for r in rows:
            self._index_terms(int(r["id"]), r["text"], r["summary"], json.loads(r["tags"] or "[]"),
                           json.loads(r["keywords"] or "[]"))
        self.conn.commit()
        terms = self.conn.execute("SELECT COUNT(*) FROM term_stat").fetchone()[0]
        return {"reindexed": len(rows), "terms": terms}

    def forget(self, mem_id: int) -> bool:
        self._invalidate_caches()
        tier_row = self.conn.execute("SELECT tier FROM memory WHERE id=?", (mem_id,)).fetchone()
        rows = self.conn.execute("SELECT term FROM doc_term WHERE mem_id=?", (mem_id,)).fetchall()
        self.conn.execute("DELETE FROM memory WHERE id=?", (mem_id,))
        self.conn.execute("DELETE FROM doc_term WHERE mem_id=?", (mem_id,))
        self.conn.execute("DELETE FROM doc_len WHERE mem_id=?", (mem_id,))
        # 依赖边也要删。原来只清了正文和索引，memory_links 留着 ——
        # 删一条 L3 会留下几条指向已不存在记录的边（实测库里攒了 15 条悬空边）。
        self.conn.execute(
            "DELETE FROM memory_links WHERE child_id=? OR parent_id=?", (mem_id, mem_id)
        )
        for r in rows:  # 递减 df，删到 0 就清掉
            self.conn.execute("UPDATE term_stat SET df = df - 1 WHERE term=?", (r["term"],))
        self.conn.execute("DELETE FROM term_stat WHERE df <= 0")
        self.conn.commit()
        return True

    def _reindex(self, mem_id: int) -> None:
        """按库里当前的 text / summary / tags / keywords 重建这一条的倒排。

        写入路径统一走它 —— 只要正文变了就调一次，别指望调用方记得。
        """
        row = self.conn.execute(
            "SELECT text, summary, tags, keywords FROM memory WHERE id=?",
            (int(mem_id),)).fetchone()
        if row is None:
            return
        try:
            tags = json.loads(row["tags"] or "[]")
        except Exception:  # noqa: BLE001
            tags = []
        try:
            keywords = json.loads(row["keywords"] or "[]")
        except Exception:  # noqa: BLE001
            keywords = []
        try:
            self._index_terms(int(mem_id), str(row["text"] or ""),
                              str(row["summary"] or ""), tags, keywords)
        except Exception:  # noqa: BLE001
            pass

    def _index_terms(self, mem_id: int, text: str, summary: str | None,
                     tags: Sequence[str] | None = None,
                     keywords: Sequence[str] | None = None) -> None:
        # 摘要命中按半权计入，避免摘要词压过原话
        tokens = tokenize(text) + [(t, w * 0.5) for t, w in tokenize(summary or "")]
        # 标签也进倒排。权重 1.5 而不是 0.8：实测「家里谁生病了」对一条
        # tag 含「生病」的记忆只拿到 bm25=0.49，差 0.01 过不了门槛。
        # 换个说法的检索主要靠这些 tag，「宁可让标签重一点」。
        if tags:
            tokens += [(t, w * TAG_WEIGHT) for t, w in tokenize(" ".join(str(x) for x in tags))]
        # 索引里的关键字：和标签一样不该被正文长度稀释，同档权重
        if keywords:
            tokens += [(t, w * TAG_WEIGHT)
                       for t, w in tokenize(" ".join(str(x) for x in keywords))]
        tf = _tf_map(tokens)
        length = sum(tf.values()) or 1.0
        self.conn.execute("DELETE FROM doc_term WHERE mem_id=?", (mem_id,))
        self.conn.executemany(
            "INSERT OR REPLACE INTO doc_term(mem_id, term, tf) VALUES (?,?,?)",
            [(mem_id, t, w) for t, w in tf.items()],
        )
        self.conn.execute("INSERT OR REPLACE INTO doc_len(mem_id, len) VALUES (?,?)", (mem_id, length))
        for t in tf:
            self.conn.execute(
                "INSERT INTO term_stat(term, df) VALUES (?,1) "
                "ON CONFLICT(term) DO UPDATE SET df = df + 1",
                (t,),
            )

    # -- 检索 ---------------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(AVG(dl.len),0) AS avgdl FROM memory m "
            "LEFT JOIN doc_len dl ON dl.mem_id = m.id"
        ).fetchone()
        return {
            "memories": row["n"],
            "avg_doc_len": round(row["avgdl"], 2),
            "terms": self.conn.execute("SELECT COUNT(*) c FROM term_stat").fetchone()["c"],
            "with_vectors": self.conn.execute("SELECT COUNT(*) c FROM memory WHERE vec IS NOT NULL").fetchone()["c"],
        }

    def bm25_scores(self, query: str) -> dict[int, float]:
        tf_q = _tf_map(tokenize(query))
        if not tf_q:
            return {}
        row = self.conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(AVG(len),0) AS avgdl FROM doc_len"
        ).fetchone()
        n_docs, avgdl = row["n"], row["avgdl"] or 1.0
        if n_docs == 0:
            return {}

        terms = list(tf_q)
        placeholders = ",".join("?" * len(terms))

        # 高频词过滤：中文 bigram 会产生大量公共前缀（「话题」「她说」这种
        # 前缀几乎出现在每条记忆里），它们的 idf 趋近 0，对排序没有贡献，
        # 却要扫描全部命中文档。实测 1.8 万条时，一个 df=18000 的词就能
        # 让一次查询从 20ms 涨到 180ms。
        # 阈值取 30% 文档数，并给一个下限保护小库（10 条以下不过滤）。
        max_df = max(10, int(n_docs * 0.3))
        df_rows = self.conn.execute(
            f"SELECT term, df FROM term_stat WHERE term IN ({placeholders}) AND df <= ?",
            (*terms, max_df),
        ).fetchall()
        df = {r["term"]: r["df"] for r in df_rows}
        if not df:
            return {}
        kept_terms = list(df)
        kept_placeholders = ",".join("?" * len(kept_terms))

        hits = self.conn.execute(
            f"""SELECT dt.mem_id, dt.term, dt.tf, dl.len
                FROM doc_term dt JOIN doc_len dl ON dl.mem_id = dt.mem_id
                WHERE dt.term IN ({kept_placeholders})""",
            kept_terms,
        ).fetchall()

        scores: dict[int, float] = {}
        for h in hits:
            term = h["term"]
            d = df.get(term, 0)
            if d <= 0:
                continue
            idf = math.log(1.0 + (n_docs - d + 0.5) / (d + 0.5))
            tf = h["tf"]
            dl = h["len"] or 1.0
            denom = tf + BM25_K1 * (1 - BM25_B + BM25_B * dl / avgdl)
            if denom <= 0:
                continue
            contrib = idf * (tf * (BM25_K1 + 1)) / denom
            scores[h["mem_id"]] = scores.get(h["mem_id"], 0.0) + contrib * tf_q.get(term, 1.0)
        return scores

    def _vec_matrix(self) -> tuple[np.ndarray, np.ndarray]:
        """常驻内存的 (ids, 单位化矩阵)。写操作会让缓存失效。

        换过 embedding 模型时库里会混着不同维度：只把出现次数最多的那一维
        建成矩阵，其它维度的旧向量跳过——比每轮查询都因为一条脏数据报错好。
        """
        if self._vec_cache is not None:
            return self._vec_cache
        with self._cache_lock:
            if self._vec_cache is not None:      # 双检：别的线程可能刚建好
                return self._vec_cache
            rows = self.conn.execute(
                "SELECT id, vec, vec_dim FROM memory WHERE vec IS NOT NULL AND vec_dim > 0"
            ).fetchall()
            empty = (np.zeros(0, dtype=np.int64), np.zeros((0, 0), dtype=np.float32))
            if not rows:
                self._vec_cache = empty
                return empty
            dims = np.fromiter((int(r["vec_dim"]) for r in rows), dtype=np.int64, count=len(rows))
            uniq, counts = np.unique(dims, return_counts=True)
            main_dim = int(uniq[counts.argmax()])
            picked = [(int(r["id"]), r["vec"]) for r, d in zip(rows, dims) if int(d) == main_dim]
            if not picked:
                self._vec_cache = empty
                return empty
            ids = np.fromiter((p[0] for p in picked), dtype=np.int64, count=len(picked))
            mat = np.frombuffer(b"".join(p[1] for p in picked), dtype="<f4").reshape(len(picked), main_dim)
            norms = np.linalg.norm(mat, axis=1)
            norms[norms == 0] = 1.0
            mat = mat / norms[:, None]
            self._vec_cache = (ids, mat)
            return self._vec_cache

    def vec_search(self, query_vec: Sequence[float], candidate_ids: set[int] | None = None) -> dict[int, float]:
        ids, mat = self._vec_matrix()
        if ids.size == 0:
            return {}
        q = np.asarray(query_vec, dtype=np.float32)
        if q.size != mat.shape[1]:
            return {}
        qn = float(np.linalg.norm(q)) or 1.0
        sims = mat @ (q / qn)
        return dict(zip(ids.tolist(), sims.tolist()))

    def _light_rows(self) -> dict[int, tuple]:
        """id → (ts, half_life_days, tier, scope, ...)。

        算分只需要这几列；把 text/summary/tags 留到最后取，避免对几千个
        候选读大字段。实测这一步省下约 500ms。
        """
        if self._light_cache is not None:
            return self._light_cache
        rows = self.conn.execute(
            "SELECT id, ts, half_life_days, tier, scope, stale_at, "
            "stability_days, last_recalled_at, active_until, merged_into, anchor_at FROM memory"
        ).fetchall()
        self._light_cache = {
            int(r["id"]): (float(r["ts"]), r["half_life_days"], r["tier"],
                           (r["scope"] or "global"), r["stale_at"],
                           r["stability_days"], r["last_recalled_at"], r["active_until"],
                           r["merged_into"], r["anchor_at"])
            for r in rows
        }
        return self._light_cache

    def search(
        self,
        query: str,
        query_vec: Sequence[float] | None = None,
        top_k: int = 6,
        tiers: Sequence[str] | None = None,
        min_fused: float = MIN_FUSED,
        focus: str | None = None,
        now: float | None = None,
        log: bool = True,
        scopes: Sequence[str] | None = None,
        before_ts: float | None = None,
    ) -> list[Hit]:
        now = float(now if now is not None else time.time())

        bm25 = self.bm25_scores(query)
        if focus and focus.strip() and focus.strip() != query.strip():
            for mid, s in self.bm25_scores(focus).items():
                bm25[mid] = bm25.get(mid, 0.0) + s * FOCUS_BOOST

        vec = self.vec_search(query_vec) if query_vec is not None else {}

        candidates = set(bm25) | set(vec)
        if not candidates:
            if log:
                self._log_search(query, 0, None, None, None, "no_match")
            return []

        # ---- 第一阶段：只用轻量列算分 ----
        # 实测对 1.8 万条候选读 text/summary/tags 要 500ms+，而算分只需要
        # ts / half_life / tier。所以先算分排序，再对入选者取完整行。
        light = self._light_rows()
        tier_set = set(tiers) if tiers else None
        bm25_max = max(bm25.values(), default=0.0)

        scored: list[tuple[float, int, float, float, float]] = []
        for mid in candidates:
            meta = light.get(mid)
            if meta is None:
                continue
            ts, half, tier, sc = meta[0], meta[1], meta[2], (meta[3] if len(meta) > 3 else "global")
            stale_at = meta[4] if len(meta) > 4 else None
            stability = meta[5] if len(meta) > 5 else None
            last_recalled = meta[6] if len(meta) > 6 else None
            active_until = meta[7] if len(meta) > 7 else None
            merged_into = meta[8] if len(meta) > 8 else None
            if merged_into:
                continue
            if tier_set is not None:
                if tier not in tier_set:
                    continue
            elif tier in ("L2", "L4"):
                # L2 已退役；L4 是核心记忆，只能显式指定 tiers 时召回
                continue
            if tier == "L1" and stale_at and tiers is None:
                # 过期的 L1 不删除，只是默认不再召回；显式 tier=L1 仍可看
                continue
            if scopes and sc not in scopes:
                continue
            if before_ts is not None and ts >= float(before_ts):
                continue
            b_raw = bm25.get(mid, 0.0)
            v_raw = max(0.0, vec.get(mid, 0.0))
            rec = _recency(ts, half, now, stability_days=stability,
                           active_until=active_until)
            # 饱和映射而不是「除以本批最大值」：后者会让只有一个候选的弱命中
            # 变成满分（实测「量子纠缠」曾以 0.709 命中无关记忆）。
            fused = W_BM25 * _norm_bm25(b_raw) + W_VEC * v_raw + W_RECENCY * rec
            scored.append((fused, mid, b_raw, v_raw, rec))

        if not scored:
            if log:
                self._log_search(query, 0, None, None, None, "no_match")
            return []

        scored.sort(key=lambda x: x[0], reverse=True)

        # ---- 诚实出口 ----
        # 没有「有意义的」关键词命中时，向量必须自己达到高余弦才够格：
        # 实测这个 embedding 在无关内容上也能给到 0.65，低门槛等于放任她记错。
        if bm25_max < MIN_BM25_ABS:
            best_cos = max((s[3] for s in scored), default=0.0)
            if best_cos < VEC_ONLY_MIN_COS:
                if log:
                    # 根本没算向量（embedding 关闭或没给 query_vec）时，记 no_match 更准确
                    outcome = "vec_only_rejected" if vec else "no_match"
                    self._log_search(query, 0, None, None,
                                     round(best_cos, 4) if vec else None, outcome)
                return []

        # ---- 准入 vs 排序 ----
        # 准入看「有没有真证据」：明确的关键词命中，或者足够高的余弦。
        # 衰减只负责排序，不能把一条半年前的关键事实压到检索不出来。
        admitted = [
            s for s in scored
            if s[2] >= MIN_BM25_ABS or (s[3] >= VEC_ONLY_MIN_COS and s[0] >= min_fused)
        ]
        kept_pairs = admitted[:top_k]
        if not kept_pairs:
            if log:
                self._log_search(query, 0, None, None, None, "no_match")
            return []

        # ---- 第二阶段：只对入选者取完整行 ----
        rows = self._load_rows({s[1] for s in kept_pairs}, tiers, scopes)
        by_id = {int(r["id"]): r for r in rows}
        kept: list[Hit] = []
        for fused, mid, b_raw, v_raw, rec in kept_pairs:
            r = by_id.get(mid)
            if r is None:
                continue
            kept.append(Hit(
                id=mid,
                tier=r["tier"],
                text=r["text"],
                summary=r["summary"],
                ts=r["ts"],
                score=fused,
                bm25=b_raw,
                vec=v_raw,
                recency=rec,
                tags=json.loads(r["tags"] or "[]"),
                title=str(r["thread_title"] or ""),
            ))

        if not kept and log:
            self._log_search(query, 0, None, None, None, "no_match")
        elif log:
            top = kept[0]
            self._log_search(query, len(kept), round(top.score, 4), round(top.bm25, 4),
                             round(top.vec, 4), "ok")
        return kept

    def profile(self) -> list[Hit]:
        """已废弃：L4 现在是按需召回的核心记忆，不再每轮注入。"""
        return []

    # -- 人格设定：宪法区 / 自我认知区 -----------------------------------------
    #
    # 这层和记忆是两种东西：记忆回答「发生过什么」，人格回答「我是谁」。
    # 前者检索着取，后者每轮必带 —— 而且 AI 只能写其中一半。
    #
    # 分区不是界面上的礼貌，是服务端这里的墙：
    #   set_persona()    两半都能改，只给设置页用；
    #   set_self_model() 只能改自我认知，插件侧的工具调的就是它。
    # 宪法区绕不过去，除非有人直接动数据库文件。

    CONSTITUTION_MAX = 15000
    SELF_MODEL_MAX = 4000

    def get_persona(self) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT constitution, self_model, updated_at, self_updated_at FROM persona WHERE id=1",
        ).fetchone()
        if row is None:   # schema 里插了 id=1，这里只做防御
            return {"constitution": "", "self_model": "",
                    "updated_at": 0.0, "self_updated_at": 0.0}
        return {
            "constitution": row["constitution"] or "",
            "self_model": row["self_model"] or "",
            "updated_at": float(row["updated_at"] or 0.0),
            "self_updated_at": float(row["self_updated_at"] or 0.0),
        }

    def set_persona(self, constitution: str | None = None,
                    self_model: str | None = None) -> dict[str, Any]:
        """设置页入口：两半都能改。传 None = 这一半不动。"""
        current = self.get_persona()
        next_constitution = current["constitution"] if constitution is None else str(constitution)
        next_self = current["self_model"] if self_model is None else str(self_model)
        if len(next_constitution) > self.CONSTITUTION_MAX:
            raise ValueError(f"宪法区超过上限 {self.CONSTITUTION_MAX} 字符（现在 {len(next_constitution)}）")
        if len(next_self) > self.SELF_MODEL_MAX:
            raise ValueError(f"自我认知区超过上限 {self.SELF_MODEL_MAX} 字符（现在 {len(next_self)}）")

        now = time.time()
        self.conn.execute(
            "UPDATE persona SET constitution=?, self_model=?, updated_at=?, self_updated_at=? WHERE id=1",
            (
                next_constitution,
                next_self,
                now if constitution is not None else current["updated_at"],
                now if self_model is not None else current["self_updated_at"],
            ),
        )
        self.conn.commit()
        return self.get_persona()

    def set_self_model(self, text: str) -> dict[str, Any]:
        """AI 入口：只能写自我认知区。想改宪法请走设置页。"""
        return self.set_persona(self_model=str(text))
    # -- 运行时状态：心情 / 亲密度 / 日记 / 勿扰 -------------------------------
    #
    # 记忆回答「发生过什么」，人格回答「我是谁」，状态回答「我现在怎么样」。
    # 三者都要，缺了状态，角色每轮都一样，像 NPC 不像人。

    MOODS = ("normal", "happy", "tired", "annoyed", "bored")


    def get_user_profile(self) -> str:
        """用户画像（手动维护的，每轮注入）。"""
        try:
            row = self.conn.execute("SELECT user_profile FROM persona WHERE id=1").fetchone()
            return str(row["user_profile"] or "") if row else ""
        except Exception:
            return ""

    def set_user_profile(self, text: str) -> None:
        self.conn.execute("UPDATE persona SET user_profile=? WHERE id=1", (str(text or "")[:8000],))
        self.conn.commit()

    # -- 通用键值：任务自己记「上次跑到哪」 --------------------------------------

    def meta_get(self, key: str, default: str = "") -> str:
        try:
            row = self.conn.execute("SELECT v FROM meta WHERE k=?", (str(key),)).fetchone()
        except Exception:  # noqa: BLE001
            return default
        return str(row["v"]) if row is not None and row["v"] is not None else default

    def meta_set(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO meta(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (str(key), str(value)),
        )
        self.conn.commit()

    def meta_get_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self.meta_get(key, "") or default)
        except (TypeError, ValueError):
            return default

    def get_state(self) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM state WHERE id=1").fetchone()
        if row is None:
            return {
                "mood": "normal", "mood_updated": 0.0,
                "last_interaction": 0.0,
                "dnd_start": 23, "dnd_end": 8,
                "fatigue": 0.0, "arousal_d": 0.0, "body_ts": 0.0,
                "relationship": self.get_relationship(),
            }
        data = {
            "mood": row["mood"] or "normal",
            "mood_updated": float(row["mood_updated"] or 0.0),
            "last_interaction": float(row["last_interaction"] or 0.0),
            "dnd_start": int(row["dnd_start"] or 23),
            "dnd_end": int(row["dnd_end"] or 8),
            "activity": row["activity"] or "",
            "activity_ts": float(row["activity_ts"] or 0)
            if "activity_ts" in row.keys() else 0.0,
            "weather": row["weather"] or "",
            "weather_updated": float(row["weather_updated"] or 0.0),
            "game_score": int(row["game_score"] or 0),
            "game_plays": int(row["game_plays"] or 0),
            "valence": float(row["valence"] or 0),
            "arousal": float(row["arousal"] or 0.5),
            "chat_since_wake": int(row["chat_since_wake"] or 0),
            "interaction_count": float(row["interaction_count"] or 0.0),
            # 身体轴：疲劳 / 精神头 / 性欲。
            # 疲劳代码算（只按时间），精神头她自己填，性欲她也报增量。
            "fatigue": float(row["fatigue"] or 0.0),
            "wake": float(row["wake"] or 0.5) if "wake" in row.keys() else 0.5,
            "wake_ts": float(row["wake_ts"] or 0.0)
            if "wake_ts" in row.keys() else 0.0,
            "arousal_d": float(row["arousal_d"] or 0.0),
            "body_ts": float(row["body_ts"] or 0.0),
            "body_report_ts": float(row["body_report_ts"] or 0.0),
            "body_levels": str(row["body_levels"] or "{}"),
        }
        data["relationship"] = self.get_relationship()
        return data

    # ---------- 关系 ----------
    # 两节：recent（最近关系，会变）/ bond（我们之间，攒下来的）。
    # 原来写在 persona.constitution 里，跟着人格段走；但它们讲的是
    # 「我和他之间」，不是「我是谁」，而且变化速度差得远，混在一起互相干扰。

    RELATIONSHIP_SLOTS = ("recent", "bond")

    def get_relationship(self) -> dict:
        """最近的关系状态。给 /state 用，summary 取 recent 那节。

        原来读 diary 表最后一条有 relationship 的日记 —— 日记停写之后就冻住了。
        现在读独立的 relationship 表。
        """
        row = None
        try:
            row = self.conn.execute(
                "SELECT text,updated_at FROM relationship WHERE slot='recent'"
            ).fetchone()
        except Exception:  # noqa: BLE001
            row = None
        if row is None:
            return {"summary": "", "date": "", "evidence_ids": [], "updated_at": 0.0}
        updated = float(row["updated_at"] or 0)
        return {
            "summary": str(row["text"] or ""),
            "date": time.strftime("%Y-%m-%d", time.localtime(updated)) if updated else "",
            "evidence_ids": [],
            "updated_at": updated,
        }

    def get_relationship_slot(self, slot: str) -> dict:
        """取一节关系正文。slot: recent / bond。"""
        slot = str(slot or "").strip()
        if slot not in self.RELATIONSHIP_SLOTS:
            return {"slot": slot, "text": "", "updated_at": 0.0}
        try:
            row = self.conn.execute(
                "SELECT text,updated_at FROM relationship WHERE slot=?", (slot,)
            ).fetchone()
        except Exception:  # noqa: BLE001
            row = None
        if row is None:
            return {"slot": slot, "text": "", "updated_at": 0.0}
        return {"slot": slot, "text": str(row["text"] or ""),
                "updated_at": float(row["updated_at"] or 0)}

    def get_relationships(self) -> dict[str, dict]:
        """两节一起取。拼人格段时用。"""
        return {s: self.get_relationship_slot(s) for s in self.RELATIONSHIP_SLOTS}

    def set_relationship_slot(self, slot: str, text: str) -> dict:
        """写一节。没传过就插入，传过就覆盖。"""
        slot = str(slot or "").strip()
        if slot not in self.RELATIONSHIP_SLOTS:
            raise ValueError(f"未知的关系槽位：{slot}")
        now = time.time()
        self.conn.execute(
            "INSERT INTO relationship(slot, text, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(slot) DO UPDATE SET text=excluded.text, updated_at=excluded.updated_at",
            (slot, str(text or ""), now),
        )
        self.conn.commit()
        return {"slot": slot, "text": str(text or ""), "updated_at": now}

    def append_relationship(self, slot: str, lines, *, dry_run: bool = False) -> tuple[str, int]:
        """往一节末尾追加几行，已有的一个字不动。返回 (新正文, 真加了几条)。

        只给 bond 用：recent 是「会变的」，每次整段重写；bond 是「攒下来的」，
        只增不改。所以追加这一步必须由代码做 —— 让模型重写整段，
        它就可能悄悄把旧条目改掉或删掉。

        去重不看日期：同一条约定隔几天又被提一次，日期不同但说的是同一件事，
        所以比较的是剥掉开头「- 2026-11-17 」之后的内容。

        dry_run 只算不写，给关系复盘的预演用。
        """
        slot = str(slot or "").strip()
        if slot not in self.RELATIONSHIP_SLOTS:
            raise ValueError(f"未知的关系槽位：{slot}")
        old = str(self.get_relationship_slot(slot)["text"] or "")
        existing = [line for line in old.splitlines() if line.strip()]
        seen = {_bond_key(line) for line in existing}
        out = list(existing)
        added = 0
        for item in lines or []:
            text = str(item or "").strip()
            if not text:
                continue
            line = text if text.startswith("- ") else "- " + text
            key = _bond_key(line)
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(line)
            added += 1
        if not added:
            return old, 0
        new_text = "\n".join(out)
        if not dry_run:
            self.set_relationship_slot(slot, new_text)
        return new_text, added

    def apply_relationship_ops(self, ops, *, dry_run: bool = False) -> dict:
        """按 ops 改「我们之间」那一节。返回 {text, applied, missed}。

        支持的 op（和画像 / 人格那两套同名）：
            add     {"op":"add","text":"2026-11-25 …"}
            edit    {"op":"edit","from":"原句","text":"改后"}
            drop    {"op":"drop","from":"原句"}
            merge   {"op":"merge","from":["旧1","旧2"],"text":"合并后"}

        **点不到原句就跳过，记进 missed，不抛异常** —— 一条对不上不该毁掉整轮。

        为什么不让模型交整段：它会顺手把没提到的旧条目改掉或删掉。
        给 op 就只能动它引用的那几行。
        """
        old = str(self.get_relationship_slot("bond")["text"] or "")
        lines = [line for line in old.splitlines() if line.strip()]
        missed: list[str] = []
        applied = 0

        def find(quote: str) -> int | None:
            """找原句。先整行比，再剥日期前缀比。都是确定性比较。"""
            raw = str(quote or "").strip()
            if not raw:
                return None
            target = raw if raw.startswith("- ") else "- " + raw
            for k, line in enumerate(lines):
                if line.strip() == target:
                    return k
            key = _bond_key(target)
            for k, line in enumerate(lines):
                if _bond_key(line) == key:
                    return k
            return None

        def date_prefix(line: str) -> str:
            """取「- 2026-11-17 」这个前缀，改的时候要保住日期。"""
            m = _BOND_DATE.match(str(line or "").strip())
            return m.group(0) if m else "- "

        def as_line(text: str, keep_from: str = "") -> str:
            body = str(text or "").strip()
            if body.startswith("- "):
                return body
            # 模型新写的那条如果自己带了日期，就照它的；否则沿用旧行的日期
            if _BOND_DATE.match("- " + body):
                return "- " + body
            return date_prefix(keep_from) + body

        for op in ops or []:
            if not isinstance(op, dict):
                continue
            kind = str(op.get("op") or "add").strip().lower()
            text = str(op.get("text") or "").strip()

            if kind == "add":
                if not text:
                    continue
                line = as_line(text)
                key = _bond_key(line)
                if not key or any(_bond_key(x) == key for x in lines):
                    continue        # 已经有同一条，不重复加
                lines.append(line)
                applied += 1
                continue

            if kind in ("edit", "modify", "drop", "remove"):
                quote = str(op.get("from") or "").strip() or text
                hit = find(quote)
                if hit is None:
                    missed.append(f"{'删' if kind.startswith(('d', 'r')) else '改'}：{quote[:80]}")
                    continue
                if kind.startswith(("d", "r")):
                    lines.pop(hit)
                else:
                    if not text:
                        continue
                    lines[hit] = as_line(text, keep_from=lines[hit])
                applied += 1
                continue

            if kind == "merge":
                srcs = op.get("from")
                if isinstance(srcs, str):
                    srcs = [srcs]
                srcs = [str(x).strip() for x in (srcs or []) if str(x).strip()]
                merged = str(op.get("text") or op.get("to") or "").strip()
                if len(srcs) < 2 or not merged:
                    continue
                idxs = []
                for one in srcs:
                    hit = find(one)
                    if hit is None:
                        missed.append(f"并：{one[:60]}")
                        continue
                    idxs.append(hit)
                if len(idxs) < 2:
                    continue        # 凑不齐就不合，原样留着
                idxs.sort()
                lines[idxs[0]] = as_line(merged, keep_from=lines[idxs[0]])
                for hit in reversed(idxs[1:]):
                    lines.pop(hit)
                applied += 1
                continue

        new_text = "\n".join(lines)
        if applied and not dry_run:
            self.set_relationship_slot("bond", new_text)
        return {"text": new_text, "applied": applied, "missed": missed}

    def set_relationship(self, summary: str, evidence_ids: list[int] | None = None) -> dict:
        """写今天那一行的 relationship 列。"""
        import datetime as _dt
        self.diary_add(
            _dt.date.today().isoformat(),
            "", "",
            relationship=str(summary or "")[:5000],
        )
        return self.get_relationship()

    def apply_body(self, state_text: str = "", now: float | None = None,
                   wake_text: str = "") -> dict:
        """把这轮的 [[state:...]] 折进身体数值，返回新的三项。

        顺序很重要：先算基线漂移，再叠她报的增量。
        反过来也行，但先漂移更符合直觉 —— 时间过去是客观的，
        她报的是「在这之上多了一点」。
        """
        import body_state as _body

        now = float(now if now is not None else time.time())
        cur = self.get_state()
        fatigue = float(cur.get("fatigue") or 0.0)
        wake = float(cur.get("wake") or 0.5)
        arousal = float(cur.get("arousal_d") or 0.0)
        last = float(cur.get("body_ts") or 0.0)
        last_wake = float(cur.get("wake_ts") or 0.0)
        last_report = float(cur.get("body_report_ts") or 0.0)

        before_f = fatigue
        before_w = wake
        before_a = arousal

        # ---- 疲劳：只按时间。静默够久就当睡了一觉 ----
        # 这是唯一能让疲劳下降的路径。她报「困」不再影响它 ——
        # 以前「聊爽了」会直接扣困意，等于电表倒转。
        slept = bool(last and (now - last) / 3600 >= _body.SLEEP_GAP_HOURS)
        fatigue = _body.drift(fatigue, last, now, slept=slept)

        # ---- 精神头：先按半衰回落，她这轮写了就覆盖 ----
        wake = _body.decay_wake(wake, last_wake, now)
        # 她这轮填了精神头就覆盖。插件把 [[wake:很兴奋]] 单独传过来；
        # 从 state_text 里找是兼容老调用方（桥接直接打 /hook/turn-end 时）。
        reported = str(wake_text or "")
        if not reported:
            import re as _re
            m2 = _re.search(r"wake\s*[:：]\s*([^,，\]]+)", str(state_text or ""), _re.I)
            reported = m2.group(1) if m2 else ""
        wake_filled = False
        if reported:
            v = _body.wake_value(reported.strip())
            if v is not None:
                wake = v
                wake_filled = True

        # ---- 性欲：漂移 + 她报的增量（唯一还需要报数值的轴）----
        arousal = _body.drift_libido(arousal, last, now)
        arousal, seen, reset = _body.apply_state_text(arousal, state_text)

        self.conn.execute(
            "UPDATE state SET fatigue=?, wake=?, wake_ts=?, arousal_d=?, "
            "body_ts=?, body_report_ts=? WHERE id=1",
            (fatigue, wake,
             now if wake_filled else last_wake,
             arousal, now, now if seen else last_report),
        )
        self.conn.commit()
        return {
            "fatigue": fatigue,
            "wake": wake,
            "arousal_d": arousal,
            "body_ts": now,
            "slept": slept,
            "seen": seen,
            "reset": sorted(reset),
            "level": _body.fatigue_level(fatigue),
            "wake_level": _body.wake_level(wake),
            "libido_level": _body.libido_level(arousal),
            # 变化前后，面板要显示「0.45 → 0.51」这种
            "before": {"fatigue": before_f, "wake": before_w,
                       "arousal_d": before_a},
        }

    def set_body(self, fatigue=None, libido=None, wake=None,
                 now: float | None = None) -> dict:
        """把身体数值直接设成指定值。面板手动调节用。

        和 apply_body 的区别：那个是「按增量漂移+叠加」，这个是覆盖。
        手动调完把时间戳挪到现在，否则下一次读取会立刻又漂一段，
        看起来像没生效。
        """
        now = float(now if now is not None else time.time())
        cur = self.get_state()
        f = float(cur.get("fatigue") or 0.0) if fatigue is None else float(fatigue)
        a = float(cur.get("arousal_d") or 0.0) if libido is None else float(libido)
        w = float(cur.get("wake") or 0.5) if wake is None else float(wake)
        f = max(0.0, min(1.0, f))
        a = max(0.0, min(1.0, a))
        w = max(0.0, min(1.0, w))
        import body_state as _body
        self.conn.execute(
            "UPDATE state SET fatigue=?, wake=?, wake_ts=?, arousal_d=?, body_ts=? "
            "WHERE id=1",
            (f, w, now if wake is not None else float(cur.get("wake_ts") or 0.0),
             a, now),
        )
        self.conn.commit()
        return {
            "fatigue": f,
            "wake": w,
            "arousal_d": a,
            "fatigue_level": _body.fatigue_level(f),
            "wake_level": _body.wake_level(w),
            "libido_level": _body.libido_level(a),
        }

    def set_body_delta(self, mem_id: int, body_text: str, got: dict) -> None:
        """把这一轮的身体变动记到那条 L0 上。

        面板要看的是「她那句话把身体推到哪儿」—— 脱离那一轮就看不懂了，
        所以存在 L0 行上，不单独开一张变动表。

        只记真有变化的轴：她报「无」或者只报了一个轴时，另一个轴不该出现
        0.00→0.00 这种噪音。
        """
        before = got.get("before") or {}
        text = str(body_text or "").strip()
        if not text or text in ("无", "没变", "不变"):
            return
        delta: dict[str, Any] = {}

        # 疲劳：只在「她说了睡了、疲劳归位」时记。
        # 2026-11-26 改：以前疲劳也跟着她报的增量变，所以每轮都能记。
        # 现在疲劳只按时间涨 —— 每轮都在变，全记下来就是噪音。
        # 时间的事归时间，不该挂在她的某一句话下面。
        if got.get("slept"):
            delta["fatigue"] = {
                "before": round(float(before.get("fatigue") or 0), 3),
                "after": round(float(got.get("fatigue") or 0), 3),
                "level": str(got.get("level") or ""),
                "why": "睡了一觉",
            }

        # 精神头：她填的就记 —— 这是她这一句真的改变了的东西
        w_after = float(got.get("wake") or 0)
        w_before = float(before.get("wake") or 0)
        if abs(w_after - w_before) > 0.004:
            delta["wake"] = {
                "before": round(w_before, 3), "after": round(w_after, 3),
                "level": str(got.get("wake_level") or ""),
            }

        a_after = float(got.get("arousal_d") or 0)
        a_before = float(before.get("arousal_d") or 0)
        if abs(a_after - a_before) > 0.004:
            delta["libido"] = {
                "before": round(a_before, 3), "after": round(a_after, 3),
                "level": str(got.get("libido_level") or ""),
            }
        if not delta:
            return
        self.conn.execute(
            "UPDATE memory SET body_text=?, body_delta=? WHERE id=?",
            (str(body_text or "")[:200],
             json.dumps(delta, ensure_ascii=False), int(mem_id)),
        )
        self.conn.commit()

    def bump_interaction(self, delta: float = 1.0) -> float:
        cur = self.get_state()
        value = max(0.0, float(cur.get("interaction_count") or 0) + float(delta))
        self.conn.execute("UPDATE state SET interaction_count=? WHERE id=1", (value,))
        self.conn.commit()
        return value

    def set_state(self, mood=None, diary=None, diary_date=None,
                  dnd_start=None, dnd_end=None, game_score=None, game_plays=None,
                  activity=None, valence=None, arousal=None) -> dict[str, Any]:
        cur = self.get_state()
        now = time.time()
        next_mood = cur["mood"] if mood is None else str(mood)
        if next_mood not in self.MOODS:
            next_mood = "normal"
        # activity 真变了才更新时间戳 —— 唤醒时要靠它判断「这句旧不旧」。
        next_activity = cur.get("activity", "") if activity is None else str(activity)
        activity_ts = float(cur.get("activity_ts") or 0)
        if activity is not None and str(next_activity).strip() != str(cur.get("activity") or "").strip():
            activity_ts = now
        self.conn.execute(
            """UPDATE state SET mood=?, mood_updated=?, last_interaction=?,
                               dnd_start=?, dnd_end=?,
                               game_score=?, game_plays=?, activity=?, activity_ts=?,
                               valence=?, arousal=? WHERE id=1""",
            (
                next_mood,
                now if (mood is not None or valence is not None or arousal is not None) else cur["mood_updated"],
                now,
                cur["dnd_start"] if dnd_start is None else int(dnd_start),
                cur["dnd_end"] if dnd_end is None else int(dnd_end),
                cur.get("game_score", 0) if game_score is None else int(game_score),
                cur.get("game_plays", 0) if game_plays is None else int(game_plays),
                next_activity,
                activity_ts,
                max(-1.0, min(1.0, cur.get("valence", 0.0) if valence is None else float(valence))),
                max(0.0, min(1.0, cur.get("arousal", 0.5) if arousal is None else float(arousal))),
            ),
        )
        self.conn.commit()
        return self.get_state()

    def current_activity(self) -> str:
        """她现在在干嘛。**只认她自己写的。**

        以前 activity 为空时会从 activity_log 猜一句（「在摸鱼」「发呆」
        「在忙自己的事」）—— 那是按固定规则编的，不是她说的。
        而它只在「她还没开始自己写」那两天真被用到过（21 次，
        11-22 21:45 → 11-23 08:00）；11-23 08:00 她第一次自己写之后，
        这一行就再没走到过兜底。

        2026-11-25 关掉：空就返回空。面板显示「—」，
        也不再往上下文里注入一句假的「你在：在摸鱼」。
        宁可不说，也不说错的。

        hour 参数删了 —— 它从来没被用过。
        """
        return str(self.get_state().get("activity") or "").strip()

    def current_weather(self, ttl: float = 1800.0, fetch: bool = False) -> str:
        """拉天气（wttr.in，缓存 ttl 秒）。默认只读缓存，避免阻塞面板/hook。"""
        cur = self.get_state() if hasattr(self, "get_state") else {}
        now = time.time()
        cached = cur.get("weather", "") if cur else ""
        updated = float(cur.get("weather_updated", 0) or 0) if cur else 0.0
        if cached and now - updated < ttl:
            return cached
        if not fetch:
            return cached
        try:
            import urllib.request as _ur
            req = _ur.Request("https://wttr.in/?format=%C+%t&lang=zh", headers={"User-Agent": "curl/7.88"})
            with _ur.urlopen(req, timeout=6) as r:
                text = r.read().decode("utf-8", errors="ignore").strip()
            if text and len(text) < 60:
                self.conn.execute("UPDATE state SET weather=?, weather_updated=? WHERE id=1", (text, now))
                self.conn.commit()
                return text
        except Exception:
            pass
        return cached


    # -- 日记本：每天一篇 ------------------------------------------------------

    def diary_add(self, date: str, text: str,
                  changes: str = "", open_questions: str = "",
                  relationship: str = "") -> dict:
        """中间层：日记带几个附段，都是可空的。

        关系复盘也写这里（relationship 列），不再单独存 relationship_state。

        只更新传了的字段，没传的保留原值——每日日记和 reflect 写入的
        变化/没想清是两条路径，不能互相覆盖。
        """
        now = time.time()
        row = self.conn.execute("SELECT date FROM diary WHERE date=?", (str(date),)).fetchone()
        if row is None:
            self.conn.execute(
                "INSERT INTO diary(date, text, changes, open_questions, relationship, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (str(date), str(text), str(changes),
                 str(open_questions), str(relationship), now),
            )
        else:
            sets, args = [], []
            for col, val in (("text", text), ("changes", changes),
                             ("open_questions", open_questions),
                             ("relationship", relationship)):
                if val:
                    sets.append(f"{col}=?")
                    args.append(str(val))
            if sets:
                sets.append("created_at=?")
                args.extend([now, str(date)])
                self.conn.execute(f"UPDATE diary SET {', '.join(sets)} WHERE date=?", args)
        self.conn.commit()
        return {"date": date, "text": text,
                "changes": changes, "open_questions": open_questions,
                "relationship": relationship}

    def diary_list(self, limit: int = 60) -> list[dict]:
        rows = self.conn.execute(
            "SELECT date, text, changes, open_questions, relationship, created_at "
            "FROM diary ORDER BY date DESC LIMIT ?",
            (max(1, min(int(limit), 366)),),
        ).fetchall()
        return [self._diary_row(r) for r in rows]

    def diary_get(self, date: str) -> dict | None:
        r = self.conn.execute(
            "SELECT date, text, changes, open_questions, relationship, created_at "
            "FROM diary WHERE date=?", (str(date),),
        ).fetchone()
        return self._diary_row(r) if r is not None else None

    @staticmethod
    def _diary_row(r) -> dict:
        return {
            "date": r["date"], "text": r["text"],
            "changes": str(r["changes"] or ""),
            "open_questions": str(r["open_questions"] or ""),

            "relationship": str(r["relationship"] or ""),
            "created_at": float(r["created_at"] or 0),
        }

    def diary_recent(self, days: int = 7) -> list[dict]:
        """最近几天的中间层，按时间正序给复盘用。"""
        n = max(1, min(int(days), 60))
        rows = self.conn.execute(
            "SELECT date, text, changes, open_questions, relationship, created_at "
            "FROM diary ORDER BY date DESC LIMIT ?", (n,),
        ).fetchall()
        return [self._diary_row(r) for r in reversed(rows)]


    # -- 活动日志：她真的做过什么 ----------------------------------------------

    # ---------- 多用户画像（除主人外，按 QQ 号区分）----------

    def profile_get(self, user_id: str) -> dict | None:
        """取某个人的画像。没有返回 None。"""
        try:
            row = self.conn.execute(
                "SELECT * FROM profiles WHERE user_id = ?", (str(user_id),)
            ).fetchone()
            return dict(row) if row else None
        except Exception:
            return None

    def profile_upsert(self, user_id: str, name: str = "", profile: str = "",
                       avatar: str = "", manual_profile: str | None = None) -> None:
        """新建或更新某个人的画像（空字段不覆盖已有值）。

        manual_profile 的三种语义（这个必须分清楚，不然清不空）：
            None -> 完全不碰（_touch_profile 走这条，自动累积绝不覆盖手编）
            ""   -> 清空
            其他 -> 覆盖
        """
        import time as _time
        now = _time.time()
        set_manual = 0 if manual_profile is None else 1
        manual_val = "" if manual_profile is None else str(manual_profile)
        try:
            self.conn.execute("""
                INSERT INTO profiles(user_id, name, avatar, profile, manual_profile, msg_count, first_seen, updated_at)
                VALUES(?,?,?,?,?,1,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    name    = CASE WHEN excluded.name    != '' THEN excluded.name    ELSE profiles.name    END,
                    avatar  = CASE WHEN excluded.avatar  != '' THEN excluded.avatar  ELSE profiles.avatar  END,
                    profile = CASE WHEN excluded.profile != '' THEN excluded.profile ELSE profiles.profile END,
                    manual_profile = CASE WHEN ? THEN excluded.manual_profile ELSE profiles.manual_profile END,
                    msg_count = profiles.msg_count + 1,
                    updated_at = excluded.updated_at
            """, (str(user_id), str(name or ""), str(avatar or ""), str(profile or ""),
                  manual_val, now, now, set_manual))
            self.conn.commit()
        except Exception:
            pass

    def profile_list(self, limit: int = 200) -> list:
        """所有非主人画像，按最近活跃排序。"""
        try:
            rows = self.conn.execute(
                "SELECT * FROM profiles ORDER BY updated_at DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception:
            return []

    def profile_delete(self, user_id: str) -> bool:
        try:
            self.conn.execute("DELETE FROM profiles WHERE user_id = ?", (str(user_id),))
            self.conn.commit()
            return True
        except Exception:
            return False

    def log_activity(self, kind: str, detail: str = "", thought: str = "",
                     summary: str = "") -> int | None:
        """记一条活动。thought = 她当时的想法（可以空）。"""
        try:
            cur = self.conn.execute(
                "INSERT INTO activity_log(ts, kind, detail, thought, summary) "
                "VALUES (?,?,?,?,?)",
                (time.time(), str(kind), str(detail)[:300], str(thought)[:600],
                 str(summary)[:1200]),
            )
            self.conn.commit()
            return int(cur.lastrowid)
        except Exception:
            return None

    def list_activities(self, date: str | None = None, limit: int = 100,
                        kind: str = "") -> list[dict]:
        where = []
        args: list = []
        if kind:
            where.append("kind=?")
            args.append(str(kind))
        if date:
            import datetime as _dt
            try:
                day = _dt.date.fromisoformat(date)
            except Exception:
                day = _dt.date.today()
            start = _dt.datetime.combine(day, _dt.time.min).timestamp()
            end = start + 86400
            where.append("ts >= ? AND ts < ?")
            args.extend([start, end])
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        rows = self.conn.execute(
            "SELECT id,ts,kind,detail,thought,summary,insight,insight_kind,l3_id,shared,shared_at "
            f"FROM activity_log{clause} ORDER BY ts DESC LIMIT ?",
            (*args, max(1, min(int(limit), 500))),
        ).fetchall()
        return [{
            "id": int(r["id"]), "ts": float(r["ts"]), "kind": r["kind"],
            "detail": r["detail"], "thought": r["thought"] or "",
            "summary": r["summary"] or "", "insight": r["insight"] or "",
            "insight_kind": r["insight_kind"] or "", "l3_id": r["l3_id"],
            "shared": bool(r["shared"]), "shared_at": r["shared_at"],
        } for r in rows]

    def unshared_activities(self, kind: str = "bili", limit: int = 5, days: int = 7) -> list[dict]:
        since = time.time() - max(1, int(days)) * 86400
        rows = self.conn.execute(
            "SELECT id,ts,kind,detail,thought,summary,insight,insight_kind FROM activity_log "
            "WHERE kind=? AND shared=0 AND ts>=? ORDER BY ts DESC LIMIT ?",
            (str(kind), since, max(1, min(int(limit), 20))),
        ).fetchall()
        return [{
            "id": int(r["id"]), "ts": float(r["ts"]), "kind": r["kind"],
            "detail": r["detail"], "thought": r["thought"] or "",
            "summary": r["summary"] or "", "insight": r["insight"] or "",
            "insight_kind": r["insight_kind"] or "",
        } for r in rows]

    # 感悟现在按 insight_target 分类（me / us / none），
    # 老调用还在传 self / relation / style，这里统一翻译。
    _TARGET_ALIASES = {"self": "me", "relation": "us", "style": "none",
                       "me": "me", "us": "us", "none": "none"}

    def bili_insights(self, kind: str = "", limit: int = 20, days: int = 90) -> list[dict]:
        since = time.time() - max(1, int(days)) * 86400
        # 感悟现在写在正文里，靠 insight_target 分类
        sql = ("SELECT id,ts,text,insight_target,source_activity_id "
               "FROM memory WHERE tier='L3' AND insight_target!='' AND ts>=?")
        args: list = [since]
        target = self._TARGET_ALIASES.get(str(kind or "").strip(), "")
        if target:
            # 兼容改造前落的老数据：那时候分类写在 insight_kind 里
            sql += " AND insight_target=?"
            args.append(target)
        sql += " ORDER BY ts DESC LIMIT ?"
        args.append(max(1, min(int(limit), 50)))
        rows = self.conn.execute(sql, args).fetchall()
        return [{
            "id": int(r["id"]), "ts": float(r["ts"]), "text": r["text"],
            "insight_target": str(r["insight_target"] or ""),
            "behavior_relevant": int(r["behavior_relevant"] or 0),
            "source_activity_id": r["source_activity_id"],
        } for r in rows]

    # B 站用的是旧分类 self/style/relation，落到 insight_target 要换名字
    _BILI_KIND_TO_TARGET = {"self": "me", "relation": "us", "style": "none",
                            "me": "me", "us": "us", "none": "none"}

    def mark_activity_shared(self, activity_id: int) -> bool:
        cur = self.conn.execute(
            "UPDATE activity_log SET shared=1, shared_at=? WHERE id=? AND shared=0",
            (time.time(), int(activity_id)),
        )
        self.conn.commit()
        return bool(cur.rowcount)



    # -- 学说话 / 亲和度 / 任务 / 便签 / 睡眠 --------------------------------

    def slang_add(self, phrase: str, n: int = 1, meaning: str = "",
                  example: str = "", source: str = "chat",
                  memory_id: int | None = None) -> None:
        """记一个词/短语。

        口头禅是「短词」，不是句子。原来门槛只有「<=12 字」，结果
        「你爹现在在调试你」「上上下下左右左右BABA」这种整句全进来了。
        2026-10-27 收紧：<=8 字、不含任何标点空白、不是纯数字。
        """
        import re as _re
        phrase = str(phrase).strip()[:20]
        if not phrase or len(phrase) < 2 or len(phrase) > 8:
            return
        # 白名单：只允许汉字 / 字母 / 数字。
        # 标点、空格、#%&@ 这类符号一律不是「词」——黑名单永远漏（#sl、
        # 好感度增加20% 就是这么漏进来的）。
        if not _re.fullmatch(r"[\u4e00-\u9fa5A-Za-z0-9]+", phrase):
            return
        # 纯数字（QQ号/UID/BV号）没有语义
        if _re.search(r"^\d+$", phrase):
            return
        # 测试文本/图片占位
        if _re.search(r"(测试|重启后|\[图片|^（|^\()", phrase):
            return
        now = time.time()
        self.conn.execute(
            "INSERT INTO slang(phrase, count, last_seen, meaning, example, source, memory_id) "
            "VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(phrase) DO UPDATE SET count = count + ?, last_seen = ?, "
            "  meaning = CASE WHEN ? != '' THEN ? ELSE meaning END, "
            "  example = CASE WHEN ? != '' THEN ? ELSE example END",
            (phrase, n, now, str(meaning)[:120], str(example)[:160], str(source)[:20], memory_id,
             n, now, str(meaning), str(meaning)[:120], str(example), str(example)[:160]),
        )
        self.conn.commit()

    def slang_set_meaning(self, phrase: str, meaning: str, example: str = "") -> None:
        self.conn.execute(
            "UPDATE slang SET meaning=?, example=? WHERE phrase=?",
            (str(meaning)[:120], str(example)[:160], str(phrase)),
        )
        self.conn.commit()

    def slang_list(self, limit: int = 15, only_repeated: bool = False,
                   min_count: int = 2, require_meaning: bool = False) -> list[dict]:
        """only_repeated=True 时只返回「够 min_count 次」或「她主动学的」。

        口头禅的门槛是 6 次（2026-10-27 定）：说一两次不算口头禅。
        """
        sql = "SELECT phrase, count, meaning, example, source FROM slang"
        if only_repeated:
            sql += f" WHERE (count >= {max(1, int(min_count))} OR source = 'taught')"
            if require_meaning:
                sql += " AND meaning IS NOT NULL AND meaning != ''"
        sql += " ORDER BY count DESC, last_seen DESC LIMIT ?"
        rows = self.conn.execute(sql, (max(1, min(int(limit), 50)),)).fetchall()
        return [{
            "phrase": r["phrase"], "count": int(r["count"]),
            "meaning": r["meaning"] or "", "example": r["example"] or "",
            "source": r["source"] or "chat",
        } for r in rows]

    def slang_pending(self, min_count: int = 6, limit: int = 4) -> list[dict]:
        """够次数、但还不知道什么意思的词 —— 该去问主人了。

        口头禅的意义必须问出来才算学会。这些词只计数，不进提示词的「你会说」。
        """
        rows = self.conn.execute(
            "SELECT phrase, count FROM slang WHERE count >= ?"
            " AND (meaning IS NULL OR meaning = '') AND source != 'taught'"
            " ORDER BY count DESC, last_seen DESC LIMIT ?",
            (max(1, int(min_count)), max(1, min(int(limit), 20))),
        ).fetchall()
        return [{"phrase": r["phrase"], "count": int(r["count"])} for r in rows]
    def note_add(self, text: str, author: str = "", date: str = "") -> dict:
        now = time.time()
        import datetime as _dt
        if not date:
            date = _dt.date.today().isoformat()
        cur = self.conn.execute(
            "INSERT INTO notes(date, text, author, created) VALUES (?,?,?,?)",
            (str(date), str(text)[:300], str(author), now),
        )
        self.conn.commit()
        return {"id": cur.lastrowid, "date": date, "text": text, "author": author}

    def note_list(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, date, text, author, created FROM notes ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 200)),),
        ).fetchall()
        return [
            {"id": int(r["id"]), "date": r["date"], "text": r["text"],
             "author": r["author"], "created": float(r["created"] or 0)}
            for r in rows
        ]

    def outbound_recent(self, scope: str = "", limit: int = 5) -> list[dict]:
        """最近由桥接主动发出的 L0（带 outbound 标签）。

        排除 bili：自主刷的轮次以前也带 outbound，于是被插件回灌进聊天、
        写成「（我刚才说的：刷了…）」，她下一轮就接着聊自己刚看的视频。
        现在写入那边已经不打这个标签了，这里再挡一道。
        """
        sql = ("SELECT id,text,ts,scope,tags FROM memory WHERE tier='L0' "
               "AND tags LIKE '%outbound%' AND tags NOT LIKE '%\"bili\"%'")
        args: list = []
        if scope:
            sql += " AND (scope=? OR scope='global')"
            args.append(str(scope))
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 20)))
        rows = self.conn.execute(sql, args).fetchall()
        return [
            {"id": int(r["id"]), "text": str(r["text"]), "ts": float(r["ts"] or 0),
             "scope": str(r["scope"] or ""), "tags": str(r["tags"] or "")}
            for r in rows
        ]

    def sleep_add(self, date: str, text: str) -> dict:
        """每天一条：同一天再写就覆盖旧的那条。"""
        now = time.time()
        self.conn.execute("DELETE FROM sleep_log WHERE date=?", (str(date),))
        self.conn.execute(
            "INSERT INTO sleep_log(date, text, created) VALUES (?,?,?)",
            (str(date), str(text), now),
        )
        self.conn.commit()
        return {"date": date, "text": text}

    def sleep_list(self, limit: int = 30) -> list[dict]:
        rows = self.conn.execute(
            "SELECT date, text, created FROM sleep_log ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
        return [
            {"date": r["date"], "text": r["text"], "created": float(r["created"] or 0)}
            for r in rows
        ]


    # -- 表情包索引：按情绪/关键词找图 ----------------------------------------

    def meme_upsert(self, file: str, emotion: str = "", caption: str = "", keywords: str = "", pack: str = "found") -> dict:
        now = time.time()
        self.conn.execute(
            "INSERT INTO meme(file, emotion, caption, keywords, pack, created, updated) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(file) DO UPDATE SET emotion=excluded.emotion, caption=excluded.caption, "
            "keywords=excluded.keywords, pack=excluded.pack, updated=excluded.updated",
            (str(file), str(emotion), str(caption), str(keywords), str(pack or "found"), now, now),
        )
        self.conn.commit()
        return {"file": file, "emotion": emotion, "caption": caption, "pack": pack}

    def meme_list(self, emotion: str = "", q: str = "", limit: int = 20, pack: str = "") -> list[dict]:
        sql = "SELECT * FROM meme"
        where = []
        params = []
        if pack:
            where.append("pack = ?")
            params.append(pack)
        if emotion:
            where.append("(emotion = ? OR emotion LIKE ?)")
            params.extend([emotion, "%" + emotion + "%"])
        if q:
            where.append("(caption LIKE ? OR keywords LIKE ? OR file LIKE ?)")
            kw = "%" + q + "%"
            params.extend([kw, kw, kw])
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY used_count ASC, RANDOM() LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        rows = self.conn.execute(sql, tuple(params)).fetchall()
        return [
            {"id": int(r["id"]), "file": r["file"], "emotion": r["emotion"],
             "caption": r["caption"], "keywords": r["keywords"], "used_count": int(r["used_count"]),
             "pack": r["pack"] if "pack" in r.keys() else "dafeiyu"}
            for r in rows
        ]

    def _packs_file(self) -> str:
        import os as _os
        d = _os.environ.get("CMEM_DATA_DIR", ".")
        return _os.path.join(d, "meme-packs.json")

    def _packs_file(self) -> str:
        import os as _os
        d = _os.environ.get("CMEM_DATA_DIR", ".")
        return _os.path.join(d, "meme-packs.json")

    def _packs_read(self) -> list[dict]:
        """读原始包配置（保留 cover 等字段）。"""
        import json as _json
        import os as _os
        defaults = [
            {"id": "all", "name": "全部表情包"},
            {"id": "dafeiyu", "name": "大肥鱼"},
            {"id": "user", "name": "用户表情包"},
            {"id": "found", "name": "大肥鱼叼回来的"},
        ]
        try:
            f = self._packs_file()
            if _os.path.exists(f):
                with open(f, encoding="utf-8") as fh:
                    data = _json.load(fh)
                if isinstance(data, list) and data:
                    # 老配置里没有 all 的话补一个（虚拟包：全部表情包）
                    if not any(str(x.get("id")) == "all" for x in data):
                        data.insert(0, {"id": "all", "name": "全部表情包"})
                        self._packs_write(data)
                    return data
        except Exception:
            pass
        return defaults

    def _packs_write(self, arr: list[dict]) -> None:
        import json as _json
        import os as _os
        f = self._packs_file()
        _os.makedirs(_os.path.dirname(f), exist_ok=True)
        with open(f, "w", encoding="utf-8") as fh:
            _json.dump(arr, fh, ensure_ascii=False, indent=2)

    def meme_packs_list(self) -> list[dict]:
        """图库包列表（JSON 文件 + 每包数量）。"""
        import json as _json
        import os as _os
        defaults = [
            {"id": "dafeiyu", "name": "大肥鱼"},
            {"id": "user", "name": "用户表情包"},
            {"id": "found", "name": "大肥鱼叼回来的"},
        ]
        packs = self._packs_read()
        rows = self.conn.execute(
            "SELECT COALESCE(pack, 'dafeiyu') AS p, COUNT(*) AS n FROM meme GROUP BY p"
        ).fetchall()
        counts = {r["p"]: int(r["n"]) for r in rows}
        # 每包第一张图当封面
        covers = {}
        for r in self.conn.execute("SELECT pack, file FROM meme ORDER BY id"):
            pk = r["pack"] if "pack" in r.keys() else "dafeiyu"
            if pk not in covers:
                covers[pk] = r["file"]

        out = []
        for pk in packs:
            pid = str(pk.get("id") or "")
            if not pid:
                continue
            out.append({
                "pack": pid,
                "name": str(pk.get("name") or pid),
                "count": counts.get(pid, 0),
                "cover": str(pk.get("cover") or covers.get(pid, "")),
            })
        # 库里存在但列表里没有的包，也带上
        known = {x["pack"] for x in out}
        for pid, n in counts.items():
            if pid not in known and n > 0:
                out.append({"pack": pid, "name": pid, "count": n})
        # 虚拟包 all（全部表情包）：count = 总数，名字/封面可编辑
        all_cfg = None
        for pk in packs:
            if str(pk.get("id")) == "all":
                all_cfg = pk
                break
        if all_cfg:
            # 按 pack 字段去重（遍历时可能已经带出来一条）
            for x in out:
                if x["pack"] == "all":
                    x["count"] = sum(counts.values())
                    x["virtual"] = True
                    x["name"] = str(all_cfg.get("name") or "全部表情包")
                    x["cover"] = str(all_cfg.get("cover") or x.get("cover") or "")
                    break
            else:
                out.insert(0, {
                    "pack": "all",
                    "name": str(all_cfg.get("name") or "全部表情包"),
                    "count": sum(counts.values()),
                    "cover": str(all_cfg.get("cover") or ""),
                    "virtual": True,
                })
        return out

    def meme_pack_stats(self) -> list[dict]:
        return self.meme_packs_list()

    def meme_pack_add(self, pid: str, name: str) -> dict:
        """新建图库包。"""
        import json as _json
        import os as _os
        pid = str(pid or "").strip()
        name = str(name or "").strip() or pid
        if not pid:
            return {"ok": False, "error": "id required"}
        arr = self._packs_read()
        if any(str(x.get("id")) == pid for x in arr):
            return {"ok": False, "error": "already exists"}
        arr.append({"id": pid, "name": name})
        self._packs_write(arr)
        return {"ok": True, "id": pid, "name": name}

    def meme_pack_update(self, pid: str, name: str = "", cover: str = "") -> dict:
        """改图库名/封面。cover 传空 = 恢复自动（第一张）。"""
        import json as _json
        import os as _os
        pid = str(pid or "").strip()
        if not pid:
            return {"ok": False, "error": "id required"}
        arr = self._packs_read()
        hit = None
        for x in arr:
            if str(x.get("id")) == pid:
                hit = x
                break
        if not hit:
            return {"ok": False, "error": "not found"}
        if name:
            hit["name"] = name
        if cover is not None:
            if cover:
                hit["cover"] = cover
            else:
                hit.pop("cover", None)
        self._packs_write(arr)
        return {"ok": True, "id": pid, "name": hit.get("name"), "cover": hit.get("cover", "")}

    def meme_pack_remove(self, pid: str) -> dict:
        """删图库包（只删列表，不动图）。"""
        import json as _json
        import os as _os
        pid = str(pid or "").strip()
        arr = [x for x in self._packs_read() if str(x.get("id")) != pid]
        self._packs_write(arr)
        return {"ok": True, "removed": pid}

    def meme_mark_used(self, file: str) -> None:
        self.conn.execute("UPDATE meme SET used_count = used_count + 1, updated = ? WHERE file = ?",
                          (time.time(), str(file)))
        self.conn.commit()


    # -- 用户发过的图：按内容 hash 计数 ----------------------------------------

    def scan_seen(self) -> int:
        """扫 mediaDir 下用户发来的图，按内容 hash 计数。返回新图数量。"""
        import hashlib
        import os as _os
        meme_dir = _os.environ.get("CMEM_MEME_DIR", "/home/ubuntu/.dsh/media/onebot/memes")
        media_dir = _os.path.dirname(meme_dir)
        if not _os.path.isdir(media_dir):
            return 0
        exts = (".jpg", ".jpeg", ".png", ".webp", ".gif")
        added = 0
        for name in _os.listdir(media_dir):
            if not name.startswith("media_") or not name.lower().endswith(exts):
                continue
            path = _os.path.join(media_dir, name)
            try:
                with open(path, "rb") as f:
                    h = hashlib.md5(f.read()).hexdigest()
            except Exception:
                continue
            row = self.conn.execute("SELECT count FROM meme_seen WHERE hash=?", (h,)).fetchone()
            now = time.time()
            if row is None:
                self.conn.execute(
                    "INSERT INTO meme_seen(hash, path, count, last_seen) VALUES (?,?,?,?)",
                    (h, path, 1, now),
                )
                added += 1
            else:
                self.conn.execute(
                    "UPDATE meme_seen SET count = count + 1, path=?, last_seen=? WHERE hash=?",
                    (path, now, h),
                )
        self.conn.commit()
        return added

    def seen_liked(self, min_count: int = 2, limit: int = 5) -> list[dict]:
        """用户发过 >= min_count 次的图（他喜欢的）。"""
        rows = self.conn.execute(
            "SELECT hash, path, count, last_seen FROM meme_seen WHERE count >= ? ORDER BY count DESC, last_seen DESC LIMIT ?",
            (int(min_count), max(1, min(int(limit), 20))),
        ).fetchall()
        return [
            {"hash": r["hash"], "path": r["path"], "count": int(r["count"]),
             "last_seen": float(r["last_seen"] or 0)}
            for r in rows
        ]


    # -- 她的见闻：刷到的东西 ------------------------------------------------

    def browsed_add(self, title: str, url: str = "") -> None:
        # 统一 strip：B站标题常带前导空格，不 strip 会导致去重失效
        clean = str(title).strip()
        if clean:
            self.conn.execute(
                "INSERT INTO browsed(title, url, ts) VALUES (?,?,?)",
                (clean[:200], str(url)[:300], time.time()),
            )
            self.conn.commit()

    def browsed_list(self, limit: int = 5) -> list[dict]:
        rows = self.conn.execute(
            "SELECT title, url, ts FROM browsed ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 1000)),),
        ).fetchall()
        return [{"title": r["title"], "url": r["url"], "ts": float(r["ts"] or 0)} for r in rows]


    # -- 情感层：情绪轨迹 ------------------------------------------------------


    def bump_chat(self, delta: int = 1) -> int:
        cur = self.get_state()
        n = int(cur.get("chat_since_wake") or 0) + int(delta)
        self.conn.execute("UPDATE state SET chat_since_wake = ?", (n,))
        self.conn.commit()
        return n

    def reset_chat(self) -> None:
        self.conn.execute("UPDATE state SET chat_since_wake = 0")
        self.conn.commit()

    def in_dnd(self, hour: int | None = None) -> bool:
        s = self.get_state()
        if hour is None:
            hour = time.localtime().tm_hour
        start, end = s["dnd_start"], s["dnd_end"]
        if start <= end:
            return start <= hour < end
        return hour >= start or hour < end


    # -- 导出 / 导入：记忆转移 -------------------------------------------------
    #
    # 为什么不是「直接拷贝 memories.db」：
    #   1. WAL 模式下最近的写入还在 -wal 里，单拷主文件会拿到一个几乎空库
    #      （实测：主文件 4KB，-wal 288KB）。
    #   2. .db 是 SQLite 的物理格式，schema 一变它就不是「记忆」而是「实现细节」。
    # 这里导出的是一行一条 JSON 的中立格式：字段由代码定义，向量按原始
    # float32 字节 base64 编码，跨机器、跨版本无损。

    EXPORT_VERSION = 1

    def export_records(self) -> list[dict]:
        out: list[dict] = []
        for r in self.conn.execute("SELECT * FROM memory ORDER BY id"):
            out.append({
                "type": "memory",
                "id": int(r["id"]),
                "tier": r["tier"],
                "text": r["text"],
                "summary": r["summary"],
                "source_ids": json.loads(r["source_ids"] or "[]"),
                "tags": json.loads(r["tags"] or "[]"),
                "ts": r["ts"],
                "half_life_days": r["half_life_days"],
                # 衰减状态也带走：只搬 text 的话，导回来那一刻所有条目的新近度
                # 都按默认半衰期重算，排序就不一样了（test_transfer 会挂）。
                "memorability": r["memorability"],
                "keywords": json.loads(r["keywords"] or "[]"),
                "stability_days": r["stability_days"],
                "vec_b64": base64.b64encode(r["vec"]).decode("ascii") if r["vec"] else None,
                "vec_dim": r["vec_dim"],
                "vec_model": r["vec_model"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })
        return out

    def export_manifest(self) -> dict:
        """导出时附带的清单：条数 + 内容指纹，用来在另一台机器上核对。"""
        fp = self.fingerprint()
        return {
            "type": "manifest",
            "format": "dsh-remembers-jsonl",
            "version": self.EXPORT_VERSION,
            "exported_at": time.time(),
            "count": fp["count"],
            "with_vectors": fp["with_vectors"],
            "content_sha256": fp["sha256"],
            "schema_version": self.conn.execute(
                "SELECT v FROM meta WHERE k='schema_version'"
            ).fetchone()[0],
        }

    def fingerprint(self) -> dict:
        """内容指纹：不含 id、不含时间戳的创建时间，只对有意义的字段算。

        转移前后指纹一致 = 记忆内容一字未变（id 在 merge 模式下会重排，
        所以不能进指纹）。
        """
        rows = self.conn.execute(
            "SELECT tier, text, ts, vec_dim, summary FROM memory "
            "ORDER BY tier, text, ts"
        ).fetchall()
        h = hashlib.sha256()
        with_vec = 0
        for r in rows:
            h.update(
                f"{r['tier']}|{r['text']}|{float(r['ts']):.3f}"
                f"|{r['vec_dim']}|{r['summary'] or ''}\n".encode("utf-8")
            )
            if (r["vec_dim"] or 0) > 0:
                with_vec += 1
        return {"count": len(rows), "with_vectors": with_vec, "sha256": h.hexdigest()}

    def import_records(self, records: Iterable[dict], mode: str = "merge") -> dict:
        """导入导出记录。

        mode="replace"：清空后导入，保留原 id（整库搬家）
        mode="merge"  ：追加，分配新 id（合并另一台机器的记忆）
        """
        if mode not in {"replace", "merge"}:
            raise ValueError("mode must be 'replace' or 'merge'")

        if mode == "replace":
            self.conn.execute("DELETE FROM memory")
            self.conn.execute("DELETE FROM doc_term")
            self.conn.execute("DELETE FROM term_stat")
            self.conn.execute("DELETE FROM doc_len")
            self.conn.commit()
            self._invalidate_caches()

        imported = skipped = 0
        now = time.time()
        for rec in records:
            if not isinstance(rec, dict):
                skipped += 1
                continue
            if rec.get("type") not in (None, "memory"):
                continue  # manifest 之类的元信息行，跳过
            text = str(rec.get("text") or "").strip()
            if not text:
                skipped += 1
                continue

            vec_blob, vec_dim = None, 0
            b64 = rec.get("vec_b64")
            if b64:
                try:
                    raw = base64.b64decode(b64)
                    vec_blob, vec_dim = raw, len(raw) // 4
                except Exception:  # noqa: BLE001 - 坏向量不至于让整条记忆进不来
                    vec_blob, vec_dim = None, 0

            tags = rec.get("tags") or []
            source_ids = rec.get("source_ids") or []
            ts = float(rec.get("ts") or now)
            half = rec.get("half_life_days")
            half = float(half) if half is not None else None

            explicit_id = int(rec["id"]) if (mode == "replace" and rec.get("id")) else None
            cols = ("tier, text, summary, source_ids, tags, ts, half_life_days, "
                    "memorability, stability_days, keywords, "
                    "vec, vec_dim, vec_model, created_at, updated_at")
            vals = (
                str(rec.get("tier") or "L1"),
                text,
                rec.get("summary"),
                json.dumps(list(source_ids), ensure_ascii=False),
                json.dumps(list(tags), ensure_ascii=False),
                ts,
                half,
                _clamp_memo(rec.get("memorability")),
                (float(rec["stability_days"])
                 if rec.get("stability_days") is not None else None),
                json.dumps(list(rec.get("keywords") or []), ensure_ascii=False),
                vec_blob,
                vec_dim,
                rec.get("vec_model"),
                float(rec.get("created_at") or now),
                float(rec.get("updated_at") or now),
            )
            if explicit_id is not None:
                cur = self.conn.execute(
                    f"INSERT OR REPLACE INTO memory(id, {cols}) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (explicit_id, *vals),
                )
                mem_id = explicit_id
            else:
                cur = self.conn.execute(
                    f"INSERT INTO memory({cols}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", vals)
                mem_id = int(cur.lastrowid)

            self._index_terms(mem_id, text, rec.get("summary"), tags,
                           rec.get("keywords") or [])
            imported += 1

        self.conn.commit()
        self._invalidate_caches()
        return {"imported": imported, "skipped": skipped, "mode": mode, **self.fingerprint()}

    def candidates(self, query: str, top_k: int = 5) -> list[Hit]:
        """宽松召回，只给「判定器」用，不用于回答。

        和 search() 的区别：**不过诚实出口、不设准入阈值**。
        判定「这条新事实该 ADD 还是 UPDATE」时，宁可多看几条不相关的，
        也不能漏掉相关的——漏掉就会错误地 ADD，把矛盾记忆留在库里。
        """
        bm25 = self.bm25_scores(query)
        if not bm25:
            return []
        light = self._light_rows()
        scored: list[tuple[float, int]] = []
        for mid, b in bm25.items():
            meta = light.get(mid)
            if meta is None:
                continue
            tier = meta[2]
            if tier in ("L0", "L2", "L4"):
                continue
            scored.append((b, mid))
        if not scored:
            return []
        scored.sort(reverse=True)
        ids = {mid for _, mid in scored[:top_k]}
        rows = {int(r["id"]): r for r in self.conn.execute(
            f"SELECT * FROM memory WHERE id IN ({','.join('?' * len(ids))})", tuple(ids)
        ).fetchall()}
        out: list[Hit] = []
        for b, mid in scored[:top_k]:
            r = rows.get(mid)
            if r is None:
                continue
            out.append(Hit(
                id=mid, tier=r["tier"], text=r["text"],
                summary=r["summary"], ts=r["ts"], score=b, bm25=b, vec=0.0,
                recency=_recency(r["ts"], r["half_life_days"], time.time()),
                tags=json.loads(r["tags"] or "[]"),
                title=str(r["thread_title"] or ""),
            ))
        return out

    def _load_rows(self, ids: set[int], tiers: Sequence[str] | None,
                   scopes: Sequence[str] | None = None):
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        sql = f"SELECT * FROM memory WHERE id IN ({placeholders})"
        params: list[Any] = list(ids)
        if tiers:
            sql += f" AND tier IN ({','.join('?' * len(tiers))})"
            params.extend(tiers)
        else:
            # 默认检索不召回退役的 L2 和按需召回的 L4。
            sql += " AND tier NOT IN ('L2','L4')"
        if scopes:
            sql += f" AND COALESCE(scope,'global') IN ({','.join('?' * len(scopes))})"
            params.extend(scopes)
        return self.conn.execute(sql, params).fetchall()

    def _log_search(self, query: str, hits: int, top: float | None, bm: float | None,
                    vec: float | None, outcome: str) -> None:
        self.conn.execute(
            "INSERT INTO search_log(ts, query, hits, top_score, top_bm25, top_vec, outcome) "
            "VALUES (?,?,?,?,?,?,?)",
            (time.time(), query[:500], hits, top, bm, vec, outcome),
        )
        self.conn.commit()


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def _pack_vec(vec: Sequence[float] | None) -> tuple[bytes | None, int]:
    if not vec:
        return None, 0
    arr = np.asarray(vec, dtype="<f4")
    return arr.tobytes(), int(arr.size)


def _norm_bm25(score: float) -> float:
    """BM25 绝对分 → [0,1)。饱和映射。

    不能用「除以本批最大值」：只有一个弱候选时它会变成满分。实测中
    「量子纠缠退相干」曾以 0.709 命中一条完全不相关的记忆，就是这个原因。
    """
    if score <= 0:
        return 0.0
    return score / (score + BM25_SATURATION)


def _recency(ts: float, half_life_days: float | None, now: float,
             stability_days: float | None = None,
             active_until: float | None = None) -> float:
    """这条记忆现在「多新」。

    只看真实年龄和它自己的半衰期：半衰期越长，同样年龄算出来的 R 越高 ——
    「越用越牢」就是靠这个体现的，不需要再单独挪锚点。
    窗口内取不低于 RECALL_WINDOW_VALUE，那是「正在聊这件事」的临时高亮。
    """
    span = float(stability_days) if stability_days and float(stability_days) > 0 else half_life_days
    if span is None or float(span) <= 0:
        return 1.0
    age_days = max(0.0, (now - float(ts or 0)) / 86400.0)
    rec = float(2.0 ** (-age_days / float(span)))
    if active_until is not None and now < float(active_until):
        rec = max(rec, RECALL_WINDOW_VALUE)
    return rec


def cos_sim(a: Sequence[float], b: Sequence[float]) -> float:
    va, vb = np.asarray(a, dtype=np.float32), np.asarray(b, dtype=np.float32)
    denom = (float(np.linalg.norm(va)) or 1.0) * (float(np.linalg.norm(vb)) or 1.0)
    return float(np.dot(va, vb) / denom)
