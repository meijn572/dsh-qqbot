import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

CORE = Path(__file__).resolve().parents[1] / "core" / "main.py"


class CoreProcess:
    def __init__(self, database, *args):
        self.process = subprocess.Popen(
            [sys.executable, "-B", "-u", str(CORE), "--database", str(database), "--subject", "subject-a", *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
        )
        self.seq = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.process.stdin.close()
        self.process.wait(timeout=5)
        self.process.stdout.close()
        self.process.stderr.close()

    def ready(self):
        return json.loads(self.process.stdout.readline())

    def request(self, method, **params):
        self.seq += 1
        self.process.stdin.write(json.dumps({"id": self.seq, "method": method, "params": params}) + "\n")
        self.process.stdin.flush()
        reply = json.loads(self.process.stdout.readline())
        assert reply["id"] == self.seq
        return reply

    def call(self, method, **params):
        return self.request(method, **params)["result"]


class CoreTest(unittest.TestCase):
    def test_attachment_only_input_records_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            with CoreProcess(Path(directory) / "companion.sqlite3") as core:
                self.assertTrue(core.ready()["ready"])
                reference = {"kind": "image", "id": "fixture-attachment", "name": "kite.png"}
                self.assertTrue(core.call("memory.record", event_id="image:1",
                                         conversation="session", role="user", text="",
                                         attachments=[reference])["inserted"])
                self.assertEqual(core.call("memory.recent")[0]["attachments"], [reference])
                self.assertEqual(core.call("memory.recall", query="kite"), [])

    def test_standalone_persistence_and_raw_event_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "companion.sqlite3"
            with CoreProcess(database, "--activity-delay", "3") as core:
                self.assertEqual(core.ready(), {"ready": True, "version": 2})
                event = dict(event_id="session:user:r1", conversation="session", role="user", text=" 我喜欢琥珀风筝。 \n",
                             occurred_at_ms=1700000000100, source_seq=1, source_index=0)
                self.assertTrue(core.call("memory.record", **event)["inserted"])
                self.assertFalse(core.call("memory.record", **event)["inserted"])
                self.assertIn("error", core.request("memory.record", **{**event, "text": "changed"}))
                self.assertEqual(core.call("memory.recall", query="琥珀风筝")[0]["text"], event["text"])
                self.assertEqual(core.call("memory.recall", query="琥珀风筝", exclude=[event["event_id"]]), [])
                self.assertEqual(core.call("personality.update", text="新的人格")["revision"], 2)
                runs = core.request("host.dialogue_completed")["runs"]
                self.assertEqual(runs[1]["kind"], "followup")
                self.assertEqual(runs[1]["delaySeconds"], 3)
                self.assertEqual(core.request("host.dialogue_completed")["runs"], [])
                task = runs[0]
                self.assertIn("琥珀风筝", task["prompt"])
                self.assertEqual(core.call("host.execution_finished", id=task["id"], status="completed",
                                           text="喜欢琥珀风筝。"), "Saved a recall note.")
                self.assertEqual(core.request("host.tool_invoked", name="companion_make_recall_note",
                                              arguments={})["runs"], [])
            with CoreProcess(database) as restarted:
                self.assertTrue(restarted.ready()["ready"])
                self.assertEqual(restarted.call("personality.get"), {"text": "新的人格", "revision": 2})
                self.assertEqual(len(restarted.call("memory.recent")), 1)
                self.assertEqual(restarted.request("host.dialogue_completed")["runs"], [])
                self.assertTrue(any(row["kind"] == "recall_note" for row in restarted.call("memory.recall", query="风筝")))

    def test_delayed_writes_and_exact_review_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "companion.sqlite3"
            with CoreProcess(database) as core:
                core.ready()
                values = dict(conversation="one", role="user", source_index=0)
                core.call("memory.record", **values, event_id="later", text="Second sample",
                          occurred_at_ms=2000, source_seq=9)
                core.call("memory.record", **values, event_id="earlier", text="First sample",
                          occurred_at_ms=1000, source_seq=4)
                core.call("memory.record", **{**values, "source_index": 1},
                          event_id="same-event", text="Second item in original batch", occurred_at_ms=2000, source_seq=9)
                self.assertFalse(core.call("memory.record", **values, event_id="earlier", text="First sample",
                                           occurred_at_ms=9000, source_seq=99)["inserted"])
                rows = core.call("memory.recent")
                self.assertEqual([(r["event_id"], r["occurred_at_ms"], r["source_seq"], r["source_index"]) for r in rows],
                                 [("same-event", 2000, 9, 1), ("later", 2000, 9, 0), ("earlier", 1000, 4, 0)])
                action, = core.request("host.dialogue_completed")["runs"]
                self.assertEqual(action["kind"], "internal")
                core.call("memory.record", **values, event_id="arrived-after-snapshot", text="Not evidence",
                          occurred_at_ms=1500, source_seq=6)
                core.call("host.execution_finished", id=action["id"], status="completed", text="A note")
            with closing(sqlite3.connect(database)) as connection:
                task_id, ids = connection.execute("SELECT task_id, evidence_ids FROM recall_note").fetchone()
                self.assertEqual(json.loads(ids), ["earlier", "later", "same-event"])
            with CoreProcess(database) as restarted:
                restarted.ready()
                note = restarted.call("memory.note_evidence", task_id=task_id)
                self.assertEqual([row["text"] for row in note["evidence"]],
                                 ["First sample", "Second sample", "Second item in original batch"])
                self.assertIsInstance(note["generated_at_ms"], int)

    def test_v1_migration_preserves_old_values_and_unknown_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "legacy-companion.sqlite3"
            with closing(sqlite3.connect(database)) as connection:
                connection.executescript("""
                    PRAGMA application_id = 1129270608;
                    PRAGMA user_version = 1;
                    CREATE TABLE personality (subject TEXT PRIMARY KEY, text TEXT, revision INTEGER);
                    CREATE TABLE dialogue (
                        row_id INTEGER PRIMARY KEY, subject TEXT, event_id TEXT, conversation TEXT,
                        role TEXT, text TEXT, attachments TEXT, UNIQUE(subject, event_id));
                    CREATE TABLE recall_note (
                        row_id INTEGER PRIMARY KEY, subject TEXT, task_id TEXT, text TEXT, UNIQUE(subject, task_id));
                    INSERT INTO personality VALUES ('subject-a', 'legacy persona', 4);
                    INSERT INTO dialogue VALUES (1, 'subject-a', 'old-id', 'legacy', 'user', 'old exact text', '[]');
                    INSERT INTO recall_note VALUES (1, 'subject-a', 'old-note', 'legacy note');
                """)
            with CoreProcess(database) as core:
                self.assertTrue(core.ready()["ready"])
                old, = core.call("memory.recent")
                self.assertEqual(old["text"], "old exact text")
                self.assertEqual([old[k] for k in ("occurred_at_ms", "source_seq", "source_index")], [None] * 3)
                self.assertEqual(core.call("personality.get")["revision"], 4)
                self.assertEqual(core.call("memory.note_evidence", task_id="old-note"),
                                 {"evidence": None, "generated_at_ms": None, "text": "legacy note"})
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_reject_foreign_sqlite_database(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "foreign.sqlite3"
            with closing(sqlite3.connect(database)) as connection, connection:
                connection.execute("CREATE TABLE legacy(value TEXT)")
            with CoreProcess(database) as core:
                self.assertEqual(core.process.stdout.readline(), "")
                self.assertIn("not a Companion schema", core.process.stderr.read())
                self.assertNotEqual(core.process.wait(timeout=5), 0)
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute("SELECT name FROM sqlite_schema WHERE type='table'").fetchall(), [("legacy",)])


if __name__ == "__main__":
    unittest.main()
