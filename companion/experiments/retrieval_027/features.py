"""Query-only diagnostics over an existing 023 BM25 index."""
import math
import re
import statistics as st
from ..retrieval_023.prototype import lexical_terms


def validate(rows):
    topics, seen = {}, set()
    for split, topic, q, label, intent in rows:
        if split not in ("dev","hold") or type(label)!=int or label not in (0,1,2):
            raise ValueError("bad split or grade")
        if not all(isinstance(s,str) and s.strip() for s in [topic,q,intent]):
            raise ValueError("missing text")
        if topics.setdefault(topic,split)!=split or q.strip().lower() in seen:
            raise ValueError("topic leakage or duplicate")
        seen.add(q.strip().lower())


def quantile(seq, p):
    return seq[math.ceil(p*len(seq))-1] if seq else None


def describe(index):
    n = len(index.length)
    for term, score in index.idf.items():
        df = len(index.post[term])
        expected = math.log(1+(n-df+.5)/(df+.5))
        if not math.isfinite(score) or score!=expected:
            raise ValueError("invalid IDF")
    values = sorted(index.idf.values())
    return dict(n=n, vocabulary=len(values), singletons=sum(len(p)==1 for p in index.post.values()),
                cuts={str(i):quantile(values,i/100) for i in (50,75,90,100)})


def extract(index, query, profile):
    tokens = list(lexical_terms(query))
    accepted = [w for w in tokens if w in index.idf]
    words = list(dict.fromkeys(accepted))
    values = [index.idf[w] for w in words]
    if not all(map(math.isfinite,values)):
        raise ValueError("nonfinite term")
    features = dict(chars=len(query), tokens=len(tokens), valid=len(accepted), unique=len(words),
                    coverage=len(accepted)/len(tokens) if tokens else None,
                    avg=st.mean(values) if values else None, peak=max(values,default=None),
                    total=sum(values) if values else None,
                    repeated=sum(index.idf[w] for w in accepted) if values else None)
    # Sensitivity check when percentile thresholds coincide with the maximum.
    features["single"] = sum(len(index.post[w])==1 for w in words)
    features["fraction"] = features["single"]/len(words) if words else None
    for p in ("75","90"):
        count = sum(x > profile["cuts"][p] for x in values)
        features["above"+p] = count
        features["share"+p] = count/len(values) if values else None
    # Mirror analyzer boundaries only for diagnostics on dropped text.
    dropped = [s for s in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+|[^a-z0-9\u3400-\u9fff]+",
                                      query.lower()) if not list(lexical_terms(s))]
    return dict(empty=not query.strip(), filtered=dropped,
                unknown=[t for t in tokens if t not in index.idf],
                df={t:len(index.post[t]) for t in words}, features=features)
