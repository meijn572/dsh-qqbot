"""Offline evaluation helpers. Outputs contain private rankings, keep them local."""
from __future__ import annotations

import json
import statistics
import time

from delivery import encode, page
from prototype import Key

VARIANTS = {
    "direct": (0, False),
    "one": (1, False),
    "two": (2, False),
    "source": (0, True),
    "both": (2, True),
    "near": (1, True),
}


def facts(shown, marks):
    """A mark is (fact ID, required text fragment). Empty fragment requires full text."""
    return {f for key, text, full in shown for f, marker in marks.get(key, ())
            if full or (marker and marker in text)}


def direct_rows(snapshot, keys):
    return [(k, snapshot.versions[k].text, True) for k in keys]


def inspect(snapshot, order, trace, meter, marks, k, variant, *,
            slots=3, tokens=180, preview=56, scans=512, repeats=3):
    """Protect the K seeds. Compare marginal frames against the next query hits."""
    depth, shared = VARIANTS[variant]
    seeds = order[:k]
    rest = order[k:]
    elapsed = []
    for _ in range(repeats):
        start = time.perf_counter_ns()
        d = snapshot.discover(seeds, depth, shared, revisions=variant != "direct", limit=scans)
        elapsed.append(time.perf_counter_ns() - start)
    plan = page(snapshot, d, trace, meter, graph_limit=slots, graph_tokens=tokens, preview=preview)
    frames = plan["frames"]
    direct = direct_rows(snapshot, seeds)
    baseline = facts(direct, marks)
    hints = json.loads(frames["graph"])["hints"] if frames["graph"] else []
    shown = [(Key(n, r), text, text == snapshot.versions[Key(n, r)].text)
             for n, r, text, *_ in hints]
    assert [j for j, *_ in shown] == d.candidates()[:len(shown)]

    def outcome(rows, price):
        all_rows = direct_rows(snapshot, [key for key, *_ in rows])
        visible = facts(rows, marks) - baseline
        recoverable = facts(all_rows, marks) - baseline
        useful = [key for key, txt, full in rows if facts([(key, txt, full)], marks)-baseline]
        return dict(count=len(rows), tokens=price, visible=sorted(visible),
                    additional_if_read=sorted(recoverable-visible),
                    useful=[j.wire() for j in useful],
                    ids=[j.wire() for j, *_ in rows])

    def grow(count, budget, compact=False):
        packet, rows, price = [], [], 0
        for j in rest[:count]:
            v = snapshot.versions[j]
            if compact:
                text = v.text[:preview]+("…" if len(v.text)>preview else "")
                row = [*j.wire(), text, ["query"], 1]
                cost = meter(encode(dict(hints=packet+[row], more=len(packet)+1<len(rest))))
            else:
                text = v.text
                row = [*j.wire(), text, len(v.segments)]
                cost = meter(encode(packet+[row]))
            if cost > budget:
                break  # do not promote cheaper hits out of order
            rows.append((j, text, text == v.text))
            packet.append(row)
            price = cost
        return outcome(rows, price)

    # Compare equally many equally short hints under the same per-question cap.
    # Keep the honest "more" flag even on a shortened page.
    short = grow(slots, tokens, True)
    n = min(short["count"], len(shown))
    matched_graph = None
    if n:
        paired = page(snapshot, d, trace, meter, graph_limit=n,
                      graph_tokens=tokens, preview=preview)
        n = paired["status"]["returned"]
        matched_graph = outcome(shown[:n], paired["budget"]["graph"])
    unique = d.candidates()
    path_count = sum(len(paths) for paths in d.paths.values())
    versions = {k: snapshot.versions[k] for k in unique}
    return dict(
        k=k, variant=variant, preview=preview, base=sorted(baseline), plan=plan,
        discovery_us=statistics.median(elapsed)/1000, paths=path_count,
        overlap=len(set(seeds) & d.paths.keys()), unique=len(unique),
        pool_useful=[j.wire() for j,v in versions.items()
                     if facts([(j,v.text,True)],marks)-baseline],
        graph=outcome(shown,plan["budget"]["graph"]),
        same_count_possible=len(rest) >= len(shown),
        same_count=grow(len(shown),float("inf")),
        same_cap=grow(slots,tokens),
        same_spend=grow(slots,plan["budget"]["graph"]),
        short_direct=short,
        matched_direct=grow(n,tokens,True),
        matched_graph=matched_graph or outcome([],0),
    )


def evaluate(snapshot, query, vector_scores, marks, meter, method="alternate", sweep=False):
    """No retrieval model dependency. Inputs are query scores, never pair scores."""
    order, trace = snapshot.search(query, vector_scores, method)
    for k in (2,3,5):
        for name in VARIANTS:
            yield inspect(snapshot, order, trace, meter, marks, k, name)
        if sweep:
            for slots, tokens, preview in ((1,90,56),(2,120,56),(5,300,56),(3,180,32),(3,180,96)):
                yield inspect(snapshot, order, trace, meter, marks, k, "both",
                              slots=slots, tokens=tokens, preview=preview)
    if sweep:
        for k in (8,10):
            yield inspect(snapshot, order, trace, meter, marks, k, "direct")
