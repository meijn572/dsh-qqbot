"""Private, owner-scoped retrieval. No dependency on research archives."""
from collections import Counter, defaultdict
from itertools import zip_longest
from typing import Protocol
import json
import math
import re

from recall_frame import deliver


class VectorProvider(Protocol):
    version: str
    def encode(self, text: str, query: bool): ...


def terms(text):
    for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text.lower()):
        if word.isascii():
            if len(word) >= 3:
                yield word
        else:
            for i in range(len(word)-1):
                yield word[i:i+2]


class Index:
    def __init__(self):
        self.post = defaultdict(dict)
        self.size = {}
        self.text = {}
        self.total = 0
        self.vectors = {}
        self.version = None

    def add(self, key, text):
        if key in self.text:
            return
        counts = Counter(terms(text))
        for word, freq in counts.items():
            self.post[word][key] = freq
        self.size[key] = sum(counts.values())
        self.total += self.size[key]
        self.text[key] = text

    def retain(self, keys):
        for key in self.text.keys()-keys:
            for word in set(terms(self.text.pop(key))):
                del self.post[word][key]
                if not self.post[word]:
                    del self.post[word]
            self.total -= self.size.pop(key)
            self.vectors.pop(key,None)

    def lexical(self, query, exclude):
        skip = self.size.keys() & exclude
        n = len(self.size)-len(skip)
        avg = (self.total-sum(self.size[k] for k in skip))/max(1,n) or 1
        scores = defaultdict(float)
        for term in dict.fromkeys(terms(query)):
            posting = self.post.get(term, {})
            df = len(posting)-len(posting.keys() & skip)
            weight = math.log(1+(n-df+.5)/(df+.5))
            for k,f in posting.items():
                if k not in skip:
                    scores[k] += weight*f*2.2/(f+1.2*(.35+.65*self.size[k]/avg))
        return scores

    def vector(self, provider, query, exclude):
        if self.version != provider.version:
            self.vectors.clear()
            self.version = provider.version
        # Keys are immutable Event IDs or (node, revision) in this owner database.
        scores = {}
        remaining = 8
        for k,text in self.text.items():
            if k in exclude:
                continue
            if k not in self.vectors:
                if not remaining:
                    return None
                self.vectors[k] = unit(provider.encode(text, False))
                remaining -= 1
            v = self.vectors[k]
            if len(v)!=len(query):
                raise ValueError("vector dimension")
            scores[k] = sum(x*y for x,y in zip(query,v))
        return scores


def unit(vector):
    values = tuple(map(float,vector))
    norm = math.hypot(*values)
    if not norm or not math.isfinite(norm):
        raise ValueError("invalid vector")
    return tuple(x/norm for x in values)


def fuse(lexical, vector, limit):
    def rank(scores):
        return sorted(scores,key=lambda k:(-scores[k],k))[:limit]
    stream = (k for pair in zip_longest(rank(vector or {}),rank(lexical)) for k in pair if k is not None)
    return list(dict.fromkeys(stream))[:limit]


class GraphView:
    def __init__(self, db, previous):
        self.index = previous.index if previous else Index()
        self.groups = defaultdict(list)
        self.reverse = defaultdict(list)
        self.adj = defaultdict(list)
        self.text = {}
        heads = {}
        refs = []
        for node,head,rev,body,base,related in db.execute("""
            SELECT n.id,n.head,r.revision,r.text,r.base_revision,r.related
            FROM node n JOIN revision r ON r.node_id=n.id
            WHERE n.deleted=0 AND NOT EXISTS (SELECT 1 FROM role_binding b WHERE b.node_id=n.id)
            ORDER BY n.id,r.revision"""):
            k = node,rev
            self.text[k] = body
            if head==rev:
                heads[node] = k
                self.index.add(k,body)
            if base:
                refs.append((k,(node,base),"前版","后版"))
            for item in json.loads(related):
                refs.append((k,(item["node_id"],item["revision"]),"引用","被引用"))
        self.index.retain(set(heads.values()))
        for a,b,t,u in refs:
            if b in self.text:
                self.adj[a,"ref"].append((t,b))
                self.adj[b,"ref"].append((u,a))
        for parent,child in db.execute("SELECT parent,child FROM edge ORDER BY parent,child"):
            if parent in heads and child in heads:
                self.adj[heads[parent],"down"].append(("子",heads[child]))
                self.adj[heads[child],"up"].append(("父",heads[parent]))
        for node,rev,segment,eid in db.execute("""
            SELECT e.node_id,e.revision,e.segment,e.event_id FROM evidence e
            JOIN node n ON n.id=e.node_id AND n.head=e.revision
            ORDER BY e.node_id,e.revision,e.segment,e.position"""):
            k = node,rev
            if k not in self.index.text:
                continue
            groups = self.groups[k]
            if len(groups)==segment:
                groups.append([])
            groups[segment].append(eid)
        self.members = {k:dict.fromkeys(e for group in groups for e in group)
                        for k,groups in self.groups.items()}
        for k,ids in self.members.items():
            for eid in ids:
                self.reverse[eid].append(k)

    def neighbors(self, key, mode):
        if mode=="shared":
            for e in self.members.get(key,()):
                for dest in self.reverse[e]:
                    yield "共源",dest
        else:
            yield from self.adj.get((key,mode),())

    def walk(self, roots, events, limit, budget=512):
        paths = defaultdict(list)
        overlap = []
        todo = [(k,(),self.neighbors(k,m)) for k in roots for m in ("up","down","shared","ref")]
        scans = 0
        while todo and scans<budget:
            children = []
            while todo and scans<budget:
                active = []
                for root,steps,it in todo:
                    if scans>=budget:
                        break
                    edge = next(it,None)
                    if not edge:
                        continue
                    scans += 1
                    active.append((root,steps,it))
                    tag,k = edge
                    if k==root or any(prev==k for _,prev in steps):
                        continue
                    path = (root,steps+(edge,))
                    if path in paths[k]:
                        continue
                    paths[k].append(path)
                    if tag=="共源":
                        a,b = self.members[root].keys(),self.members[k].keys()
                        def counts(ids):
                            return len(ids),sum(len(events[e]["text"]) for e in ids)
                        both,union = counts(a&b),counts(a|b)
                        overlap.append([root,k,[both[0],union[0]],[both[1],union[1]]])
                    if not steps and tag in ("父","子"):
                        children.extend((root,(edge,),self.neighbors(k,m)) for m in ("up","down"))
                todo = active
            todo = children
        graph = [k for k in paths if k not in roots][:limit]
        return graph,paths,dict(scans=scans,overlap=overlap)


class Recall:
    def __init__(self, db, provider=None, meter=None):
        self.db,self.provider,self.meter = db,provider,meter
        self.graph = self.revision = None
        self.events,self.index,self.high = {},Index(),0

    def snapshot(self):
        db = self.db
        if db.in_transaction:
            raise ValueError("recall needs committed data")
        with db:
            db.execute("BEGIN")
            rev,high = db.execute("""SELECT revision,(SELECT coalesce(max(row_id),0) FROM dialogue)
                                      FROM graph_state WHERE singleton=1""").fetchone()
            if self.revision!=rev:
                self.graph = GraphView(db,self.graph)
                self.revision = rev
            for r in db.execute("SELECT * FROM dialogue WHERE row_id>? AND row_id<=? ORDER BY row_id",
                                (self.high,high)):
                self.index.add(r["event_id"],r["text"])
                self.events[r["event_id"]] = r
                self.high = r["row_id"]

    def plan(self, query, exclude, exposure, prefix, n=3,e=3,g=3,ratio=.25):
        if any(type(v)!=int or not 0<=v<=64 for v in (n,e,g)) or ratio not in (0,.25,.5,1):
            raise ValueError("invalid recall settings")
        self.snapshot()
        graph = self.graph
        skip = set(exclude)
        nv = ev = None
        status = "disabled"
        if self.provider:
            try:
                q = unit(self.provider.encode(query,True))
                nv = graph.index.vector(self.provider,q,set())
                ev = self.index.vector(self.provider,q,skip)
                status = "ready" if nv is not None and ev is not None else "warming"
            except Exception:
                nv = ev = None
                status = "failed"
        roots = fuse(graph.index.lexical(query,set()),nv,n)
        hits = fuse(self.index.lexical(query,skip),ev,e)
        extra,paths,stats = graph.walk(roots,self.events,g)
        answer = deliver(graph,self.events,roots,hits,extra,paths,exposure,prefix,ratio,self.meter)
        answer["stats"].update(stats,graph_revision=self.revision,through=self.high,
                               vector=status,direct=roots,hits=hits,graph=extra)
        return answer
