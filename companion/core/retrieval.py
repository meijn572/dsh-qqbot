"""Private, owner-scoped retrieval. No dependency on research archives."""
from collections import Counter, defaultdict, deque
from threading import Condition, Thread
import time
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


class Warmup:
    """Only immutable keys/text cross into this worker. Node keys are tuples, events strings."""
    def __init__(self):
        self.cv = Condition()
        self.thread = self.provider = self.version = None
        self.closed = self.failed = False
        self.epoch = 0
        self.ready = {}
        self.pending = {}
        self.queue = deque()

    def refresh(self, provider, nodes, events, changed, added):
        with self.cv:
            version = provider.version if provider else None
            reset = provider is not self.provider or version != self.version
            if reset:
                self.epoch += 1
                self.provider, self.version = provider, version
                self.failed = False
                self.ready.clear()
                self.pending.clear()
                self.queue.clear()
            if not provider or self.closed or self.failed:
                return
            if reset or changed:
                for mapping in (self.pending,self.ready):
                    for k in list(mapping):
                        if isinstance(k,tuple) and k not in nodes:
                            del mapping[k]
                for k,text in nodes.items():
                    if k not in self.pending and k not in self.ready:
                        self.pending[k] = text
                        self.queue.append(k)
            for k in events if reset else added:
                self.pending[k] = events[k]
                self.queue.append(k)
            if self.queue and not self.thread:
                try:
                    worker = Thread(target=self.run,daemon=True,name="companion-vectors")
                    worker.start()
                    self.thread = worker
                except RuntimeError:
                    self.fail()
            self.cv.notify_all()

    def fail(self):
        self.failed = True
        self.ready.clear()
        self.queue.clear()
        self.pending.clear()
        self.cv.notify_all()

    def run(self):
        while True:
            for _ in range(4):
                with self.cv:
                    self.cv.wait_for(lambda: self.closed or self.queue)
                    if self.closed:
                        return
                    k = self.queue.popleft()
                    if k not in self.pending:
                        continue
                    text,provider,epoch = self.pending[k],self.provider,self.epoch
                try:
                    vector = unit(provider.encode(text,False))
                except Exception:
                    with self.cv:
                        if self.epoch==epoch and k in self.pending:
                            self.fail()
                    continue
                with self.cv:
                    if self.closed:
                        return
                    if self.epoch==epoch and k in self.pending:
                        self.ready[k] = vector
                        del self.pending[k]
                        self.cv.notify_all()
            time.sleep(.01)

    def rank(self, query, exclude):
        with self.cv:
            provider = self.provider
            state = ("disabled" if not provider else "failed" if self.failed else
                     "warming" if self.pending else "ready")
            stats = dict(vector=state,vectorVersion=self.version,readyCount=len(self.ready),
                         pendingCount=len(self.pending))
            if not self.ready or not re.search(r"[a-zA-Z0-9\u3400-\u9fff]",query):
                return {},{},stats
            snapshot = self.ready.copy()
        try:
            q = unit(provider.encode(query,True))
            nodes,events = {},{}
            for k,v in snapshot.items():
                if k in exclude:
                    continue
                if len(v)!=len(q):
                    raise ValueError("vector dimension")
                target = nodes if isinstance(k,tuple) else events
                target[k] = sum(a*b for a,b in zip(q,v))
            return nodes,events,stats
        except Exception:
            with self.cv:
                self.fail()
            stats.update(vector="failed",readyCount=0,pendingCount=0)
            return {},{},stats

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify_all()
        if self.thread:
            self.thread.join(timeout=1)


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
        self.warm = Warmup()
        self.graph = self.revision = None
        self.events,self.index,self.high = {},Index(),0

    def snapshot(self):
        db = self.db
        if db.in_transaction:
            raise ValueError("recall needs committed data")
        added = []
        with db:
            db.execute("BEGIN")
            rev,high = db.execute("""SELECT revision,(SELECT coalesce(max(row_id),0) FROM dialogue)
                                      FROM graph_state WHERE singleton=1""").fetchone()
            changed = self.revision!=rev
            if changed:
                self.graph = GraphView(db,self.graph)
                self.revision = rev
            for r in db.execute("SELECT * FROM dialogue WHERE row_id>? AND row_id<=? ORDER BY row_id",
                                (self.high,high)):
                self.index.add(r["event_id"],r["text"])
                self.events[r["event_id"]] = r
                self.high = r["row_id"]
                added.append(r["event_id"])
        self.warm.refresh(self.provider,self.graph.index.text,self.index.text,changed,added)

    def plan(self, query, exclude, exposure, prefix, n=3,e=3,g=3,ratio=.25,
             candidate_limit=32,token_cap=4096):
        if any(type(v)!=int or v<0 for v in (candidate_limit,token_cap)):
            raise ValueError("invalid original bounds")
        if any(type(v)!=int or not 0<=v<=64 for v in (n,e,g)) or ratio not in (0,.25,.5,1):
            raise ValueError("invalid recall settings")
        self.snapshot()
        graph = self.graph
        skip = set(exclude)
        nv,ev,vector_stats = self.warm.rank(query,skip)
        roots = fuse(graph.index.lexical(query,set()),nv,n)
        hits = fuse(self.index.lexical(query,skip),ev,e)
        extra,paths,stats = graph.walk(roots,self.events,g)
        answer = deliver(graph,self.events,roots,hits,extra,paths,exposure,prefix,ratio,self.meter,
                         candidate_limit,token_cap)
        answer["stats"].update(stats,graph_revision=self.revision,through=self.high,
                               direct=roots,hits=hits,graph=extra,**vector_stats)
        return answer
