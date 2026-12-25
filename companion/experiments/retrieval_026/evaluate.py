"""Offline aggregates only. No serving policy."""
from collections import Counter
from itertools import groupby
import json
import math
from pathlib import Path
import statistics as st
import sys

from .capture import SIGNALS, token, validate


def ratio(a,b):
    return round(a/b,3) if b else None


def metrics(pairs):
    """ROC via pair wins, AP via whole tied groups, omit missing scores."""
    rows = sorted(((x,int(y)) for x,y in pairs if x is not None),reverse=True)
    p = sum(y for _,y in rows)
    n = len(rows)-p
    seen = hits = wins = ap = 0
    for _, part in groupby(rows,lambda r:r[0]):
        batch = list(part)
        pos = sum(y for _,y in batch)
        wins += (hits + pos/2)*(len(batch)-pos)
        seen += len(batch)
        hits += pos
        ap += pos*hits/seen
    return [len(rows),p,ratio(wins,p*n),ratio(ap,p) if n else None]


def scan(rows, thresholds):
    # Labels here are maxima in the fused Top-5.
    rows = [(x,y) for x,y in rows if x is not None]
    for t in thresholds:
        high = [y for x,y in rows if x>=t]
        low = [y for x,y in rows if x<t]
        yield dict(t=t,high=len(high),false_high=high.count(0),false_low=low.count(2),
                   precision=ratio(len(high)-high.count(0),len(high)),
                   recall=ratio(len(high)-high.count(0),sum(y>0 for x,y in rows)),
                   fhr=ratio(high.count(0),sum(y==0 for x,y in rows)),
                   flr=ratio(low.count(2),sum(y==2 for x,y in rows)))


def stats(values):
    a = sorted(x for x in values if x is not None)
    if not a:
        return [0]
    return [len(a),*[round(v,3) for v in (a[(len(a)-1)//4],st.median(a),a[3*(len(a)-1)//4])]]


def describe(items):
    # Each item: (score, label, chars, distinct terms, active terms, document length)
    known = [r for r in items if r[0] is not None]
    out = dict(labels=dict(Counter(r[1] for r in items)),
               quartiles=[stats(r[0] for r in items if r[1]==y) for y in range(3)])
    out["corr"] = []
    for j in range(2,6):
        try:
            v = st.correlation([r[0] for r in known],[r[j] for r in known])
        except st.StatisticsError:
            v = None
        out["corr"].append(round(v,3) if v is not None and math.isfinite(v) else None)
    for level in (2,1):
        out[str(level)] = metrics((r[0],r[1]>=level) for r in items)
    return out


def report(groups, labels):
    validate(groups,labels)
    result = {}
    for channel in ("N","E"):
        gs = [g for g in groups if g["channel"]==channel]
        def label(g,r):
            return labels[token(g,r)][0]
        def best(g):
            return max((label(g,r) for r in g["rows"]),default=0)
        def features(g,r):
            return (g["chars"],g["terms"],g["active"],r["length"] if r else 0)
        def value(g,s,field):
            return (g["stats"][s] or {}).get(field)
        out = result[channel] = {}
        for s,rank in SIGNALS.items():
            for f in (s,rank):
                out[f] = describe([(r[f] if f==s or r[f] is None else -r[f],
                                    label(g,r),*features(g,r)) for g in gs for r in g["rows"]])
            out[s+"_paired"] = describe([(r[s],label(g,r),*features(g,r))
                for g in gs for r in g["rows"] if all(r[k] is not None for k in SIGNALS)])
            out[s+"_within"] = []
            for level in (2,1):
                aucs = [metrics((r[s],label(g,r)>=level) for r in g["rows"])[2] for g in gs]
                valid = [x for x in aucs if x is not None]
                out[s+"_within"].append([len(valid),ratio(sum(valid),len(valid))])
            for field in ("top","gap","relative","mean","sd"):
                rows = [(value(g,s,field),best(g),*features(g,next(iter(g["routes"][s]),None)))
                        for g in gs]
                out[s+"_"+field] = describe(rows)
                if field in ("gap","relative"):
                    out[s+"_"+field+"_first"] = describe([
                        (value(g,s,field),label(g,g["routes"][s][0]),*features(g,g["routes"][s][0]))
                        for g in gs if g["routes"][s]])
            for split in ("dev","hold"):
                rows = [(value(g,s,"top"),best(g)) for g in gs if g["split"]==split]
                grid = [.5,.6,.7,.8] if s=="cosine" else [3,6,9,12]
                out[s+"_"+split] = list(scan(rows,grid))
                out[s+"_"+split+"_metrics"] = [metrics((x,y>=l) for x,y in rows) for l in (2,1)]
                if s=="cosine":
                    means = [(value(g,s,"mean"),best(g)) for g in gs if g["split"]==split]
                    out["mean_"+split] = list(scan(means,[.45,.5,.55,.6,.65]))
                    out["mean_"+split+"_metrics"] = [metrics((x,y>=l) for x,y in means) for l in (2,1)]
    return result


if __name__=="__main__":
    def read(path):
        return json.loads(Path(path).read_text("utf8"))
    print(json.dumps(report(read(sys.argv[1]),read(sys.argv[2])),allow_nan=False))
