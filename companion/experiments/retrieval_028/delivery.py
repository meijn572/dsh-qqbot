"""Offline projection of a single frozen retrieval. No policy or model client."""
from copy import copy
from dataclasses import dataclass
from datetime import datetime
from itertools import zip_longest

from ..retrieval_024.delivery import encode
from ..retrieval_024.sources import merge
from ..retrieval_025.delivery import Context, Plan


@dataclass
class Frame:
    packet: dict
    coverage: dict
    tokens: int


class Frozen:
    def __init__(self, db, walk, hits, meter, limit=3, namespace=None, event_first=True):
        self.db, self.walk, self.hits = db, walk, tuple(dict.fromkeys(hits))
        self.meter = meter
        ctx = Context(db,namespace)
        self.namespace = ctx.namespace
        full = ctx.plan(walk,self.hits,meter,limit)
        self.full = Frame(full.packet,full.after.coverage,full.tokens)
        self.keys = walk[0].starts
        self.graph = full.graph
        self.units = tuple(self._ordered(event_first))
        self.empty = self.project(0)
        assert self.project(len(self.units)) == self.full

    def _ordered(self, event_first):
        # Rank within each channel, event first on a tie. Merge BEFORE budgeting.
        seen = set()
        for event,key in zip_longest(self.hits,self.keys):
            refs = self.db.by_key[key] if key is not None else {}
            direct = [event] if event is not None else []
            sources = sorted(refs,key=self.db.order)
            for eid in (direct+sources if event_first else sources+direct):
                for iv in self.full.coverage[eid]:
                    if eid!=event and not any(iv[0]<=a and b<=iv[1] for a,b in refs[eid]):
                        continue
                    if (eid,iv) not in seen:
                        seen.add((eid,iv))
                        yield eid,iv

    def project(self, count, initial_context=None):
        selected = {}
        for eid,iv in self.units[:count]:
            selected[eid] = merge((*selected.get(eid,()),iv))
        # A view of just the selected references. Never modify the frozen archive.
        view = copy(self.db)
        view.by_key = {}
        for k in self.keys:
            view.by_key[k] = {}
            for eid,ranges in self.db.by_key[k].items():
                kept = tuple((a,b) for a,b in ranges if any(
                    l<=a and b<=r for l,r in selected.get(eid,())))
                if kept:
                    view.by_key[k][eid] = kept
        events = [e for e in self.hits if e in selected]
        ctx = Context(view,self.namespace)
        if initial_context is not None:
            ctx.prefix = initial_context.prefix
        after,packet,cost = ctx._project(self.keys,events,self.graph,self.walk[0].paths,self.meter)
        assert after.coverage==selected
        if initial_context is not None:
            after.linked.clear()
            initial_context.visible = after
        return Frame(packet,after.coverage,cost)

    def curve(self):
        yield 0,self.empty
        previous = self.empty
        pending = iter((25,50,75))
        pct = next(pending)
        for i in range(1,len(self.units)+1):
            frame = self.project(i)
            while pct and 100*(frame.tokens-self.empty.tokens)>pct*(self.full.tokens-self.empty.tokens):
                yield pct,previous
                pct = next(pending,None)
            if pct is None:
                break
            previous = frame
        if pct:
            yield pct,previous
            for value in pending:
                yield value,previous
        yield 100,self.full


class OnDemand:
    """One private instance per context. Reset discards every expansion capability."""
    def __init__(self, frozen, namespace=None):
        self.f = frozen
        self.ctx = Context(frozen.db,namespace)
        self.handles = {}

    def reset(self):
        self.ctx.reset()
        self.handles.clear()

    def initial(self):
        if self.handles or self.ctx.visible.nodes:
            raise ValueError("reset first")
        f = self.f
        # Render exactly the same nodes/paths, without marking sources as linked.
        packet = f.project(0,self.ctx).packet
        prefix = self.ctx.prefix
        def add(key,event,display):
            handle = "R"+prefix+str(len(self.handles)+1)
            self.handles[handle] = (key,event)
            packet.setdefault("可展开",[]).append([handle,*display])
        for key in f.keys:
            if f.db.by_key[key]:
                add(key,None,[self.ctx.visible.nodes[key]])
        for eid in f.hits:
            e = f.db.events[eid]
            if any((0,len(e.text)) in f.db.by_key[k].get(eid,()) for k in f.keys):
                continue
            when = datetime.fromtimestamp(e.ms/1000,self.ctx.zone).strftime("%Y-%m-%d %H:%M")
            add(None,eid,[e.role,when,"预览",e.text[:min(12,len(e.text)//2)]+"…"])
        return Frame(packet,{},f.meter(encode(packet)) if packet else 0)

    def expand(self, handles):
        if not isinstance(handles,list) or not handles or not all(isinstance(h,str) for h in handles):
            raise ValueError("expected a nonempty handle list")
        selected = [self.handles[h] for h in dict.fromkeys(handles)]
        keys = [k for k,e in selected if k is not None]
        hits = [e for k,e in selected if e is not None]
        after,packet,_ = self.ctx._project(keys,hits,(),{},self.f.meter)
        if hits:
            packet["原话位置"] = [[h,list(dict.fromkeys(label for _,_,label in after.pieces[e]))]
                               for h in dict.fromkeys(handles) for _,e in [self.handles[h]] if e is not None]
        if not packet:
            packet = {"状态":"已在上下文"}
        request = self.f.meter(encode({"expand":handles}))
        return request,Plan(self.ctx.visible,after,packet,(),self.f.meter(encode(packet)),0,False)

    def delivered(self, plan):
        self.ctx.accept(plan)
