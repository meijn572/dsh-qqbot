"""Revisioned semantic nodes, evidence and fixed session roles."""

import json
import re
from uuid import uuid4

from domains import Handles, PAGE_LIMIT, integer, required_text


ROLES = ("personality", "profile")


def text_for_node(value, allow_empty=False):
    if allow_empty and value == "":
        return value
    return required_text(value, "node text", 12000)


class Cognition:
    def __init__(self, database, memory, subject, persona, profile):
        self.db = database
        self.memory = memory
        self.pages = Handles()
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

    def _new(self, text, reason, groups, related):
        node = uuid4().hex
        self.db.execute("INSERT INTO node VALUES (?,1)", (node,))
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
            personality, profile = (self._role_node(role) for role in ROLES)
            state = (conversation, personality, self._head(personality), profile, self._head(profile))
            self.db.execute("INSERT INTO session_snapshot VALUES (?,?,?,?,?)", state)
            return dict(zip(("conversation", "personality_id", "personality_rev", "profile_id", "profile_rev"), state))

    def snapshot(self, conversation):
        row = self.open_session(conversation)
        return {role: self.read(row[role + "_id"], row[role + "_rev"]) for role in ROLES}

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
        groups = self.memory.select(caller, evidence) if evidence is not None else []
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            node = self._new(text_for_node(text), "Created by the agent", groups, [])
            self._touch()
        return self.read(node, 1)

    def _update(self, node, base_revision, text, reason, groups, related):
        integer(base_revision, "base_revision", 1)
        if self._head(node) != base_revision:
            raise ValueError(f"revision conflict: {node} is at revision {self._head(node)}")
        revision = base_revision + 1
        self._write_revision(node, revision, base_revision, text, reason, groups, related)
        self.db.execute("UPDATE node SET head=? WHERE id=?", (revision, node))
        self._touch()
        return self.read(node, revision)

    def revise(self, caller, node_id, base_revision, text, evidence=None, reason="Updated by the agent"):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self._ordinary_head(node_id)
            groups = self._groups(node_id, base_revision) if evidence is None else self.memory.select(caller, evidence)
            return self._update(node_id, base_revision, text_for_node(text),
                                required_text(reason, "reason", 1200), groups, [])

    def revise_role(self, caller, role, base_revision, text, reason, evidence=None, related=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            node = self._role_node(role)
            groups = self.memory.select(caller, evidence) if evidence is not None else []
            return self._update(node, base_revision, text_for_node(text, allow_empty=role == "profile"),
                                required_text(reason, "reason", 1200), groups, self._related([] if related is None else related))

    def rollback_role(self, role, base_revision, target_revision, reason):
        integer(target_revision, "target_revision", 1)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            node = self._role_node(role)
            target = self.read(node, target_revision)
            return self._update(
                node, base_revision, target["text"],
                f"Restored revision {target_revision}: " + required_text(reason, "reason", 1200),
                target["evidence"], [{"node_id": node, "revision": target_revision}])

    def link(self, parent, child):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self._head(parent)
            self._head(child)
            found = self.db.execute("""
                WITH RECURSIVE descendants(id) AS (
                    SELECT ?
                    UNION
                    SELECT edge.child FROM edge JOIN descendants ON edge.parent=descendants.id
                )
                SELECT 1 FROM descendants WHERE id=?
            """, (child, parent)).fetchone()
            if found:
                raise ValueError("link would create a cycle")
            result = self.db.execute("INSERT OR IGNORE INTO edge VALUES (?,?)", (parent, child))
            if result.rowcount:
                self._touch()
        return {"parent": parent, "child": child, "inserted": bool(result.rowcount)}

    def search(self, caller, query="", root=None, direction="down", cursor=None, limit=15):
        integer(limit, "limit", 1, PAGE_LIMIT)
        generation = self.db.execute("SELECT revision FROM graph_state").fetchone()[0]
        after = ""
        if cursor is not None:
            if query or root is not None or direction != "down":
                raise ValueError("continue a search with the cursor only")
            query, root, direction, before, after = self.pages.get(cursor, caller, "index cursor")
            if before != generation:
                raise ValueError("graph changed; start search again")
        if not isinstance(query, str) or len(query) > 300 or direction not in ("up", "down"):
            raise ValueError("invalid index search")
        prefix, args = "", []
        if root is not None:
            self._head(root)
            source, target = ("parent", "child") if direction == "down" else ("child", "parent")
            prefix = f"""
                WITH RECURSIVE reachable(id) AS (
                    SELECT edge.{target} FROM edge WHERE edge.{source}=?
                    UNION
                    SELECT edge.{target} FROM edge JOIN reachable ON edge.{source}=reachable.id
                )
            """
            args.append(root)
        where = "WHERE n.id > ? AND instr(lower(r.text),lower(?)) > 0" if query else "WHERE n.id > ?"
        if root is not None:
            where += " AND n.id IN (SELECT id FROM reachable)"
        args.extend([after, query] if query else [after])
        rows = self.db.execute(prefix + """
            SELECT n.id, r.revision, substr(r.text,1,500) AS preview, b.purpose
            FROM node n JOIN revision r ON r.node_id=n.id AND r.revision=n.head
            LEFT JOIN role_binding b ON b.node_id=n.id
        """ + where + " ORDER BY n.id LIMIT ?", (*args, limit + 1)).fetchall()
        page = [dict(row) for row in rows[:limit]]
        next_cursor = self.pages.add(caller, "index cursor", (query, root, direction, generation, page[-1]["id"])) if len(rows) > limit else None
        return {"matches": page, "next_cursor": next_cursor}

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
            SELECT n.id, n.head AS revision, substr(r.text,1,350) AS text, count(*) AS score
            FROM node n JOIN revision r ON r.node_id=n.id AND r.revision=n.head
            JOIN terms ON instr(lower(r.text),terms.word)>0
            WHERE NOT EXISTS (SELECT 1 FROM role_binding b WHERE b.node_id=n.id)
            GROUP BY n.id ORDER BY score DESC,n.id LIMIT ?
        """, (*terms, len(exclude) + 5))
        skip = set(exclude)
        return [{"id": row["id"], "revision": row["revision"], "text": row["text"]}
                for row in rows if f'{row["id"]}:{row["revision"]}' not in skip][:5]
