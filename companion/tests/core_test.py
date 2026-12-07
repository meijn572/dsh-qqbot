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
                self.assertEqual(core.ready(), {"ready": True, "version": 1})
                event = dict(event_id="session:user:r1", conversation="session", role="user", text=" 我喜欢琥珀风筝。 \n")
                self.assertTrue(core.call("memory.record", **event)["inserted"])
                self.assertFalse(core.call("memory.record", **event)["inserted"])
                self.assertIn("error", core.request("memory.record", **{**event, "text": "changed"}))
                self.assertEqual(core.call("memory.recall", query="琥珀风筝")[0]["text"], event["text"])
                self.assertEqual(core.call("memory.recall", query="琥珀风筝", exclude=[event["event_id"]]), [])
                self.assertEqual(core.call("personality.update", text="新的人格")["revision"], 2)
                self.assertEqual(core.call("activity.offer")["delaySeconds"], 3)
                self.assertIsNone(core.call("activity.offer"))
                task = core.call("memory.prepare_note")
                self.assertIn("琥珀风筝", task["prompt"])
                self.assertTrue(core.call("memory.finish_note", task_id=task["taskId"], text="喜欢琥珀风筝。")["saved"])
                self.assertIsNone(core.call("memory.prepare_note"))
            with CoreProcess(database) as restarted:
                self.assertTrue(restarted.ready()["ready"])
                self.assertEqual(restarted.call("personality.get"), {"text": "新的人格", "revision": 2})
                self.assertEqual(len(restarted.call("memory.recent")), 1)
                self.assertIsNone(restarted.call("activity.offer"))
                self.assertTrue(any(row["kind"] == "recall_note" for row in restarted.call("memory.recall", query="风筝")))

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
