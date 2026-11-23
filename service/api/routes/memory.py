"""记忆路由逻辑：写入、检索、遗忘。"""
from __future__ import annotations

from memory_core import MemoryInput


def ingest(store, lock, embedder, body: dict) -> dict:
    text = (body.get("text") or "").strip()
    if not text:
        raise ValueError("text is required")
    tier = str(body.get("tier") or "L1")
    vec = None
    vec_model = None
    if body.get("embed", True) and embedder.enabled:
        vec = embedder.embed_one(text)
        vec_model = embedder.model if vec else None
    with lock:
        mid = store.add(MemoryInput(
            text=text,
            tier=tier,
            summary=body.get("summary"),
            source_ids=body.get("source_ids"),
            tags=body.get("tags"),
            ts=body.get("ts"),
            half_life_days=body.get("half_life_days"),
            vec=vec,
            vec_model=vec_model,
            user_id=str(body.get("user_id") or ""),
            scope=str(body.get("scope") or "global"),
            nickname=str(body.get("nickname") or ""),
        ))
    return {
        "ok": True,
        "id": mid,
        "embedded": vec is not None,
        "embedding_error": None if vec or not embedder.enabled else embedder.last_error,
    }


def _norm_title(text: str) -> str:
    """标题归一：去空白和标点，只留字。

    她可能写成「恋人这层认了」「恋人 这层认了」「恋人-这层认了」，
    这些都该算同一个。
    """
    import re as _re
    return _re.sub(r"[\s\-_·,，。.、:：;；!！?？()（）\[\]【】「」『』]+", "",
                   str(text or ""))


def read_event(store, body: dict) -> dict:
    """按标题（或 id）取一条 L3 的正文和全部原话。

    和 search_events 的分工：
      search_events  不确定是哪条 → 按意思搜
      read_event     看过标题 → 按标题精确取，不会混进别的事件

    容错只做三层：完全一致、去标点后一致、标题互相包含。
    不做拼音、编辑距离、语义 —— 那些是 search_events 的活。
    """
    title = str(body.get("title") or "").strip()
    try:
        mid = int(body.get("id") or 0)
    except (TypeError, ValueError):
        mid = 0
    if not title and not mid:
        return {"ok": False, "error": "title 或 id 必须给一个"}

    rows: list[dict] = []
    if mid:
        got = store.conn.execute(
            "SELECT id, thread_title, text, ts, thread_status "
            "FROM memory WHERE id=? AND tier='L3'", (mid,)).fetchone()
        if got:
            rows.append(dict(got))

    if not rows and title:
        target = _norm_title(title)
        if target:
            all_rows = store.conn.execute(
                "SELECT id, thread_title, text, ts, thread_status "
                "FROM memory WHERE tier='L3' AND thread_title IS NOT NULL "
                "AND thread_title != '' ORDER BY ts DESC").fetchall()
            exact, contains = [], []
            for r in all_rows:
                got_title = _norm_title(r["thread_title"])
                if got_title == target:
                    exact.append(dict(r))
                elif target in got_title or got_title in target:
                    contains.append(dict(r))
            # 完全一致优先；没有再退到包含
            rows = exact or contains

    if not rows:
        return {"ok": True, "count": 0, "items": [],
                "note": "没找到这个标题的事件。不确定标题的话用 search_events 按意思搜。"}

    quotes = _l3_quotes_by_batch(store, rows)
    import time as _time
    items = []
    for r in rows[:5]:
        stamp = ""
        try:
            ts = float(r["ts"] or 0)
            if ts:
                stamp = _time.strftime("%m-%d %H:%M",
                                       _time.localtime(ts))
        except (TypeError, ValueError, OSError):
            stamp = ""
        items.append({
            "id": int(r["id"]),
            "title": str(r["thread_title"] or ""),
            "status": str(r["thread_status"] or ""),
            "time": stamp,
            "text": str(r["text"] or "")[:1200],
            "quotes": quotes.get(int(r["id"]), []),
        })
    return {"ok": True, "count": len(items), "items": items}


def _l3_quotes_by_batch(store, l3_rows, max_chars: int = 12000) -> dict:
    """按批取 L3 的原话。

    返回 {l3_id: [原话行, ...]}。批号来自 memory.segment_ids，重放算出批内容。

    为什么要整批而不是挑几句：用户的要求是「查原话要够全面」。
    原来挑 2-3 句是替她决定哪些重要，反而可能正好漏掉她想找的那句。
    """
    import json as _json
    import time as _time

    from batch_index import BatchIndex

    try:
        # 必须用和归并时同一份配置。
        # server._load_config() 读的是 remembers-data 下那份，里面没有 segment 段，
        # 会退回默认阈值（idle=300/span=10）→ 重放出 599 批而不是 338 批，
        # 批号含义变了，segment_ids 指向的就成了别的段。
        cfg: dict = {}
        try:
            import json as _j
            import os as _os
            path = _os.environ.get("CMEM_MAIN_CONFIG") or ""
            if path and _os.path.exists(path):
                cfg = _j.loads(open(path, encoding="utf-8").read()) or {}
        except Exception:  # noqa: BLE001
            cfg = {}
        idx = BatchIndex(store.conn, cfg)
    except Exception as exc:  # noqa: BLE001
        print(f"[quotes] BatchIndex 失败: {exc!r}", flush=True)
        return {}

    # Hit.to_dict() 只带固定字段，没有 segment_ids —— 得回库里取。
    ids = [int(r.get("id") or 0) for r in l3_rows if r.get("id")]
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    seg_raw: dict[int, str] = {}
    for r in store.conn.execute(
            f"SELECT id, segment_ids FROM memory WHERE id IN ({marks})", ids):
        seg_raw[int(r["id"])] = str(r["segment_ids"] or "")

    # 行号是稳定的，批号不是 —— 先按链接反查，再说别的。
    # 关系方向：child=派生出来的 L3，parent=它的来源。
    linked: dict[int, list[int]] = {}
    if ids:
        marks = ",".join("?" for _ in ids)
        for r in store.conn.execute(
                f"SELECT l.child_id AS cid, m.id AS sid, m.tier AS tier "
                f"FROM memory_links l JOIN memory m ON m.id = l.parent_id "
                f"WHERE l.child_id IN ({marks}) ORDER BY m.ts", ids):
            if str(r["tier"]) == "L0":
                linked.setdefault(int(r["cid"]), []).append(int(r["sid"]))

    out: dict[int, list[str]] = {}
    for row in l3_rows:
        mid = int(row.get("id") or 0)
        if not mid:
            continue

        # 一、按链接里的 L0 现算批次（正确路径）
        segs: list[int] = []
        for l0_id in linked.get(mid) or []:
            try:
                b = idx.batch_of(l0_id)
            except Exception:  # noqa: BLE001
                b = None
            if b is not None and b not in segs:
                segs.append(b)

        # 二、没有链接才退回存的批号（老数据，可能已经错位）
        if not segs:
            raw = seg_raw.get(mid, "").strip()
            if not raw or raw in ("[]", ""):
                print(f"[quotes] #{mid} 没有 segment_ids 也没链接", flush=True)
                continue
            try:
                segs = [int(x) for x in _json.loads(raw)]
            except Exception:  # noqa: BLE001
                continue

        l0_ids = idx.l0_of(segs)
        if not l0_ids:
            print(f"[quotes] #{mid} segs={segs} 但取不到 L0", flush=True)
            continue
        marks = ",".join("?" for _ in l0_ids)
        lines: list[str] = []
        used = 0
        for r in store.conn.execute(
                f"SELECT id, ts, text FROM memory WHERE id IN ({marks}) ORDER BY ts",
                l0_ids):
            text = " ".join(str(r["text"] or "").split())
            if not text:
                continue
            if used + len(text) > max_chars:
                rest = len(l0_ids) - len(lines)
                if rest > 0:
                    lines.append(f"…（还有 {rest} 条没列出）")
                break
            stamp = ""
            try:
                ts = float(r["ts"] or 0)
                if ts:
                    stamp = _time.strftime("%m-%d %H:%M ", _time.localtime(ts))
            except (TypeError, ValueError, OSError):
                stamp = ""
            lines.append(f"{stamp}{text}"[:400])
            used += len(text)
        if lines:
            out[mid] = lines
    return out


def search(store, embedder, body: dict) -> dict:
    query = (body.get("query") or "").strip()
    focus = body.get("focus")
    if not query and not focus:
        raise ValueError("query or focus is required")
    qvec = None
    if embedder.enabled and body.get("embed_query", True):
        qvec = embedder.embed_one(query or focus or "")
    hits = store.search(
        query=query,
        query_vec=qvec,
        top_k=int(body.get("top_k") or 6),
        scopes=body.get("scopes") or None,
        tiers=body.get("tiers"),
        # 相关性下限。默认 0.30 太松：实测查「恋人 那晚」，
        # 0.33 的「降温拿奶茶」、0.31 的「深夜讲故事」都被搜出来了。
        min_fused=float(body.get("min_fused") or 0.45),
        focus=focus,
    )
    hit_dicts = [h.to_dict() for h in hits]

    # 搜到 L3 时把原话一起带上 —— 一次给全，不做「先给目录再展开」。
    # 实测一次调用的固定成本约 197K 字，而目录只省 450 字，
    # 多一步调用完全不划算（多花的是省下内容的四百多倍）。
    with_quotes = bool(body.get("with_quotes"))
    if with_quotes:
        l3_rows = [h for h in hit_dicts if str(h.get("tier") or "") == "L3"]
        if l3_rows:
            quotes = _l3_quotes_by_batch(store, l3_rows)
            for h in hit_dicts:
                got = quotes.get(int(h.get("id") or 0))
                if got:
                    h["quotes"] = got

    return {
        "ok": True,
        "query": query,
        "hits": hit_dicts,
        "count": len(hit_dicts),
        "embedding_used": qvec is not None,
    }


def forget(store, lock, mem_id: int) -> dict:
    with lock:
        ok = store.forget(int(mem_id))
    return {"ok": ok, "id": int(mem_id)}
