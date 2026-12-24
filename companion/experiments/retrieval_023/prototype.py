"""Read-only research prototype. No host hooks, storage writes or model calls."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import zip_longest
import json
import math
from pathlib import Path
import re
import sqlite3


@dataclass(frozen=True, order=True)
class Key:
    node: str
    rev: int

    def wire(self):
        return [self.node, self.rev]


@dataclass(frozen=True)
class Version:
    text: str
    segments: tuple = ()  # ordered tuples of Event IDs
    base: int | None = None
    related: tuple = ()   # exact Keys


@dataclass(frozen=True)
class PathInfo:
    start: Key
    steps: tuple          # (direction, destination Key) pairs
    event: str | None = None

    def wire(self):
        return [self.start.wire(), [[d, k.wire()] for d, k in self.steps],
                self.event, len(self.steps)]


def lexical_terms(text):
    for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text.lower()):
        if word.isascii():
            if len(word) >= 3:
                yield word
        else:
            for n in range(len(word) - 1):
                yield word[n:n+2]


class BM25:
    """Same analyzer and saturation as RETRIEVAL-021. One index per object type."""
    def __init__(self, docs):
        self.post = defaultdict(dict)
        self.length = {}
        for key, text in docs.items():
            words = list(lexical_terms(text))
            self.length[key] = len(words)
            for word in words:
                posting = self.post[word]
                posting[key] = posting.get(key, 0) + 1
        self.avg = sum(self.length.values()) / max(len(docs), 1) or 1
        self.idf = {w: math.log(1 + (len(docs)-len(p)+.5)/(len(p)+.5))
                    for w, p in self.post.items()}

    def score(self, query):
        scores = defaultdict(float)
        for w in dict.fromkeys(lexical_terms(query)):
            for k, f in self.post.get(w, {}).items():
                scores[k] += self.idf[w]*f*2.2/(f+1.2*(.35+.65*self.length[k]/self.avg))
        return dict(scores)


def positions(keys):
    return {key: r for r, key in enumerate(keys, 1)}


def ranking(scores):
    return sorted(scores, key=lambda key: (-scores[key], key))


class Snapshot:
    """Single authorized, frozen scope. One chosen revision per node for discovery."""
    def __init__(self, versions, heads, edges, events, selected=None):
        self.versions = {k: v for k, v in versions.items() if k.node in heads}
        self.heads = {n: Key(n, rev) for n, rev in heads.items()}
        self.visible = dict(self.heads)
        for key in selected or ():
            if key not in self.versions:
                raise KeyError(key)
            self.visible[key.node] = key
        self.events = dict(events)
        self.up, self.down = defaultdict(set), defaultdict(set)
        for parent, child in edges:
            if parent in heads and child in heads and parent != child:
                p, c = self.visible[parent], self.visible[child]
                self.up[c].add(p)
                self.down[p].add(c)
        self.sources, self.refs = defaultdict(set), defaultdict(set)
        for key in self.visible.values():
            version = self.versions[key]
            for group in version.segments:
                for event in group:
                    if event in self.events:
                        self.sources[event].add(key)
        for key, version in self.versions.items():
            if version.base is not None:
                prior = Key(key.node, version.base)
                if prior in self.versions and prior != key:
                    self.refs[key].add(("base", prior))
                    self.refs[prior].add(("successor", key))
            for ref in version.related:
                if ref in self.versions and ref != key:
                    self.refs[key].add(("related", ref))
                    self.refs[ref].add(("referenced_by", key))
        for index in (self.up, self.down, self.sources, self.refs):
            for item in index:
                index[item] = tuple(sorted(index[item]))
        self.lexical = BM25({k: self.versions[k].text for k in self.visible.values()})
        self.originals = BM25({k: v["text"] for k, v in self.events.items()})

    @classmethod
    def from_copy(cls, path, selected=None):
        """Offline, authorized single-owner Companion snapshot only. No migrations."""
        db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            heads = dict(db.execute("""
                SELECT id,head FROM node n WHERE deleted=0 AND NOT EXISTS
                (SELECT 1 FROM role_binding r WHERE r.node_id=n.id)
            """))
            groups = defaultdict(lambda: defaultdict(list))
            for n, rev, seg, eid in db.execute("""
                SELECT node_id,revision,segment,event_id FROM evidence
                ORDER BY node_id,revision,segment,position
            """):
                if n in heads:
                    groups[Key(n, rev)][seg].append(eid)
            versions = {}
            for n, rev, base, text, refs in db.execute(
                "SELECT node_id,revision,base_revision,text,related FROM revision"
            ):
                if n in heads:
                    key = Key(n, rev)
                    versions[key] = Version(
                        text, tuple(map(tuple, groups[key].values())), base,
                        tuple(Key(x["node_id"], x["revision"]) for x in json.loads(refs)))
            events = {eid: dict(conversation=c, role=r, time=t, text=s,
                                attachments=json.loads(att))
                      for eid, c, r, t, s, att in db.execute(
                          "SELECT event_id,conversation,role,occurred_at_ms,text,attachments FROM dialogue")}
            return cls(versions, heads, db.execute("SELECT parent,child FROM edge"), events, selected)
        finally:
            db.close()

    def search_events(self, query):
        return ranking(self.originals.score(query))

    def search(self, query, vector_scores, method="alternate"):
        """Supplied query-to-node cosine scores must belong to this exact snapshot."""
        if any(k != self.visible.get(k.node) or not math.isfinite(v)
               for k, v in vector_scores.items()):
            raise ValueError("invalid version or vector score")
        lexical = self.lexical.score(query)
        vr, br = positions(ranking(vector_scores)), positions(ranking(lexical))
        if method == "alternate":
            mixed = dict.fromkeys(k for pair in zip_longest(vr, br) for k in pair if k is not None)
        elif method == "rrf":
            scores = defaultdict(float)
            for route in (vr, br):
                for key, rank in route.items():
                    if rank <= 20:
                        scores[key] += 1 / (60 + rank)
            mixed = {k: scores[k] for k in ranking(scores)}
        else:
            raise ValueError("unknown query fusion")
        trace = {k: dict(vector_rank=vr.get(k), bm25_rank=br.get(k),
                         vector=vector_scores.get(k), bm25=lexical.get(k),
                         fusion_rank=i, fusion=mixed[k])
                 for i, k in enumerate(mixed, 1)}
        for k in (vr.keys() | br.keys()) - mixed.keys():
            trace[k] = dict(vector_rank=vr.get(k), bm25_rank=br.get(k),
                            vector=vector_scores.get(k), bm25=lexical.get(k),
                            fusion_rank=None, fusion=None)
        return list(mixed), trace

    def expand(self, keys, present=()):
        """Only return missing complete events. Caller commits IDs after actual delivery."""
        known = set(present)
        groups, bodies = [], {}
        for key in dict.fromkeys(keys):
            for index, group in enumerate(self.versions[key].segments):
                for event in group:
                    if event not in self.events:
                        raise KeyError("incomplete evidence segment")
                    if event not in known:
                        bodies[event] = self.events[event]
                groups.append([key.wire(), index, list(group)])
        return dict(segments=groups, events=bodies)

    def _edges(self, key, direction):
        if direction == "shared":
            seen = set()
            for group in self.versions[key].segments:
                for eid in group:
                    if eid not in seen:
                        seen.add(eid)
                        for j in self.sources.get(eid, ()):
                            yield direction, j, eid
        elif direction == "revisions":
            for tag, j in self.refs.get(key, ()):
                yield tag, j, None
        else:
            table = self.up if direction == "up" else self.down
            for j in table.get(key, ()):
                yield direction, j, None

    def discover(self, seeds, depth=2, shared=True, revisions=True, limit=512):
        """Round-robin within BFS layers. Only structural paths recurse."""
        if depth not in (0, 1, 2) or limit < 0:
            raise ValueError("depth 0..2 and nonnegative work limit required")
        starts = tuple(dict.fromkeys(seeds))
        paths = defaultdict(list)
        streams = []
        for s in starts:
            if s != self.visible.get(s.node):
                raise KeyError("select the desired revision when creating the snapshot")
            modes = ["up", "down"] if depth else []
            if shared:
                modes.append("shared")
            if revisions:
                modes.append("revisions")
            for direction in modes:
                streams.append((s, (), direction, self._edges(s, direction)))
        scanned = 0
        visited = set()
        while streams:
            children = []
            while streams:
                active = []
                for root, prefix, mode, stream in streams:
                    edge = next(stream, None)
                    if edge is None:
                        continue
                    if scanned == limit:
                        return Discovery(starts, paths, scanned, True,
                                         (root, prefix, mode))
                    scanned += 1
                    active.append((root, prefix, mode, stream))
                    tag, dest, eid = edge
                    if dest == root or any(dest == k for _, k in prefix):
                        continue
                    steps = prefix + ((tag, dest),)
                    paths[dest].append(PathInfo(root, steps, eid))
                    if tag in ("up", "down") and len(steps) < depth:
                        if (root, dest) not in visited:
                            visited.add((root, dest))
                            for direction in ("up", "down"):
                                children.append((root, steps, direction, self._edges(dest, direction)))
                streams = active
            streams = children
        return Discovery(starts, paths, scanned, False, None)


@dataclass
class Discovery:
    starts: tuple
    paths: dict
    scanned: int
    work_truncated: bool
    next_direction: tuple | None

    def candidates(self):
        direct = set(self.starts)
        return [k for k in self.paths if k not in direct]
