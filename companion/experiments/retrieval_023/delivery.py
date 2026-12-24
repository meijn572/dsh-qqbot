"""The backend keeps full traces. Only the two compact frames are model input."""
from __future__ import annotations

import json

from prototype import PathInfo


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def route(path: PathInfo):
    # Event IDs and path details stay in the backend, never in the model hint.
    return [*path.start.wire(), *[part for tag, to in path.steps[:-1]
                                  for part in (tag, *to.wire())], path.steps[-1][0]]


def entry(key, result, trace):
    paths = result.paths.get(key, ())
    return dict(key=key.wire(), direct=key in result.starts,
                ranks=trace.get(key), paths=[p.wire() for p in paths])


def page(snapshot, result, trace, meter, *, graph_limit, graph_tokens,
         preview=56, offset=0, direct_tokens=None):
    """Never trim a direct result to accommodate a graph hint.

    This returns a plan. If the protected frame exceeds its own cap, the
    host must retry with a smaller K or supply a larger direct budget.
    """
    candidates = result.candidates()
    if min(graph_limit, graph_tokens, preview, offset) < 0 or offset > len(candidates):
        raise ValueError("invalid page limits")
    if not preview:
        raise ValueError("an index must contain text")
    primary = [[*k.wire(), snapshot.versions[k].text, len(snapshot.versions[k].segments)]
               for k in result.starts] if offset == 0 else []
    direct = encode(primary) if primary else ""
    cost = meter(direct)
    if direct_tokens is not None and cost > direct_tokens:
        raise ValueError(f"protected direct frame requires {cost} tokens")
    def frame(rows, stop):
        more = result.work_truncated or stop < len(candidates)
        return encode({"hints": rows, "more": more}) if rows or more else ""

    picked = []
    limit = min(len(candidates), offset + graph_limit)
    for k in candidates[offset:limit]:
        body = snapshot.versions[k].text
        short = body[:preview] + ("…" if len(body) > preview else "")
        paths = result.paths[k]
        row = [*k.wire(), short, route(paths[0]), len(paths)]
        if meter(frame(picked + [row], offset + len(picked) + 1)) > graph_tokens:
            break
        picked.append(row)
    end = offset + len(picked)
    graph = frame(picked, end)
    if meter(graph) > graph_tokens:  # even the continuation flag cannot fit
        graph = ""
    partial = end < len(candidates)
    todo = result.next_direction
    return dict(
        direct_hits=[entry(k, result, trace) for k in result.starts],
        graph_candidates=[entry(k, result, trace) for k in candidates],
        frames=dict(direct=direct, graph=graph),
        budget=dict(direct=cost, graph=meter(graph), graph_limit=graph_limit,
                    graph_tokens=graph_tokens, direct_tokens=direct_tokens),
        status=dict(
            returned=len(picked), remaining=len(candidates)-end,
            next_offset=end if partial else None,
            needs_larger_page=partial and end == offset,
            scanned=result.scanned, work_truncated=result.work_truncated,
            next_scan=[todo[0].wire(), [[tag, k.wire()] for tag,k in todo[1]], todo[2]]
            if todo else None,
            truncated=partial or result.work_truncated,
        ),
    )
