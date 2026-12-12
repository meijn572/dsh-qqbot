"""Revisioned semantic nodes, evidence and fixed session roles."""

import json
import re
from uuid import uuid4

from domains import PAGE_LIMIT, integer, required_text
from store import write_transaction


ROLES = ("personality", "profile")


def text_for_node(value, allow_empty=False):
    if allow_empty and value == "":
        return value
    return required_text(value, "node text", 12000)


class Cognition:
    def __init__(self, database, memory, subject, persona, profile):
        self.db = database
        self.memory = memory
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            owner = self.db.execute("SELECT subject FROM owner").fetchone()
            if owner and owner["subject"] != subject:
                raise ValueError("database belongs to another owner")
            if not owner:
                self.db.execute("INSERT INTO owner VALUES (1, ?)", (subject,))
                for purpose, text in zip(ROLES, (text_for_node(persona), text_for_node(profile, allow_empty=True))):
                    node = self._new(text, "Owner-provided initial state" if text else "Initial empty profile", [], [])
                    self.db.execute("INSERT INTO role_binding VALUES (?,?)", (purpose, node))

    def _new(self, text, reason, groups, related, *, node_id=None):
        node = node_id or uuid4().hex
        self.db.execute("INSERT INTO node (id,head) VALUES (?,1)", (node,))
        self._write_revision(node, 1, None, text, reason, groups, related)
        return node

    def _write_revision(self, node, revision, base, text, reason, groups, related):
        self.db.execute("INSERT INTO revision VALUES (?,?,?,?,?,?)",
                        (node, revision, base, text, reason, json.dumps(related)))
        self.db.executemany("INSERT INTO evidence VALUES (?,?,?,?,?)", (
            (node, revision, segment, position, event_id)
            for segment, members in enumerate(groups) for position, event_id in enumerate(members)
        ))

    def _head(self, node):
        required_text(node, "node ID", 64)
        row = self.db.execute("SELECT head FROM node WHERE id=?", (node,)).fetchone()
        if not row:
            raise ValueError("unknown node")
        return row["head"]

    def _ordinary_head(self, node):
        head = self._head(node)
        if self.db.execute("SELECT 1 FROM role_binding WHERE node_id=?", (node,)).fetchone():
            raise ValueError("protected role requires its dedicated revision tool")
        if self.db.execute("SELECT deleted FROM node WHERE id=?", (node,)).fetchone()[0]:
            raise ValueError("node is soft-deleted")
        return head

    def _role_node(self, role):
        if role not in ROLES:
            raise ValueError("role must be personality or profile")
        return self.db.execute("SELECT node_id FROM role_binding WHERE purpose=?", (role,)).fetchone()[0]

    def _groups(self, node, revision):
        groups = []
        for row in self.db.execute(
            "SELECT segment,event_id FROM evidence WHERE node_id=? AND revision=? ORDER BY segment,position",
            (node, revision),
        ):
            if row["segment"] == len(groups):
                groups.append([])
            groups[-1].append(row["event_id"])
        return groups

    def read(self, node_id, revision=None):
        revision = self._head(node_id) if revision is None else integer(revision, "revision", 1)
        row = self.db.execute(
            "SELECT * FROM revision WHERE node_id=? AND revision=?", (node_id, revision)).fetchone()
        if not row:
            raise ValueError("unknown node revision")
        return {**dict(row), "related": json.loads(row["related"]), "evidence": self._groups(node_id, revision)}

    def read_role(self, role, revision=None):
        return self.read(self._role_node(role), revision)

    def open_session(self, conversation):
        required_text(conversation, "conversation", 200)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT * FROM session_snapshot WHERE conversation=?", (conversation,)).fetchone()
            if row:
                return dict(row)
            if self.db.execute("""SELECT 1 FROM review_attempt WHERE session_id=?
                UNION ALL SELECT 1 FROM exploration_run WHERE session_id=? LIMIT 1""",
                (conversation, conversation)).fetchone():
                raise ValueError("cognitive execution session cannot open as a foreground session")
            personality, profile = (self._role_node(role) for role in ROLES)
            state = (conversation, personality, self._head(personality), profile, self._head(profile))
            self.db.execute("INSERT INTO session_snapshot VALUES (?,?,?,?,?)", state)
            self.db.execute("INSERT INTO session_pin_context VALUES (?,?,NULL)", (conversation, uuid4().hex))
            self.db.execute("""INSERT INTO session_pin_item
                SELECT ?,p.id,p.version,p.node_id,n.head FROM pin_binding p JOIN node n ON n.id=p.node_id
                WHERE p.active=1 AND p.scope='global' AND n.deleted=0""", (conversation,))
            return dict(zip(("conversation", "personality_id", "personality_rev", "profile_id", "profile_rev"), state))

    def snapshot(self, conversation):
        row = self.open_session(conversation)
        return {role: self.read(row[role + "_id"], row[role + "_rev"]) for role in ROLES}

    def pin_context(self, conversation):
        context = self.db.execute("SELECT token,injected_seq FROM session_pin_context WHERE conversation=?",
                                  (conversation,)).fetchone()
        if not context:
            return None
        items = self.db.execute("""SELECT i.binding_id,i.binding_version,i.node_id,i.node_revision,r.text
            FROM session_pin_item i JOIN revision r ON (i.node_id,i.node_revision)=(r.node_id,r.revision)
            WHERE i.conversation=? ORDER BY i.binding_id""", (conversation,)).fetchall()
        return {**dict(context), "items": [dict(row) for row in items]}

    def frozen_pins(self, caller, after=None, limit=20):
        integer(limit, "pin page size", 1, PAGE_LIMIT)
        boundary = "" if after is None else required_text(after, "binding ID", 64)
        rows = self.db.execute("""SELECT binding_id,binding_version,node_id,node_revision
            FROM session_pin_item WHERE conversation=? AND binding_id>? ORDER BY binding_id LIMIT ?""",
            (caller.conversation, boundary, limit + 1)).fetchall()
        return {"items": [dict(row) for row in rows[:limit]],
                "next_after": rows[limit - 1]["binding_id"] if len(rows) > limit else None}

    def inherit_pin_context(self, conversation, token, seq):
        required_text(token, "inherited context token", 64)
        integer(seq, "native context sequence")
        with write_transaction(self.db):
            source = self.db.execute("SELECT conversation FROM session_pin_context WHERE token=?", (token,)).fetchone()
            if source is None or source[0] == conversation:
                raise ValueError("unknown inherited Companion global context")
            updated = self.db.execute("""UPDATE session_pin_context SET injected_seq=?
                WHERE conversation=? AND injected_seq IS NULL""", (seq, conversation))
            if updated.rowcount != 1:
                raise ValueError("native context receipt conflict")
            self.db.execute("DELETE FROM session_pin_item WHERE conversation=?", (conversation,))
            self.db.execute("""INSERT INTO session_pin_item
                SELECT ?,binding_id,binding_version,node_id,node_revision FROM session_pin_item WHERE conversation=?""",
                (conversation, source[0]))
            return self.pin_context(conversation)

    def mark_pin_context(self, conversation, token, seq):
        integer(seq, "native context sequence")
        with write_transaction(self.db):
            updated = self.db.execute("""UPDATE session_pin_context SET injected_seq=?
                WHERE conversation=? AND token=? AND (injected_seq IS NULL OR injected_seq=?)""",
                (seq, conversation, token, seq))
            if updated.rowcount != 1:
                raise ValueError("native context receipt conflict")
        return True

    def active_session(self, conversation):
        return bool(self.db.execute(
            "SELECT 1 FROM session_snapshot WHERE conversation=?", (conversation,)).fetchone())

    def _touch(self):
        self.db.execute("UPDATE graph_state SET revision=revision+1 WHERE singleton=1")

    def _related(self, related):
        if not isinstance(related, list) or len(related) > 16:
            raise ValueError("provide at most 16 related revisions")
        for item in related:
            if not isinstance(item, dict) or set(item) != {"node_id", "revision"}:
                raise ValueError("related reference requires node_id and revision")
            self.read(item["node_id"], integer(item["revision"], "related revision", 1))
        return related

    def create(self, caller, text, evidence=None):
        return self.create_with_id(caller, text, evidence)

    def create_with_id(self, caller, text, evidence=None, *, node_id=None):
        groups = self.memory.select(caller, evidence) if evidence is not None else []
        with write_transaction(self.db):
            node = self._new(text_for_node(text), "Created by the agent", groups, [], node_id=node_id)
            self._touch()
        return self.read(node, 1)

    def _update(self, node, base_revision, text, reason, groups, related, *, touch=True):
        integer(base_revision, "base_revision", 1)
        if self._head(node) != base_revision:
            raise ValueError(f"revision conflict: {node} is at revision {self._head(node)}")
        revision = base_revision + 1
        self._write_revision(node, revision, base_revision, text, reason, groups, related)
        self.db.execute("UPDATE node SET head=? WHERE id=?", (revision, node))
        if touch:
            self._touch()
        return self.read(node, revision)

    def revise(self, caller, node_id, base_revision, text, evidence=None, reason="Updated by the agent",
               related=None):
        integer(base_revision, "base_revision", 1)
        with write_transaction(self.db):
            self._ordinary_head(node_id)
            return self._revise(caller, node_id, base_revision, text_for_node(text), reason, evidence, related)

    def _revise(self, caller, node, base_revision, text, reason, evidence, related):
        current = self.read(node)
        groups = current["evidence"] if evidence is None else self.memory.select(caller, evidence)
        refs = current["related"] if related is None else self._related(related)
        return self._update(node, base_revision, text, required_text(reason, "reason", 1200), groups, refs)

    def revise_role(self, caller, role, base_revision, text, reason, evidence=None, related=None):
        integer(base_revision, "base_revision", 1)
        with write_transaction(self.db):
            node = self._role_node(role)
            return self._revise(caller, node, base_revision, text_for_node(text, allow_empty=role == "profile"),
                                reason, evidence, related)

    def rollback_role(self, role, base_revision, target_revision, reason):
        integer(target_revision, "target_revision", 1)
        with write_transaction(self.db):
            node = self._role_node(role)
            target = self.read(node, target_revision)
            return self._update(
                node, base_revision, target["text"],
                f"Restored revision {target_revision}: " + required_text(reason, "reason", 1200),
                target["evidence"], [{"node_id": node, "revision": target_revision}])

    def suggest(self, query, exclude):
        if not isinstance(query, str) or not isinstance(exclude, list) or not all(isinstance(e, str) for e in exclude):
            raise ValueError("invalid recall request")
        query = query[:2000].lower()
        terms = re.findall(r"[a-z0-9]{3,}", query)
        for word in re.findall(r"[\u3400-\u9fff]+", query):
            terms.extend(word[i:i+2] for i in range(len(word) - 1))
        terms = list(dict.fromkeys(terms))[:32]
        if not terms:
            return []
        values = ",".join("(?)" for _ in terms)
        rows = self.db.execute(f"""
            WITH terms(word) AS (VALUES {values})
            SELECT n.id, n.head AS revision,
                   substr(r.text,max(1,min(instr(lower(r.text),terms.word))-100),350) AS text,
                   count(*) AS score
            FROM node n JOIN revision r ON r.node_id=n.id AND r.revision=n.head
            JOIN terms ON instr(lower(r.text),terms.word)>0
            WHERE n.deleted=0 AND NOT EXISTS (SELECT 1 FROM role_binding b WHERE b.node_id=n.id)
            GROUP BY n.id ORDER BY score DESC,n.id LIMIT ?
        """, (*terms, len(exclude) + 5))
        skip = set(exclude)
        return [{"id": row["id"], "revision": row["revision"], "text": row["text"]}
                for row in rows if f'{row["id"]}:{row["revision"]}' not in skip][:5]
