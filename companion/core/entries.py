"""Natural-language navigation entries for trusted cognitive executions."""

from functools import partial
from time import time_ns

from domains import PAGE_LIMIT, integer, required_text
from execution import Tool


CONTENT_LIMIT = 4000
ENTRY_ID = {"type": "string", "required": True, "description": "Stable exploration entry ID."}
CONTENT = {"type": "string", "description": "Natural-language entry text, at most 4000 characters."}
EXPECTED = {"entry_id": ENTRY_ID,
            "expected_version": {"type": "integer", "required": True, "description": "Current entry version."}}


def now_ms():
    return time_ns() // 1_000_000


class Entries:
    def __init__(self, database, handles):
        self.db = database
        self.handles = handles

    def tools(self):
        return [
            Tool("entry_list", "Browse exploration entry previews in creation order. Open entries are the default. "
                 "Use them as optional leads, or choose your own direction.",
                 {"status": {"type": "string", "description": "open, closed or all."},
                  "cursor": {"type": "string", "description": "Continue with the returned cursor."},
                  "limit": {"type": "integer", "description": "Page size, up to 30."}},
                 self.list, contextual=True),
            Tool("entry_read", "Read an entry's full text, status and version. Reading alone does not mark it reviewed.",
                 {"entry_id": ENTRY_ID}, self.read, contextual=True),
            Tool("entry_create", "Save a natural-language lead worth exploring in the future.",
                 {"content": {**CONTENT, "required": True}}, self.create),
            Tool("entry_update", "Update the natural-language text of an exploration entry.",
                 {**EXPECTED, "content": {**CONTENT, "required": True}}, self.update),
            Tool("entry_close", "Close an entry when it no longer merits attention. You may record why in its text.",
                 {**EXPECTED, "content": CONTENT},
                 partial(self.change, status="closed")),
            Tool("entry_reopen", "Reopen a closed entry when it becomes useful again.",
                 {**EXPECTED, "content": CONTENT},
                 partial(self.change, status="open")),
            Tool("entry_mark_reviewed", "Record that you considered this entry after reading its full content.",
                 {**EXPECTED, "read_receipt": {"type": "string", "required": True,
                                             "description": "Receipt from entry_read in this execution."}},
                 partial(self.change, reviewed=True)),
        ]

    def _entry(self, entry_id):
        required_text(entry_id, "entry ID", 64)
        row = self.db.execute("SELECT * FROM exploration_entry WHERE id=?", (entry_id,)).fetchone()
        if row is None:
            raise ValueError("unknown exploration entry")
        return dict(row)

    def list(self, caller, status=None, cursor=None, limit=15):
        integer(limit, "entry page size", 1, PAGE_LIMIT)
        if cursor is not None:
            if status is not None:
                raise ValueError("continue an entry listing with the cursor only")
            status, fence, after = self.handles.get(cursor, caller, "entry cursor")
        else:
            status = "open" if status is None else status
            if status not in ("open", "closed", "all"):
                raise ValueError("entry status must be open, closed or all")
            fence = self.db.execute("SELECT coalesce(max(rowid),0) FROM exploration_entry").fetchone()[0]
            after = 0
        rows = self.db.execute("""
            SELECT rowid,id,status,created_at,updated_at,last_reviewed_at,version,substr(content,1,180) AS preview,
                length(content)>180 AS preview_truncated
            FROM exploration_entry WHERE rowid>? AND rowid<=? AND (?='all' OR status=?) ORDER BY rowid LIMIT ?
        """, (after, fence, status, status, limit + 1)).fetchall()
        page = [dict(row) for row in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            next_cursor = self.handles.add(caller, "entry cursor", (status, fence, page[-1]["rowid"]))
        for row in page:
            row.pop("rowid")
        return {"entries": page, "next_cursor": next_cursor}

    def read(self, caller, entry_id):
        row = self._entry(entry_id)
        proof = self.handles.add(caller, "entry read receipt", (row["id"], row["version"]))
        return {**row, "read_receipt": proof}

    def require_read(self, caller, entry_id, expected_version, receipt):
        integer(expected_version, "expected entry version", 1)
        if self.handles.get(receipt, caller, "entry read receipt") != (entry_id, expected_version):
            raise ValueError("entry read receipt does not match this version")

    def create(self, content, *, entry_id):
        timestamp = now_ms()
        row = self.db.execute("""INSERT INTO exploration_entry (id,content,status,created_at,updated_at,version)
            VALUES (?,?,'open',?,?,1) RETURNING *""",
            (entry_id, required_text(content, "entry content", CONTENT_LIMIT), timestamp, timestamp)).fetchone()
        return dict(row)

    def update(self, entry_id, expected_version, content):
        return self.change(entry_id, expected_version, required_text(content, "entry content", CONTENT_LIMIT))

    def change(self, entry_id, expected_version, content=None, *, status=None, reviewed=False):
        integer(expected_version, "expected entry version", 1)
        row = self._entry(entry_id)
        if row["version"] != expected_version:
            raise ValueError(f"entry version conflict: {entry_id} is at version {row['version']}; read it again")
        if status == row["status"]:
            raise ValueError(f"exploration entry is already {status}")
        text = row["content"] if content is None else required_text(content, "entry content", CONTENT_LIMIT)
        timestamp = max(now_ms(), row["updated_at"])
        changed = self.db.execute("""UPDATE exploration_entry SET content=?,status=?,updated_at=?,
            last_reviewed_at=?,version=version+1 WHERE id=? AND version=? RETURNING *""",
            (text, status or row["status"], timestamp, timestamp if reviewed else row["last_reviewed_at"],
             entry_id, expected_version)).fetchone()
        return dict(changed)
