"""Adapter yields (id, split, query, 024 Search, node scores, event scores).
Run as module with adapter:factory and a new private output path."""
import importlib
import json
import math
import statistics as st
import sys
from pathlib import Path

from ..retrieval_023.prototype import lexical_terms

SIGNALS = {"bm25": "bm25_rank", "cosine": "vector_rank"}


def summary(values):
    if not values:
        return None
    top = values[0]
    gap = top - values[1] if len(values)>1 else None
    return dict(top=top, mean=st.mean(values), sd=st.pstdev(values), gap=gap,
                relative=gap/abs(top) if gap is not None and abs(top)>1e-9 else None)


def capture(samples, k=5):
    if k < 1:
        raise ValueError("bad depth")
    for ident, split, query, search, ns, es in samples:
        for name, index, (hits, trace) in zip(("N","E"), (search.nodes, search.events),
                                              search.query(query,ns,es)):
            docs = search.data.versions if name=="N" else search.data.events
            terms = set(lexical_terms(query))
            def row(key):
                return dict(key=key.wire() if name=="N" else key, length=index.length[key],
                            text=docs[key].text, **trace[key])
            routes = {}
            stats = {}
            for signal, field in SIGNALS.items():
                ordered = sorted((x for x in hits if trace[x][field] is not None),
                                 key=lambda x: trace[x][field])[:k]
                routes[signal] = [row(x) for x in ordered]
                stats[signal] = summary([trace[x][signal] for x in ordered])
            yield dict(id=ident, split=split, channel=name, query=query, chars=len(query),
                       terms=len(terms), active=len(terms.intersection(index.post)),
                       avg_length=index.avg, rows=list(map(row,hits[:k])), routes=routes, stats=stats)


def token(group, row):
    return json.dumps([group["id"],group["channel"],row["key"]],ensure_ascii=False)


def validate(groups, labels):
    seen, required, splits = set(), set(), {}
    for g in groups:
        ident, channel = g["id"], g["channel"]
        if channel not in ("N","E") or (ident,channel) in seen:
            raise ValueError("duplicate or unknown channel")
        seen.add((ident,channel))
        if splits.setdefault(ident,(g["split"],g["query"])) != (g["split"],g["query"]):
            raise ValueError("inconsistent query")
        for rows in [g["rows"],*g["routes"].values()]:
            if len({token(g,r) for r in rows})!=len(rows):
                raise ValueError("duplicate candidate")
            for r in rows:
                for s,rank in SIGNALS.items():
                    if (r[s] is None)!=(r[rank] is None) or (r[s] is not None and not math.isfinite(r[s])):
                        raise ValueError("invalid score")
        for s, rows in g["routes"].items():
            if g["stats"][s]!=summary([r[s] for r in rows]):
                raise ValueError("inconsistent statistics")
        required.update(token(g,r) for r in g["rows"])
    if len(seen)!=2*len(splits) or required!=set(labels):
        raise ValueError("missing channel or unmatched labels")
    for y, reason in labels.values():
        if type(y)!=int or y not in (0,1,2) or (y==1 and not reason.strip()):
            raise ValueError("invalid judgement")


if __name__=="__main__":
    module, fn = sys.argv[1].split(":")
    result = list(capture(getattr(importlib.import_module(module),fn)()))
    with Path(sys.argv[2]).open("x",encoding="utf8") as f:
        json.dump(result,f,ensure_ascii=False,allow_nan=False)
