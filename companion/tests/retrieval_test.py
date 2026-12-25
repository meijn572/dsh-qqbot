import json
import math
import os
from pathlib import Path
import sys
import tempfile
from threading import Event, current_thread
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
        self.engine.provider = None
        self.addCleanup(self.core.close)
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

    def warm(self):
        self.engine.snapshot()
        w=self.engine.warm
        with w.cv:
            self.assertTrue(w.cv.wait_for(lambda:not w.pending,timeout=4))
            self.assertFalse(w.failed)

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
        self.warm()
        first=self.ask("lateword")
        self.assertEqual(first["stats"]["through"],14)
        self.assertNotIn("lateword",first["text"])
        self.engine.provider=None
        second=self.ask("lateword")
        self.assertEqual(second["stats"]["through"],15)
        self.assertEqual(second["stats"]["direct"],[("late",1)])
        self.assertEqual(messages(second),["lateword"])

    def test_limits(self):
        self.add("a","needle",[[self.ids[1],self.ids[4],self.ids[7]]])
        self.add("b","needle",[[self.ids[1],self.ids[8]]])
        self.add("c","parent")
        self.edge("c","a")
        full=self.ask("needle 正文")
        limited=self.ask("needle 正文",candidate_limit=2)
        self.assertEqual(messages(limited),self.text[:2])
        for k in ("direct","hits","graph"):
            self.assertEqual(full["stats"][k],limited["stats"][k])
        self.assertEqual([limited["stats"][k] for k in ("raw","unique","cut")],[8,7,5])
        links=packet(limited)["出处"]
        self.assertEqual([row[1] for row in links],["部分","部分"])
        self.assertEqual(links[0][2],links[1][2])
        for name in ("candidate_limit","token_cap"):
            zero=self.ask("needle 正文",**{name:0})
            self.assertFalse(messages(zero))
            for key in ("记忆","线索","关系"):
                self.assertEqual(packet(full)[key],packet(zero)[key])
            for bad in (-1,1.2,None,True,"1"):
                with self.assertRaises(ValueError):
                    self.ask("needle",**{name:bad})
        self.assertEqual(self.ask("needle 正文",candidate_limit=2,ratio=.25)["stats"]["ratioBudget"],
                         limited["stats"]["candidateDelta"]/4)

    def test_cap(self):
        self.add("a","alpha",[self.ids])
        first=self.ask("alpha",candidate_limit=1)
        cost=first["stats"]["deliveredTokens"]
        self.assertGreater(cost,len(self.text[0]))
        for ratio in (.25,.5,1):
            self.assertFalse(messages(self.ask("alpha",ratio=ratio,token_cap=cost-1)))
            r=self.ask("alpha",ratio=ratio,token_cap=cost)
            self.assertEqual(messages(r),self.text[:1])
            self.assertEqual(r["stats"]["deliveredTokens"],cost)
        follow=self.ask("alpha",r["receipt"])
        self.assertEqual(messages(follow),self.text[1:])
        self.assertIn("承接",follow["text"])
        with self.db:
            self.core.memory.record("twin","session","user",self.text[0],[],30000,30,0)
        self.add("t","twins",[[self.ids[0],"twin"]])
        self.assertEqual(messages(self.ask("twins",candidate_limit=2)),[self.text[0]]*2)
        self.assertEqual(messages(self.ask("twins",candidate_limit=1)),self.text[:1])

    def test_background(self):
        blocked,release=Event(),Event()
        self.addCleanup(release.set)
        main=current_thread()
        class Provider:
            version="v1"
            calls=[]
            def encode(self,text,query):
                self.calls.append((text,query,current_thread() is main))
                if text=="apple" and not query:
                    blocked.set()
                    if not release.wait(4):
                        raise RuntimeError()
                return [1,0] if query or text=="banana" else [0,1]
        self.add("a","banana")
        self.add("b","apple")
        self.engine.provider=p=Provider()
        self.engine.snapshot()
        self.assertTrue(blocked.wait(2))
        r=self.ask("apple")["stats"]
        self.assertEqual((r["vector"],r["readyCount"],r["pendingCount"]),("warming",1,15))
        self.assertEqual(r["direct"],[("a",1),("b",1)])
        self.assertEqual(messages(self.ask("正文",e=1)),self.text[:1])
        self.assertFalse(release.is_set())
        release.set()
        self.warm()
        self.assertEqual(self.ask("apple")["stats"]["vector"],"ready")
        for q in ("😂","？！","   "):
            self.assertFalse(self.ask(q)["text"])
        self.assertTrue(all(query==foreground and text.strip() not in ("😂","？！","")
                            for text,query,foreground in p.calls))
        with self.db:
            self.c._update("b",1,"applepie","test",[],[])
            self.db.execute("UPDATE node SET deleted=1 WHERE id='a'")
            self.c._touch()
            self.core.memory.record("new","session","user","fruit",[],30000,30,0)
        self.warm()
        self.assertEqual(sum(not query for _,query,_ in p.calls),18)
        w=self.engine.warm
        self.assertEqual(set(w.ready),{("b",2),"new",*self.ids})
        self.core.close()
        self.assertFalse(w.thread.is_alive())

    def test_inflight_replacement(self):
        blocked,release=Event(),Event()
        self.addCleanup(release.set)
        class Slow:
            version="one"
            def encode(self,text,query):
                if self.version=="one":
                    blocked.set()
                    if not release.wait(4):
                        raise RuntimeError()
                    return [1,0]
                return [0,1]
        self.add("a","old")
        self.engine.provider=p=Slow()
        self.engine.snapshot()
        self.assertTrue(blocked.wait(2))
        p.version="two"
        with self.db:
            self.c._update("a",1,"new","test",[],[])
        r=self.ask("new")["stats"]
        self.assertEqual((r["vectorVersion"],r["readyCount"],r["direct"]),("two",0,[("a",2)]))
        release.set()
        self.warm()
        self.assertNotIn(("a",1),self.engine.warm.ready)
        self.assertEqual(set(self.engine.warm.ready.values()),{(0.,1.)})

    @unittest.skipUnless(os.getenv("COMPANION_BGE_DIR"),"optional offline BGE")
    def test_local_bge(self):
        from local_bge import LocalBGE
        self.engine.provider=LocalBGE(os.environ["COMPANION_BGE_DIR"])
        docs=["猫咪喜欢吃鱼","火车站附近有公交车","烤蛋糕要准备鸡蛋和面粉"]
        for i,text in enumerate(docs):
            self.add(str(i),text)
            with self.db:
                self.core.memory.record(str(i),"session","user",text,[],30000+i,30+i,0)
        self.engine.snapshot()
        w=self.engine.warm
        with w.cv:
            self.assertTrue(w.cv.wait_for(lambda:not w.pending,timeout=30))
            self.assertEqual(len(w.ready),20)
            for v in w.ready.values():
                self.assertEqual(len(v),512)
                self.assertAlmostEqual(math.hypot(*v),1)
        for i,q in enumerate(["小猫爱吃什么","坐列车去哪里上车","烘焙甜点需要哪些食材"]):
            r=self.ask(q)["stats"]
            self.assertEqual((r["vector"],r["hits"][0],r["direct"][0]),("ready",str(i),(str(i),1)))

    def test_provider_failure(self):
        class Broken:
            version="bad"
            count=0
            def encode(self,text,query):
                self.count+=1
                if self.count>=self.stop:
                    raise RuntimeError(text)
                return [1]
        for stop in (1,3):
            self.engine.provider=p=Broken()
            p.stop=stop
            self.engine.snapshot()
            w=self.engine.warm
            with w.cv:
                self.assertTrue(w.cv.wait_for(lambda:w.failed,timeout=2))
            r=self.ask("正文",e=1)
            self.assertEqual(messages(r),self.text[:1])
            self.assertEqual(r["stats"]["vector"],"failed")
            self.assertEqual(p.count,stop)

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
        self.warm()
        self.assertEqual(self.ask("apple")["stats"]["direct"],[("b",1),("a",1)])
        self.ask("apple")
        self.ask("apple")
        self.assertEqual(p.calls,16)
        p.version="two"
        self.warm()
        self.ask("apple")
        self.assertGreater(p.calls,16)
        p.encode=lambda *args: [float("nan")]
        r=self.ask("apple")
        self.assertEqual(r["stats"]["vector"],"failed")
        self.assertEqual(r["stats"]["direct"],[("a",1)])


if __name__=="__main__":
    unittest.main()
