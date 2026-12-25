"""Offline orchestration. No model client, host plugin registration or persistent store."""
from dataclasses import dataclass
from itertools import zip_longest
from time import perf_counter_ns

from .delivery import Context, Plan
from .state import Owner, State


@dataclass(frozen=True)
class Input:
    kind: str
    text: str
    rpc: str = ""
    admitted: bool = True
    ordinary: bool = True
    trusted: bool = True


def _pick(lists, count, method):
    if count<0:
        raise ValueError("negative direct count")
    first = lists[0]
    if len(lists)==1:
        return first[:count]
    if method=="C":
        stream = (k for pair in zip_longest(*lists) for k in pair if k is not None)
    else:
        # Protect at least the top current result. Allocate at most one slot to hint.
        keep = max(1,count-1)
        protected = first[:keep]
        extra = next((k for k in lists[1] if k not in protected),None)
        stream = protected+([] if extra is None else [extra])+first[keep:]
    return list(dict.fromkeys(stream))[:count]


def retrieve(search, text, hint, method, n, e, vectors=None):
    if method not in ("A","B","C","D"):
        raise ValueError("invalid query method")
    started = perf_counter_ns()
    queries = {"current":text}
    if isinstance(hint,str) and hint.strip() and hint!=text and method!="A":
        if method=="B":
            queries = {"joint":text+"\n"+hint}
        else:
            queries["hint"] = hint
    trace = {}
    for tag,q in queries.items():
        scores = vectors(q) if vectors else (None,None)
        trace[tag] = search.query(q,*scores)
    nodes = _pick([pair[0][0] for pair in trace.values()],n,method)
    events = _pick([pair[1][0] for pair in trace.values()],e,method)
    return nodes,events,trace,(perf_counter_ns()-started)/1e6


@dataclass(frozen=True)
class Turn:
    message: Input
    base: State
    nodes: list
    events: list
    rankings: dict
    walk: tuple
    plan: Plan
    retrieval_ms: float
    navigation_ms: float
    projection_ms: float
    state_frame: str | None


class Loop:
    def __init__(self, search, meter, vectors=None, *, owner=None, namespace=None):
        self.search,self.meter,self.vectors = search,meter,vectors
        self.owner = owner or Owner()
        self.context = Context(search.data,namespace)
        self.pending = None
        self.shown_state = None
        self.completed = set()

    def reset(self, new_session=False):
        """Invalidate on any uncertain visibility, even if a summary survives."""
        self.context.reset()
        self.shown_state = None
        self.pending = None
        if new_session:
            self.completed.clear()

    def start(self, message, method="A", n=2, e=3, graph=2, graph_tokens=None, total=None):
        if (message.kind!="user" or not message.admitted or not message.ordinary
                or not message.trusted or not isinstance(message.rpc,str)
                or not message.rpc or message.rpc in self.completed):
            return None
        if self.pending is not None:
            raise ValueError("finish or abandon the active turn first")
        state = self.owner.state
        keys,events,trace,query_ms = retrieve(
            self.search,message.text,state.hint,method,n,e,self.vectors)
        t = perf_counter_ns()
        walk = self.search.walk(keys,depth=2 if graph else 0,shared=bool(graph),revisions=bool(graph))
        u = perf_counter_ns()
        plan = self.context.plan(walk,events,self.meter,graph,graph_tokens,total)
        v = perf_counter_ns()
        update = state.semantic_state if state.semantic_state!=self.shown_state else None
        self.accepted = False
        self.pending = Turn(message,state,keys,events,trace,walk,plan,query_ms,
                            (u-t)/1e6,(v-u)/1e6,update)
        return self.pending

    def delivered(self, turn):
        if turn is not self.pending:
            raise ValueError("inactive turn")
        self.context.accept(turn.plan)
        self.accepted = True
        self.shown_state = turn.base.semantic_state

    def finish(self, turn, final_response):
        if turn is None or turn is not self.pending or not self.accepted:
            raise ValueError("inactive or undelivered turn")
        result = self.owner.complete(turn.base,turn.message.text,final_response)
        self.completed.add(turn.message.rpc)
        self.pending = None
        return result

    def abandon(self):
        self.pending = None
