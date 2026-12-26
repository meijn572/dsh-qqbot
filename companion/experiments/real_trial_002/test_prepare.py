"""Structural tests with disposable fixtures only. No access to the private inbox."""
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

import prepare as p


def sample(key, start):
    mapping = {}
    parent = None
    for i, (role,text) in enumerate([("system","skip"),("user","  hello\n"),
                                     ("assistant","answer"),("user","next"),("assistant","end")]):
        mid = key+str(i)
        mapping[mid] = dict(parent=parent,message=dict(id=mid,author=dict(role=role),
            content=dict(content_type="text",parts=[text]),create_time=start+i+.123))
        parent = mid
    mapping["unused"+key] = dict(parent=key+"1",message=dict(id="unused"+key))
    return dict(id=key,create_time=start,current_node=parent,mapping=mapping)


class Test(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = {"H":sample("h",100),"T":sample("t",103)}

    def test_active_path(self):
        r=p.path_rows(self.data["H"])
        self.assertEqual([m["mid"] for m in r],["h1","h2","h3","h4"])
        self.assertEqual(r[0]["text"],"  hello\n")
        self.assertEqual(r[0]["time"],101123)
        self.data["H"]["mapping"]["h0"]["parent"]="h1"
        with self.assertRaises(ValueError):
            p.path_rows(self.data["H"])

    def test_hidden_empty(self):
        tree=self.data["H"]["mapping"]
        tree["h2"]["message"]["metadata"]={"is_visually_hidden_from_conversation":True}
        tree["h3"]["message"]["content"]["parts"]=[" "]
        self.assertEqual([r["mid"] for r in p.path_rows(self.data["H"])],["h1","h4"])
        tree["h3"]["message"]["content"]["parts"]=[{}]
        with self.assertRaises(ValueError):
            p.path_rows(self.data["H"])

    def test_zip(self):
        with zipfile.ZipFile(self.root/"data.zip","w") as z:
            z.writestr("sub/conversations-000.json",json.dumps([self.data["H"]]))
            z.writestr("conversations-001.json",json.dumps([self.data["T"]]))
            z.writestr("../../other.txt","ignore")
        self.assertEqual(len(p.read_export(self.root)),2)
        self.assertEqual(len(list(self.root.iterdir())),1)

    def test_overlap(self):
        self.data["H"]["mapping"]["h1"]["message"]["id"]="t1"
        with self.assertRaises(ValueError):
            p.split(self.data,"T",["H"],1)
        with self.assertRaises(ValueError):
            p.split(self.data,"T",["T"],1)

    def test_late_edit(self):
        self.data["H"]["mapping"]["h2"]["message"]["update_time"]=103
        history,*_=p.split(self.data,"T",["H"],1)
        self.assertEqual([r["mid"] for r in history],["h1"])

    def test_freeze_and_build(self):
        self.data["T"]["mapping"]["t2"]["message"]["content"]["parts"]=["holdout-only"]
        self.assertEqual(p.freeze(self.root,self.data,"T",["H"],2),2)
        self.assertNotIn("holdout-only",(self.root/"split/history.json").read_text())
        self.assertNotIn("holdout-only",(self.root/"split/questions.json").read_text())
        p.write(self.root/"nodes.json",dict(nodes=[
            dict(key="a",text="first",ranges=[["H",1,2]]),
            dict(key="b",text="second",ranges=[["H",1,1]])],edges=[["a","b"]]))
        self.assertEqual(p.build(self.root),dict(events=2,nodes=2,edges=1))
        db=self.root/"initial/companion.sqlite3"
        with p.closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as con:
            self.assertEqual(con.execute("pragma user_version").fetchone()[0],10)
            self.assertEqual(con.execute("select count(*) from evidence").fetchone()[0],3)
            self.assertEqual(con.execute("select count(*) from edge").fetchone()[0],1)
            self.assertEqual(con.execute("select text from dialogue order by row_id").fetchall(),
                             [("  hello\n",),("answer",)])
        with self.assertRaises(ValueError):
            p.build(self.root)

    def test_rollback(self):
        p.freeze(self.root,self.data,"T",["H"],1)
        p.write(self.root/"nodes.json",dict(nodes=[dict(key="a",text="first",ranges=[["H",1,3]])],edges=[]))
        with self.assertRaises(ValueError):
            p.build(self.root)
        self.assertFalse((self.root/"initial").exists())

    def test_private_comparison(self):
        from compare import render
        p.freeze(self.root,self.data,"T",["H"],1)
        p.write(self.root/"observations.json",dict(summary={},turns=[dict(
            mid="t1",reply="<script>throw 1</script>",diverged=True,notes="",trace={})]))
        render(self.root)
        page=(self.root/"comparison.html").read_text("utf8")
        self.assertIn("上下文分岔",page)
        self.assertNotIn("<script>",page)


if __name__=="__main__":
    unittest.main()
