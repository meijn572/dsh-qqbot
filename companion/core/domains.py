"""Original dialogue, stable browsing and evidence selected from actual read results."""

from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
import json
from time import monotonic
from uuid import uuid4

PAGE_LIMIT = 30
VIEW_TTL_SECONDS = 900
VIEW_LIMIT = 512


def required_text(value: object, name: str, limit: int | None = None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonempty text")
    if limit is not None and len(value) > limit:
        raise ValueError(f"{name} exceeds {limit} characters")
    return value


def integer(value, name, minimum=0, maximum=2**63 - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"invalid {name}")
    return value


@dataclass(frozen=True)
class Caller:
    conversation: str
    turn: int
    execution_id: str | None = None
    execution_kind: str | None = None
    snapshot_through: int | None = None


@dataclass(frozen=True)
class FrozenEvidence:
    caller: Caller
    groups: list


class Handles:
    """Bound short-lived read receipts. Durable evidence never depends on these."""

    def __init__(self):
        self.entries = OrderedDict()

    def add(self, caller, kind, value):
        identifier = uuid4().hex
        self.entries[identifier] = (monotonic(), caller, kind, value)
        if len(self.entries) > VIEW_LIMIT:
            self.entries.popitem(last=False)
        return identifier

    def get(self, identifier, caller, kind):
        required_text(identifier, kind, 64)
        entry = self.entries.get(identifier)
        if not entry or monotonic() - entry[0] >= VIEW_TTL_SECONDS or entry[1:3] != (caller, kind):
            raise ValueError(f"{kind} expired or unavailable in this execution; read again")
        return entry[3]


def decode(row):
    return {**dict(row), "attachments": json.loads(row["attachments"])}


_FIELDS = "event_id, conversation, role, text, attachments, occurred_at_ms, source_seq, source_index"


class Memory:
    def __init__(self, database):
        self.database = database
        self.handles = Handles()

    def record(self, event_id, conversation, role, text, attachments, occurred_at_ms, source_seq, source_index):
        required_text(event_id, "event identity", 400)
        required_text(conversation, "conversation", 200)
        if role not in ("user", "assistant"):
            raise ValueError("unsupported dialogue role")
        if not isinstance(attachments, list) or (attachments and role != "user"):
            raise ValueError("invalid dialogue attachments")
        for ref in attachments:
            if not isinstance(ref, dict) or set(ref) - {"kind", "id", "name"} or ref.get("kind") not in ("image", "file"):
                raise ValueError("invalid attachment")
            required_text(ref.get("id"), "attachment ID", 200)
            if "name" in ref:
                required_text(ref["name"], "attachment name", 400)
        if not isinstance(text, str) or not (text.strip() or attachments):
            raise ValueError("dialogue requires text or an attachment")
        for value, name in ((occurred_at_ms, "event time"), (source_seq, "source sequence"), (source_index, "source index")):
            integer(value, name)
        args = (conversation, role, text, json.dumps(attachments, ensure_ascii=False, sort_keys=True),
                occurred_at_ms, source_seq, source_index)
        stored = self.database.execute(
            "SELECT conversation,role,text,attachments,occurred_at_ms,source_seq,source_index "
            "FROM dialogue WHERE event_id = ?", (event_id,)).fetchone()
        if stored:
            if tuple(stored) != args:
                raise ValueError("dialogue identity conflict: original content or source differs")
            return {"inserted": False}
        self.database.execute(f"INSERT INTO dialogue ({_FIELDS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (event_id, *args))
        return {"inserted": True}

    def checkpoint(self, conversation):
        row = self.database.execute(
            "SELECT through_seq FROM capture_checkpoint WHERE conversation = ?", (conversation,)).fetchone()
        return row[0] if row else None

    def capture(self, conversation, entries, through_seq):
        required_text(conversation, "conversation", 200)
        if through_seq is not None:
            integer(through_seq, "through_seq")
        if not isinstance(entries, list):
            raise ValueError("invalid entries")
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            for entry in entries:
                if not isinstance(entry, dict) or entry.get("conversation") != conversation:
                    raise ValueError("entry outside capture session")
                self.record(**entry)
            if through_seq is not None:
                self.database.execute(
                    "INSERT INTO capture_checkpoint VALUES (?, ?) ON CONFLICT (conversation) "
                    "DO UPDATE SET through_seq = max(through_seq, excluded.through_seq)",
                    (conversation, through_seq))
        return through_seq

    def restore_projection(self, conversation):
        with self.database:
            self.database.execute("BEGIN")
            row = self.database.execute(
                "SELECT next_seq, turn FROM session_projection WHERE conversation=?", (conversation,)).fetchone()
            if not row:
                return None
            recalled = self.database.execute(
                "SELECT node_id AS id, revision FROM session_recall WHERE conversation=? ORDER BY rowid",
                (conversation,)).fetchall()
            return {"next_seq": row["next_seq"], "turn": json.loads(row["turn"]) if row["turn"] else None,
                    "recalled": [dict(key) for key in recalled]}

    def _record_admission(self, entry):
        # A v9 checkpoint can fall between inbox insertion and user/message.
        # Match only pre-upgrade originals from the same RPC, never relax the
        # general identity check or rewrite an existing piece of evidence.
        conversation = entry["conversation"]
        if entry["role"] == "user" and entry["event_id"].startswith(conversation + ":user:"):
            old = self.database.execute("""
                SELECT text,attachments FROM dialogue WHERE event_id=? AND conversation=?
                AND role='user' AND source_seq<? AND row_id<=(SELECT through_row FROM legacy_inbox_boundary)
            """, (entry["event_id"], conversation, entry["source_seq"])).fetchone()
            if old:
                if old["text"] == entry["text"] and json.loads(old["attachments"]) == entry["attachments"]:
                    return
                # The owner edited the old queued input. Give its actual
                # admission an independent, deterministic source identity.
                entry = {**entry, "event_id": f"{conversation}:admitted-user:{entry['source_seq']}"}
        self.record(**entry)

    def save_projection(self, conversation, expected_seq, next_seq, turn, entries, recalled):
        integer(next_seq, "next_seq")
        if expected_seq is not None:
            integer(expected_seq, "expected_seq")
            if next_seq <= expected_seq:
                raise ValueError("capture projection must advance")
        if not isinstance(entries, list) or not isinstance(recalled, list):
            raise ValueError("invalid capture projection")
        if turn is not None:
            if (not isinstance(turn, dict) or set(turn) != {"number", "owner", "replies"}
                    or type(turn["owner"]) is not bool or not isinstance(turn["replies"], list)):
                raise ValueError("invalid open turn projection")
            integer(turn["number"], "turn number")
        encoded_turn = json.dumps(turn, ensure_ascii=False, sort_keys=True) if turn is not None else None
        digest = sha256(json.dumps([expected_seq, next_seq, turn, entries, recalled],
                                   ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            row = self.database.execute(
                "SELECT next_seq, commit_digest FROM session_projection WHERE conversation=?", (conversation,)).fetchone()
            current = row["next_seq"] if row else None
            retry = current == next_seq and row["commit_digest"] == digest
            if not retry and current != expected_seq:
                raise ValueError("capture projection checkpoint conflict")
            for entry in entries:
                if entry["conversation"] != conversation or entry["source_seq"] >= next_seq:
                    raise ValueError("entry outside capture projection")
                self._record_admission(entry)
            if not retry:
                self.database.execute(
                    "INSERT INTO session_projection VALUES (?, ?, ?, ?) ON CONFLICT (conversation) "
                    "DO UPDATE SET next_seq=excluded.next_seq, turn=excluded.turn, commit_digest=excluded.commit_digest",
                    (conversation, next_seq, encoded_turn, digest))
            for key in recalled:
                self.database.execute("INSERT OR IGNORE INTO session_recall VALUES (?, ?, ?)", (
                    conversation, required_text(key["id"], "recalled node ID", 64),
                    integer(key["revision"], "recalled revision", 1)))
            if next_seq:
                self.database.execute(
                    "INSERT INTO capture_checkpoint VALUES (?, ?) ON CONFLICT (conversation) "
                    "DO UPDATE SET through_seq = max(through_seq, excluded.through_seq)", (conversation, next_seq - 1))
        return next_seq

    def search(self, caller, query="", conversation=None, since_ms=None, until_ms=None, cursor=None, limit=15):
        integer(limit, "limit", 1, PAGE_LIMIT)
        if cursor is not None:
            if query or conversation is not None or since_ms is not None or until_ms is not None:
                raise ValueError("continue a search with the cursor only")
            query, conversation, since_ms, until_ms, fence, after = self.handles.get(cursor, caller, "raw cursor")
        else:
            fence = caller.snapshot_through
            if fence is None:
                fence = self.database.execute("SELECT coalesce(max(row_id),0) FROM dialogue").fetchone()[0]
            after = None
        if not isinstance(query, str) or len(query) > 300:
            raise ValueError("query must be at most 300 characters")
        terms = query.split()
        if len(terms) > 12:
            raise ValueError("use at most 12 search terms")
        where, args = ["row_id <= ?"], [fence]
        if terms:
            where.append("(" + " OR ".join("instr(lower(text),lower(?))>0" for _ in terms) + ")")
            args.extend(terms)
        if conversation is not None:
            where.append("conversation = ?")
            args.append(required_text(conversation, "conversation", 200))
        if since_ms is not None:
            where.append("occurred_at_ms >= ?")
            args.append(integer(since_ms, "since_ms"))
        if until_ms is not None:
            where.append("occurred_at_ms < ?")
            args.append(integer(until_ms, "until_ms"))
        if after is not None:
            where.append("(occurred_at_ms,row_id) < (?,?)")
            args.extend(after)
        rows = self.database.execute(
            "SELECT row_id,event_id,conversation,role,occurred_at_ms,source_seq,source_index, "
            "substr(text,1,180) AS preview, length(text)>180 AS preview_truncated "
            "FROM dialogue WHERE " + " AND ".join(where) +
            " ORDER BY occurred_at_ms DESC,row_id DESC LIMIT ?", (*args, limit + 1)).fetchall()
        page = [dict(row) for row in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            last = page[-1]
            after = (last["occurred_at_ms"], last["row_id"])
            next_cursor = self.handles.add(caller, "raw cursor", (query, conversation, since_ms, until_ms, fence, after))
        for row in page:
            row.pop("row_id")
        return {"matches": page, "next_cursor": next_cursor}

    def read(self, caller, event_id, before=0, after=0):
        required_text(event_id, "event ID", 400)
        integer(before, "before", 0, 20)
        integer(after, "after", 0, 20)
        pivot = self.database.execute(
            f"SELECT {_FIELDS} FROM dialogue WHERE event_id=?", (event_id,)).fetchone()
        if not pivot:
            raise ValueError("unknown original event")
        location = (pivot["conversation"], pivot["source_seq"], pivot["source_index"])
        older = self.database.execute(
            f"SELECT {_FIELDS} FROM dialogue WHERE conversation=? AND (source_seq,source_index)<(?,?) "
            "ORDER BY source_seq DESC,source_index DESC LIMIT ?", (*location, before + 1)).fetchall()
        newer = self.database.execute(
            f"SELECT {_FIELDS} FROM dialogue WHERE conversation=? AND (source_seq,source_index)>(?,?) "
            "ORDER BY source_seq,source_index LIMIT ?", (*location, after + 1)).fetchall()
        # Trim only outside the returned contiguous span. Never cut through an event.
        # An individually long event is still returned whole when requested directly.
        left, right = list(older[:before]), list(newer[:after])
        size = len(pivot["text"]) + sum(len(row["text"]) for row in left + right)
        while size > 24000 and (left or right):
            side = left if len(left) >= len(right) else right
            size -= len(side.pop()["text"])
        rows = [*reversed(left), pivot, *right]
        handle = self.handles.add(caller, "evidence view", tuple(row["event_id"] for row in rows))
        return {"view": handle, "messages": [decode(row) for row in rows], "scope": "owner",
                "earlier": older[len(left)]["event_id"] if len(older) > len(left) else None,
                "later": newer[len(right)]["event_id"] if len(newer) > len(right) else None}

    def select(self, caller, segments):
        if isinstance(segments, FrozenEvidence):
            if caller != segments.caller or caller.execution_id is None:
                raise ValueError("frozen evidence is outside this execution")
            return segments.groups
        if not isinstance(segments, list) or len(segments) > 16:
            raise ValueError("provide at most 16 evidence ranges")
        groups = []
        for segment in segments:
            if not isinstance(segment, dict) or set(segment) != {"view", "first", "last"}:
                raise ValueError("a range needs view, first and last event IDs")
            members = self.handles.get(segment["view"], caller, "evidence view")
            if segment["first"] not in members or segment["last"] not in members:
                raise ValueError("evidence endpoints must be present in the displayed view")
            first, last = members.index(segment["first"]), members.index(segment["last"])
            if first > last:
                raise ValueError("evidence range must follow the displayed order")
            groups.append(members[first:last + 1])
        return groups
