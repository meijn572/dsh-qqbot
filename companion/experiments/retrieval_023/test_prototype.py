import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from delivery import page
from prototype import BM25, Key, Snapshot, Version


def k(n, r=1):
    return Key(n, r)


def fixture():
    return Snapshot({
        k("p"): Version("topic"),
        k("a"): Version("apple", (("e", "f"), ("f",))),
        k("b"): Version("apple", (("f", "g"),)),
        k("c"): Version("car", (("e",),)),
        k("v"): Version("old", (("f",),)),
        k("v", 2): Version("new", (("g",),), 1, (k("c"),)),
        k("x"): Version("tombstone", (("e",),)),
    }, {"p": 1, "a": 1, "b": 1, "c": 1, "v": 2},
        [("p", "a"), ("p", "b"), ("p", "x"), ("a", "c"), ("b", "c")],
        {"e": {"text": "same"}, "f": {"text": "different"}, "g": {"text": "same"}})


def show(s, d, **kwargs):
    limits = dict(graph_limit=20, graph_tokens=10000)
    limits.update(kwargs)
    return page(s, d, {}, len, **limits)


class RetrievalTest(unittest.TestCase):
    def test_direct(self):
        s = fixture()
        order, trace = s.search("apple", {k("b"): .6, k("c"): .9})
        self.assertEqual(order, [k("c"), k("a"), k("b")])
        self.assertEqual(trace[k("b")]["bm25_rank"], 2)
        self.assertEqual(trace[k("b")]["vector_rank"], 2)
        self.assertEqual(trace[k("b")]["fusion_rank"], 3)
        self.assertEqual(s.search("apple", {k("b"): .6, k("c"): .9}, "rrf")[0][0], k("b"))
        self.assertEqual(s.search_events("same"), ["e", "g"])
        self.assertEqual(s.search("same", {})[0], [])
        self.assertIn("降温", BM25({"a":"突然降温"}).idf)
        for scores in ({k("v"): .8}, {k("x"): .7}, {k("b"): float("nan")}):
            with self.assertRaises(ValueError):
                s.search("apple", scores)

    def test_multi_source_and_diamond(self):
        s = fixture()
        d = s.discover([k("a"), k("b"), k("a")])
        self.assertEqual(len(d.starts), 2)
        self.assertEqual({p.start for p in d.paths[k("c")]}, set(d.starts))
        self.assertEqual(d.candidates().count(k("c")), 1)
        self.assertNotIn(k("b"), d.candidates())
        self.assertNotIn(k("x"), d.paths)
        self.assertEqual({tuple(tag for tag, _ in p.steps) for p in d.paths[k("b")]},
                         {("up","down"), ("down","up"), ("shared",)})
        overlap = show(s, d)["direct_hits"][1]
        self.assertTrue(overlap["direct"] and overlap["paths"])
        self.assertEqual(len(s.discover([k("p")]).paths[k("c")]), 2)
        self.assertNotIn(k("b"), s.discover([k("a")], 1, False).paths)

    def test_cycles(self):
        s = Snapshot({k(n):Version(n) for n in "abc"}, dict.fromkeys("abc",1),
                     [("a","b"), ("b","c"), ("c","a")], {})
        d = s.discover([k("a")], 2, False)
        self.assertNotIn(k("a"), d.paths)
        self.assertEqual(set(d.candidates()), {k("b"), k("c")})
        self.assertEqual(d.scanned, 6)
        self.assertFalse(d.work_truncated)

    def test_revision_and_context(self):
        s = fixture()
        d = s.discover([k("a")], 0)
        self.assertNotIn(k("v"), d.paths)
        self.assertNotIn(k("v", 2), d.paths)
        self.assertEqual(len(d.paths[k("b")]), 1)
        self.assertEqual(d.paths[k("b")][0].event, "f")
        d = s.discover([k("v", 2)], 0)
        self.assertEqual(d.paths[k("v")][0].steps[0][0], "base")
        self.assertEqual(d.paths[k("c")][0].steps[0][0], "related")
        a = s.expand([k("a"), k("a"), k("b")])
        self.assertEqual(list(a["events"]), ["e","f","g"])
        self.assertEqual(len(a["segments"]), 3)
        self.assertEqual(a["segments"][1][-1], ["f"])
        self.assertEqual(s.expand([k("v")], a["events"])["events"], {})
        self.assertEqual(list(s.expand([k("v",2)], ["f"])["events"]), ["g"])
        self.assertEqual(list(s.expand([k("v")])["events"]), ["f"])
        with self.assertRaises(KeyError):
            s.expand([k("x")])
        with self.assertRaises(KeyError):
            s.discover([k("x")])
        s.events.pop("e")
        with self.assertRaises(KeyError):
            s.expand([k("a")])

    def test_pagination_and_independence(self):
        s = fixture()
        d = s.discover([k("a"), k("v", 2)])
        x = show(s, d, graph_tokens=1)
        self.assertTrue(x["status"]["truncated"])
        self.assertTrue(x["status"]["needs_larger_page"])
        self.assertEqual(x["frames"]["graph"], "")
        self.assertEqual(x["status"]["next_offset"], 0)
        self.assertNotIn("different", json.dumps(x))
        with self.assertRaises(ValueError):
            show(s, d, direct_tokens=1)
        seen = []
        cursor = 0
        while cursor is not None:
            y = show(s, d, graph_limit=1, offset=cursor)
            self.assertEqual(y["frames"]["direct"], "" if cursor else x["frames"]["direct"])
            frame = json.loads(y["frames"]["graph"])
            seen.extend(row[:2] for row in frame["hints"])
            cursor = y["status"]["next_offset"]
            self.assertEqual(frame["more"], cursor is not None)
        self.assertEqual(seen, [j.wire() for j in d.candidates()])

    def test_hub_and_scan_resume(self):
        heads = {str(i):1 for i in range(1000)}
        heads["z"] = 1
        s = Snapshot({k(n):Version(n, (("hot",),)) for n in heads}, heads,
                     [("0",n) for n in heads if n!="z"]+[("z","9")], {"hot":{"text":"body"}})
        starts = [k("0"), k("z")]
        a = s.discover(starts, limit=8)
        self.assertTrue(a.work_truncated)
        self.assertEqual(a.scanned, 8)
        self.assertIn(k("9"), a.paths)
        self.assertTrue(show(s, a)["status"]["next_scan"])
        b = s.discover(starts, limit=10000)
        self.assertFalse(b.work_truncated)
        self.assertEqual(b.candidates()[:len(a.candidates())], a.candidates())
        self.assertEqual(len(b.candidates()), 999)
        self.assertLessEqual(show(s, b, graph_tokens=120)["budget"]["graph"],120)

    def test_actual_sql_shapes(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder)/"fixture.db"
            db = sqlite3.connect(file)
            db.executescript("""
              CREATE TABLE node(id,head,deleted);
              INSERT INTO node VALUES ('a',2,0),('b',1,0),('x',1,1),('role',1,0);
              CREATE TABLE role_binding(node_id);
              INSERT INTO role_binding VALUES('role');
              CREATE TABLE revision(node_id,revision,base_revision,text,related);
              INSERT INTO revision VALUES ('a',1,NULL,'old','[]'),('a',2,1,'new','[]'),
                ('b',1,NULL,'second','[{"node_id":"a","revision":1}]'),
                ('role',1,NULL,'hidden','[]'),('x',1,NULL,'gone','[]');
              CREATE TABLE edge(parent,child);
              INSERT INTO edge VALUES ('x','a'),('role','a');
              CREATE TABLE evidence(node_id,revision,segment,position,event_id);
              INSERT INTO evidence VALUES ('a',1,0,0,'e'),('b',1,0,0,'e'),('x',1,0,0,'e');
              CREATE TABLE dialogue(event_id,conversation,role,occurred_at_ms,text,attachments);
              INSERT INTO dialogue VALUES ('e','room','user',9,'same','[]');
            """)
            db.close()
            before = file.read_bytes()
            live = Snapshot.from_copy(file)
            old = Snapshot.from_copy(file, [k("a")])
            self.assertEqual(len(old.versions), 3)
            self.assertNotIn(k("b"), live.discover([k("a",2)]).paths)
            paths = old.discover([k("b")]).paths[k("a")]
            self.assertEqual({p.steps[0][0] for p in paths}, {"shared","related"})
            self.assertEqual(old.discover([k("a")]).paths[k("a",2)][0].steps[0][0], "successor")
            self.assertEqual(file.read_bytes(), before)


class IntegrationTest(unittest.TestCase):
    def test_native_snapshot(self):
        import sys
        core = Path(__file__).resolve().parents[2] / "core"
        sys.path.insert(0, str(core))
        try:
            from store import open_store
            from cognition import Cognition
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.db"
            db = open_store(path)
            try:
                c = Cognition(db, None, "test", "protected", "")
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    for n,role in enumerate(["user", "assistant"]):
                        db.execute("""INSERT INTO dialogue
                            (event_id,conversation,role,text,attachments,occurred_at_ms,
                             source_seq,source_index) VALUES (?,?,?,?,?,?,?,?)""",
                            (str(n),"room",role,"same","[]",45,1,n))
                    c._new("former", "first", [["0","1"]], [], node_id="a")
                    c._new("other", "second", [["1"]], [dict(node_id="a",revision=1)], node_id="b")
                    c._update("a", 1, "later", "test", [["0"]], [])
                    db.execute("INSERT INTO edge(parent,child) VALUES ('a','b')")
            finally:
                db.close()
            before = path.read_bytes()
            s = Snapshot.from_copy(path)
            self.assertEqual(set(s.heads), {"a","b"})
            self.assertEqual(s.expand([k("a",2)])["segments"], [[["a",2],0,["0"]]])
            self.assertEqual([p.steps[0][0] for p in s.discover([k("a",2)]).paths[k("b")]], ["down"])
            historical = Snapshot.from_copy(path, [k("a")])
            self.assertEqual(len(historical.discover([k("a")]).paths[k("b")]), 3)
            self.assertEqual(list(historical.expand([k("a"),k("b")])["events"]), ["0","1"])
            self.assertEqual(before,path.read_bytes())

    def test_measurements(self):
        from benchmark import evaluate
        s = fixture()
        rows = list(evaluate(s, "apple", {k("a"):1, k("b"):.9, k("c"):.2},
                             {k("c"):[("answer","car")]}, len))
        self.assertEqual(len(rows), 18)
        self.assertEqual(rows[5]["variant"], "near")
        self.assertTrue(all(p[-1] == 1 for c in rows[5]["plan"]["graph_candidates"]
                            for p in c["paths"]))
        short = rows[4]
        self.assertEqual(short["graph"]["visible"], ["answer"])
        self.assertEqual(short["plan"]["frames"]["direct"], rows[0]["plan"]["frames"]["direct"])
        self.assertFalse(short["same_count_possible"])
        self.assertLess(short["same_count"]["count"],short["graph"]["count"])
        all_scores = {k("a"):1, k("b"):.9, k("c"):.2, k("p"):.1, k("v",2):.05}
        complete = list(evaluate(s, "apple", all_scores, {}, len))[4]
        self.assertTrue(complete["same_count_possible"])
        self.assertEqual(complete["graph"]["count"], complete["same_count"]["count"])
        for row in rows:
            self.assertEqual(row["matched_graph"]["count"], row["matched_direct"]["count"])
            for key in ("matched_graph","matched_direct"):
                self.assertLessEqual(row[key]["tokens"],180)

    def test_long_hint(self):
        from benchmark import inspect
        s = Snapshot({k("a"):Version("one"), k("b"):Version("part then target")},
                     {"a":1,"b":1}, [("a","b")], {})
        row = inspect(s,[k("a"),k("b")],{},len,{k("b"):[("x","target")]},
                      1,"one",preview=4)
        self.assertEqual(row["graph"]["visible"], [])
        self.assertEqual(row["graph"]["additional_if_read"], ["x"])
        self.assertEqual(row["same_count"]["visible"], ["x"])


if __name__ == "__main__":
    unittest.main()
