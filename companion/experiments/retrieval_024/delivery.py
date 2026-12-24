"""Model-facing frames. The caller only accepts returned coverage after delivery."""
from collections import defaultdict
import json

from .sources import merge, subtract


def encode(payload):
    return json.dumps(payload,ensure_ascii=False,separators=(",",":"))


def originals(db, keys=(), event_hits=(), present=None):
    present = present or {}
    refs, wanted = [], defaultdict(list)
    for k in dict.fromkeys(keys):
        groups = [db.resolve(r) for r in db.versions[k].source_refs]
        refs.append([*k.wire(),groups])
        for eid,iv in db.by_key[k].items():
            wanted[eid].extend(iv)
    hits = list(dict.fromkeys(event_hits))
    for eid in hits:
        wanted[eid].append((0,len(db.events[eid].text)))
    messages = []
    after = dict(present)
    for eid in sorted(wanted,key=db.order):
        e = db.events[eid]
        before = present.get(eid,())
        iv = merge(wanted[eid])
        missing = [[l,r,e.text[l:r]] for l,r in subtract(iv,before)]
        after[eid] = merge(iv+tuple(before))
        if missing:
            row = [eid,e.conversation,e.role,e.ms,e.seq,e.index,missing]
            if e.attachments and iv == ((0,len(e.text)),):
                row.append(e.attachments)
            messages.append(row)
    return dict(refs=refs,event_hits=hits,messages=messages),after


def paths(k, discovery, metrics):
    routes = []
    for p in discovery.paths.get(k,()):
        # Final destination is already the key of the delivered node.
        row = [*p.start.wire()]
        for tag,via in p.steps[:-1]:
            row.extend([tag,*via.wire()])
        row.append(p.steps[-1][0])
        if row[-1] == "source":
            pair = metrics[p.start,k]
            row.extend([pair["events"],pair["text"]])
        routes.append(row)
    return routes


def pack(db, walk, event_hits, meter, *, limit=3, cap=None, offset=0, present=None):
    """Fit the entire serialized frame. Never skip a long item or truncate text."""
    discovery, metrics = walk
    candidates = discovery.candidates()
    if limit < 0 or not 0 <= offset <= len(candidates):
        raise ValueError("invalid page")
    def node(k):
        return [*k.wire(),db.versions[k].text,paths(k,discovery,metrics)]
    if offset:
        packet, after = {}, dict(present or {})
    else:
        packet, after = originals(db,discovery.starts,event_hits,present)
        packet["direct"] = [node(k) for k in discovery.starts]
    packet["graph"] = []
    end = offset
    def price():
        packet["more"] = end < len(candidates) or discovery.work_truncated
        return meter(encode(packet))
    cost = price()
    if cap is not None and cost > cap:
        raise ValueError("protected frame exceeds budget")
    for k in candidates[offset:offset+limit]:
        end += 1
        packet["graph"].append(node(k))
        candidate_price = price()
        if cap is not None and candidate_price > cap:
            packet["graph"].pop()
            end -= 1
            cost = price()
            break
        cost = candidate_price
    return dict(packet=packet, coverage=after, cost=cost,
                next_offset=end if end < len(candidates) else None,
                needs_larger_page=end==offset and end<len(candidates),
                scanned=discovery.scanned, scan_limited=discovery.work_truncated,
                next_direction=discovery.next_direction)


def expand(db, keys, present, meter):
    selected = tuple(dict.fromkeys(keys))
    call = {"expand":[k.wire() for k in selected]}
    reply, after = originals(db,selected,present=present)
    return dict(call=call, packet=reply, coverage=after,
                output=meter(encode(call)), input=meter(encode(reply)))
