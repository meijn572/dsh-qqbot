from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest
from random import Random

from companion.experiments.retrieval_024.sources import (
    Archive, Event, Key, Ref, Revision, merge, overlap, subtract)
from companion.experiments.retrieval_024.search import Search
from companion.experiments.retrieval_024.delivery import originals, pack, expand, encode
from companion.experiments.retrieval_024.benchmark import Trial


def key(n, r=1):
    return Key(n,r)


def raw():
    return {
        "b": Event("x",1,1,"assistant",10,"完整一句！"),
        "c": Event("x",5,0,"user",90,"结尾ABC"),
        "a": Event("x",1,0,"user",75,"前，🌙e\u0301后"),
        "d": Event("y",1,0,"assistant",50,"完整一句！"),
    }


def db():
    versions = {
        key("a"): Revision("历史版", (Ref("x","a","a",0,1),)),
        key("a",2): Revision("当前雨天", (Ref("x","a","c",2,2),Ref("y","d","d")),1),
        key("b"): Revision("另一路线", (Ref("x","a","a",1,4),Ref("x","c","c",1,4))),
        key("p"): Revision("上层", (), None, (key("a"),)),
        key("s"): Revision("公共点"*100, (Ref("x","c","c",2,5),)),
        key("x"): Revision("不应出现", (Ref("y","d","d"),)),
    }
    return Archive(raw(),versions,{"a":2,"b":1,"p":1,"s":1},
                   [("p","a"),("p","b"),("a","s"),("b","s"),("s","a"),("x","b")])


class Sources(unittest.TestCase):
    def test_ranges_and_sequence(self):
        a = db()
        p, _ = originals(a,[key("a",2)])
        self.assertEqual([x[:6] for x in p["messages"]], [
            ["a","x","user",75,1,0],["b","x","assistant",10,1,1],
            ["c","x","user",90,5,0],["d","y","assistant",50,1,0]])
        self.assertEqual([x[6][0][2] for x in p["messages"]],
                         ["🌙e\u0301后","完整一句！","结尾","完整一句！"])
        self.assertEqual(len(p["refs"][0][2]),2)
        self.assertEqual(a.by_key[key("a")],{"a":((0,1),)})
        self.assertEqual(a.resolve(Ref("x","b","b")),[("b",0,5)])
        self.assertNotIn(key("x"),a.versions)

    def test_reject_invalid_or_changed_sources(self):
        a = db()
        for ref in [Ref("x","b","d"),Ref("x","c","a"),Ref("x","c","c",3,2),
                    Ref("x","a","a",-1),Ref("x","b","b",0,6),Ref("x","b","b",True)]:
            with self.assertRaises(ValueError):
                a.resolve(ref)
        with self.assertRaises(KeyError):
            a.resolve(Ref("x","a","missing"))
        r = Ref("x","a","c")
        signed = replace(r,digest=a.fingerprint(a.resolve(r)))
        a.resolve(signed)
        for change in ({"b":replace(raw()["b"],text="修改")}, {"new":Event("x",2,0,"user",2,"迟到")}):
            with self.assertRaises(ValueError):
                Archive({**raw(),**change},{},{}).resolve(signed)
        with self.assertRaises(ValueError):
            Archive({**raw(),"z":raw()["b"]},{},{})

    def test_exact_overlap(self):
        a = db().by_key
        pair = overlap(a[key("a",2)],a[key("b")])
        self.assertEqual(pair,dict(events=(2,4),text=(3,19),shared_ids=("a","c")))
        self.assertEqual(overlap(a[key("b")],a[key("s")])["events"],(1,2))
        self.assertEqual(overlap(a[key("a",2)],a[key("s")])["events"],(0,4))
        self.assertEqual(overlap(a[key("a")],a[key("s")])["events"],(0,2))
        tiny = {"a":((3,4),)}
        self.assertEqual(overlap(tiny,tiny),dict(events=(1,1),text=(1,1),shared_ids=("a",)))
        self.assertEqual(overlap({},{} )["text"],(0,0))

    def test_overlap_properties(self):
        rng = Random(124)
        for _ in range(300):
            def intervals():
                return merge(tuple(sorted(rng.sample(range(17),2))) for _ in range(rng.randrange(9)))
            def points(rows):
                return {i for l,r in rows for i in range(l,r)}
            a,b = intervals(),intervals()
            x,y = points(a),points(b)
            self.assertEqual(points(subtract(a,b)),x-y)
            self.assertEqual(overlap({"i":a},{"i":b})["text"],(len(x&y),len(x|y)))

    def test_long_gaps_and_provenance(self):
        text = "前"*700+"甲！🍬"+"跳过"*800+"乙，𠮷"+"终"*700
        refs = (Ref("x","a","a",700,702),Ref("x","a","a",701,703),
                Ref("x","a","a",2303,2306))
        a = Archive({"a":replace(raw()["a"],text=text)},
                    {key("one"):Revision("一",refs),key("two"):Revision("二",refs[:1])},
                    {"one":1,"two":1})
        p,cover = originals(a,[key("one"),key("two")])
        self.assertEqual(p["messages"][0][6],[[700,703,"甲！🍬"],[2303,2306,"乙，𠮷"]])
        self.assertEqual([len(r[2]) for r in p["refs"]],[3,1])
        more, _ = originals(a,[],["a"],cover)
        self.assertEqual([(l,r) for l,r,_ in more["messages"][0][6]],[(0,700),(703,2303),(2306,len(text))])
        all_data, _ = originals(a,[key("one"),key("two")],["a","a"])
        self.assertEqual(all_data["messages"][0][6],[[0,len(text),text]])
        self.assertEqual(all_data["event_hits"],["a"])
        self.assertEqual(len(all_data["refs"]),2)

    def test_attachment_only(self):
        e = Event("z",2,0,"user",10,"",({"kind":"file","id":"f"},))
        a = Archive({"a":e},{key("n"):Revision("附件",(Ref("z","a","a"),))},{"n":1})
        first,cover = originals(a,[key("n")])
        self.assertEqual(first["messages"][0][-1],e.attachments)
        self.assertFalse(originals(a,[],["a"],cover)[0]["messages"])
        self.assertEqual(overlap(cover,cover)["events"],(0,1))


class Graph(unittest.TestCase):
    def test_rankings_and_namespaces(self):
        s = Search(db())
        (n,nt),(e,et) = s.query("雨天完整",{key("b"):.7,key("a",2):.2},{"a":.8})
        self.assertEqual(n,[key("b"),key("a",2)])
        self.assertEqual(e,["a","b","d"])
        self.assertEqual(nt[key("a",2)]["vector_rank"],2)
        self.assertEqual(nt[key("a",2)]["bm25_rank"],1)
        self.assertEqual(et["b"]["bm25_rank"],1)
        self.assertIsNone(et["a"]["bm25"])
        with self.assertRaises(ValueError):
            s.query("雨天",{key("a"):1})
        walk = s.walk([])
        self.assertFalse(walk[0].paths)
        self.assertEqual(pack(s.data,walk,e,len)["packet"]["event_hits"],e)

    def test_paths_and_cycles(self):
        s = Search(db())
        a,b = key("a",2),key("b")
        d,metrics = s.walk([a,b])
        self.assertEqual({p.start for p in d.paths[key("s")]},{a,b})
        self.assertIn(b,d.paths)
        self.assertNotIn(b,d.candidates())
        self.assertIn(["up","down"],[[tag for tag,_ in p.steps] for p in d.paths[b]])
        self.assertIn((a,b),metrics)
        self.assertNotIn((a,key("s")),metrics)
        self.assertEqual(metrics[a,b]["events"],(2,4))
        self.assertIn("base",[p.steps[0][0] for p in d.paths[key("a")]])
        self.assertTrue(all(len(p.steps)<=2 and dest!=p.start for dest,ps in d.paths.items() for p in ps))
        self.assertNotIn(key("x"),d.paths)
        self.assertIn(key("a"),s.walk([key("p")])[0].paths)

    def test_direct_intersection_and_graph(self):
        s = Search(db())
        a,b = key("a",2),key("b")
        walk = s.walk([a,b])
        f = pack(s.data,walk,["b"],len,limit=10)
        self.assertEqual([r[:2] for r in f["packet"]["direct"]],[a.wire(),b.wire()])
        self.assertEqual(len(f["packet"]["direct"][1][3]),len(walk[0].paths[b]))
        self.assertEqual(f["packet"]["direct"][0][2],s.data.versions[a].text)
        self.assertEqual(f["packet"]["event_hits"],["b"])
        self.assertEqual(len(f["packet"]["refs"]),2)
        self.assertEqual(len(f["packet"]["messages"]),4)
        self.assertEqual(f["coverage"]["c"],((0,4),))
        item, = [r for r in f["packet"]["graph"] if r[0]=="s"]
        self.assertEqual(item[2],"公共点"*100)
        ext = expand(s.data,[key("s")],f["coverage"],len)
        self.assertEqual(ext["packet"]["messages"][0][6],[[4,5,"C"]])
        self.assertFalse(expand(s.data,[key("s")],ext["coverage"],len)["packet"]["messages"])
        self.assertEqual(expand(s.data,[key("a")],{},len)["coverage"],{"a":((0,1),)})

    def test_limits_and_resume(self):
        s = Search(db())
        small,_ = s.walk([key("a",2)],scans=1)
        self.assertTrue(small.work_truncated and small.next_direction)
        walk = s.walk([key("a",2)])
        self.assertEqual(walk[0].candidates()[:len(small.candidates())],small.candidates())
        price = pack(s.data,walk,[],len,limit=0)["cost"]
        with self.assertRaises(ValueError):
            pack(s.data,walk,[],len,cap=price-1)
        short = pack(s.data,walk,[],len,cap=price)
        self.assertTrue(short["needs_larger_page"])
        seen, offset = [],0
        while offset is not None:
            page = pack(s.data,walk,[],len,offset=offset,limit=1)
            self.assertEqual(page["cost"],len(encode(page["packet"])))
            self.assertEqual("direct" in page["packet"],not offset)
            seen += [row[:2] for row in page["packet"]["graph"]]
            offset = page["next_offset"]
        self.assertEqual(seen,[k.wire()for k in walk[0].candidates()])

    def test_complementary_wording_and_missing_only(self):
        from companion.experiments.retrieval_024.demo import example
        s = Search(example())
        (ns,_),(es,_) = s.query("青石桥")
        self.assertEqual((ns,es),([],["e1"]))
        (ns,_),(es,_) = s.query("汛期绕行")
        self.assertEqual((ns,es),([key("a")],[]))
        plan = pack(s.data,s.walk(ns),es,len)
        self.assertEqual(plan["packet"]["graph"][0][3][-1][-2:],[(1,4),(5,25)])
        more = expand(s.data,[key("b")],plan["coverage"],len)
        self.assertEqual({x[0] for x in more["packet"]["messages"]},{"e3","e4"})
        self.assertNotIn("改走北门",encode(more["packet"]))

    def test_dense_sources(self):
        snap = Archive(raw(),{key(str(i)):Revision("item",(Ref("x","b","b"),))
                              for i in range(1000)},{str(i):1 for i in range(1000)})
        s = Search(snap)
        d,metrics = s.walk([key("0"),key("1")],scans=8)
        self.assertEqual(d.scanned,8)
        self.assertTrue(d.work_truncated)
        self.assertEqual({k.node for k,_ in metrics},{"0","1"})
        self.assertTrue(all(x["events"]==(1,1) for x in metrics.values()))

    def test_counterfactual(self):
        s = Search(db())
        t = Trial(s,*s.query("",{k:i for i,k in enumerate(s.data.visible.values())}),len,{}, {})
        for cap in (0,500,10000):
            row = t.paired(2,0,cap)
            self.assertTrue(all(row[k][0]<=cap for k in ("direct","graph","capped_direct","capped_graph")))


class Native(unittest.TestCase):
    def test_real_schema(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"core"))
        try:
            from store import open_store
            from cognition import Cognition
            from domains import Memory
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"case.db"
            db = open_store(path)
            try:
                m = Memory(db)
                c = Cognition(db,m,"test","secret","")
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    for eid,e in raw().items():
                        m.record(eid,e.conversation,e.role,e.text,[],e.ms,e.seq,e.index)
                    c._new("v1","test",[["a","b","c"],["d"]],[],node_id="n")
                    c._update("n",1,"v2","edit",[["a","c"]],[])
                    c._new("hidden","test",[["d"]],[],node_id="t")
                    db.execute("UPDATE node SET deleted=1 WHERE id='t'")
            finally:
                db.close()
            before = path.read_bytes()
            with self.assertRaises(PermissionError):
                Archive.from_copy(path,"wrong")
            arc = Archive.from_copy(path,"test")
            self.assertEqual(arc.visible,{"n":key("n",2)})
            self.assertEqual(set(arc.by_key[key("n",2)]),{"a","c"})
            old = Archive.from_copy(path,"test",[key("n")])
            self.assertEqual(len(old.versions[key("n")].source_refs),2)
            self.assertEqual(list(old.by_key[key("n")]),["a","b","c","d"])
            self.assertEqual(path.read_bytes(),before)


if __name__=="__main__":
    unittest.main()
