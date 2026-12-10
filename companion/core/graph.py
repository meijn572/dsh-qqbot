"""Bounded graph reads and explicit, atomic DAG maintenance."""

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
from uuid import uuid4

from cognition import text_for_node
from domains import Handles, PAGE_LIMIT, integer, required_text
from store import write_transaction


SCAN_BUDGET = 128
EDGE_LIMIT = 128
EDGE_TRANSACTION_LIMIT = 2 * EDGE_LIMIT
VERSION_LIMIT = 2 * EDGE_TRANSACTION_LIMIT + 32
PIN_LIMIT = 64
SCOPES = ("global", "contextual")


def objects(value, fields, name, maximum, minimum=0):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ValueError(f"invalid number of {name} ({minimum}–{maximum})")
    for item in value:
        if not isinstance(item, dict) or set(item) != fields:
            raise ValueError(f"invalid {name} item; required: {', '.join(sorted(fields))}")
    return value


def unique_keys(items, field, label):
    result = {}
    for item in items:
        key = required_text(item[field], label, 64)
        if key in result:
            raise ValueError(f"duplicate {label}: {key}")
        result[key] = item
    return result


@dataclass
class Traversal:
    query: str
    direction: str
    direct: bool
    root: str | None
    revision: int
    frontier: deque = field(default_factory=deque)
    seen: set = field(default_factory=set)
    after: str = ""


@dataclass
class Continuation:
    scan: Traversal
    result: dict | None = None


class Graph:
    def __init__(self, cognition):
        self.cognition = cognition
        self.db = cognition.db
        self.cursors = Handles()

    def revision(self):
        return self.db.execute("SELECT revision FROM graph_state WHERE singleton=1").fetchone()[0]

    def _node(self, node_id):
        required_text(node_id, "node ID", 64)
        row = self.db.execute("""
            SELECT n.head, n.deleted, r.purpose FROM node n
            LEFT JOIN role_binding r ON r.node_id=n.id WHERE n.id=?
        """, (node_id,)).fetchone()
        if not row:
            raise ValueError(f"missing node or destination: {node_id}")
        return row

    def _pins(self, node_id, active=False):
        return self.db.execute("""
            SELECT id,node_id,scope,active,version FROM pin_binding
            WHERE node_id=? AND (?=0 OR active=1) ORDER BY id LIMIT ?
        """, (node_id, int(active), PIN_LIMIT + 1)).fetchall()

    def _neighbors(self, node_id, direction, after="", limit=PAGE_LIMIT):
        source, target = ("parent", "child") if direction == "down" else ("child", "parent")
        return [r[0] for r in self.db.execute(f"""
            SELECT {target} FROM edge WHERE {source}=? AND {target}>?
            ORDER BY {target} LIMIT ?
        """, (node_id, after, limit))]

    def read(self, node_id, revision=None):
        with self.db:
            self.db.execute("BEGIN")
            node = self._node(node_id)
            row = self.cognition.read(node_id, revision)
            parents = self._neighbors(node_id, "up", limit=PAGE_LIMIT + 1)
            children = self._neighbors(node_id, "down", limit=PAGE_LIMIT + 1)
            pins = self._pins(node_id)
            row.update(head_revision=node["head"], deleted=bool(node["deleted"]), purpose=node["purpose"],
                       parents=parents[:PAGE_LIMIT], children=children[:PAGE_LIMIT],
                       more_parents=len(parents) > PAGE_LIMIT, more_children=len(children) > PAGE_LIMIT,
                       bindings=[dict(pin) for pin in pins[:PIN_LIMIT]], more_bindings=len(pins) > PIN_LIMIT,
                       replacements=[r[0] for r in self.db.execute(
                           "SELECT target FROM node_replacement WHERE source=? ORDER BY target", (node_id,))],
                       graph_revision=self.revision())
            return row

    def pin_read(self, node_id, after=None):
        with self.db:
            self.db.execute("BEGIN")
            self._node(node_id)
            rows = self.db.execute("""
                SELECT * FROM pin_binding WHERE node_id=? AND id>? ORDER BY id LIMIT ?
            """, (node_id, "" if after is None else required_text(after, "binding ID", 64), PIN_LIMIT + 1)).fetchall()
            history = self.db.execute("""
                SELECT * FROM pin_revision WHERE node_id=? ORDER BY rowid DESC LIMIT ?
            """, (node_id, PIN_LIMIT + 1)).fetchall()
            return {"bindings": [dict(row) for row in rows[:PIN_LIMIT]], "graph_revision": self.revision(),
                    "next_after": rows[PIN_LIMIT - 1]["id"] if len(rows) > PIN_LIMIT else None,
                    "recent_history": [dict(row) for row in history[:PIN_LIMIT]],
                    "more_history": len(history) > PIN_LIMIT}

    def _preview(self, node_id, scan):
        row = self.db.execute("""
            SELECT n.id,r.revision,substr(r.text,1,500) AS preview,b.purpose,n.deleted
            FROM node n JOIN revision r ON r.node_id=n.id AND r.revision=n.head
            LEFT JOIN role_binding b ON b.node_id=n.id
            WHERE n.id=? AND (? OR n.deleted=0) AND (?='' OR instr(lower(r.text),lower(?))>0)
        """, (node_id, scan.direct, scan.query, scan.query)).fetchone()
        return dict(row) if row else None

    def _scan_page(self, scan, limit):
        matches = []
        used = 0
        exhausted = False
        while used < SCAN_BUDGET and len(matches) < limit:
            used += 1
            if scan.root is None:
                row = self.db.execute("SELECT id FROM node WHERE id>? ORDER BY id LIMIT 1", (scan.after,)).fetchone()
                if row is None:
                    exhausted = True
                    break
                node_id = scan.after = row["id"]
            else:
                if not scan.frontier:
                    exhausted = True
                    break
                neighbors = self._neighbors(scan.frontier[0], scan.direction, scan.after, 1)
                if not neighbors:
                    scan.frontier.popleft()
                    scan.after = ""
                    continue
                node_id = scan.after = neighbors[0]
                if node_id in scan.seen:
                    continue
                scan.seen.add(node_id)
                if not scan.direct:
                    scan.frontier.append(node_id)
            preview = self._preview(node_id, scan)
            if preview:
                matches.append(preview)
        if scan.root is not None and not scan.frontier:
            exhausted = True
        return matches, used, exhausted

    def search(self, caller, query="", root=None, direction="down", cursor=None, limit=15, direct=False):
        integer(limit, "limit", 1, PAGE_LIMIT)
        if type(direct) is not bool or not isinstance(query, str) or len(query) > 300 or direction not in ("up", "down"):
            raise ValueError("invalid index search")
        with self.db:
            self.db.execute("BEGIN")
            generation = self.revision()
            previous = None
            if cursor is not None:
                if query or root is not None or direction != "down" or direct:
                    raise ValueError("continue a search with the cursor only")
                previous = self.cursors.get(cursor, caller, "index cursor")
                scan = previous.scan
                if scan.revision != generation:
                    raise ValueError("graph changed; index cursor stale, start search again")
                if previous.result is not None:
                    return previous.result
            else:
                if direct and root is None:
                    raise ValueError("direct navigation requires a root")
                scan = Traversal(query, direction, direct, root, generation)
                if root is not None:
                    self._node(root)
                    scan.frontier.append(root)
                    scan.seen.add(root)
            matches, work, exhausted = self._scan_page(scan, limit)
            next_cursor = None if exhausted else self.cursors.add(caller, "index cursor", Continuation(scan))
            result = {"matches": matches, "next_cursor": next_cursor, "exhausted": exhausted,
                      "budget_exhausted": work == SCAN_BUDGET and not exhausted,
                      "scanned": work, "graph_revision": generation}
            if previous is not None:
                previous.result = result
            return result

    @contextmanager
    def _transaction(self, expected_graph_revision, expected_nodes, expected_pins=None):
        with write_transaction(self.db):
            current = self.revision()
            if integer(expected_graph_revision, "expected graph revision") != current:
                raise ValueError(f"graph changed; expected {expected_graph_revision}, current {current}")
            nodes = unique_keys(objects(expected_nodes, {"node_id", "revision"}, "expected nodes", VERSION_LIMIT),
                                "node_id", "expected node")
            pins = unique_keys(objects(expected_pins if expected_pins is not None else [],
                                       {"binding_id", "version"}, "expected bindings", PIN_LIMIT),
                               "binding_id", "expected binding")
            for node_id, item in nodes.items():
                head = self._node(node_id)["head"]
                if integer(item["revision"], "expected head revision", 1) != head:
                    raise ValueError(f"node revision stale: {node_id}, current {head}")
            for pin_id, item in pins.items():
                pin = self._binding(pin_id)
                if integer(item["version"], "expected binding version", 1) != pin["version"]:
                    raise ValueError(f"binding stale: {pin_id}, current {pin['version']}")
            yield nodes.keys(), pins.keys()

    def _record(self, operation, detail):
        self.cognition._touch()
        version = self.revision()
        self.db.execute("INSERT INTO graph_change VALUES (?,?,?)", (version, operation, json.dumps(detail)))
        return {"operation": operation, "graph_revision": version, **detail}

    def _require_nodes(self, found, expected):
        missing = set(found) - expected
        if missing:
            raise ValueError("missing expected node revision: " + ", ".join(sorted(missing)))

    def _ordinary(self, node_id):
        node = self._node(node_id)
        if node["purpose"]:
            raise ValueError(f"protected role: {node_id}")
        if node["deleted"]:
            raise ValueError(f"node is soft-deleted: {node_id}")
        return node

    def _binding(self, pin_id):
        required_text(pin_id, "binding ID", 64)
        row = self.db.execute("SELECT * FROM pin_binding WHERE id=?", (pin_id,)).fetchone()
        if not row:
            raise ValueError(f"missing binding: {pin_id}")
        return row

    def _active_at(self, node_id, scope):
        return self.db.execute(
            "SELECT * FROM pin_binding WHERE node_id=? AND scope=? AND active=1", (node_id, scope)).fetchone()

    def _pin_write(self, pin_id, node_id, scope, active, version, action, related=None):
        integer(version, "binding version", 1)
        self.db.execute("""
            INSERT INTO pin_binding VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            node_id=excluded.node_id,active=excluded.active,version=excluded.version
        """, (pin_id, node_id, scope, int(active), version))
        self.db.execute("INSERT INTO pin_revision VALUES (?,?,?,?,?,?,?)",
                        (pin_id, version, node_id, scope, int(active), action, related))
        return dict(self._binding(pin_id))

    def pin_set(self, node_id, scope, active, expected_graph_revision, expected_nodes,
                expected_version=0, binding_id=None):
        with self._transaction(expected_graph_revision, expected_nodes) as (nodes, _):
            self._require_nodes([node_id], nodes)
            self._ordinary(node_id)
            if scope not in SCOPES or type(active) is not bool:
                raise ValueError("binding requires global/contextual scope and explicit active state")
            integer(expected_version, "expected binding version")
            existing = self._binding(binding_id) if binding_id is not None else None
            if existing:
                if existing["version"] != expected_version:
                    raise ValueError(f"binding stale: {binding_id}, current {existing['version']}")
                if (existing["node_id"], existing["scope"]) != (node_id, scope):
                    raise ValueError("binding identity differs; transfers require a structural transaction")
            elif expected_version != 0 or not active:
                raise ValueError("new binding requires active=true and expected_version=0")
            occupied = self._active_at(node_id, scope)
            if active and occupied and occupied["id"] != binding_id:
                raise ValueError(f"active binding already exists for scope {scope}: {occupied['id']}")
            if existing and bool(existing["active"]) == active:
                return {"binding": dict(existing), "graph_revision": self.revision(), "changed": False}
            verb = ("reactivate" if active else "deactivate") if existing else "create"
            pin = self._pin_write(binding_id or uuid4().hex, node_id, scope, active, expected_version + 1, verb)
            return self._record("pin_set", {"binding": pin, "changed": True})

    def _edge_pairs(self, edges, label):
        rows = objects(edges, {"parent", "child"}, label, EDGE_LIMIT)
        return {(required_text(row["parent"], "parent", 64), required_text(row["child"], "child", 64))
                for row in rows}

    def _incident(self, node_ids):
        if not node_ids:
            return set()
        marks = ",".join("?" for _ in node_ids)
        unique = set()
        for column in ("parent", "child"):
            rows = self.db.execute(f"""
                SELECT parent,child FROM edge WHERE {column} IN ({marks}) LIMIT ?
            """, (*node_ids, EDGE_LIMIT + 1)).fetchall()
            unique.update(tuple(row) for row in rows)
            if len(unique) > EDGE_LIMIT:
                raise ValueError(f"too many incident edges for one transaction (limit {EDGE_LIMIT})")
        return unique

    def _apply_edges(self, remove, add):
        if len(remove | add) > EDGE_TRANSACTION_LIMIT:
            raise ValueError("too many edges in one transaction")
        removed, added = [], []
        for parent, child in sorted(remove):
            if not self.db.execute("SELECT 1 FROM edge WHERE parent=? AND child=?", (parent, child)).fetchone():
                raise ValueError(f"missing edge: {parent} -> {child}")
            if (parent, child) not in add:
                self.db.execute("DELETE FROM edge WHERE parent=? AND child=?", (parent, child))
                removed.append([parent, child])
        for parent, child in sorted(add):
            if parent == child:
                raise ValueError("cycle: self edge")
            if self.db.execute("SELECT 1 FROM edge WHERE parent=? AND child=?", (parent, child)).fetchone():
                continue
            if self._node(parent)["deleted"] or self._node(child)["deleted"]:
                raise ValueError("edge destination or source is soft-deleted")
            self.db.execute("INSERT INTO edge VALUES (?,?)", (parent, child))
            added.append([parent, child])
        for parent, child in added:
            reaches = self.db.execute("""
                WITH RECURSIVE descendants(id) AS (
                    SELECT ? UNION
                    SELECT edge.child FROM edge JOIN descendants ON edge.parent=descendants.id
                )
                SELECT 1 FROM descendants WHERE id=?
            """, (child, parent)).fetchone()
            if reaches:
                raise ValueError(f"cycle: {parent} -> {child} closes a path")
        return {"removed": removed, "added": added}

    def reconnect(self, remove, add, expected_graph_revision, expected_nodes):
        removed, added = self._edge_pairs(remove, "removed edges"), self._edge_pairs(add, "added edges")
        with self._transaction(expected_graph_revision, expected_nodes) as (nodes, _):
            self._require_nodes({node for edge in removed | added for node in edge}, nodes)
            result = self._apply_edges(removed, added)
            if not any(result.values()):
                return {"graph_revision": self.revision(), **result}
            return self._record("reconnect", result)

    def link(self, parent, child, expected_graph_revision, expected_nodes):
        result = self.reconnect([], [{"parent": parent, "child": child}], expected_graph_revision, expected_nodes)
        return {**result, "parent": parent, "child": child, "inserted": bool(result["added"])}

    def _pin_plan(self, node_ids, moves, expected):
        plans = unique_keys(objects(moves, {"binding_id", "destinations"}, "binding dispositions", PIN_LIMIT),
                            "binding_id", "binding disposition")
        active = [pin for node_id in node_ids for pin in self._pins(node_id, active=True)]
        if len(active) > PIN_LIMIT:
            raise ValueError(f"too many affected bindings (limit {PIN_LIMIT})")
        if set(plans) != {pin["id"] for pin in active}:
            raise ValueError("explicit disposition required for every affected active binding")
        result = []
        for pin in active:
            if pin["id"] not in expected:
                raise ValueError(f"missing expected binding version: {pin['id']}")
            targets = plans[pin["id"]]["destinations"]
            if not isinstance(targets, list) or len(targets) > 8:
                raise ValueError("invalid binding destinations")
            for target in targets:
                required_text(target, "binding destination", 64)
            if len(targets) != len(set(targets)):
                raise ValueError("duplicate binding destination")
            result.append((pin, targets))
        return result

    def _move_pins(self, plan, expected):
        changes = []
        checked = set(expected)
        for pin, targets in plan:
            pin_id, old_node, scope = pin["id"], pin["node_id"], pin["scope"]
            self_retained = old_node in targets
            available = None if self_retained else pin_id
            collisions = []
            for target in targets:
                self._ordinary(target)
                if target == old_node:
                    continue
                occupied = self._active_at(target, scope)
                if occupied:
                    if occupied["id"] not in checked:
                        raise ValueError(f"missing expected binding version for collision: {occupied['id']}")
                    collisions.append(occupied["id"])
                    continue
                destination_id = available or uuid4().hex
                changes.append(self._pin_write(destination_id, target, scope, True,
                                               pin["version"] + 1 if available else 1,
                                               "move" if available else "split-copy", pin_id if not available else None))
                checked.add(destination_id)
                available = None
            if available:
                changes.append(self._pin_write(pin_id, old_node, scope, False, pin["version"] + 1,
                                               "coalesce" if collisions else "deactivate", collisions[0] if collisions else None))
            for occupied_id in collisions:
                changes.append({"binding_id": pin_id, "coalesced_into": occupied_id})
        return changes

    def _retire(self, node_id, targets):
        self.db.execute("UPDATE node SET deleted=1 WHERE id=?", (node_id,))
        self.db.executemany("INSERT INTO node_replacement VALUES (?,?)", ((node_id, target) for target in targets))

    def soft_delete(self, node_id, reason, expected_graph_revision, expected_nodes, expected_pins, binding_moves):
        with self._transaction(expected_graph_revision, expected_nodes, expected_pins) as (nodes, pins):
            self._ordinary(node_id)
            plan = self._pin_plan([node_id], binding_moves, pins)
            if any(len(targets) > 1 for _, targets in plan):
                raise ValueError("soft delete bindings may move to one destination or be deactivated")
            destinations = {target for _, targets in plan for target in targets}
            if node_id in destinations:
                raise ValueError("binding cannot remain on a node being soft-deleted")
            self._require_nodes({node_id} | destinations, nodes)
            changes = self._move_pins(plan, pins)
            self._retire(node_id, [])
            return self._record("soft_delete", {"node_id": node_id, "bindings": changes,
                                               "reason": required_text(reason, "reason", 1200)})

    def merge(self, caller, target, sources, text, reason, evidence, expected_graph_revision,
              expected_nodes, expected_pins, binding_moves):
        references = unique_keys(objects(sources, {"node_id", "revision"}, "merge sources", 16, 1),
                                 "node_id", "merge source")
        if target in references:
            raise ValueError("merge survivor cannot be a source")
        segments = self.cognition.memory.select(caller, evidence)
        with self._transaction(expected_graph_revision, expected_nodes, expected_pins) as (nodes, pins):
            survivor = self._ordinary(target)
            for source, reference in references.items():
                if self._ordinary(source)["head"] != integer(reference["revision"], "source revision", 1):
                    raise ValueError(f"source revision stale: {source}")
            old = self._incident(list(references))
            self._require_nodes({target, *references, *(node for edge in old for node in edge)}, nodes)
            plan = self._pin_plan(references, binding_moves, pins)
            if any(destinations not in ([], [target]) for _, destinations in plan):
                raise ValueError("merge bindings must migrate to the survivor or be deactivated")
            mapped = {(target if p in references else p, target if c in references else c) for p, c in old}
            edges = self._apply_edges(old, {(p, c) for p, c in mapped if p != c})
            changes = self._move_pins(plan, pins)
            reason = required_text(reason, "reason", 1200)
            new = self.cognition._update(target, survivor["head"], text_for_node(text), reason,
                                         segments, sources, touch=False)
            for source in references:
                self._retire(source, [target])
            return self._record("merge", {"target": target, "target_revision": new["revision"],
                                         "sources": sources, "edges": edges, "bindings": changes, "reason": reason})

    def split(self, caller, source, parts, keep_source, routes, reason, expected_graph_revision,
              expected_nodes, expected_pins, binding_moves, hub_children=None):
        parts = unique_keys(objects(parts, {"key", "text", "evidence", "related"}, "split parts", 8, 2),
                            "key", "part key")
        if type(keep_source) is not bool or "source" in parts:
            raise ValueError("split requires explicit keep_source; source is a reserved part key")
        if hub_children is None:
            hub_children = []
        if not isinstance(hub_children, list) or len(hub_children) > 8:
            raise ValueError("invalid hub children")
        destinations = set(parts) | ({"source"} if keep_source else set())
        route_items = objects(routes, {"parent", "child", "destinations"}, "split routes", EDGE_LIMIT)
        with self._transaction(expected_graph_revision, expected_nodes, expected_pins) as (nodes, pins):
            self._ordinary(source)
            old = self._incident([source])
            self._require_nodes({source, *(node for edge in old for node in edge)}, nodes)
            routed = {}
            for item in route_items:
                edge = (required_text(item["parent"], "route parent", 64), required_text(item["child"], "route child", 64))
                if edge in routed:
                    raise ValueError("duplicate split route")
                routed[edge] = _split_targets(item["destinations"], destinations)
            if routed.keys() != old:
                raise ValueError("explicit route required for every incident edge")
            hubs = _split_targets(hub_children, set(parts))
            if hubs and not keep_source:
                raise ValueError("retired source cannot be a hub")
            plan = [(pin, _split_targets(keys, destinations))
                    for pin, keys in self._pin_plan([source], binding_moves, pins)]
            reason = required_text(reason, "reason", 1200)
            allocated = {key: self.cognition._new(text_for_node(part["text"]), reason,
                         self.cognition.memory.select(caller, part["evidence"]),
                         self.cognition._related(part["related"]))
                         for key, part in parts.items()}
            pinned = {**allocated, "source": source}
            new_edges = {(source, allocated[key]) for key in hubs}
            for (parent, child), keys in routed.items():
                for key in keys:
                    mapped = pinned[key]
                    new_edges.add((mapped if parent == source else parent, mapped if child == source else child))
            edges = self._apply_edges(old, new_edges)
            changes = self._move_pins([(pin, [pinned[key] for key in keys]) for pin, keys in plan], pins)
            if not keep_source:
                self._retire(source, list(allocated.values()))
            return self._record("split", {"source": source, "kept_source": keep_source, "parts": allocated,
                                         "edges": edges, "bindings": changes, "reason": reason})


def _split_targets(value, allowed):
    if not isinstance(value, list) or len(value) > 8:
        raise ValueError("invalid split destinations")
    for key in value:
        if not isinstance(key, str) or key not in allowed:
            raise ValueError("missing split destination")
    if len(set(value)) != len(value):
        raise ValueError("duplicate split destination")
    return value
