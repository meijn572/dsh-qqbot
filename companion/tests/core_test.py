import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core" / "main.py"


class CoreProcess:
    def __init__(self, database, subject="owner", profile="", executable=CORE):
        self.process = subprocess.Popen(
            [sys.executable, "-B", str(executable), f"--database={database}",
             "--subject", subject, "--initial-persona", "Initial persona", "--initial-profile", profile],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.subject = subject
        self.foreground_writes = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.process.stdin.close()
        self.process.wait(timeout=12)
        self.process.stdout.close()
        self.process.stderr.close()

    def ready(self):
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError(self.process.stderr.read())
        return json.loads(line)

    def call(self, method, **params):
        return self.request(method, **params)["result"]

    def request(self, method, **params):
        request_id = uuid4().int % (2**32)
        self.process.stdin.write(json.dumps({"id": request_id, "method": method, "params": params}) + "\n")
        self.process.stdin.flush()
        response = json.loads(self.process.stdout.readline())
        if response["id"] != request_id:
            raise AssertionError("wrong response identity")
        if "error" in response:
            raise ValueError(response["error"])
        return response

    def open(self, conversation="chat"):
        return self.call("session.open", owner=self.subject, conversation=conversation)

    def capture(self, entries, through=None, conversation="chat"):
        return self.call("memory.capture", owner=self.subject, conversation=conversation, entries=entries, through_seq=through)

    def tool(self, name, conversation="chat", turn=1, **arguments):
        if self.foreground_writes is None:
            self.foreground_writes = self.call("host.describe").get("foreground_writes", [])
        identity = {"call_id": uuid4().hex} if name in self.foreground_writes else {}
        return self.call("host.tool_invoked", name=name, arguments=arguments, **identity,
                         context={"owner": self.subject, "conversation": conversation, "turn": turn})


def entry(seq, text, *, event_id=None, conversation="chat", time=None, role="user", attachments=None):
    return dict(conversation=conversation, source_seq=seq, source_index=0, role=role, text=text,
                occurred_at_ms=time if time is not None else seq, event_id=event_id or f"{conversation}-{seq}",
                attachments=attachments or [])


def selection(view, first=None, last=None):
    return {"view": view["view"], "first": first or view["messages"][0]["event_id"],
            "last": last or view["messages"][-1]["event_id"]}


def versions(core, *nodes):
    checked = [core.tool("memory_read", node_id=node) for node in dict.fromkeys(nodes)]
    return dict(expected_graph_revision=checked[-1]["graph_revision"] if checked else core.tool("memory_search")["graph_revision"],
                expected_nodes=[dict(node_id=row["node_id"], revision=row["head_revision"]) for row in checked])


def edge(parent, child):
    return dict(parent=parent, child=child)


def link(core, parent, child):
    return core.tool("memory_link", **edge(parent, child), **versions(core, parent, child))


def new_nodes(core, *texts):
    return [core.tool("memory_create", text=text)["node_id"] for text in texts]


def bind(core, node_id, scope="global"):
    return core.tool("pin_set", node_id=node_id, scope=scope, active=True, **versions(core, node_id))["binding"]


def pin_version(pin):
    return dict(binding_id=pin["id"], version=pin["version"])


def disposition(pin, *destinations):
    return dict(binding_id=pin["id"], destinations=list(destinations))


def old_schema(conn, version):
    conn.executescript("DROP TABLE foreground_receipt; DROP TABLE legacy_inbox_boundary;")
    if version == 9:
        conn.execute("PRAGMA user_version=9")
        return
    conn.executescript("""
        DROP TABLE native_review;
        DROP TABLE session_pin_item;
        DROP TABLE session_pin_context;
    """)
    if version == 8:
        conn.execute("PRAGMA user_version=8")
        return
    conn.executescript("""
        DROP TABLE exploration_operation;
        DROP TABLE exploration_delivery;
        DROP TABLE exploration_run;
        DROP TABLE exploration_entry;
        ALTER TABLE review_operation DROP COLUMN reserved_entry_id;
    """)
    if version == 7:
        conn.execute("PRAGMA user_version=7")
        return
    conn.executescript("""
        DROP TRIGGER review_snapshot_insert;
        DROP TRIGGER review_snapshot_immutable;
        ALTER TABLE review_batch DROP COLUMN snapshot_through;
    """)
    if version == 6:
        conn.execute("PRAGMA user_version=6")
        return
    conn.executescript("""
        DROP TABLE review_operation;
        DROP TABLE review_delivery;
        DROP TABLE review_attempt;
        DROP TABLE review_member;
        DROP TABLE review_batch;
        DROP TABLE review_cursor;
        DROP TRIGGER dialogue_no_update;
        DROP TRIGGER dialogue_no_delete;
        DROP TRIGGER dialogue_no_replace;
        DROP TRIGGER dialogue_append_order;
    """)
    if version == 5:
        conn.execute("PRAGMA user_version=5")
        return
    conn.executescript("""
        DROP TABLE graph_change;
        DROP TABLE pin_revision;
        DROP TABLE pin_binding;
        DROP TABLE node_replacement;
        ALTER TABLE node DROP COLUMN deleted;
    """)
    if version == 3:
        conn.executescript("DROP TABLE session_recall; DROP TABLE session_projection; DROP TABLE internal_receipt;")
    conn.execute(f"PRAGMA user_version={version}")


class TestCore(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "companion.sqlite3"

    def test_foreground_receipt_atomic_replay_and_identity(self):
        request = dict(name="memory_create", call_id="owner-call",
                       context=dict(owner="owner", conversation="chat", turn=1))
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Original")], 1)
            view = core.tool("original_read", event_id="chat-1")
            request["arguments"] = dict(text="One creation", evidence=[selection(view)])
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("""CREATE TRIGGER receipt_fault BEFORE INSERT ON foreground_receipt
                    BEGIN SELECT raise(ABORT, 'receipt fault'); END""")
            with self.assertRaisesRegex(ValueError, "receipt fault"):
                core.call("host.tool_invoked", **request)
            self.assertFalse(core.tool("memory_search", query="One creation")["matches"])
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("DROP TRIGGER receipt_fault")
            original = core.call("host.tool_invoked", **request)
        with CoreProcess(self.db) as core:
            core.ready()
            # Even after restart the original read handle need not be live.
            self.assertEqual(core.call("host.tool_invoked", **request), original)
            with self.assertRaisesRegex(ValueError, "replay conflict"):
                core.call("host.tool_invoked", **(request | {"arguments": dict(text="Different")}))
            self.assertEqual(len(core.tool("memory_search", query="One creation")["matches"]), 1)
            self.assertEqual(original["evidence"], [["chat-1"]])

    def test_revision_support_inheritance_explicit_clear_and_bad_integer(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Observed")], 1)
            node, = new_nodes(core, "Related")
            proof = [selection(core.tool("original_read", event_id="chat-1"))]
            refs = [dict(node_id=node, revision=1)]
            for name, target in [("role_revise", dict(role="profile")), ("memory_revise", dict(node_id=node))]:
                args = dict(target, text="Observation", reason="test")
                with self.assertRaisesRegex(ValueError, "base_revision"):
                    core.tool(name, **args, base_revision=10**19)
                core.tool(name, **args, base_revision=1, evidence=proof, related=refs)
                same = core.tool(name, **args, base_revision=2)
                self.assertEqual((same["evidence"], same["related"]), ([["chat-1"]], refs))
                cleared = core.tool(name, **args, base_revision=3, evidence=[], related=[])
                self.assertEqual((cleared["evidence"], cleared["related"]), ([], []))

    def test_v9_inbox_checkpoint_replayed_at_actual_admission(self):
        common = dict(owner="owner", conversation="chat")
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.call("memory.project_capture", **common, expected_seq=None, next_seq=3, turn=None, recalled=[],
                      entries=[entry(1, "same", event_id="chat:user:a"), entry(2, "draft", event_id="chat:user:b")])
        with closing(sqlite3.connect(self.db)) as db, db:
            old_schema(db, 9)
        with CoreProcess(self.db) as core:
            core.ready()
            projection = dict(common, expected_seq=3, next_seq=20, turn=None, recalled=[], entries=[
                entry(5, "same", event_id="chat:user:a"), entry(10, "edited", event_id="chat:user:b"),
                entry(15, "new", event_id="chat:user:c")])
            for _ in range(2):
                self.assertEqual(core.call("memory.project_capture", **projection), 20)
            rows = core.tool("original_search")["matches"]
            self.assertEqual([r["preview"] for r in rows], ["new", "edited", "draft", "same"])
            with self.assertRaisesRegex(ValueError, "identity conflict"):
                core.call("memory.project_capture", **common, expected_seq=20, next_seq=30, turn=None,
                          recalled=[], entries=[entry(22, "different", event_id="chat:user:c")])

    def test_recall_large_exclusion_and_matching_preview(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            node, = new_nodes(core, "无关" * 300 + "琥珀风筝")
            matches = core.call("memory.suggest", owner=core.subject, conversation="chat", turn=1,
                                query="琥珀", exclude=[str(i) + ":1" for i in range(505)])
            self.assertEqual([item["id"] for item in matches], [node])
            self.assertIn("琥珀", matches[0]["text"])

    def test_full_history_without_indexes_and_stable_pagination(self):
        with CoreProcess(self.db) as core:
            self.assertEqual(core.ready(), {"ready": True, "version": 4})
            core.open()
            old = "A previous conversation about amber kites. " * 80
            entries = [entry(1, old), *[entry(i, f"new material {i}") for i in range(2, 152)]]
            core.capture(entries, 155)
            self.assertEqual(core.tool("memory_search", query="amber kites")["matches"], [])
            results = core.tool("original_search", query="amber kites", since_ms=1, until_ms=2, conversation="chat")
            self.assertEqual([row["event_id"] for row in results["matches"]], ["chat-1"])
            self.assertTrue(results["matches"][0]["preview_truncated"])
            self.assertEqual(core.tool("original_read", event_id="chat-1")["messages"][0]["text"], old)
            page = core.tool("original_search", limit=2)
            core.capture([entry(160, "late arrival", time=149)], 165)
            next_page = core.tool("original_search", cursor=page["next_cursor"], limit=2)
            self.assertEqual([item["event_id"] for item in next_page["matches"]], ["chat-149", "chat-148"])
            with self.assertRaisesRegex(ValueError, "expired|unavailable"):
                core.tool("original_search", cursor=page["next_cursor"], turn=2)

    def test_capture_conflict_is_atomic_and_attachment_is_exact(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            attachment = {"kind": "image", "id": "img", "name": "kite.png"}
            saved = entry(5, "", attachments=[attachment])
            core.capture([saved], 10)
            core.capture([saved], 10)
            with self.assertRaisesRegex(ValueError, "identity conflict"):
                core.capture([entry(11, "must roll back"), {**saved, "source_seq": 12}], 15)
            with self.assertRaisesRegex(ValueError, "identity conflict"):
                core.capture([{**saved, "occurred_at_ms": 999}], 20)
            self.assertEqual(core.call("memory.checkpoint", owner=core.subject, conversation="chat"), 10)
            self.assertEqual(len(core.tool("original_search")["matches"]), 1)
            self.assertEqual(core.tool("original_read", event_id="chat-5")["messages"][0]["attachments"], [attachment])
            with self.assertRaisesRegex(ValueError, "unknown trusted session"):
                core.tool("original_search", conversation="foreign")
            with self.assertRaisesRegex(ValueError, "owner access denied"):
                core.call("session.open", owner="foreign", conversation="chat")

    def test_frozen_views_late_arrival_evidence_and_role_history(self):
        with CoreProcess(self.db) as core:
            core.ready()
            old = core.open()
            core.open("other")
            core.capture([entry(1, "What do you collect?"), entry(3, "Amber kites.")], 5)
            core.capture([entry(1, "Also copper bells.", conversation="other")], 4, conversation="other")
            read = core.tool("original_read", event_id="chat-1", after=1)
            near = core.tool("original_read", event_id="other-1")
            core.capture([entry(2, "Clarifying question arrived late.", time=2)], 7)
            with self.assertRaises(ValueError):
                core.tool("memory_create", turn=2, text="Bad", evidence=[selection(read)])
            with self.assertRaises(ValueError):
                core.tool("memory_create", text="Bad", evidence=[selection(read, last="chat-2")])
            index = core.tool("memory_create", text="Collects amber kites and copper bells.",
                              evidence=[selection(read), selection(near)])
            expected = [["chat-1", "chat-3"], ["other-1"]]
            self.assertEqual(index["evidence"], expected)
            changed = core.tool("role_revise", role="profile", base_revision=1, text="Collects amber kites.",
                                reason="Owner confirmed the collection.", evidence=[selection(read)],
                                related=[{"node_id": index["node_id"], "revision": 1}])
            self.assertEqual(changed["revision"], 2)
            self.assertEqual(changed["evidence"], [["chat-1", "chat-3"]])
            core.tool("memory_revise", node_id=index["node_id"], base_revision=1,
                      text="Updated collection summary.", evidence=[])
            self.assertEqual(core.tool("memory_read", node_id=index["node_id"], revision=1)["evidence"], expected)
            self.assertEqual(core.open()["profile"], old["profile"])
            self.assertEqual(core.open("new")["profile"], changed)
            restored = core.tool("role_rollback", role="profile", base_revision=2, target_revision=1, reason="Rollback trial.")
            self.assertEqual((restored["revision"], restored["text"]), (3, ""))
            self.assertEqual(core.tool("role_read", role="profile", revision=2)["evidence"], [["chat-1", "chat-3"]])

    def test_dag_dedup_cycle_bounds_and_role_protection(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            a, b, c, d = [core.tool("memory_create", text=f"Node {i}")["node_id"] for i in range(4)]
            for p, q in [(a, b), (a, c), (b, d), (c, d)]:
                link(core, p, q)
            result = core.tool("memory_search", root=a, limit=2)
            following = core.tool("memory_search", cursor=result["next_cursor"], limit=2)
            self.assertCountEqual([row["id"] for row in result["matches"] + following["matches"]], [b, c, d])
            self.assertCountEqual([row["id"] for row in core.tool("memory_search", root=d, direction="up")["matches"]], [a, b, c])
            with self.assertRaisesRegex(ValueError, "cycle"):
                link(core, d, a)
            role = core.tool("role_read", role="profile")
            with self.assertRaisesRegex(ValueError, "protected role"):
                core.tool("memory_revise", node_id=role["node_id"], base_revision=1, text="Bypass")
            core.tool("memory_revise", node_id=b, base_revision=1, text="Revised node")
            with self.assertRaisesRegex(ValueError, "graph changed"):
                core.tool("memory_search", cursor=result["next_cursor"])

    def test_concurrent_revision_conflict_and_restored_session(self):
        with CoreProcess(self.db, profile="Seed") as first, CoreProcess(self.db, profile="Seed") as second:
            first.ready()
            second.ready()
            first.open("a")
            second.open("b")
            def change(core, session, text):
                try:
                    return core.tool("role_revise", conversation=session, role="profile", base_revision=1,
                                     text=text, reason="Test conflict.")
                except ValueError as exc:
                    return str(exc)
            with ThreadPoolExecutor() as executor:
                a = executor.submit(change, first, "a", "A")
                b = executor.submit(change, second, "b", "B")
                results = [a.result(), b.result()]
            self.assertEqual(sum(isinstance(result, dict) for result in results), 1)
            self.assertTrue(any(isinstance(result, str) and "revision conflict" in result for result in results))
        with CoreProcess(self.db) as core:
            core.ready()
            self.assertEqual(core.open("a")["profile"]["text"], "Seed")
            self.assertEqual(core.open("fresh")["profile"]["revision"], 2)

    def test_capture_projection_restores_open_turn_and_deduplicates_ack(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            common = {"owner": core.subject, "conversation": "chat"}
            one = entry(1, "Source message.")
            reply = entry(5, "Reply before the turn ends.", role="assistant")
            open_turn = {"number": 1, "owner": True, "replies": [reply]}
            initial = dict(common, expected_seq=None, next_seq=7, turn=open_turn,
                           entries=[one], recalled=[{"id": "node", "revision": 1}])
            self.assertEqual(core.call("memory.project_capture", **initial), 7)
            self.assertEqual(core.call("memory.project_capture", **initial), 7)
            self.assertEqual(len(core.tool("original_search")["matches"]), 1)
        with CoreProcess(self.db) as core:
            core.ready()
            state = core.call("memory.capture_state", **common)["projection"]
            self.assertEqual(state, {"next_seq": 7, "turn": open_turn, "recalled": [{"id": "node", "revision": 1}]})
            wrong = dict(common, expected_seq=3, next_seq=9, turn=None, entries=[reply], recalled=[])
            with self.assertRaisesRegex(ValueError, "checkpoint conflict"):
                core.call("memory.project_capture", **wrong)
            self.assertEqual(core.call("memory.capture_state", **common)["projection"], state)
            final = dict(common, expected_seq=7, next_seq=9, turn=None, entries=[reply],
                         recalled=[{"id": "node", "revision": 1}, {"id": "node", "revision": 2}])
            self.assertEqual(core.call("memory.project_capture", **final), 9)
            self.assertEqual(core.call("memory.project_capture", **final), 9)
            with self.assertRaisesRegex(ValueError, "checkpoint conflict"):
                core.call("memory.project_capture", **{**final, "recalled": []})
            self.assertCountEqual([row["event_id"] for row in core.tool("original_search")["matches"]], ["chat-1", "chat-5"])
            self.assertEqual(core.call("memory.capture_state", **common)["projection"]["recalled"],
                             [{"id": "node", "revision": 1}, {"id": "node", "revision": 2}])

    def test_v3_migration_preserves_checkpoint_and_dialogue(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(2, "Legacy original.")], 4)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            old_schema(conn, 3)
        with CoreProcess(self.db) as core:
            core.ready()
            capture = core.call("memory.capture_state", owner=core.subject, conversation="chat")
            self.assertEqual(capture, {"projection": None, "legacy_through": 4})
            self.assertEqual(core.tool("original_read", event_id="chat-2")["messages"][0]["text"], "Legacy original.")

    def test_internal_receipt_is_restored_without_reexecuting(self):
        test_core = ROOT / "tests" / "extra_core.py"
        with CoreProcess(self.db, executable=test_core) as core:
            core.ready()
            core.open()
            request = dict(owner=core.subject, conversation="chat")
            run, = core.request("host.dialogue_completed", **request)["runs"]
            finished = {"id": run["id"], "session_id": "session-companion-internal-" + run["id"],
                        "status": "completed", "text": "isolated result"}
            wrong = {**finished, "session_id": "chat"}
            with self.assertRaisesRegex(ValueError, "invalid internal session"):
                core.call("host.execution_finished", **wrong)
            core.call("host.execution_finished", **finished)
        with CoreProcess(self.db) as core:
            core.ready()
            receipt = core.call("host.internal_receipt", owner=core.subject, id=run["id"])
            self.assertEqual(receipt, finished)
            self.assertIsNone(core.call("host.execution_finished", **finished))
            with self.assertRaisesRegex(ValueError, "conflicting"):
                core.call("host.execution_finished", **{**finished, "text": "other result"})
            self.assertEqual(core.tool("original_search")["matches"], [])

    def test_old_fixture_and_foreign_database_are_preserved(self):
        for app_id, version, expected in [(0x434F4D50, 2, "unsupported Companion schema version 2"),
                                          (0, 0, "not a Companion schema")]:
            path = self.db.with_name(f"old-{app_id}.sqlite3")
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.executescript(f"PRAGMA application_id={app_id}; PRAGMA user_version={version};"
                                         "CREATE TABLE payload(value TEXT); INSERT INTO payload VALUES ('unchanged');")
            before = path.read_bytes()
            with CoreProcess(path) as core:
                self.assertEqual(core.process.stdout.readline(), "")
                self.assertIn(expected, core.process.stderr.read())
            self.assertEqual(path.read_bytes(), before)

    def test_bounded_exploration_long_chain_multiple_roots_and_cursor_replay(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            chain = new_nodes(core, *[f"Depth {i}" for i in range(135)], "Needle destination")
            other, = new_nodes(core, "Second root")
            edges = [edge(a, b) for a, b in zip(chain, chain[1:])]
            for part in (edges[:120], edges[120:] + [edge(other, chain[80])]):
                core.tool("memory_reconnect", remove=[], add=part,
                          **versions(core, *(n for item in part for n in item.values())))
            page = core.tool("memory_search", root=chain[0], query="Needle", limit=1)
            self.assertEqual(page["matches"], [])
            self.assertTrue(page["budget_exhausted"])
            self.assertEqual(page["scanned"], 128)
            cursor = page["next_cursor"]
            repeated = core.tool("memory_search", cursor=cursor)
            self.assertEqual(repeated, core.tool("memory_search", cursor=cursor))
            all_ids = []
            for _ in range(10):
                all_ids += [item["id"] for item in page["matches"]]
                if page["exhausted"]:
                    break
                self.assertIsNotNone(page["next_cursor"])
                page = core.tool("memory_search", cursor=page["next_cursor"], limit=1)
            self.assertTrue(page["exhausted"])
            self.assertIsNone(page["next_cursor"])
            self.assertEqual(all_ids, [chain[-1]])
            visited = []
            page = core.tool("memory_search", root=chain[-1], direction="up", limit=20)
            while True:
                visited += [item["id"] for item in page["matches"]]
                if page["exhausted"]:
                    break
                page = core.tool("memory_search", cursor=page["next_cursor"], limit=20)
            self.assertEqual(visited.count(chain[80]), 1)
            self.assertCountEqual(visited, chain[:-1] + [other])
            direct = core.tool("memory_read", node_id=chain[80])
            self.assertCountEqual(direct["parents"], [chain[79], other])
            self.assertEqual(direct["children"], [chain[81]])
            page = core.tool("memory_search", root=chain[0], limit=1)
            core.tool("memory_create", text="Changes the revision")
            with self.assertRaisesRegex(ValueError, "cursor stale"):
                core.tool("memory_search", cursor=page["next_cursor"])

    def test_pin_lifecycle_and_soft_delete_preserve_edges_and_history(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            parent, node, child = new_nodes(core, "parent", "tombstone needle", "child")
            link(core, parent, node)
            link(core, node, child)
            global_pin = bind(core, node)
            scenario = bind(core, node, "contextual")
            def flip(pin, active):
                return core.tool("pin_set", node_id=node, scope=pin["scope"], active=active,
                                 binding_id=pin["id"], expected_version=pin["version"],
                                 **versions(core, node))["binding"]
            self.assertEqual(flip(scenario, False)["version"], 2)
            with self.assertRaisesRegex(ValueError, "binding stale"):
                flip(scenario, True)
            scenario = {**scenario, "version": 2}
            self.assertEqual(flip(scenario, True)["version"], 3)
            core.tool("memory_revise", node_id=node, base_revision=1, text="tombstone needle v2")
            pins = core.tool("pin_read", node_id=node)
            self.assertCountEqual([(p["scope"], p["active"], p["version"]) for p in pins["bindings"]],
                                  [("global", 1, 1), ("contextual", 1, 3)])
            self.assertEqual(core.tool("memory_read", node_id=node)["children"], [child])
            params = dict(node_id=node, reason="Retire", expected_pins=[pin_version(global_pin),
                          pin_version({**scenario, "version": 3})], **versions(core, node))
            with self.assertRaisesRegex(ValueError, "explicit disposition"):
                core.tool("memory_soft_delete", binding_moves=[disposition(global_pin)], **params)
            self.assertFalse(core.tool("memory_read", node_id=node)["deleted"])
            core.tool("memory_soft_delete", binding_moves=[disposition(global_pin),
                      disposition(scenario)], **params)
            old = core.tool("memory_read", node_id=node, revision=1)
            self.assertTrue(old["deleted"])
            self.assertEqual(old["head_revision"], 2)
            self.assertEqual(old["parents"], [parent])
            self.assertEqual(old["children"], [child])
            self.assertEqual(old["text"], "tombstone needle")
            self.assertEqual(core.tool("memory_search", query="tombstone needle")["matches"], [])
            self.assertEqual(core.call("memory.suggest", owner=core.subject, conversation="chat",
                                       turn=1, query="tombstone needle", exclude=[]), [])
            self.assertFalse(any(pin["active"] for pin in core.tool("pin_read", node_id=node)["bindings"]))
            self.assertFalse(core.tool("memory_read", node_id=child)["deleted"])
            core.tool("memory_reconnect", remove=[edge(node, child)], add=[], **versions(core, node, child))
            with self.assertRaisesRegex(ValueError, "soft-deleted"):
                link(core, node, child)


    def test_merge_rewires_and_coalesces_pins_without_losing_revisions(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Original source evidence.")], 2)
            displayed = core.tool("original_read", event_id="chat-1")
            evidence = [selection(displayed)]
            source = core.tool("memory_create", text="Source", evidence=evidence)["node_id"]
            owner, target, child = new_nodes(core, "Owner", "Survivor", "Child")
            for parent, endpoint in [(owner, source), (owner, target), (source, target), (source, child)]:
                link(core, parent, endpoint)
            src_pin, dst_pin = bind(core, source), bind(core, target)
            params = dict(target=target, sources=[{"node_id": source, "revision": 1}], text="Merged",
                          reason="Keep the survivor", evidence=evidence,
                          binding_moves=[disposition(src_pin, target)], **versions(core, target, source, owner, child))
            with self.assertRaisesRegex(ValueError, "collision"):
                core.tool("memory_merge", expected_pins=[pin_version(src_pin)], **params)
            self.assertEqual(core.tool("memory_read", node_id=source)["children"], sorted([target, child]))
            self.assertEqual(core.tool("memory_read", node_id=target)["head_revision"], 1)
            result = core.tool("memory_merge", expected_pins=[pin_version(src_pin), pin_version(dst_pin)], **params)
            self.assertEqual(result["target_revision"], 2)
            tombstone = core.tool("memory_read", node_id=source, revision=1)
            self.assertTrue(tombstone["deleted"])
            self.assertEqual(tombstone["evidence"], [["chat-1"]])
            self.assertEqual(tombstone["replacements"], [target])
            self.assertEqual(tombstone["children"], [])
            latest = core.tool("memory_read", node_id=target)
            self.assertEqual(latest["related"], [{"node_id": source, "revision": 1}])
            self.assertEqual(latest["parents"], [owner])
            self.assertEqual(latest["children"], [child])
            self.assertEqual(latest["bindings"], [dst_pin])
            self.assertIn({"binding_id": src_pin["id"], "coalesced_into": dst_pin["id"]}, result["bindings"])

    def test_merge_cycle_and_reconnect_check_the_final_graph(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            a, middle, b = new_nodes(core, "A", "Bridge", "B")
            link(core, a, middle)
            link(core, middle, b)
            pin = bind(core, b)
            state = versions(core, a, middle, b)
            with self.assertRaisesRegex(ValueError, "cycle"):
                core.tool("memory_merge", target=a, sources=[{"node_id": b, "revision": 1}],
                          text="Bad cycle", reason="Test", evidence=[], binding_moves=[disposition(pin, a)],
                          expected_pins=[pin_version(pin)], **state)
            read = core.tool("memory_read", node_id=b)
            self.assertEqual(read["bindings"], [pin])
            self.assertFalse(read["deleted"])
            self.assertEqual(read["parents"], [middle])
            self.assertEqual(read["graph_revision"], state["expected_graph_revision"])
            core.tool("memory_reconnect", remove=[edge(middle, b)], add=[edge(b, a)], **state)
            self.assertEqual(core.tool("memory_read", node_id=b)["children"], [a])
            again = link(core, b, a)
            self.assertFalse(again["inserted"])

    def test_reconnect_edge_and_node_version_limits(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            nodes = new_nodes(core, *(f"Endpoint {index}" for index in range(545)))
            removed_pairs = list(zip(nodes[:256:2], nodes[1:256:2]))
            added_pairs = list(zip(nodes[256:512:2], nodes[257:512:2]))
            remove = [edge(*pair) for pair in removed_pairs]
            add = [edge(*pair) for pair in added_pairs]
            seeded = core.tool("memory_reconnect", remove=[], add=remove, **versions(core, *nodes[:256]))
            state = versions(core, *nodes[:512])
            self.assertEqual(seeded["graph_revision"], state["expected_graph_revision"])
            self.assertEqual(len(state["expected_nodes"]), 512)

            # A cycle is detected after the delete and insert statements have run.
            cyclic_add = add[:-1] + [edge(*reversed(added_pairs[0]))]
            extra_versions = versions(core, *nodes)["expected_nodes"]
            rejected = [
                ("remove list", remove + [add[0]], add, state["expected_nodes"],
                 r"invalid number of removed edges \(0–128\)"),
                ("add list", remove, add + [remove[0]], state["expected_nodes"],
                 r"invalid number of added edges \(0–128\)"),
                ("version list", remove, add, extra_versions,
                 r"invalid number of expected nodes \(0–544\)"),
                ("missing endpoint", remove, add, state["expected_nodes"][:-1],
                 "missing expected node revision"),
                ("final cycle", remove, cyclic_add, state["expected_nodes"], "cycle:"),
            ]
            with closing(sqlite3.connect(self.db)) as db:
                for label, remove_arg, add_arg, expected, error in rejected:
                    with self.subTest(rejected=label):
                        with self.assertRaisesRegex(ValueError, error):
                            core.tool("memory_reconnect", remove=remove_arg, add=add_arg, expected_nodes=expected,
                                      expected_graph_revision=state["expected_graph_revision"])
                        self.assertEqual(db.execute("SELECT revision FROM graph_state").fetchone()[0],
                                         state["expected_graph_revision"])
                        self.assertCountEqual(db.execute("SELECT parent, child FROM edge").fetchall(), removed_pairs)

                result = core.tool("memory_reconnect", remove=remove, add=add, **state)
                self.assertEqual(result["removed"], [list(pair) for pair in sorted(removed_pairs)])
                self.assertEqual(result["added"], [list(pair) for pair in sorted(added_pairs)])
                self.assertEqual(result["graph_revision"], state["expected_graph_revision"] + 1)
                self.assertCountEqual(db.execute("SELECT parent, child FROM edge").fetchall(), added_pairs)

            cleared = core.tool("memory_read", node_id=removed_pairs[0][0])
            self.assertEqual(cleared["children"], [])
            linked = core.tool("memory_read", node_id=added_pairs[0][1])
            self.assertEqual(linked["parents"], [added_pairs[0][0]])
            at_version_limit = core.tool("memory_reconnect", remove=[], add=add,
                                         expected_graph_revision=result["graph_revision"],
                                         expected_nodes=extra_versions[:544])
            self.assertEqual(at_version_limit, {"removed": [], "added": [], "graph_revision": result["graph_revision"]})

    def test_split_explicit_evidence_routes_and_binding_fanout(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "First half"), entry(2, "Second half")], 3)
            first = selection(core.tool("original_read", event_id="chat-1"))
            second = selection(core.tool("original_read", event_id="chat-2"))
            parent, source, child = new_nodes(core, "Ancestor", "Combined", "Descendant")
            link(core, parent, source)
            link(core, source, child)
            pin = bind(core, source, "contextual")
            parts = [
                dict(key="one", text="First part", evidence=[first], related=[dict(node_id=source, revision=1)]),
                dict(key="two", text="Second part", evidence=[second], related=[]),
            ]
            params = dict(source=source, parts=parts, keep_source=True, reason="Two independent entries",
                          expected_pins=[pin_version(pin)], binding_moves=[disposition(pin, "source", "one", "two")],
                          hub_children=["one", "two"], **versions(core, parent, source, child))
            with self.assertRaisesRegex(ValueError, "explicit route"):
                core.tool("memory_split", routes=[], **params)
            core.tool("memory_split", routes=[dict(edge(parent, source), destinations=["source"]),
                      dict(edge(source, child), destinations=["two"])], **params)
            latest = core.tool("memory_read", node_id=source)
            self.assertEqual(latest["bindings"], [pin])
            self.assertEqual(len(latest["children"]), 2)
            rows = [core.tool("memory_read", node_id=node_id) for node_id in latest["children"]]
            self.assertCountEqual([row["evidence"] for row in rows], [[["chat-1"]], [["chat-2"]]])
            self.assertTrue(all(row["bindings"][0]["scope"] == "contextual" for row in rows))
            first_part = next(row for row in rows if row["text"] == "First part")
            self.assertEqual(first_part["related"], [dict(node_id=source, revision=1)])
            retiring, = new_nodes(core, "Retire on split")
            old_pin = bind(core, retiring)
            plan = dict(source=retiring, parts=parts, keep_source=False, routes=[], reason="Replace broad entry",
                        expected_pins=[pin_version(old_pin)], **versions(core, retiring))
            with self.assertRaisesRegex(ValueError, "missing split destination"):
                core.tool("memory_split", binding_moves=[disposition(old_pin, "source")], **plan)
            split = core.tool("memory_split", binding_moves=[disposition(old_pin, "one")], **plan)
            old = core.tool("memory_read", node_id=retiring, revision=1)
            self.assertTrue(old["deleted"])
            self.assertCountEqual(old["replacements"], split["parts"].values())
            self.assertEqual(core.tool("pin_read", node_id=split["parts"]["one"])["bindings"][0]["id"], old_pin["id"])


    def test_protected_roles_and_concurrent_structure_and_pin_conflicts(self):
        with CoreProcess(self.db) as a, CoreProcess(self.db) as b:
            a.ready()
            b.ready()
            a.open()
            b.open()
            node, neighbor = new_nodes(a, "Ordinary node", "Neighbor")
            role = a.tool("role_read", role="profile")["node_id"]
            with self.assertRaisesRegex(ValueError, "protected role"):
                bind(a, role)
            protected = dict(expected_pins=[], binding_moves=[], **versions(a, role, node))
            with self.assertRaisesRegex(ValueError, "protected role"):
                a.tool("memory_merge", target=role, sources=[dict(node_id=node, revision=1)],
                       text="Bad merge", reason="Test", evidence=[], **protected)
            with self.assertRaisesRegex(ValueError, "protected role"):
                a.tool("memory_soft_delete", node_id=role, reason="Test", **protected)
            with self.assertRaisesRegex(ValueError, "protected role"):
                a.tool("memory_split", source=role, keep_source=False, reason="Test", routes=[],
                       parts=[dict(key=x, text=x, evidence=[], related=[]) for x in ("a", "b")], **protected)
            pin = bind(a, node)
            args = dict(node_id=node, scope="global", binding_id=pin["id"], expected_version=1,
                        active=False, **versions(a, node))
            def race(core):
                try:
                    return core.tool("pin_set", **args)
                except ValueError as error:
                    return str(error)
            with ThreadPoolExecutor() as pool:
                results = list(pool.map(race, [a, b]))
            self.assertEqual(sum(isinstance(item, dict) for item in results), 1)
            self.assertTrue(any(isinstance(item, str) and "graph changed" in item for item in results))
            pins = a.tool("pin_read", node_id=node)
            self.assertEqual(len(pins["recent_history"]), 2)
            self.assertEqual(pins["bindings"][0]["version"], 2)
            with self.assertRaisesRegex(ValueError, "binding stale"):
                a.tool("pin_set", **{**args, **versions(a, node), "active": True})
            stale = versions(a, node, neighbor)
            a.tool("memory_revise", node_id=node, base_revision=1, text="New text")
            current = versions(a, node, neighbor)
            with self.assertRaisesRegex(ValueError, "node revision stale"):
                a.tool("memory_link", parent=node, child=neighbor, expected_nodes=stale["expected_nodes"],
                       expected_graph_revision=current["expected_graph_revision"])
            self.assertEqual(a.tool("memory_read", node_id=node)["children"], [])
            self.assertEqual(a.tool("role_read", role="profile")["revision"], 1)

    def test_v4_migration_preserves_all_original_tables(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            event = entry(1, "Preserved evidence.")
            core.call("memory.project_capture", owner=core.subject, conversation="chat", expected_seq=None,
                      next_seq=2, turn=None, entries=[event], recalled=[dict(id="seen", revision=3)])
            proof = core.tool("original_read", event_id="chat-1")
            a = core.tool("memory_create", text="Preserved node", evidence=[selection(proof)])["node_id"]
            b, = new_nodes(core, "Preserved edge")
            link(core, a, b)
        queries = ("owner", "dialogue", "node", "revision", "evidence", "edge", "role_binding",
                   "session_snapshot", "graph_state", "capture_checkpoint", "session_projection",
                   "session_recall", "internal_receipt")
        def snapshot(conn):
            return {table: conn.execute(f"SELECT {'id,head' if table == 'node' else '*'} "
                                        f"FROM {table} ORDER BY rowid").fetchall() for table in queries}
        with closing(sqlite3.connect(self.db)) as conn, conn:
            old_schema(conn, 4)
            conn.execute("INSERT INTO internal_receipt VALUES ('test','session-companion-internal-test','completed','done')")
            previous = snapshot(conn)
        with CoreProcess(self.db) as core:
            core.ready()
            self.assertEqual(core.tool("memory_read", node_id=a)["children"], [b])
            self.assertEqual(core.tool("memory_read", node_id=a)["evidence"], [["chat-1"]])
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 10)
            self.assertEqual(snapshot(conn), previous)



class ReviewDriver:
    """Receives exact private-channel payloads and supplies synthetic trusted terminal events."""

    def __init__(self, core, batch, name):
        self.core = core
        started = core.call("review.start", owner=core.subject, batch_id=batch["batch_id"],
                            session_id="isolated-" + name, run_id="run-" + name)
        self.context = started["context"]
        self.graph_revision = started["graph_revision"]

    def send(self, method, **params):
        return self.core.call(f"review.{method}", context=self.context, **params)

    def receive(self, event_id):
        fragments, offset = [], 0
        while offset is not None:
            delivery = self.send("material", event_id=event_id, offset=offset)
            payload = delivery["payload"]
            chunk = json.loads(payload)
            self.send("acknowledge", delivery_id=delivery["delivery_id"],
                      sha256=sha256(payload.encode("utf-8")).hexdigest())
            fragments.append(chunk["fragment"])
            offset = chunk["next_offset"]
        return json.loads("".join(fragments))

    def stage(self, call_id, name, **arguments):
        return self.send("tool", name=name, arguments=arguments, call_id=call_id)

    def succeeded(self, terminal_id="success"):
        return self.send("finish", terminal_id=terminal_id, outcome="succeeded")

    def versions(self, *nodes):
        return dict(expected_graph_revision=self.graph_revision,
                    expected_nodes=[dict(node_id=node, revision=revision) for node, revision in nodes])


class IsolatedReviewTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "review.sqlite3"

    def candidate(self, core):
        return core.call("review.candidate", owner=core.subject)

    def prepare(self, core, **params):
        return core.call("review.prepare", owner=core.subject, **params)

    def read_db(self, sql, *args):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute(sql, args).fetchall()

class TestReview(IsolatedReviewTest):
    def test_review_snapshot_stays_fixed_through_pagination_and_retry(self):
        def search(review, **arguments):
            return review.send("tool", name="original_search", arguments=arguments)

        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.open("other")
            left = entry(10, "Selected first member", time=200)
            right = entry(30, "Selected history beyond the member limit", time=100)
            late = entry(20, "Selected late arrival in the middle of the source range", time=10)
            later = entry(25, "Selected arrival between attempts", time=5)
            padding = [entry(i, f"Filler {i}", conversation="other") for i in range(1, 32)]
            core.capture([left], 40)
            core.capture(padding, 40, conversation="other")
            core.capture([right], 40)
            batch = self.prepare(core)
            self.assertEqual((batch["member_count"], batch["end_at"], batch["snapshot_through"]), (32, 32, 33))
            first = ReviewDriver(core, batch, "snapshot-first")
            first_page = search(first, query="selected", limit=1)
            self.assertEqual([row["event_id"] for row in first_page["matches"]], [left["event_id"]])
            core.capture([late], 40)
            continuation = search(first, cursor=first_page["next_cursor"], limit=1)
            self.assertEqual([row["event_id"] for row in continuation["matches"]], [right["event_id"]])
            self.assertIsNone(continuation["next_cursor"])
            self.assertEqual([row["event_id"] for row in search(first, query="selected")["matches"]],
                             [left["event_id"], right["event_id"]])
            self.assertEqual([row["event_id"] for row in core.tool("original_search", query="selected")["matches"]],
                             [left["event_id"], right["event_id"], late["event_id"]])
            foreground = core.tool("original_read", event_id=late["event_id"])
            self.assertEqual(foreground["messages"][0]["text"], late["text"])
            with self.assertRaisesRegex(ValueError, "wrong tool arguments"):
                search(first, query="selected", snapshot_through=9999)
            with self.assertRaisesRegex(ValueError, "unavailable"):
                first.send("tool", name="original_read", arguments={"event_id": late["event_id"]})
            with self.assertRaisesRegex(ValueError, "review snapshot"):
                first.send("material", event_id=late["event_id"])
            with self.assertRaisesRegex(ValueError, "review snapshot"):
                first.send("evidence_view", first=left["event_id"], last=late["event_id"])
            self.assertEqual(first.receive(right["event_id"])["text"], right["text"])
            first.receive(left["event_id"])
            view = first.send("evidence_view", first=left["event_id"], last=right["event_id"])
            self.assertEqual(view["members"], [left["event_id"], right["event_id"]])
            old_proof = dict(view=view["view"], first=left["event_id"], last=right["event_id"])
            first.stage("old", "memory_create", text="Staged in the first attempt", evidence=[old_proof])
            first.send("finish", terminal_id="failure", outcome="failed")
            core.capture([later], 40)

            self.assertEqual(self.prepare(core), batch)
            retry = ReviewDriver(core, batch, "snapshot-retry")
            with self.assertRaisesRegex(ValueError, "raw cursor expired or unavailable"):
                search(retry, cursor=first_page["next_cursor"])
            self.assertEqual([row["event_id"] for row in search(retry, query="selected")["matches"]],
                             [left["event_id"], right["event_id"]])
            for event in (late, later):
                with self.subTest(event=event["event_id"]):
                    with self.assertRaisesRegex(ValueError, "review snapshot"):
                        retry.send("material", event_id=event["event_id"])
                    with self.assertRaisesRegex(ValueError, "review snapshot"):
                        retry.send("evidence_view", first=event["event_id"], last=right["event_id"])
            for proof in (old_proof, selection(foreground)):
                with self.assertRaisesRegex(ValueError, "evidence view expired or unavailable"):
                    retry.stage("invalid", "memory_create", text="Outside this attempt", evidence=[proof])
            with self.assertRaisesRegex(ValueError, "undelivered"):
                retry.send("confirm", expected_operations=0)

            for event in (left, *padding):
                retry.receive(event["event_id"])
            self.assertEqual(self.read_db("SELECT count(*) FROM review_delivery WHERE attempt_id=?",
                                          retry.context["attempt_id"]), [(32,)])
            self.assertEqual(self.candidate(core)["cursor"], 0)
            retry.receive(right["event_id"])
            view = retry.send("evidence_view", first=left["event_id"], last=right["event_id"])
            self.assertEqual(view["members"], [left["event_id"], right["event_id"]])
            proof = dict(old_proof, view=view["view"])
            staged = retry.stage("valid", "memory_create", text="Observation with historical evidence", evidence=[proof])
            retry.send("confirm", expected_operations=1)
            self.assertEqual(self.candidate(core)["cursor"], 0)
            self.assertEqual(retry.succeeded()["receipt"]["end_at"], 32)

            self.assertEqual(self.read_db("SELECT event_id FROM evidence WHERE node_id=? ORDER BY position",
                                          staged["reserved_node_id"]), [(left["event_id"],), (right["event_id"],)])
            self.assertEqual(self.read_db("SELECT state,receipt IS NOT NULL FROM review_attempt ORDER BY rowid"),
                             [("failed", 0), ("completed", 1)])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(32,)])
            self.assertEqual(self.read_db("SELECT row_id FROM review_delivery WHERE row_id>33"), [])
            self.assertEqual(self.read_db("SELECT count(*) FROM review_member WHERE batch_id=? AND row_id>32",
                                          batch["batch_id"]), [(0,)])
            core.capture([entry(5, "Already visible outside the next batch", time=0)], 40)
            next_batch = self.prepare(core, limit=3)
            self.assertEqual((next_batch["start_after"], next_batch["end_at"], next_batch["snapshot_through"]), (32, 35, 36))
            next_review = ReviewDriver(core, next_batch, "snapshot-next")
            self.assertEqual([row["event_id"] for row in next_review.send("page")["members"]],
                             [right["event_id"], late["event_id"], later["event_id"]])
            for event in (right, late, later):
                self.assertEqual(next_review.receive(event["event_id"])["text"], event["text"])
            # Row 36 is visible but was not delivered or required to confirm this batch.
            self.assertEqual(self.read_db("SELECT row_id FROM review_delivery WHERE row_id=36"), [])
            next_review.send("confirm", expected_operations=0)
            self.assertEqual(self.candidate(core)["cursor"], 32)
            self.assertEqual(next_review.succeeded()["receipt"]["end_at"], 35)
            self.assertEqual(self.read_db("SELECT end_at,snapshot_through FROM review_batch ORDER BY rowid"),
                             [(32, 33), (35, 36)])

    def test_fixed_ingest_prefix_and_late_capture(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.open("other")
            self.assertEqual(self.candidate(core)["state"], "empty")
            self.assertIsNone(self.prepare(core))
            first = entry(1, "Original first", time=200)
            second = entry(2, "Other session", conversation="other", time=100, role="assistant")
            late = entry(3, "Late original", time=10)
            core.capture([first], 4)
            core.capture([second], 4, conversation="other")
            self.assertEqual(self.candidate(core)["state"], "new_material")
            batch = self.prepare(core, limit=2)
            self.assertEqual(self.candidate(core)["state"], "prepared")
            review = ReviewDriver(core, batch, "prefix")
            self.assertEqual(self.candidate(core)["state"], "in_flight")
            core.capture([first, late], 6)
            self.assertEqual(self.prepare(core, limit=1), batch)
            page = review.send("page", limit=1)
            self.assertEqual(page["kind"], "preview")
            following = review.send("page", offset=page["next_offset"], limit=1)
            self.assertEqual(following["members"][0]["event_id"], second["event_id"])
            self.assertEqual(page["members"][0]["event_id"], first["event_id"])
            self.assertIsNone(following["next_offset"])
            core.tool("original_read", event_id=late["event_id"])
            core.tool("memory_create", text="Immediate")
            self.assertEqual(self.candidate(core)["cursor"], 0)
            review.receive(first["event_id"])
            review.receive(second["event_id"])
            review.send("confirm", expected_operations=0)
            self.assertEqual(self.candidate(core)["cursor"], 0)
            finished = review.succeeded()
            self.assertEqual(finished["receipt"]["operations"], [])
            self.assertEqual(finished["receipt"]["end_at"], batch["end_at"])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(batch["end_at"],)])
            later = self.prepare(core)
            later_review = ReviewDriver(core, later, "late")
            self.assertEqual(later["start_after"], batch["end_at"])
            self.assertEqual(later_review.send("page")["members"][0]["event_id"], late["event_id"])
            self.assertEqual(self.read_db("SELECT event_id FROM dialogue ORDER BY row_id"),
                             [(event["event_id"],) for event in (first, second, late)])
            self.assertEqual(self.read_db("SELECT through_seq FROM capture_checkpoint WHERE conversation='chat'"), [(6,)])

    def test_delivery_gap_preview_truncation_and_history_are_distinct(self):
        long = "原文🙂" * 7000
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            sample = entry(1, long, attachments=[dict(kind="file", id="synthetic", name="材料")])
            history = entry(2, "Outside the fixed prefix", time=0)
            core.capture([sample, history], 3)
            batch = self.prepare(core, limit=1)
            review = ReviewDriver(core, batch, "read")
            self.assertTrue(review.send("page")["members"][0]["preview_truncated"])
            self.assertEqual(review.receive(history["event_id"])["text"], history["text"])
            self.assertEqual(review.send("page")["unread_positions"], [0])
            delivery = review.send("material", event_id=sample["event_id"])
            self.assertEqual(review.send("material", event_id=sample["event_id"]), delivery)
            next_offset = json.loads(delivery["payload"])["next_offset"]
            with self.assertRaisesRegex(ValueError, "previous material"):
                review.send("material", event_id=sample["event_id"], offset=next_offset)
            with self.assertRaisesRegex(ValueError, "proof mismatch"):
                review.send("acknowledge", delivery_id=delivery["delivery_id"],
                            sha256=sha256(delivery["payload"][:-1].encode("utf-8")).hexdigest())
            with self.assertRaisesRegex(ValueError, "undelivered"):
                review.send("confirm", expected_operations=0)
            with self.assertRaisesRegex(ValueError, "completely acknowledged"):
                review.send("evidence_view", first=sample["event_id"], last=sample["event_id"])
            failed = review.succeeded()
            self.assertEqual(failed["state"], "failed")
            self.assertIsNone(failed["receipt"])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(0,)])
            retry = ReviewDriver(core, self.prepare(core), "read-retry")
            with self.assertRaisesRegex(ValueError, "proof mismatch"):
                retry.send("acknowledge", delivery_id=delivery["delivery_id"],
                           sha256=sha256(delivery["payload"].encode("utf-8")).hexdigest())
            self.assertEqual(retry.receive(sample["event_id"]), {**sample, "row_id": 1})
            self.assertEqual(retry.send("page")["unread_positions"], [])
            self.assertEqual(retry.send("page")["remaining_unread"], 0)
            self.assertEqual(self.read_db("SELECT count(*) FROM review_delivery WHERE attempt_id=? AND acknowledged=1",
                                          retry.context["attempt_id"])[0][0], 3)
            retry.send("confirm", expected_operations=0)
            self.assertEqual(retry.succeeded()["state"], "completed")


    def test_ordered_staging_evidence_and_durable_receipt(self):
        with CoreProcess(self.db) as host, CoreProcess(self.db) as front:
            host.ready()
            front.ready()
            front.open()
            original, = new_nodes(front, "Old note")
            first = entry(1, "Different observation")
            last = entry(3, "Second source position")
            front.capture([first, last], 4)
            review = ReviewDriver(host, self.prepare(host), "mixed")
            for event in (first, last):
                review.receive(event["event_id"])
            view = review.send("evidence_view", first=first["event_id"], last=last["event_id"])
            proof = [dict(view=view["view"], first=first["event_id"], last=last["event_id"])]
            created = review.stage("1", "memory_create", text="Specific memory", evidence=proof)
            draft = created["reserved_node_id"]
            self.assertEqual(created, review.stage("1", "memory_create", text="Specific memory", evidence=proof))
            with self.assertRaisesRegex(ValueError, "replay conflict"):
                review.stage("1", "memory_create", text="Replacement")
            with self.assertRaisesRegex(ValueError, "missing node or destination"):
                review.send("tool", name="memory_read", arguments={"node_id": draft})
            review.stage("2", "memory_revise", node_id=original, base_revision=1, text="Revised note", evidence=proof)
            review.stage("3", "role_revise", role="profile", base_revision=1, text="New profile", reason="New material",
                         evidence=proof, related=[dict(node_id=draft, revision=1)])
            review.stage("4", "memory_link", parent=original, child=draft, **review.versions((original, 2), (draft, 1)))
            review.stage("5", "pin_set", node_id=draft, scope="global", active=True, **review.versions((draft, 1)))
            front.capture([entry(2, "Gap delivered late")], 4)
            with self.assertRaisesRegex(ValueError, "missing node or destination"):
                front.tool("memory_read", node_id=draft)
            self.assertEqual(front.tool("memory_read", node_id=original)["head_revision"], 1)
            self.assertEqual(front.tool("role_read", role="profile")["revision"], 1)
            self.assertEqual(self.read_db("SELECT * FROM edge"), [])
            self.assertEqual(self.read_db("SELECT * FROM pin_binding"), [])
            review.send("confirm", expected_operations=5)
            with self.assertRaisesRegex(ValueError, "already confirmed"):
                review.stage("6", "memory_create", text="Too late")
            args = dict(context=review.context, terminal_id="committed", outcome="succeeded")
            self.assertEqual(self.read_db("SELECT state,receipt FROM review_attempt"), [("ready", None)])
            self.assertEqual(self.candidate(host)["cursor"], 0)
        with CoreProcess(self.db) as restarted:
            restarted.ready()
            # The final response can be lost after commit; query storage on the next connection.
            restarted.request("review.finish", **args)
        with CoreProcess(self.db) as restarted:
            restarted.ready()
            finished = restarted.call("review.status", context=args["context"])
            self.assertEqual(finished["state"], "completed")
            self.assertEqual(restarted.call("review.finish", **args), finished)
            with self.assertRaisesRegex(ValueError, "terminal replay conflict"):
                restarted.call("review.finish", **{**args, "outcome": "failed"})
            self.assertEqual(restarted.call("review.cancel", context=args["context"], terminal_id="late-cancel"), finished)
            receipt = finished["receipt"]
            self.assertEqual(receipt["status"], "committed")
            self.assertEqual(restarted.tool("memory_read", node_id=draft)["evidence"],
                             [[first["event_id"], last["event_id"]]])
            self.assertEqual(restarted.tool("memory_read", node_id=original)["children"], [draft])
            self.assertEqual(restarted.tool("role_read", role="profile")["text"], "New profile")
            self.assertEqual(self.read_db("SELECT count(*) FROM node WHERE id=?", draft), [(1,)])
            self.assertEqual(self.read_db("SELECT node_id,scope,active FROM pin_binding"), [(draft, "global", 1)])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(receipt["end_at"],)])
            self.assertEqual(self.read_db("SELECT count(*) FROM review_attempt WHERE receipt IS NOT NULL"), [(1,)])
            self.assertEqual(self.read_db("SELECT count(*) FROM dialogue"), [(3,)])

    def test_storage_rollback_after_writes_and_version_rejections(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            a, b = new_nodes(core, "Parent", "Child")
            link(core, a, b)
            pin = bind(core, a)
            core.capture([entry(1, "Material")], 2)
            batch = self.prepare(core)
            tables = ("node", "revision", "edge", "pin_binding", "pin_revision", "graph_change", "graph_state",
                      "evidence", "node_replacement", "review_cursor", "review_batch")
            before = {table: self.read_db(f"SELECT * FROM {table} ORDER BY rowid") for table in tables}
            for error, args in (
                ("cycle", dict(name="memory_reconnect", remove=[], add=[edge(b, a)],
                               **versions(core, a, b))),
                ("binding stale", dict(name="pin_set", node_id=a, scope="global", active=False,
                                       binding_id=pin["id"], expected_version=2, **versions(core, a))),
                ("node revision stale", dict(name="memory_link", parent=a, child=b,
                                             expected_graph_revision=versions(core, a)["expected_graph_revision"],
                                             expected_nodes=[dict(node_id=a, revision=2), dict(node_id=b, revision=1)])),
                ("protected role", dict(name="memory_soft_delete", node_id=core.tool("role_read", role="profile")["node_id"],
                                        reason="Bad target", expected_pins=[], binding_moves=[],
                                        **versions(core, core.tool("role_read", role="profile")["node_id"]))),
            ):
                with self.subTest(error=error):
                    review = ReviewDriver(core, batch, "rollback-" + error)
                    review.receive("chat-1")
                    result = review.stage("create", "memory_create", text="Will be rolled back")
                    review.stage("pin", "pin_set", node_id=b, scope="contextual", active=True, **review.versions((b, 1)))
                    review.stage("bad", **args)
                    review.send("confirm", expected_operations=3)
                    failed = review.succeeded()
                    self.assertEqual(failed["state"], "failed")
                    self.assertIn(error, failed["failure"])
                    self.assertIsNone(failed["receipt"])
                    self.assertEqual(failed, review.succeeded())
                    after = {table: self.read_db(f"SELECT * FROM {table} ORDER BY rowid") for table in tables}
                    self.assertEqual(after, before)
                    self.assertEqual(self.read_db("SELECT count(*) FROM review_operation"), [(0,)])
                    self.assertEqual(self.read_db("SELECT count(*) FROM node WHERE id=?", result["reserved_node_id"]), [(0,)])


    def test_cancel_failure_timeout_and_recovery_keep_the_same_batch(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "First"), entry(2, "Second")], 3)
            batch = self.prepare(core)
            for outcome in ("failed", "cancelled", "deferred", "timed_out"):
                with self.subTest(outcome=outcome):
                    attempt = ReviewDriver(core, batch, outcome)
                    attempt.receive("chat-1")
                    created = attempt.stage("draft", "memory_create", text="Abandoned material")
                    result = (attempt.send("cancel", terminal_id="terminal") if outcome == "cancelled"
                              else attempt.send("finish", terminal_id="terminal", outcome=outcome))
                    self.assertEqual(result["state"], outcome)
                    self.assertIsNone(result["receipt"])
                    self.assertEqual(self.candidate(core)["state"], "retry")
                    self.assertEqual(self.prepare(core), batch)
                    with self.assertRaisesRegex(ValueError, "terminal replay conflict"):
                        attempt.succeeded()
                    with self.assertRaisesRegex(ValueError, "missing node or destination"):
                        core.tool("memory_read", node_id=created["reserved_node_id"])
            orphan = ReviewDriver(core, batch, "crash")
            orphan.receive("chat-1")
            orphan.stage("draft", "memory_create", text="Also abandoned")
            context = orphan.context
        with CoreProcess(self.db) as core:
            core.ready()
            self.assertEqual(self.candidate(core)["state"], "in_flight")
            self.assertEqual(core.call("review.status", context=context)["state"], "active")
            core.call("review.finish", context=context, terminal_id="startup-recovery", outcome="abandoned")
            retry = ReviewDriver(core, self.prepare(core), "after-restart")
            with self.assertRaisesRegex(ValueError, "undelivered"):
                retry.send("confirm", expected_operations=0)
            retry.receive("chat-1")
            retry.receive("chat-2")
            retry.send("confirm", expected_operations=0)
            self.assertEqual(retry.succeeded()["state"], "completed")
            self.assertEqual(self.read_db("SELECT count(*) FROM review_operation"), [(0,)])
            self.assertEqual(self.read_db("SELECT state FROM review_attempt ORDER BY rowid"),
                             [(state,) for state in ("failed", "cancelled", "deferred", "timed_out", "abandoned", "completed")])

    def test_two_connections_preparation_attempt_and_terminal_races(self):
        with CoreProcess(self.db) as a, CoreProcess(self.db) as b, ThreadPoolExecutor() as pool:
            a.ready()
            b.ready()
            a.open()
            a.capture([entry(1, "One"), entry(2, "Two")], 3)
            one, two = pool.map(self.prepare, [a, b])
            self.assertEqual(one, two)
            self.assertEqual(self.read_db("SELECT count(*) FROM review_batch"), [(1,)])
            def compete(pair):
                core, name = pair
                try:
                    return ReviewDriver(core, one, name)
                except ValueError as error:
                    return str(error)
            entries = list(pool.map(compete, [(a, "race-a"), (b, "race-b")]))
            match, = [item for item in entries if isinstance(item, ReviewDriver)]
            self.assertTrue(any(isinstance(item, str) and "in-flight attempt" in item for item in entries))
            match.receive("chat-1")
            match.receive("chat-2")
            match.send("confirm", expected_operations=0)
            def terminal(core):
                return core.call("review.finish", context=match.context, terminal_id="retry", outcome="succeeded")
            x, y = pool.map(terminal, [a, b])
            self.assertEqual(x, y)
            self.assertEqual(x["state"], "completed")
            self.assertEqual(self.read_db("SELECT count(*) FROM review_attempt WHERE state='completed'"), [(1,)])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(one["end_at"],)])

    def test_foreground_graph_conflict_and_untrusted_identity(self):
        with CoreProcess(self.db) as host, CoreProcess(self.db) as front:
            host.ready()
            front.ready()
            front.open()
            node, = new_nodes(front, "Old note")
            front.capture([entry(1, "Material")], 2)
            batch = self.prepare(host)
            with self.assertRaisesRegex(ValueError, "separate trusted session"):
                host.call("review.start", owner=host.subject, batch_id=batch["batch_id"], session_id="chat", run_id="r")
            with self.assertRaisesRegex(ValueError, "owner access denied"):
                host.call("review.prepare", owner="intruder")
            review = ReviewDriver(host, batch, "conflict")
            with self.assertRaisesRegex(ValueError, "cannot open as a foreground"):
                front.open(review.context["session_id"])
            with self.assertRaisesRegex(ValueError, "unknown tool"):
                front.tool("review.confirm", batch_id=batch["batch_id"])
            with self.assertRaisesRegex(ValueError, "wrong tool arguments"):
                front.tool("memory_create", text="Wrong context", attempt_id=review.context["attempt_id"])
            with self.assertRaisesRegex(ValueError, "unknown trusted session"):
                front.tool("memory_create", conversation=review.context["session_id"], text="Wrong channel")
            self.assertFalse(any(tool["name"].startswith("review.") for tool in front.call("host.describe")["tools"]))
            for field in ("owner", "session_id", "run_id", "batch_id", "attempt_id"):
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, "denied|identity mismatch"):
                    host.call("review.status", context={**review.context, field: "spoof"})
            with self.assertRaisesRegex(ValueError, "final host outcome"):
                review.send("finish", terminal_id="queued", outcome="submitted")
            self.assertEqual(self.read_db("SELECT state FROM review_attempt"), [("active",)])
            review.receive("chat-1")
            review.stage("change", "memory_revise", node_id=node, base_revision=1, text="Background change")
            review.send("confirm", expected_operations=1)
            front.tool("memory_revise", node_id=node, base_revision=1, text="Foreground wins")
            failed = review.succeeded()
            self.assertIn("graph revision conflict", failed["failure"])
            self.assertIsNone(failed["receipt"])
            self.assertEqual(front.tool("memory_read", node_id=node)["text"], "Foreground wins")
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(0,)])


    def test_v6_migration_backfills_one_boundary_and_preserves_review_state(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Already settled")], 10)
            settled_batch = self.prepare(core)
            completed = ReviewDriver(core, settled_batch, "legacy-completed")
            completed.receive("chat-1")
            completed.stage("save", "memory_create", text="Existing receipt content")
            completed.send("confirm", expected_operations=1)
            old_receipt = completed.succeeded()
            core.capture([entry(3, "Pending original")], 10)
            pending_batch = self.prepare(core)
            pending = ReviewDriver(core, pending_batch, "legacy-pending")
            pending.receive("chat-3")
            view = pending.send("evidence_view", first="chat-3", last="chat-3")
            draft = pending.stage("save", "memory_create", text="Staged during migration",
                                  evidence=[dict(view=view["view"], first="chat-3", last="chat-3")])
            pending.send("confirm", expected_operations=1)
            core.capture([entry(2, "Captured before the upgrade", time=0)], 10)
            old_pending = pending.send("status")

        queries = {
            "review_batch": "SELECT id,start_after,end_at,completed FROM review_batch ORDER BY rowid",
            "review_operation": ("SELECT attempt_id,position,name,arguments,reserved_node_id,call_id,request_digest "
                                 "FROM review_operation ORDER BY rowid"),
            **{table: f"SELECT * FROM {table} ORDER BY rowid"
               for table in ("review_cursor", "review_member", "review_attempt", "review_delivery",
                             "dialogue", "revision")},
        }
        with closing(sqlite3.connect(self.db)) as db, db:
            old_schema(db, 6)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (6,))
            before = {table: db.execute(query).fetchall() for table, query in queries.items()}

        with CoreProcess(self.db) as core:
            core.ready()
            self.assertEqual(self.read_db("PRAGMA user_version"), [(10,)])
            self.assertEqual({table: self.read_db(query) for table, query in queries.items()}, before)
            self.assertEqual(self.read_db("SELECT end_at,snapshot_through,completed FROM review_batch ORDER BY rowid"),
                             [(1, 3, 1), (2, 3, 0)])
            self.assertEqual(core.call("review.status", context=completed.context), old_receipt)
            self.assertEqual(core.call("review.status", context=pending.context), old_pending)
            self.assertEqual(self.candidate(core)["batch"]["snapshot_through"], 3)
            self.assertEqual(self.candidate(core)["cursor"], 1)

            with closing(sqlite3.connect(self.db)) as db, db:
                invalid_inserts_and_updates = (
                    ("UPDATE review_batch SET snapshot_through=4", (), "immutable"),
                    ("UPDATE review_batch SET end_at=4 WHERE completed=0", (), "CHECK constraint"),
                    ("INSERT OR REPLACE INTO review_batch (id,start_after,end_at,completed,snapshot_through)"
                     " VALUES (?,0,1,1,3)", (settled_batch["batch_id"],), "a new ID"),
                    ("INSERT INTO review_batch (id,start_after,end_at,completed) VALUES ('new',0,1,1)",
                     (), "current snapshot"),
                )
                for sql, bindings, error in invalid_inserts_and_updates:
                    with self.subTest(sql=sql), self.assertRaisesRegex(sqlite3.IntegrityError, error):
                        db.execute(sql, bindings)

            core.capture([entry(4, "Captured after migration")], 10)
            pending.core = core
            self.assertEqual(pending.receive("chat-2")["text"], "Captured before the upgrade")
            with self.assertRaisesRegex(ValueError, "review snapshot"):
                pending.send("material", event_id="chat-4")
            self.assertEqual(pending.succeeded()["receipt"]["end_at"], 2)
            self.assertEqual(self.read_db("SELECT event_id FROM evidence WHERE node_id=?", draft["reserved_node_id"]),
                             [("chat-3",)])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(2,)])
            self.assertEqual(self.read_db("PRAGMA integrity_check"), [("ok",)])
            self.assertEqual(self.read_db("PRAGMA foreign_key_check"), [])

    def test_v5_migration_preserves_tables_and_append_only_order(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Existing")], 2)
            shown = core.tool("original_read", event_id="chat-1")
            node = core.tool("memory_create", text="Indexed", evidence=[selection(shown)])["node_id"]
            bind(core, node)
        with closing(sqlite3.connect(self.db)) as db, db:
            old_schema(db, 5)
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")]
            before = {table: db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in tables}
        with CoreProcess(self.db) as core:
            core.ready()
            self.assertEqual(self.candidate(core)["cursor"], 0)
            with closing(sqlite3.connect(self.db)) as db, db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (10,))
                self.assertEqual(before, {table: db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                                          for table in tables})
                for sql in ("UPDATE dialogue SET text='changed'", "DELETE FROM dialogue",
                            "INSERT OR REPLACE INTO dialogue SELECT * FROM dialogue",
                            "INSERT INTO dialogue SELECT -1,'new',conversation,role,text,attachments,0,3,0 FROM dialogue"):
                    with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql)
            core.capture([entry(1, "Existing"), entry(3, "New late original", time=0)], 4)
            self.assertEqual(self.read_db("SELECT row_id,event_id FROM dialogue ORDER BY row_id"),
                             [(1, "chat-1"), (2, "chat-3")])
            self.assertEqual(self.read_db("PRAGMA integrity_check"), [("ok",)])
            self.assertEqual(self.read_db("PRAGMA foreign_key_check"), [])

    def test_complex_operations_use_the_same_transaction(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            a, b, c = new_nodes(core, "Target", "Source", "Leaf")
            link(core, b, c)
            pin = bind(core, b)
            core.capture([entry(1, "Evidence")], 2)
            review = ReviewDriver(core, self.prepare(core), "complex")
            review.receive("chat-1")
            view = review.send("evidence_view", first="chat-1", last="chat-1")
            evidence = [dict(view=view["view"], first="chat-1", last="chat-1")]
            review.stage("merge", "memory_merge", target=a, sources=[dict(node_id=b, revision=1)],
                         text="Combined", reason="Combine", evidence=evidence, expected_pins=[pin_version(pin)],
                         binding_moves=[disposition(pin, a)], **review.versions((a, 1), (b, 1), (c, 1)))
            review.stage("reconnect", "memory_reconnect", remove=[edge(a, c)], add=[], **review.versions((a, 2), (c, 1)))
            review.stage("split", "memory_split", source=a, keep_source=True, reason="Separate", routes=[],
                         parts=[dict(key=name, text=name, evidence=evidence, related=[]) for name in ("part-a", "part-b")],
                         hub_children=["part-a", "part-b"], expected_pins=[dict(binding_id=pin["id"], version=2)],
                         binding_moves=[disposition(pin, "source")], **review.versions((a, 2)))
            review.stage("delete", "memory_soft_delete", node_id=c, reason="Retire", expected_pins=[],
                         binding_moves=[], **review.versions((c, 1)))
            review.stage("role", "role_rollback", role="profile", base_revision=1, target_revision=1, reason="Restore")
            review.send("confirm", expected_operations=5)
            finished = review.succeeded()
            self.assertEqual(finished["state"], "completed", finished["failure"])
            operations = finished["receipt"]["operations"]
            self.assertEqual([item["tool"] for item in operations],
                             ["memory_merge", "memory_reconnect", "memory_split", "memory_soft_delete", "role_rollback"])
            self.assertEqual(self.read_db("SELECT deleted FROM node WHERE id IN (?,?)", b, c), [(1,), (1,)])
            parts = operations[2]["result"]["parts"]
            self.assertCountEqual(self.read_db("SELECT child FROM edge WHERE parent=?", a),
                                  [(value,) for value in parts.values()])
            self.assertEqual(self.read_db("SELECT node_id FROM pin_binding WHERE id=?", pin["id"]), [(a,)])
            self.assertEqual(self.read_db("SELECT event_id FROM evidence WHERE node_id=?", parts["part-a"]), [("chat-1",)])


class ExplorationDriver(ReviewDriver):
    def __init__(self, core, name):
        self.core = core
        started = core.call("exploration.start", owner=core.subject, session_id="exploration-" + name,
                            run_id="long-term-" + name)
        self.context = started["context"]
        self.graph_revision = started["graph_revision"]
        self.snapshot_through = started["snapshot_through"]

    def send(self, method, **params):
        return self.core.call(f"exploration.{method}", context=self.context, **params)

    def read_tool(self, name, **arguments):
        return self.send("tool", name=name, arguments=arguments)

    def finish_plan(self, count):
        self.send("confirm", expected_operations=count)
        result = self.succeeded()
        if result["state"] != "completed":
            raise AssertionError(result)
        return result["receipt"]


class TestExploration(IsolatedReviewTest):
    def test_entry_lifecycle_review_receipts_and_pagination(self):
        with CoreProcess(self.db) as core:
            core.ready()
            seed = ExplorationDriver(core, "seed")
            self.assertEqual(seed.read_tool("entry_list")["entries"], [])
            names = [tool["name"] for tool in seed.send("describe")["tools"]]
            self.assertIn("entry_mark_reviewed", names)
            self.assertIn("memory_search", names)
            ids = [seed.stage(str(i), "entry_create", content=f"Potential connection {i}")["reserved_entry_id"]
                   for i in range(3)]
            self.assertEqual(self.read_db("SELECT id FROM exploration_entry"), [])
            seed.finish_plan(3)
            reading = ExplorationDriver(core, "read")
            initial = reading.read_tool("entry_list", limit=1)
            self.assertEqual(initial["entries"][0]["id"], ids[0])
            self.assertNotIn("read_receipt", initial["entries"][0])
            with self.assertRaisesRegex(ValueError, "entry read receipt expired or unavailable"):
                reading.stage("fake", "entry_mark_reviewed", entry_id=ids[0], expected_version=1,
                              read_receipt=ids[0])
            entry = reading.read_tool("entry_read", entry_id=ids[0])
            self.assertEqual(entry["status"], "open")
            self.assertIsNone(entry["last_reviewed_at"])
            self.assertEqual(entry["created_at"], entry["updated_at"])
            other = ExplorationDriver(core, "other")
            new_id = other.stage("one", "entry_create", content="Created after the first page")["reserved_entry_id"]
            other.finish_plan(1)
            rest = reading.read_tool("entry_list", cursor=initial["next_cursor"])
            self.assertEqual([item["id"] for item in rest["entries"]], ids[1:])
            self.assertNotIn(new_id, [item["id"] for item in rest["entries"]])

            reading.stage("reviewed", "entry_mark_reviewed", entry_id=ids[0], expected_version=1,
                          read_receipt=entry["read_receipt"])
            reading.stage("update", "entry_update", entry_id=ids[0], expected_version=2,
                          content="Tentative patterns lack supporting evidence.")
            reading.stage("close", "entry_close", entry_id=ids[0], expected_version=3,
                          content="Still uncertain. This is no longer worth tracking.")
            self.assertEqual(self.read_db("SELECT status,version,last_reviewed_at FROM exploration_entry WHERE id=?",
                                          ids[0]), [("open", 1, None)])
            reading.finish_plan(3)

            reopen = ExplorationDriver(core, "reopen")
            closed, = reopen.read_tool("entry_list", status="closed")["entries"]
            self.assertEqual(closed["id"], ids[0])
            self.assertEqual(closed["version"], 4)
            self.assertEqual(closed["created_at"], entry["created_at"])
            self.assertIsNotNone(closed["last_reviewed_at"])
            full = reopen.read_tool("entry_read", entry_id=ids[0])
            self.assertIn("Still uncertain", full["content"])
            self.assertEqual([item["id"] for item in reopen.read_tool("entry_list")["entries"]], ids[1:] + [new_id])
            self.assertEqual(len(reopen.read_tool("entry_list", status="all")["entries"]), 4)
            reopen.stage("reopen", "entry_reopen", entry_id=ids[0], expected_version=4)
            reopen.finish_plan(1)
            self.assertEqual(self.read_db("SELECT status,version,last_reviewed_at FROM exploration_entry WHERE id=?",
                                          ids[0]), [("open", 5, closed["last_reviewed_at"])])
            joint = ExplorationDriver(core, "two-entries")
            for item in ids[1:]:
                viewed = joint.read_tool("entry_read", entry_id=item)
                joint.stage(item, "entry_mark_reviewed", entry_id=item, expected_version=1,
                            read_receipt=viewed["read_receipt"])
            joint.finish_plan(2)
            self.assertEqual(self.read_db("SELECT count(*) FROM exploration_entry WHERE last_reviewed_at IS NOT NULL"),
                             [(3,)])
            self.assertEqual([column[1] for column in self.read_db("PRAGMA table_info(exploration_entry)")],
                             ["id", "content", "status", "created_at", "updated_at", "last_reviewed_at", "version"])
            self.assertEqual(self.read_db("SELECT count(*) FROM review_batch"), [(0,)])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(0,)])

    def test_batch_entries_and_cognition_apply_or_roll_back_together(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Earlier review")], 2)
            first = ReviewDriver(core, self.prepare(core), "entry-batch-first")
            first.receive("chat-1")
            a = first.stage("a", "entry_create", content="Revisit this idea")
            self.assertEqual(a, first.stage("a", "entry_create", content="Revisit this idea"))
            with self.assertRaisesRegex(ValueError, "replay conflict"):
                first.stage("a", "entry_create", content="Different plan")
            b = first.stage("b", "entry_create", content="Consider this open question")
            saved = first.stage("note", "memory_create", text="First index")
            self.assertEqual(self.read_db("SELECT count(*) FROM exploration_entry"), [(0,)])
            first.send("confirm", expected_operations=3)
            committed = first.succeeded()
            self.assertEqual(committed["state"], "completed")
            self.assertEqual(first.succeeded(), committed)
            self.assertEqual(len(committed["receipt"]["operations"]), 3)
            a, b = a["reserved_entry_id"], b["reserved_entry_id"]
            node = saved["reserved_node_id"]
            self.assertEqual(self.read_db("SELECT count(*) FROM exploration_entry"), [(2,)])

            core.capture([entry(2, "Second review")], 3)
            batch = self.prepare(core)
            failing = ReviewDriver(core, batch, "entry-batch-rollback")
            failing.receive("chat-2")
            failing.stage("change", "entry_update", entry_id=a, expected_version=1, content="Temporary change")
            failing.stage("close", "entry_close", entry_id=b, expected_version=1)
            speculative = failing.stage("entry", "entry_create", content="Temporary entry")["reserved_entry_id"]
            failing.stage("revise", "memory_revise", node_id=node, base_revision=1, text="Temporary revision")
            failing.stage("cycle", "memory_link", parent=node, child=node, **failing.versions((node, 2)))
            failing.send("confirm", expected_operations=5)
            rejected = failing.succeeded()
            self.assertIn("cycle", rejected["failure"])
            self.assertIsNone(rejected["receipt"])
            rows = self.read_db("SELECT id,version,status,last_reviewed_at FROM exploration_entry ORDER BY rowid")
            self.assertEqual(rows, [(a, 1, "open", None), (b, 1, "open", None)])
            self.assertEqual(self.read_db("SELECT id FROM exploration_entry WHERE id=?", speculative), [])
            self.assertEqual(self.read_db("SELECT head FROM node WHERE id=?", node), [(1,)])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(1,)])

            retry = ReviewDriver(core, self.prepare(core), "entry-batch-retry")
            retry.receive("chat-2")
            retry.stage("change", "entry_update", entry_id=a, expected_version=1, content="Refined question")
            retry.stage("close", "entry_close", entry_id=b, expected_version=1)
            addition = retry.stage("entry", "entry_create", content="A further direction")["reserved_entry_id"]
            retry.stage("profile", "role_revise", role="profile", base_revision=1, text="Profile now",
                        reason="Grounded in this review")
            retry.send("confirm", expected_operations=4)
            self.assertEqual(retry.succeeded()["state"], "completed")
            self.assertEqual(self.read_db("SELECT id,version,status,last_reviewed_at FROM exploration_entry ORDER BY rowid"),
                             [(a, 2, "open", None), (b, 2, "closed", None), (addition, 1, "open", None)])
            self.assertEqual(core.tool("role_read", role="profile")["text"], "Profile now")
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(2,)])
            self.assertEqual(self.read_db("SELECT count(*) FROM exploration_run"), [(0,)])

    def test_exploration_trusted_identity_snapshot_and_historical_evidence(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Shared historical fact", time=200), entry(3, "Shared other fact", time=100)], 5)
            with self.assertRaisesRegex(ValueError, "owner access denied"):
                core.call("exploration.start", owner="someone", session_id="outside", run_id="forged")
            with self.assertRaisesRegex(ValueError, "separate trusted session"):
                core.call("exploration.start", owner=core.subject, session_id="chat", run_id="foreground")
            current = ExplorationDriver(core, "historical")
            self.assertEqual(current.snapshot_through, 2)
            self.assertEqual(core.call("exploration.start", owner=core.subject, session_id=current.context["session_id"],
                                       run_id=current.context["run_id"]), current.send("status"))
            with self.assertRaisesRegex(ValueError, "cannot open as a foreground"):
                core.open(current.context["session_id"])
            self.assertFalse(any(tool["name"].startswith("entry_") for tool in core.call("host.describe")["tools"]))
            for name in ("entry_list", "entry_read", "entry_create", "exploration.finish"):
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "unknown tool"):
                    core.tool(name)
            for key in current.context:
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "identity mismatch|access denied"):
                    core.call("exploration.tool", context={**current.context, key: "forged"}, name="entry_list", arguments={})
            with self.assertRaisesRegex(ValueError, "invalid trusted review context"):
                core.call("review.tool", context=current.context, name="entry_list", arguments={})
            with self.assertRaisesRegex(ValueError, "final host outcome"):
                current.send("finish", terminal_id="queued", outcome="submitted")

            page = current.read_tool("original_search", query="shared", limit=1)
            core.capture([entry(2, "Shared late capture", time=0)], 5)
            continuation = current.read_tool("original_search", cursor=page["next_cursor"])
            self.assertEqual([row["event_id"] for row in continuation["matches"]], ["chat-3"])
            self.assertEqual(len(current.read_tool("original_search", query="shared")["matches"]), 2)
            self.assertEqual(len(core.tool("original_search", query="shared")["matches"]), 3)
            self.assertEqual(core.tool("original_read", event_id="chat-2")["messages"][0]["text"], "Shared late capture")
            with self.assertRaisesRegex(ValueError, "tool is unavailable"):
                current.read_tool("original_read", event_id="chat-2")
            with self.assertRaisesRegex(ValueError, "exploration snapshot"):
                current.send("material", event_id="chat-2")
            with self.assertRaisesRegex(ValueError, "completely acknowledged"):
                current.send("evidence_view", first="chat-1", last="chat-3")
            current.receive("chat-1")
            current.receive("chat-3")
            view = current.send("evidence_view", first="chat-1", last="chat-3")
            self.assertEqual(view["members"], ["chat-1", "chat-3"])
            proof = dict(view=view["view"], first="chat-1", last="chat-3")
            another = ExplorationDriver(core, "after-late")
            self.assertEqual(another.snapshot_through, 3)
            self.assertEqual(another.receive("chat-2")["text"], "Shared late capture")
            with self.assertRaisesRegex(ValueError, "evidence view expired or unavailable"):
                another.stage("unauthorized", "memory_create", text="Wrong evidence", evidence=[proof])
            another.finish_plan(0)
            existing = core.tool("role_read", role="profile")["node_id"]
            self.assertEqual(current.read_tool("memory_read", node_id=existing, revision=1)["revision"], 1)
            self.assertIsInstance(current.read_tool("memory_search")["matches"], list)
            self.assertEqual(current.read_tool("role_read", role="profile")["revision"], 1)
            note = current.stage("node", "memory_create", text="Across sessions", evidence=[proof])["reserved_node_id"]
            prompt = current.stage("entry", "entry_create", content="Explore links with an older observation")
            self.assertEqual(self.read_db("SELECT id FROM node WHERE id=?", note), [])
            self.assertEqual(self.read_db("SELECT id FROM exploration_entry"), [])
            receipt = current.finish_plan(2)
            self.assertEqual(receipt["snapshot_through"], 2)
            self.assertEqual(self.read_db("SELECT event_id FROM evidence WHERE node_id=? ORDER BY position", note),
                             [("chat-1",), ("chat-3",)])
            self.assertEqual(self.read_db("SELECT id FROM exploration_entry"), [(prompt["reserved_entry_id"],)])
            self.assertEqual(self.read_db("SELECT row_id FROM exploration_delivery WHERE execution_id=? ORDER BY row_id",
                                          current.context["execution_id"]), [(1,), (2,)])
            self.assertEqual(self.read_db("SELECT count(*) FROM review_batch"), [(0,)])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(0,)])

    def test_entry_and_graph_conflicts_rollback_without_blocking_other_runs(self):
        with CoreProcess(self.db) as core, CoreProcess(self.db) as second:
            core.ready()
            second.ready()
            core.open()
            seed = ExplorationDriver(core, "conflict-seed")
            entry_id = seed.stage("entry", "entry_create", content="Earlier question")["reserved_entry_id"]
            seed.finish_plan(1)
            original, = new_nodes(core, "Old node")
            losing = ExplorationDriver(core, "conflict-losing")
            winner = ExplorationDriver(second, "conflict-winning")
            observed = losing.read_tool("entry_read", entry_id=entry_id)
            self.assertEqual(observed["version"], 1)
            speculative = losing.stage("entry", "entry_create", content="Rollback entry")["reserved_entry_id"]
            losing.stage("note", "memory_revise", node_id=original, base_revision=1, text="Rollback note")
            losing.stage("wrong-version", "entry_mark_reviewed", entry_id=entry_id,
                         expected_version=1, read_receipt=observed["read_receipt"])
            losing.send("confirm", expected_operations=3)
            winner.stage("entry", "entry_update", entry_id=entry_id, expected_version=1, content="Concurrent edit")
            winner.finish_plan(1)
            before = {table: self.read_db(f"SELECT * FROM {table} ORDER BY rowid")
                      for table in ("exploration_entry", "node", "revision", "evidence", "edge", "pin_binding", "graph_state")}
            rejected = losing.succeeded()
            self.assertIn("is at version 2; read it again", rejected["failure"])
            self.assertIsNone(rejected["receipt"])
            self.assertEqual({table: self.read_db(f"SELECT * FROM {table} ORDER BY rowid") for table in before}, before)
            self.assertEqual(self.read_db("SELECT id FROM exploration_entry WHERE id=?", speculative), [])
            self.assertEqual(self.read_db("SELECT last_reviewed_at FROM exploration_entry"), [(None,)])

            stale = ExplorationDriver(second, "graph-stale")
            stale.stage("entry", "entry_close", entry_id=entry_id, expected_version=2)
            stale.send("confirm", expected_operations=1)
            core.tool("memory_revise", node_id=original, base_revision=1, text="Foreground won")
            rejected = stale.succeeded()
            self.assertIn("graph revision conflict", rejected["failure"])
            self.assertEqual(core.tool("memory_read", node_id=original)["text"], "Foreground won")
            self.assertEqual(self.read_db("SELECT status,version FROM exploration_entry"), [("open", 2)])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(0,)])

    def test_exploration_cancellation_recovery_and_terminal_replay(self):
        with CoreProcess(self.db) as core:
            core.ready()
            seed = ExplorationDriver(core, "terminal-seed")
            entry_id = seed.stage("new", "entry_create", content="A live entry")["reserved_entry_id"]
            seed.finish_plan(1)
            for outcome in ("failed", "cancelled", "timed_out"):
                with self.subTest(outcome=outcome):
                    run = ExplorationDriver(core, outcome)
                    original = run.read_tool("entry_read", entry_id=entry_id)
                    run.stage("review", "entry_mark_reviewed", entry_id=entry_id, expected_version=1,
                              read_receipt=original["read_receipt"])
                    run.send("confirm", expected_operations=1)
                    terminal = dict(terminal_id="event", outcome=outcome)
                    self.assertEqual(run.send("finish", **terminal)["state"], outcome)
                    self.assertIsNone(run.send("finish", **terminal)["receipt"])
                    with self.assertRaisesRegex(ValueError, "terminal replay conflict"):
                        run.succeeded()
                    self.assertEqual(self.read_db("SELECT status,version,last_reviewed_at FROM exploration_entry"),
                                     [("open", 1, None)])
            orphan = ExplorationDriver(core, "orphan")
            original = orphan.read_tool("entry_read", entry_id=entry_id)
            orphan.stage("draft", "entry_close", entry_id=entry_id, expected_version=1)
            orphan.send("confirm", expected_operations=1)
        with CoreProcess(self.db) as core:
            core.ready()
            self.assertEqual(core.call("exploration.status", context=orphan.context)["state"], "ready")
            self.assertEqual(self.read_db("SELECT status,version,last_reviewed_at FROM exploration_entry"), [("open", 1, None)])
            core.call("exploration.finish", context=orphan.context, terminal_id="cleanup", outcome="abandoned")
            committed = ExplorationDriver(core, "durable")
            with self.assertRaisesRegex(ValueError, "entry read receipt expired or unavailable"):
                committed.stage("foreign", "entry_mark_reviewed", entry_id=entry_id, expected_version=1,
                                read_receipt=original["read_receipt"])
            read = committed.read_tool("entry_read", entry_id=entry_id)
            committed.stage("review", "entry_mark_reviewed", entry_id=entry_id, expected_version=1,
                            read_receipt=read["read_receipt"])
            committed.send("confirm", expected_operations=1)
            args = dict(context=committed.context, terminal_id="commit", outcome="succeeded")
            core.request("exploration.finish", **args)
        with CoreProcess(self.db) as core:
            core.ready()
            result = core.call("exploration.status", context=committed.context)
            self.assertEqual(result["state"], "completed")
            self.assertEqual(result, core.call("exploration.finish", **args))
            with self.assertRaisesRegex(ValueError, "terminal replay conflict"):
                core.call("exploration.finish", **{**args, "terminal_id": "different"})
            self.assertEqual(result, core.call("exploration.cancel", context=committed.context, terminal_id="late"))
            self.assertEqual(self.read_db("SELECT status,version,last_reviewed_at IS NOT NULL FROM exploration_entry"),
                             [("open", 2, 1)])
            self.assertEqual(self.read_db("SELECT count(*) FROM exploration_operation"), [(2,)])
            self.assertEqual(self.read_db("SELECT count(*) FROM exploration_run WHERE receipt IS NOT NULL"), [(2,)])
            self.assertEqual(self.read_db("SELECT through_row FROM review_cursor"), [(0,)])

    def test_v7_migration_preserves_all_baseline_tables_and_ready_plan(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Committed original")], 3)
            completed = ReviewDriver(core, self.prepare(core), "migration-complete")
            completed.receive("chat-1")
            completed.send("confirm", expected_operations=0)
            completed_result = completed.succeeded()
            core.capture([entry(2, "Original with staged plan")], 3)
            pending = ReviewDriver(core, self.prepare(core), "migration-ready")
            pending.receive("chat-2")
            pending.stage("node", "memory_create", text="Before the upgrade")
            pending.send("confirm", expected_operations=1)

        with closing(sqlite3.connect(self.db)) as db, db:
            old_schema(db, 7)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (7,))
            tables = [r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")]
            projections = {table: ", ".join(r[1] for r in db.execute(f"PRAGMA table_info({table})")) for table in tables}
            queries = {table: f"SELECT {fields} FROM {table} ORDER BY rowid" for table, fields in projections.items()}
            before = {table: db.execute(query).fetchall() for table, query in queries.items()}

        with CoreProcess(self.db) as core:
            core.ready()
            self.assertEqual(self.read_db("PRAGMA user_version"), [(10,)])
            self.assertEqual({table: self.read_db(query) for table, query in queries.items()}, before)
            self.assertEqual(self.read_db("SELECT count(*) FROM exploration_run"), [(0,)])
            self.assertEqual(self.read_db("SELECT count(*) FROM exploration_entry"), [(0,)])
            self.assertEqual(core.call("review.status", context=completed.context), completed_result)
            pending.core = core
            settled = pending.succeeded()
            self.assertEqual(settled["state"], "completed")
            self.assertEqual(settled["receipt"]["operations"][0]["result"]["text"], "Before the upgrade")
            self.assertEqual(self.read_db("PRAGMA foreign_key_check"), [])
            self.assertEqual(self.read_db("PRAGMA integrity_check"), [("ok",)])

class TestNativeContext(IsolatedReviewTest):
    def test_v9_pending_revision_keeps_old_defaults_and_replay_identity(self):
        args = dict(role="profile", base_revision=2, text="Replacement", reason="legacy plan")
        baseline = os.environ.get("COMPANION_TEST_V9_CORE")
        with CoreProcess(self.db, executable=baseline or CORE) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Original")], 1)
            node, = new_nodes(core, "Related")
            core.tool("role_revise", role="profile", base_revision=1, text="Initial", reason="setup",
                      related=[dict(node_id=node, revision=1)],
                      evidence=[selection(core.tool("original_read", event_id="chat-1"))])
            pending = ReviewDriver(core, self.prepare(core), "legacy")
            pending.receive("chat-1")
            staged = pending.stage("revision", "role_revise", **args)
            pending.send("confirm", expected_operations=1)
        with closing(sqlite3.connect(self.db)) as db, db:
            if not baseline:
                old_schema(db, 9)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (9,))
        with CoreProcess(self.db) as core:
            core.ready()
            pending.core = core
            self.assertEqual(pending.stage("revision", "role_revise", **args), staged)
            self.assertEqual(pending.succeeded()["state"], "completed")
            current = core.tool("role_read", role="profile")
            self.assertEqual((current["evidence"], current["related"]), ([], []))
            self.assertEqual(core.tool("role_read", role="profile", revision=2)["evidence"], [["chat-1"]])

    def test_native_stage_rejects_invalid_prefix_and_recovers_old_invalid_ready_plan(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Observed")], 1)
            start = core.call("review.start_native", owner=core.subject, batch_id=self.prepare(core)["batch_id"],
                              session_id="chat", run_id="live", prompt_id="prompt", turn=2, start_seq=4)
            ctx = start["context"]
            delivery = core.call("review.material", context=ctx, event_id="chat-1")
            core.call("review.acknowledge", context=ctx, delivery_id=delivery["delivery_id"],
                      sha256=sha256(delivery["payload"].encode()).hexdigest())
            created = core.call("review.tool", context=ctx, call_id="first", name="memory_create",
                                arguments=dict(text="Speculative"))
            args = dict(node_id=created["reserved_node_id"], text="Changed")
            for version in (42, 10**19):
                with self.assertRaisesRegex(ValueError, "revision"):
                    core.call("review.tool", context=ctx, call_id="second", name="memory_revise",
                              arguments=dict(args, base_revision=version))
            accepted = core.call("review.tool", context=ctx, call_id="second", name="memory_revise",
                                 arguments=dict(args, base_revision=1))
            self.assertEqual(accepted["position"], 1)
            self.assertEqual(self.read_db("SELECT count(*) FROM node"), [(2,)])
            core.call("review.confirm", context=ctx, expected_operations=2)
            core.call("review.native_terminal", context=ctx, prompt_id="prompt", turn=2, end_seq=8, outcome="succeeded")
            current = core.call("session.open", owner=core.subject, conversation="chat", with_context=True)
            self.assertEqual(current["last_review"]["state"], "unresolved")
        with closing(sqlite3.connect(self.db)) as db, db:
            # Recreate an older, already confirmed plan that skipped validation.
            db.execute("UPDATE review_operation SET arguments=? WHERE position=1",
                       (json.dumps(dict(args, base_revision=10**19)),))
            old_schema(db, 9)
        with CoreProcess(self.db) as core:
            core.ready()
            failed = core.call("review.finish", context=ctx, terminal_id="prompt:8", outcome="succeeded")
            self.assertEqual(failed["state"], "failed")
            self.assertIn("base_revision", failed["failure"])
            self.assertEqual(self.candidate(core)["state"], "retry")
            self.assertEqual(self.candidate(core)["cursor"], 0)
            self.assertEqual(self.read_db("SELECT count(*) FROM node"), [(2,)])
            self.assertEqual(core.call("review.native_pending", owner=core.subject), [])

    def test_native_terminal_replays_and_unrecorded_terminal_is_discarded(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Original")], 2)
            start = dict(owner=core.subject, batch_id=self.prepare(core)["batch_id"], session_id="chat",
                         run_id="native-run", prompt_id="native-prompt", turn=2, start_seq=4)
            result = core.call("review.start_native", **start)
            context = result["context"]
            self.assertEqual(core.call("review.start_native", **start), result)
            with self.assertRaisesRegex(ValueError, "start conflict"):
                core.call("review.start_native", **(start | {"turn": 3}))
            delivery = core.call("review.material", context=context, event_id="chat-1")
            core.call("review.acknowledge", context=context, delivery_id=delivery["delivery_id"],
                      sha256=sha256(delivery["payload"].encode("utf-8")).hexdigest())
            core.call("review.confirm", context=context, expected_operations=0)
            finish = dict(context=context, terminal_id="native-prompt:8", outcome="succeeded")
            with self.assertRaisesRegex(ValueError, "recorded terminal"):
                core.call("review.finish", **finish)
            terminal = dict(context=context, prompt_id="native-prompt", turn=2, end_seq=8, outcome="succeeded")
            core.call("review.native_terminal", **terminal)
            core.call("review.native_terminal", **terminal)
            self.assertEqual(self.candidate(core)["cursor"], 0)
        with CoreProcess(self.db) as core:
            core.ready()
            self.assertEqual(core.call("review.native_pending", owner=core.subject)[0]["end_seq"], 8)
            committed = core.call("review.finish", **finish)
            self.assertEqual(committed["state"], "completed")
            self.assertEqual(core.call("review.finish", **finish), committed)
            with self.assertRaisesRegex(ValueError, "replay conflict"):
                core.call("review.native_terminal", **(terminal | {"end_seq": 9}))
            core.capture([entry(3, "New original")], 4)
            next_batch = self.prepare(core)
            next_context = core.call("review.start_native", **(start | {"run_id": "next-run", "prompt_id": "next-prompt",
                "batch_id": next_batch["batch_id"], "turn": 4, "start_seq": 12}))["context"]
        with CoreProcess(self.db) as core:
            core.ready()
            pending = core.call("review.native_pending", owner=core.subject)
            self.assertEqual([(row["context"], row["outcome"]) for row in pending], [(next_context, None)])
            self.assertEqual(core.call("review.finish", context=next_context, terminal_id="next-prompt:abandoned",
                                       outcome="abandoned")["state"], "abandoned")
            self.assertEqual(self.prepare(core), next_batch)
            self.assertEqual(self.candidate(core)["cursor"], 1)

    def test_v8_backup_migration_and_ddl_rollback(self):
        baseline = os.environ.get("COMPANION_TEST_V8_CORE")
        with CoreProcess(self.db, executable=baseline or CORE) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "V8 original")], 2)
            node, = new_nodes(core, "V8 saved global pin")
            bind(core, node)
            review = ReviewDriver(core, self.prepare(core), "v8-ready")
            review.receive("chat-1")
            review.stage("lead", "entry_create", content="V8 staged notebook entry")
            review.send("confirm", expected_operations=1)
        with closing(sqlite3.connect(self.db)) as db:
            if not baseline:
                with db:
                    old_schema(db, 8)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (8,))
            before = list(db.iterdump())
            copies = [self.db.with_name(name) for name in ("upgrade.sqlite3", "failure.sqlite3", "restore.sqlite3")]
            for path in copies:
                with closing(sqlite3.connect(path)) as copy:
                    db.backup(copy)
        upgrade, failure, restore = copies
        with CoreProcess(upgrade) as core:
            core.ready()
            self.assertIsNone(core.call("session.open", owner=core.subject, conversation="chat",
                                        with_context=True)["global_context"])
            pinned = core.call("session.open", owner=core.subject, conversation="after",
                               with_context=True)["global_context"]
            self.assertEqual([row["text"] for row in pinned["items"]], ["V8 saved global pin"])
            review.core = core
            self.assertEqual(review.succeeded()["state"], "completed")
        with closing(sqlite3.connect(upgrade)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (10,))
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("SELECT content FROM exploration_entry").fetchone(), ("V8 staged notebook entry",))
        with closing(sqlite3.connect(failure)) as db, db:
            db.execute("CREATE TABLE session_pin_item (collision TEXT)")
        with CoreProcess(failure) as core, self.assertRaisesRegex(RuntimeError, "already exists"):
            core.ready()
        with closing(sqlite3.connect(failure)) as db, db:
            db.execute("DROP TABLE session_pin_item")
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (8,))
            self.assertEqual(list(db.iterdump()), before)
        for path in (self.db, restore):
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (8,))
                self.assertEqual(list(db.iterdump()), before)
        if baseline:
            with CoreProcess(restore, executable=baseline) as core:
                core.ready()
                self.assertEqual(core.call("review.status", context=review.context)["state"], "ready")

    def test_global_context_is_an_immutable_per_session_snapshot(self):
        def context(core, conversation):
            return core.call("session.open", owner=core.subject, conversation=conversation, with_context=True)["global_context"]

        with CoreProcess(self.db) as core:
            core.ready()
            self.assertEqual(context(core, "chat")["items"], [])
            global_node, contextual = new_nodes(core, "First index", "Contextual index")
            binding = bind(core, global_node)
            bind(core, contextual, "contextual")
            first = context(core, "first")
            self.assertEqual(first["items"], [dict(binding_id=binding["id"], binding_version=binding["version"],
                                node_id=global_node, node_revision=1, text="First index")])
            core.tool("memory_revise", node_id=global_node, base_revision=1, text="Second index")
            second = context(core, "second")
            self.assertEqual([(i["text"], i["node_revision"]) for i in second["items"]], [("Second index", 2)])
            self.assertEqual(context(core, "first"), first)
            additional, = new_nodes(core, "A later global index")
            bind(core, additional)
            third = context(core, "third")
            initial_page = core.tool("global_pin_list", conversation="third", limit=1)
            final_page = core.tool("global_pin_list", conversation="third", after=initial_page["next_after"], limit=1)
            self.assertIsNone(final_page["next_after"])
            references = [{field: value for field, value in item.items() if field != "text"} for item in third["items"]]
            self.assertEqual(initial_page["items"] + final_page["items"], references)
            context(core, "fork")
            core.call("session.pin_context_inherited", owner=core.subject, conversation="fork", token=first["token"], seq=4)
            self.assertEqual(context(core, "fork")["items"], first["items"])
            self.assertEqual(context(core, "fork")["injected_seq"], 4)
            receipt = dict(owner=core.subject, conversation="first", token=first["token"], seq=4)
            self.assertTrue(core.call("session.pin_context_saved", **receipt))
            self.assertTrue(core.call("session.pin_context_saved", **receipt))
            with self.assertRaisesRegex(ValueError, "receipt conflict"):
                core.call("session.pin_context_saved", **(receipt | {"seq": 5}))
        with CoreProcess(self.db) as core:
            core.ready()
            self.assertEqual(context(core, "first"), first | {"injected_seq": 4})
            self.assertEqual(context(core, "second"), second)

    def test_open_notebook_overflow_keeps_whole_entries(self):
        with CoreProcess(self.db) as core:
            core.ready()
            core.open()
            core.capture([entry(1, "Original")], 2)
        texts = [str(i) + " longer lead" * 300 for i in range(4)]
        with closing(sqlite3.connect(self.db)) as db, db:
            for i, content in enumerate(texts):
                db.execute("INSERT INTO exploration_entry (id,content,status,version,created_at,updated_at) "
                           "VALUES (?,?,'open',1,1,1)", (str(i), content))
        with CoreProcess(self.db) as core:
            core.ready()
            started = core.call("review.start_native", owner=core.subject, batch_id=self.prepare(core)["batch_id"],
                                session_id="chat", run_id="notebook-run", prompt_id="notebook-prompt", turn=2, start_seq=3)
            notebook = started["notebook"]
            n = len(notebook["entries"])
            self.assertGreater(n, 0)
            self.assertLess(n, len(texts))
            self.assertEqual(notebook["omitted"], len(texts) - n)
            self.assertEqual([row["content"] for row in notebook["entries"]], texts[:n])
            listing = core.call("review.tool", context=started["context"], name="entry_list", call_id="list", arguments={})
            self.assertIn('"3"', json.dumps(listing))

if __name__ == "__main__":
    unittest.main()
