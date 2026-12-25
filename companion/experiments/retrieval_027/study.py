"""Run as module: study samples.json adapter:indices private.json"""
from collections import Counter
import importlib
import json
from pathlib import Path
import sys
import statistics as st

from .features import validate, describe, extract, quantile
from ..retrieval_026.evaluate import metrics, ratio


def evaluate(rows):
    result = {"labels":dict(Counter(y for y,f in rows))}
    for name in rows[0][1]:
        items = [(f[name],y) for y,f in rows if f[name] is not None]
        distribution = []
        for grade in range(3):
            a = sorted(x for x,y in items if y==grade)
            distribution.append([len(a),quantile(a,.25),st.median(a),quantile(a,.75)] if a else [0])
        result[name] = dict(quartiles=distribution,
                            scores=[metrics((x,y>=t) for x,y in items) for t in (2,1)])
    return result


def scan(rows):
    for name, cuts in (("unique",[2,4,6]), ("chars",[6,10,15]), ("total",[10,20,30])):
        for cut in cuts:
            ys = [(f[name],y) for y,f in rows if f[name] is not None]
            high = [y for x,y in ys if x>=cut]
            counts = Counter(y for x,y in ys)
            yield [name,cut,len(ys),ratio(high.count(2),len(high)),ratio(high.count(2),counts[2]),
                   high.count(0),counts[0],counts[2]-high.count(2),counts[2]]


def run(samples,index):
    validate(samples)
    profile = describe(index)
    details = [extract(index,s[2],profile) for s in samples]
    rows = [(s[3],d["features"]) for s,d in zip(samples,details)]
    report = dict(profile=profile, all=evaluate(rows))
    known = [r for r in rows if r[1]["avg"] is not None]
    if known:
        report["matched"] = evaluate(known)
    for name in ("total","repeated"):
        if len(known)>1:
            try:
                report[name+"_length_r"] = st.correlation(
                    [f[name] for _,f in known],[f["tokens"] for _,f in known])
            except st.StatisticsError:
                report[name+"_length_r"] = None
    for split in ("dev","hold"):
        part = [r for r,s in zip(rows,samples) if s[0]==split]
        report[split] = evaluate(part)
        report[split]["scan"] = list(scan(part))
    return dict(details=details, report=report)


if __name__=="__main__":
    src, adapter, output = sys.argv[1:]
    samples = json.loads(Path(src).read_text("utf8"))
    module, factory = adapter.split(":")
    data = {k:run(samples,v) for k,v in getattr(importlib.import_module(module),factory)().items()}
    with Path(output).open("x",encoding="utf8") as f:
        json.dump(data,f,ensure_ascii=False,allow_nan=False)
    print(json.dumps({k:v["report"] for k,v in data.items()},allow_nan=False))
