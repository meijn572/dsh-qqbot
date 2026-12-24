"""A frozen single-owner view. All offsets are half-open Unicode code point indices."""
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3

from ..retrieval_023.prototype import Key


@dataclass(frozen=True)
class Event:
    conversation: str
    seq: int
    index: int
    role: str
    ms: int
    text: str
    attachments: tuple = ()


@dataclass(frozen=True)
class Ref:
    conversation: str
    start: str
    end: str
    left: int = 0
    right: int | None = None
    digest: str | None = None


@dataclass(frozen=True)
class Revision:
    text: str
    source_refs: tuple[Ref, ...] = ()
    base: int | None = None
    related: tuple[Key, ...] = ()


def merge(ranges):
    result = []
    for left, right in sorted(ranges):
        if result and left <= result[-1][1]:
            result[-1] = (result[-1][0], max(right, result[-1][1]))
        else:
            result.append((left, right))
    return tuple(result)


def intersect(a, b):
    """Both inputs are sorted, disjoint unions."""
    i = j = 0
    while i < len(a) and j < len(b):
        start, end = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if start < end:
            yield start, end
        if a[i][1] <= b[j][1]:
            i += 1
        else:
            j += 1


def subtract(wanted, known):
    for left, right in wanted:
        if left == right and not known:  # attachment-only message
            yield left, right
        for start, end in known:
            if end <= left:
                continue
            if start >= right:
                break
            if start > left:
                yield left, start
            left = max(left, end)
        if left < right:
            yield left, right


def length(intervals):
    return sum(r-l for l, r in intervals)


def overlap(a, b):
    """Return exact fractions as numerator/denominator. 0/0 is undefined."""
    common = {}
    for eid in sorted(a.keys() & b.keys()):
        size = length(intersect(a[eid], b[eid]))
        if size:
            common[eid] = size
    n = sum(common.values())
    total = sum(length(x) for side in (a,b) for x in side.values()) - n
    return dict(events=(len(common), len(a.keys() | b.keys())), text=(n, total),
                shared_ids=tuple(common))


class Archive:
    def __init__(self, events, versions, heads, edges=(), selected=()):
        self.events = dict(events)
        self.versions = {k:v for k,v in versions.items() if k.node in heads}
        self.visible = {n:Key(n,r) for n,r in heads.items()}
        for k in selected:
            if k not in self.versions:
                raise KeyError(k)
            self.visible[k.node] = k
        if not set(self.visible.values()) <= self.versions.keys():
            raise ValueError("missing visible version")
        self.edges = tuple((p,c) for p,c in edges if p in heads and c in heads and p != c)
        self.by_chat = defaultdict(list)
        self.position = {}
        for eid in sorted(self.events, key=self.order):
            e = self.events[eid]
            if e.role not in ("user","assistant") or not (e.text or e.attachments):
                raise ValueError("invalid message")
            chat = self.by_chat[e.conversation]
            if chat and self.order(chat[-1]) == self.order(eid):
                raise ValueError("ambiguous order")
            self.position[eid] = len(chat)
            chat.append(eid)
        self.by_key = {}
        for k, v in self.versions.items():
            covers = defaultdict(list)
            for ref in v.source_refs:
                for eid, left, right in self.resolve(ref):
                    covers[eid].append((left,right))
            self.by_key[k] = {eid:merge(iv) for eid,iv in covers.items()}

    def order(self, eid):
        e = self.events[eid]
        return e.conversation, e.seq, e.index

    def resolve(self, ref):
        a, b = self.events[ref.start], self.events[ref.end]
        if a.conversation != ref.conversation or b.conversation != ref.conversation:
            raise ValueError("cross-conversation range")
        first, last = self.position[ref.start], self.position[ref.end]
        if last < first:
            raise ValueError("backward range")
        rows = []
        for eid in self.by_chat[ref.conversation][first:last+1]:
            size = len(self.events[eid].text)
            left = ref.left if eid == ref.start else 0
            right = ref.right if eid == ref.end and ref.right is not None else size
            if (type(left) is not int or type(right) is not int or
                    not 0 <= left <= right <= size or (size and left == right)):
                raise ValueError("invalid original text offsets")
            rows.append((eid,left,right))
        if ref.digest is not None and self.fingerprint(rows) != ref.digest:
            raise ValueError("source changed")
        return rows

    def fingerprint(self, rows):
        # Pin both membership and the unsliced original, including order.
        data = [(eid,l,r,vars(self.events[eid])) for eid,l,r in rows]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    @classmethod
    def from_copy(cls, path, owner, selected=()):
        """Read an already isolated native copy without migrations or gap filling."""
        db = sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True)
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            if db.execute("SELECT subject FROM owner").fetchall() != [(owner,)]:
                raise PermissionError("owner mismatch")
            events = {eid:Event(c,s,i,role,ms,text,tuple(json.loads(att)))
                      for eid,c,s,i,role,ms,text,att in db.execute("""
                SELECT event_id,conversation,source_seq,source_index,role,occurred_at_ms,
                       text,attachments FROM dialogue""")}
            heads = dict(db.execute("""SELECT id,head FROM node n WHERE deleted=0
                AND NOT EXISTS (SELECT 1 FROM role_binding b WHERE b.node_id=n.id)"""))
            members = defaultdict(lambda: defaultdict(list))
            for n,r,g,eid in db.execute("""SELECT node_id,revision,segment,event_id FROM
                    evidence ORDER BY node_id,revision,segment,position"""):
                if n in heads:
                    members[Key(n,r)][g].append(eid)
            # Only coalesce consecutive, verified members of one stored group.
            order = cls(events, {}, {})
            def convert(group):
                start = prior = group[0]
                for eid in group[1:]:
                    if (events[prior].conversation != events[eid].conversation or
                            order.position[eid] != order.position[prior]+1):
                        yield Ref(events[start].conversation,start,prior)
                        start = eid
                    prior = eid
                yield Ref(events[start].conversation,start,prior)
            versions = {}
            for n,r,text,base,refs in db.execute(
                    "SELECT node_id,revision,text,base_revision,related FROM revision"):
                if n in heads:
                    key = Key(n,r)
                    versions[key] = Revision(text, tuple(x for group in members[key].values()
                                                         for x in convert(group)), base,
                        tuple(Key(j["node_id"],j["revision"]) for j in json.loads(refs)))
            return cls(events,versions,heads,db.execute("SELECT parent,child FROM edge"),selected)
        finally:
            db.close()
