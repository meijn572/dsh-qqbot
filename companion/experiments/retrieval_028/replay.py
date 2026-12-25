"""Use 024 benchmark.Trial objects with the same frozen rankings for every budget."""
from .delivery import Frozen, OnDemand


def measure(trial, n=3, e=3, g=3, event_first=True):
    s = trial.search
    walk = s.walk(trial.nodes[:n],2,True,True)
    f = Frozen(s.data,walk,trial.events[:e],trial.meter,g,"p",event_first)
    keys = list(f.keys)+list(f.graph)
    node_text = sum(trial.meter(s.data.versions[k].text) for k in keys)
    fixed = f.empty.packet
    def row(mode, frame):
        assert all(frame.packet[k]==v for k,v in fixed.items())
        cov = frame.coverage
        text = sum(trial.meter(s.data.events[i].text[l:r]) for i,ivs in cov.items() for l,r in ivs)
        assert sum(trial.meter(line[2]) for _,_,lines in frame.packet.get("对话",[])
                   for line in lines)==text
        return dict(mode=mode, nodes=f.empty.tokens, node_text=node_text, total=frame.tokens,
                    delta=frame.tokens-f.empty.tokens, original=text, events=len(cov),
                    raw=sorted(trial.score([],cov)), visible=sorted(trial.score(keys,cov)),
                    graph=[k.wire() for k in f.graph])
    for pct, frame in f.curve():
        assert 100*(frame.tokens-f.empty.tokens)<=pct*(f.full.tokens-f.empty.tokens)
        yield row("B"+str(pct),frame)
    yield row("C",OnDemand(f,"p").initial())
