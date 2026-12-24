"""Independent text rankings and deterministic graph navigation over a frozen Archive."""
from collections import defaultdict
from itertools import zip_longest
import math

from ..retrieval_023.prototype import BM25, Discovery, Key, PathInfo, positions, ranking
from .sources import overlap


def ranked(index, query, scores):
    lexical = index.score(query)
    if any(key not in index.length or not math.isfinite(x) for key,x in scores.items()):
        raise ValueError("invalid ranking scope or nonfinite score")
    vr, br = positions(ranking(scores)), positions(ranking(lexical))
    hits = list(dict.fromkeys(key for pair in zip_longest(vr,br) for key in pair
                              if key is not None))
    trace = {key:dict(rank=i, vector_rank=vr.get(key), bm25_rank=br.get(key),
                      cosine=scores.get(key), bm25=lexical.get(key))
             for i,key in enumerate(hits,1)}
    return hits, trace


class Search:
    def __init__(self, archive):
        self.data = archive
        self.nodes = BM25({k:archive.versions[k].text for k in archive.visible.values()})
        self.events = BM25({e:r.text for e,r in archive.events.items()})
        self.adj = defaultdict(set)
        self.reverse = defaultdict(list)
        for key in sorted(archive.visible.values()):
            for eid in archive.by_key[key]:
                self.reverse[eid].append(key)
        for p,c in archive.edges:
            up, down = archive.visible[p], archive.visible[c]
            self.adj[down,"up"].add(("up",up))
            self.adj[up,"down"].add(("down",down))
        for k, v in archive.versions.items():
            def link(tag, to, back):
                if to in archive.versions and to != k:
                    self.adj[k,"revision"].add((tag,to))
                    self.adj[to,"revision"].add((back,k))
            if v.base is not None:
                link("base",Key(k.node,v.base),"successor")
            for ref in v.related:
                link("related",ref,"referenced_by")
        self.adj = {key:sorted(rows) for key,rows in self.adj.items()}

    def query(self, text, node_scores=None, event_scores=None):
        return (ranked(self.nodes,text,node_scores or {}),
                ranked(self.events,text,event_scores or {}))

    def _neighbors(self, key, mode):
        if mode == "source":
            for eid in sorted(self.data.by_key[key], key=self.data.order):
                for neighbor in self.reverse[eid]:
                    yield "source", neighbor
        else:
            yield from self.adj.get((key,mode), ())

    def walk(self, starts, depth=2, shared=True, revisions=True, scans=512):
        if depth not in (0,1,2) or scans < 0:
            raise ValueError("invalid graph bounds")
        roots = tuple(dict.fromkeys(starts))
        todo, paths, metrics = [], defaultdict(list), {}
        for root in roots:
            if root != self.data.visible.get(root.node):
                raise KeyError(root)
            modes = ["up","down"] if depth else []
            if shared:
                modes.append("source")
            if revisions:
                modes.append("revision")
            for mode in modes:
                todo.append((root,(),mode,self._neighbors(root,mode)))
        seen, checked = set(), set()
        used = 0
        while todo:
            children = []
            while todo:
                active = []
                for root, prefix, mode, edges in todo:
                    edge = next(edges,None)
                    if edge is None:
                        continue
                    if used == scans:
                        return Discovery(roots,paths,used,True,(root,prefix,mode)),metrics
                    used += 1
                    active.append((root,prefix,mode,edges))
                    tag, key = edge
                    if root == key or any(n == key for _,n in prefix):
                        continue
                    if tag == "source":
                        if (root,key) in checked:
                            continue
                        checked.add((root,key))
                        m = overlap(self.data.by_key[root],self.data.by_key[key])
                        if not m["events"][0]:
                            continue
                        metrics[root,key] = m
                    steps = prefix+((tag,key),)
                    paths[key].append(PathInfo(root,steps))
                    if tag in ("up","down") and len(steps)<depth and (root,key) not in seen:
                        seen.add((root,key))
                        for way in ("up","down"):
                            children.append((root,steps,way,self._neighbors(key,way)))
                todo = active
            todo = children
        return Discovery(roots,paths,used,False,None),metrics
