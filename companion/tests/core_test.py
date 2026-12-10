import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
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
        return self.call("host.tool_invoked", name=name, arguments=arguments,
                         context={"owner": self.subject, "conversation": conversation, "turn": turn})


def entry(seq, text, *, event_id=None, conversation="chat", time=None, role="user", attachments=None):
    return dict(conversation=conversation, source_seq=seq, source_index=0, role=role, text=text,
                occurred_at_ms=time if time is not None else seq, event_id=event_id or f"{conversation}-{seq}",
                attachments=attachments or [])


def selection(view, first=None, last=None):
    return {"view": view["view"], "first": first or view["messages"][0]["event_id"],
            "last": last or view["messages"][-1]["event_id"]}


class TestCore(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "companion.sqlite3"

    def test_full_history_without_indexes_and_stable_pagination(self):
        with CoreProcess(self.db) as core:
            self.assertEqual(core.ready(), {"ready": True, "version": 3})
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
                core.tool("memory_link", parent=p, child=q)
            result = core.tool("memory_search", root=a, limit=2)
            following = core.tool("memory_search", cursor=result["next_cursor"], limit=2)
            self.assertCountEqual([row["id"] for row in result["matches"] + following["matches"]], [b, c, d])
            self.assertCountEqual([row["id"] for row in core.tool("memory_search", root=d, direction="up")["matches"]], [a, b, c])
            with self.assertRaisesRegex(ValueError, "cycle"):
                core.tool("memory_link", parent=d, child=a)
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
            conn.executescript("DROP TABLE session_recall; DROP TABLE session_projection; "
                               "DROP TABLE internal_receipt; PRAGMA user_version=3;")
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


if __name__ == "__main__":
    unittest.main()
