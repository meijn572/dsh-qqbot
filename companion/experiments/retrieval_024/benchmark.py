"""Offline counterfactuals with identical direct seeds. Keep all per-query traces local."""
from .delivery import expand, pack

MODES = {
    "plain": (0, False), "one": (1, False), "two": (2, False),
    "shared": (0, True), "near": (1, True), "both": (2, True),
}


class Trial:
    def __init__(self, search, ranked_nodes, ranked_events, meter, node_marks, event_marks):
        self.search, self.db = search, search.data
        self.nodes, self.node_trace = ranked_nodes
        self.events, self.event_trace = ranked_events
        self.meter = meter
        self.nm, self.em = node_marks, event_marks

    def score(self, keys, coverage):
        info = set()
        for key in keys:
            info.update(self.nm.get(key, ()))
        # Each event label requires a specific interval, never merely an ID.
        for eid, intervals in coverage.items():
            for left,right,label in self.em.get(eid, ()):
                if any(l <= left < right <= r for l,r in intervals):
                    info.add(label)
        return info

    def run(self, k, e, mode="plain", limit=3, cap=None):
        nodes, hits = self.nodes[:k], self.events[:e]
        depth, shared = MODES[mode]
        walk = self.search.walk(nodes,depth,shared,revisions=mode!="plain")
        d, metrics = walk
        frame = pack(self.db,walk,hits,self.meter,limit=limit,cap=cap)
        shown = d.candidates()[:len(frame["packet"]["graph"])]
        before = self.score(nodes,frame["coverage"])
        now = self.score(nodes+shown,frame["coverage"])
        candidates = d.candidates()
        def after(keys):
            if not keys:
                return dict(input=0,output=0,extra=[],messages=0)
            ext = expand(self.db,keys,frame["coverage"],self.meter)
            added = self.score([],ext["coverage"]) - now
            return dict(input=ext["input"],output=ext["output"],extra=sorted(added),
                        messages=len(ext["packet"]["messages"]))
        direct = {i for k in nodes for i in self.db.by_key[k]}
        return dict(
            k=k,e=e,mode=mode,base=sorted(before),visible=sorted(now),
            raw=sorted(self.score([],frame["coverage"])),initial=frame["cost"],
            count=len(shown),pool=len(candidates),truncated=frame["packet"]["more"],
            scanned=d.scanned,scan_limited=d.work_truncated,
            graph_added=sorted(now-before),path_count=sum(map(len,d.paths.values())),
            multiple=sum(len(d.paths[c])>1 for c in candidates),
            overlap_node=len(d.paths.keys() & set(nodes)),
            overlap_event=sum(bool(self.db.by_key[c].keys() & set(hits)) for c in candidates),
            repeated_sources=sum(len(self.db.by_key[k]) for k in nodes)+len(hits)
                             - len(frame["coverage"]),
            direct_event_overlap=len(direct & set(hits)),
            useful_nodes=sum(bool(self.score([n],self.db.by_key[n])) for n in nodes),
            useful_events=sum(bool(self.em.get(i)) for i in hits),
            useful_pool=sum(bool(set(self.nm.get(c,()))-before) for c in candidates),
            useful_shown=sum(bool(set(self.nm.get(c,()))-before) for c in shown),
            any_mark_shown=sum(bool(self.nm.get(c)) for c in shown),
            first=after(shown[:1]),all_shown=after(shown),
            shown=[c.wire() for c in shown],
            paths=[[c.wire(),[p.wire() for p in paths]] for c,paths in d.paths.items()],
            ratios=[[a.wire(),b.wire(),m] for (a,b),m in metrics.items()])

    def paired(self, k, e, extra_budget, slots=3):
        """Compare equal prefix lengths AND the same total per-query frame ceiling.

        Probe cost can vary with source overlap. Evaluate every prefix, no skipping.
        """
        base = self.run(k,e)
        limit = base["initial"]+extra_budget
        direct_cap = graph_cap = paired = None
        for count in range(min(slots,len(self.nodes)-len(self.nodes[:k]))+1):
            direct = self.run(k+count,e)
            graph = self.run(k,e,"both",limit=count)
            if direct["initial"] <= limit:
                direct_cap = direct
            if graph["count"]==count and graph["initial"] <= limit:
                graph_cap = graph
                if direct["initial"]<=limit:
                    paired = (direct,graph)
        # No room even for the route metadata. Neither side gets an extra slot.
        left,right = paired or (base,base)
        def delta(x):
            return [x["initial"]-base["initial"],sorted(set(x["visible"])-set(base["visible"]))]
        assert left["k"]-k==right["count"]
        return dict(k=k,e=e,budget=extra_budget,count=right["count"],
                    direct=delta(left),graph=delta(right),
                    capped_direct=delta(direct_cap),capped_graph=delta(graph_cap or base))
