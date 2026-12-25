import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"core"))
from main import Core
from store import open_store
from retrieval import fuse, terms


def packet(r):
    return json.loads(r["text"].split("\n",1)[1]) if r["text"] else {}


def messages(r):
    return [row[3] for row in packet(r).get("原话",[])]


class Retrieval(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = open_store(Path(folder.name)/"test.db")
        self.addCleanup(self.db.close)
        self.core = Core(self.db,"owner","hiddenpersona","hiddenprofile",None)
        self.core.open_session("owner","session")
        self.c = self.core.cognition
        self.engine = self.core.recall
        self.engine.meter = len
        self.ids = ["private-event-"+str(i) for i in range(1,15)]
        self.text = ["正文"+str(i) for i in range(1,15)]
        with self.db:
            for i,(eid,text) in enumerate(zip(self.ids,self.text)):
                self.core.memory.record(eid,"session","user",text,[],10000+i,i+1,0)

    def add(self,k,text,groups=(),refs=()):
        with self.db:
            self.c._new(text,"test",groups,refs,node_id=k)
            self.c._touch()
        return (k,1)

    def edge(self,a,b):
        with self.db:
            self.db.execute("INSERT INTO edge VALUES (?,?)",(a,b))
            self.c._touch()

    def ask(self,q,seen=None,exclude=(),**params):
        return self.core.automatic("owner","session",1,q,exclude,seen or {},"p",
                                   **dict({"ratio":1},**params))

    def test_independent(self):
        self.assertEqual(messages(self.ask("正文",exclude=self.ids[:13])),self.text[13:])
        self.assertFalse(self.ask("😂")["text"])
        old = self.engine.index
        with self.db:
            self.core.memory.record("new","session","assistant","紫罗兰",[],99999,22,0)
        self.assertEqual(messages(self.ask("紫罗兰")),["紫罗兰"])
        self.assertIs(old,self.engine.index)
        self.assertFalse(self.ask("hiddenpersona hiddenprofile")["text"])
        with self.assertRaises(ValueError):
            self.core.automatic("other","session",1,"正文",[],{},"p")

    def test_visibility(self):
        self.add("privateA","alpha",[self.ids[:12]])
        self.add("privateB","beta",[self.ids[2:]])
        first = self.ask("alpha",g=0)
        self.assertEqual(messages(first),self.text[:12])
        self.assertEqual(self.ask("alpha",g=0)["text"],first["text"])
        second = self.ask("beta",first["receipt"],g=0)
        self.assertEqual(messages(second),self.text[12:])
        self.assertIn("承接",second["text"])
        self.assertFalse(self.ask("beta",second["receipt"],g=0)["text"])
        self.assertEqual(messages(self.ask("beta",g=0)),self.text[2:])
        for word in ("private","revision","row_id","source_seq","rank","offset","scans"):
            self.assertNotIn(word,second["text"])

    def test_overlap(self):
        self.add("a","alpha",[self.ids[:2]])
        self.add("b","alpha",[self.ids[1:3]])
        r = self.ask("alpha 正文",e=2,exclude=self.ids[2:])
        self.assertEqual(messages(r),self.text[:3])
        self.assertEqual(len(packet(r)["出处"]),2)
        self.assertEqual(r["stats"]["overlap"][0][-2:],[[1,3],[3,9]])
        self.assertEqual(len(packet(r)["记忆"]),2)

    def test_graph(self):
        for k in "abcdefgh":
            self.add(k,"rootword" if k in "ab" else k,[[self.ids[0]]])
        for edge in ("ca","da","ce","de","ef","bg","gh","hc"):
            self.edge(*edge)
        r = self.ask("rootword",g=8)
        self.assertEqual(messages(r),self.text[:1])
        paths = packet(r)["关系"]
        self.assertIn("兄弟",str(paths))
        self.assertEqual(len([x for x in paths if x[1]=="兄弟"]),2)
        graph = self.engine.graph
        self.assertEqual(graph.walk([("a",1),("b",1)],self.engine.events,1,2)[2]["scans"],2)
        self.assertLessEqual(len(self.ask("rootword",g=1)["stats"]["graph"]),1)

    def test_two_hops(self):
        for k in "abcd":
            self.add(k,"startword" if k=="a" else k,[[self.ids[ord(k)-97]]])
        for link in ["ab","bc","cd"]:
            self.edge(*link)
        r = self.ask("startword")
        self.assertEqual(r["stats"]["graph"],[("b",1),("c",1)])
        self.assertEqual(messages(r),self.text[:1])
        self.edge("c","a")
        self.assertNotIn(("a",1),self.ask("startword")["stats"]["graph"])

    def test_revisions(self):
        a = self.add("a","alpha")
        first = self.ask("alpha")
        self.add("b","beta",refs=[{"node_id":"a","revision":1}])
        linked = self.ask("alpha",first["receipt"])
        self.assertIn("被引用",linked["text"])
        self.assertNotIn("alpha",linked["text"])
        with self.db:
            self.c._update("a",1,"alpha new","test",[],[])
        r = self.ask("alpha",linked["receipt"])
        self.assertEqual(r["stats"]["direct"],[("a",2)])
        self.assertIn("前版",r["text"])
        with self.db:
            self.db.execute("UPDATE node SET deleted=1 WHERE id='a'")
            self.c._touch()
        self.assertFalse(self.ask("alpha")["text"])
        self.assertNotIn(a,self.ask("beta")["stats"]["graph"])

    def test_budget(self):
        self.add("a","alpha "*200, [self.ids[1:12],self.ids[13:]])
        for ratio in (0,.25,.5,1):
            r=self.ask("alpha 正文",e=1,ratio=ratio)
            stats=r["stats"]
            self.assertIn("alpha "*200,r["text"])
            self.assertLessEqual(stats["tokens"]-stats["b0"],ratio*(stats["b100"]-stats["b0"]))
            self.assertNotIn(self.text[12],messages(r))
            if ratio in (.25,.5):
                self.assertEqual(messages(r)[0],self.text[0])
                self.assertIn("部分",r["text"])
        self.assertEqual(messages(self.ask("alpha 正文",e=1,ratio=0)),[])

    def test_stop(self):
        with self.db:
            self.core.memory.record("huge","session","assistant","needle"+"长"*3000,[],99999,24,0)
        self.add("a","alpha",[[self.ids[0],self.ids[5]]])
        self.assertEqual(messages(self.ask("alpha needle",ratio=.5)),[])
        self.assertEqual(messages(self.ask("alpha")),self.text[0:1]+self.text[5:6])

    def test_native_and_duplicate_text(self):
        with self.db:
            for i in range(2):
                self.core.memory.record("duplicate"+str(i),"session","user","samebody",[],20000+i,20+i,0)
        self.add("a","samebody",[["duplicate0","duplicate1"]])
        self.assertEqual(messages(self.ask("samebody")),["samebody"]*2)
        r=self.ask("samebody",{"native":["duplicate0"]})
        self.assertEqual(messages(r),["samebody"])
        self.assertIn("本会话",r["text"])
        self.assertNotIn("duplicate0",r["receipt"]["events"])
        self.assertEqual(messages(self.ask("samebody",r["receipt"])),["samebody"])

    def test_fairness(self):
        for k in "abcdef":
            self.add(k,k)
        for edge in ("ac","ad","ae","bf"):
            self.edge(*edge)
        self.engine.snapshot()
        found,_,stats=self.engine.graph.walk([("a",1),("b",1)],self.engine.events,2,2)
        self.assertEqual(found,[("c",1),("f",1)])
        self.assertEqual(stats["scans"],2)

    def test_snapshot(self):
        class Provider:
            version="one"
            def encode(_,text,query):
                if query:
                    with self.db:
                        self.core.memory.record("late","session","user","lateword",[],20001,20,0)
                    self.add("late","lateword")
                return [1,0]
        self.engine.provider=Provider()
        first=self.ask("lateword")
        self.assertEqual(first["stats"]["through"],14)
        self.assertNotIn("lateword",first["text"])
        self.engine.provider=None
        second=self.ask("lateword")
        self.assertEqual(second["stats"]["through"],15)
        self.assertEqual(second["stats"]["direct"],[("late",1)])
        self.assertEqual(messages(second),["lateword"])

    def test_fusion(self):
        self.assertEqual(list(terms("ab ABC 奶茶店")),["abc","奶茶","茶店"])
        self.assertEqual(fuse({"a":1,"b":1},{"c":2,"a":1},3),["c","a","b"])
        class Provider:
            version="one"
            calls=0
            def encode(self,text,query):
                if not query:
                    self.calls+=1
                return [1,0] if query or text=="banana" else [0,1]
        self.engine.provider=p=Provider()
        self.add("a","apple")
        self.add("b","banana")
        self.assertEqual(self.ask("apple")["stats"]["direct"],[("b",1),("a",1)])
        self.ask("apple")
        self.ask("apple")
        self.assertEqual(p.calls,16)
        p.version="two"
        self.ask("apple")
        self.assertGreater(p.calls,16)
        p.encode=lambda *args: [float("nan")]
        r=self.ask("apple")
        self.assertEqual(r["stats"]["vector"],"failed")
        self.assertEqual(r["stats"]["direct"],[("a",1)])


if __name__=="__main__":
    unittest.main()
