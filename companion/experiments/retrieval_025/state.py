"""Single-owner semantic state and a simulated final-response channel, offline only."""
from dataclasses import dataclass
import json


@dataclass(frozen=True)
class State:
    revision: int = 0
    semantic_state: str = ""
    hint: str = ""


def _fields(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate field")
    return obj


def _text(value, limit):
    if not isinstance(value,str) or len(value)>limit or (value and not value.strip()):
        raise ValueError("invalid metadata text")
    value.encode("utf-8")
    return value


def decode(raw, base):
    """Parse ONE completed response before publishing any text. Never fall back to raw."""
    try:
        frame = json.loads(raw, object_pairs_hook=_fields)
    except (ValueError, RecursionError, TypeError):
        raise ValueError("invalid response frame") from None
    if not isinstance(frame,dict) or set(frame)-{"reply","memory"}:
        raise ValueError("invalid response shape")
    reply = frame.get("reply")
    if not isinstance(reply,str) or not reply.strip():
        raise ValueError("missing public reply")
    reply.encode("utf-8")
    meta = frame.get("memory",{})
    if not isinstance(meta,dict) or set(meta)-{"state","hint"}:
        raise ValueError("unexpected memory field")
    prior = base.semantic_state
    state = meta.get("state",prior)
    if isinstance(state,dict):
        if set(state)!={"old","new"}:
            raise ValueError("invalid patch")
        old, new = _text(state["old"],2000), _text(state["new"],2000)
        if not old or prior.find(old)<0 or prior.find(old)!=prior.rfind(old):
            raise ValueError("patch anchor absent or ambiguous")
        state = prior.replace(old,new,1)
    state = _text(state,2000)
    # A rewritten focus cannot silently inherit the previous retrieval projection.
    hint = _text(meta.get("hint",base.hint if state==prior else ""),240)
    if hint and len(hint)>=len(state):
        raise ValueError("hint must be shorter than state")
    if (state,hint)==(prior,base.hint):
        return reply,base
    return reply,State(base.revision+1,state,hint)


class Owner:
    """Share within one isolated owner only. The host supplies the captured base."""
    def __init__(self):
        self.state = State()
        self.dialogue = []

    def complete(self, base, user_text, raw):
        reply, update = decode(raw,base)
        # As in the real capture path, store only public dialogue.
        self.dialogue.extend([("user",user_text),("assistant",reply)])
        if update==base:
            return reply,"unchanged"
        if self.state!=base:
            return reply,"conflict"
        self.state = update
        return reply,"updated"
