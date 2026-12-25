"""Incremental model projection over an authorized, frozen 024 Archive."""
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
import secrets

from ..retrieval_024.delivery import encode, originals
from ..retrieval_024.sources import intersect


@dataclass
class Exposure:
    nodes: dict = field(default_factory=dict)       # Key -> opaque handle
    linked: set = field(default_factory=set)      # attribution already shown
    paths: set = field(default_factory=set)
    coverage: dict = field(default_factory=dict)  # Event ID -> union of intervals
    pieces: dict = field(default_factory=dict)    # Event ID -> delivered intervals and labels
    serial: int = 0

    def copy(self):
        return Exposure(self.nodes.copy(),self.linked.copy(),self.paths.copy(),
                        self.coverage.copy(),self.pieces.copy(),self.serial)


@dataclass(frozen=True)
class Plan:
    before: Exposure
    after: Exposure
    packet: dict
    graph: tuple
    tokens: int
    remaining: int
    scan_limited: bool


def adjacent(db, left, right):
    a,_,end = left
    b,start,_ = right
    if a==b:
        return end==start
    x,y = db.events[a],db.events[b]
    return (x.conversation==y.conversation and db.position[b]==db.position[a]+1
            and end==len(x.text) and start==0)


def _touches(a,b):
    return a==b or bool(next(intersect((a,),(b,)),None))


def _chain(db, missing, history):
    """Relate newly delivered text to immediately adjacent old pieces only."""
    result = []
    for boundary,side,step in ((missing[0],"承接",-1),(missing[-1],"后接",1)):
        eid = boundary[0]
        chat = db.by_chat[db.events[eid].conversation]
        idx = db.position[eid]+step
        for candidate in [eid]+([chat[idx]] if 0<=idx<len(chat) else []):
            for l,r,label in history.get(candidate,()):
                old = (candidate,l,r)
                pair = (old,boundary) if step==-1 else (boundary,old)
                if adjacent(db,*pair):
                    result.append([side,label])
    return result


def _messages(db, state, keys, events, prefix, zone):
    # 024 remains the single source of truth for interval subtraction.
    raw, state.coverage = originals(db,keys,events,state.coverage)
    past = state.pieces
    blocks = []
    for row in raw["messages"]:
        eid = row[0]
        for l,r,_ in row[6]:
            owners = tuple(k for k in keys if any(_touches(iv,(l,r)) for iv in db.by_key[k].get(eid,())))
            part = (eid,l,r)
            if not blocks or blocks[-1][0]!=owners or not adjacent(db,blocks[-1][1][-1],part):
                blocks.append((owners,[]))
            blocks[-1][1].append(part)
    packet = []
    new = past.copy()
    for _,parts in blocks:
        state.serial += 1
        label = "S"+prefix+str(state.serial)
        rows = []
        date = None
        for eid,l,r in parts:
            ev = db.events[eid]
            ts = datetime.fromtimestamp(ev.ms/1000,zone)
            when = ts.strftime("%H:%M" if date==ts.date() else "%Y-%m-%d %H:%M")
            date = ts.date()
            line = [ev.role,when,ev.text[l:r]]
            if l or r!=len(ev.text):
                line.append("节选")
            if ev.attachments and l==0 and r==len(ev.text):
                line.append([item.get("kind","attachment") for item in ev.attachments])
            rows.append(line)
            new[eid] = new.get(eid,())+((l,r,label),)
        packet.append([label,_chain(db,parts,past),rows])
    state.pieces = new
    return packet


def _labels(db, state, key):
    # A handle can cover more than this node cites. Never imply full attribution then.
    labels = {}
    for eid, intervals in db.by_key[key].items():
        for l,r,label in state.pieces[eid]:
            if any(_touches(iv,(l,r)) for iv in intervals):
                labels[label] = True
    for eid,pieces in state.pieces.items():
        for l,r,label in pieces:
            if label in labels and not any(i<=l and r<=j for i,j in db.by_key[key].get(eid,())):
                labels[label] = False
    return [s if complete else s+"（部分）" for s,complete in labels.items()]


_TAG = {"up":"父","down":"子","source":"共源","related":"引用",
        "referenced_by":"被引用","base":"前版","successor":"后版"}


class Context:
    def __init__(self, archive, namespace=None, zone=timezone(timedelta(hours=8))):
        self.db = archive
        self.namespace = namespace or secrets.token_hex(5)
        self.zone = zone
        self.generation = 0
        self.reset()

    def reset(self):
        self.generation += 1
        self.prefix = self.namespace+str(self.generation)+"."
        self.visible = Exposure()

    def accept(self, plan):
        if plan.before is not self.visible:
            raise ValueError("stale delivery or context")
        self.visible = plan.after

    def _project(self, keys, events, graph, routes, meter):
        state = self.visible.copy()
        packet = {}
        for key in (*keys,*graph):
            if key not in state.nodes:
                handle = "N"+self.prefix+str(len(state.nodes)+1)
                state.nodes[key] = handle
                packet.setdefault("线索" if key in graph else "记忆",[]).append(
                    [handle,self.db.versions[key].text])
        for key in (*keys,*graph):
            for path in routes.get(key,()):
                if path in state.paths:
                    continue
                tags = tuple(t for t,_ in path.steps)
                via = "兄弟" if tags==("up","down") else "→".join(_TAG[t] for t in tags)
                src = state.nodes[path.start]
                target = state.nodes[key]
                row = [src,via,target]
                if len(tags)>1:
                    mid = state.nodes.get(path.steps[0][1])
                    if mid:
                        row.append(["经",mid])
                if row not in packet.setdefault("关系",[]):
                    packet["关系"].append(row)
                state.paths.add(path)
        messages = _messages(self.db,state,keys,events,self.prefix,self.zone)
        if messages:
            packet["对话"] = messages
        for key in keys:
            if key not in state.linked:
                labels = _labels(self.db,state,key)
                if labels:
                    packet.setdefault("出处",[]).append([state.nodes[key],labels])
                state.linked.add(key)
        return state,packet,meter(encode(packet)) if packet else 0

    def plan(self, walk, events, meter, graph_limit=2, graph_tokens=None, total=None):
        d,_ = walk
        if graph_limit<0 or (graph_tokens is not None and graph_tokens<0):
            raise ValueError("negative budget")
        candidates = d.candidates()
        events = tuple(dict.fromkeys(events))
        # Additional graph paths, even to a direct hit, belong to the graph budget.
        best = self._project(d.starts,events,(),{},meter)
        if total is not None and best[2]>total:
            raise ValueError("protected direct frame too large")
        ceiling = best[2]+graph_tokens if graph_tokens is not None else float("inf")
        if total is not None:
            ceiling = min(total,ceiling)
        chosen = ()
        if graph_limit:
            for n in range(min(graph_limit,len(candidates))+1):
                prefix = tuple(candidates[:n])
                proposal = self._project(d.starts,events,prefix,d.paths,meter)
                if proposal[2]>ceiling:
                    break
                chosen,best = prefix,proposal
        after,packet,cost = best
        return Plan(self.visible,after,packet,chosen,cost,len(candidates)-len(chosen),d.work_truncated)

    def expand(self, handles, meter):
        known = {label:key for key,label in self.visible.nodes.items()}
        keys = tuple(dict.fromkeys(known[h] for h in handles))
        after,packet,cost = self._project(keys,(),(),{},meter)
        return Plan(self.visible,after,packet,(),cost,0,False)
