import unittest
from companion.experiments.retrieval_024.sources import Archive, Event, Ref, Revision, Key
from companion.experiments.retrieval_024.search import Search
from companion.experiments.retrieval_024.delivery import encode
from companion.experiments.retrieval_028.delivery import Frozen, OnDemand


def make(hits=("other",)):
    a,b,c = (Key(k,3) for k in ("alpha","beta","gamma"))
    def ref(l,r):
        return Ref("hidden","private","private",l,r)
    db = Archive({"private":Event("hidden",0,0,"user",2000,"甲乙丙丁戊己庚辛"),
                  "other":Event("hidden",1,0,"assistant",2200,"第一段另外的完整正文")},
                 {a:Revision("桥面",(ref(0,3),ref(7,8))),
                  b:Revision("路灯",(ref(2,5),)),
                  c:Revision("山路",(ref(5,7),))},
                 {k.node:3 for k in (a,b,c)},[("alpha","gamma")])
    return Frozen(db,Search(db).walk([a,b]),hits,len,3,"t")


def lines(packet):
    return [r[2] for _,_,rows in packet.get("对话",[]) for r in rows]


class Budget(unittest.TestCase):
    def setUp(self):
        self.f = make()
        self.c = OnDemand(self.f,"t")
        self.start = self.c.initial()
        self.keys = list(self.c.handles)

    def test_prefix(self):
        frames = dict(self.f.curve())
        self.assertEqual(list(frames),[0,25,50,75,100])
        self.assertEqual(frames[100],self.f.full)
        self.assertEqual(lines(frames[0].packet),[])
        for p,f in frames.items():
            self.assertLessEqual(100*(f.tokens-frames[0].tokens),p*(frames[100].tokens-frames[0].tokens))
            for key,value in frames[0].packet.items():
                self.assertEqual(f.packet[key],value)
        self.assertEqual(lines(frames[100].packet),["甲乙丙丁戊","辛","第一段另外的完整正文"])

    def test_event_overrides_partial(self):
        f = make(("private","private"))
        self.assertEqual(lines(f.full.packet),["甲乙丙丁戊己庚辛"])

    def test_no_leaks(self):
        self.assertEqual(len(self.keys),3)
        self.assertIn("山路",encode(self.start.packet))
        self.assertNotIn("第一段另外的完整正文",encode(self.start.packet))
        for p in [self.start.packet,self.f.full.packet,self.c.expand(self.keys)[1].packet]:
            for word in ("hidden","private","alpha","gamma","offset","revision","score"):
                self.assertNotIn(word,encode(p))

    def test_batch(self):
        request,p = self.c.expand(self.keys*2)
        self.assertEqual(request,len(encode({"expand":self.keys*2})))
        self.assertEqual(p.tokens,len(encode(p.packet)))
        self.assertEqual(lines(p.packet),lines(self.f.full.packet))
        self.assertEqual(p.after.coverage,self.f.full.coverage)
        self.c.delivered(p)
        self.assertFalse(lines(self.c.expand(self.keys)[1].packet))

    def test_incremental(self):
        _,p = self.c.expand(self.keys[:1])
        self.assertEqual(lines(p.packet),["甲乙丙","辛"])
        self.assertEqual(self.c.expand(self.keys[:1])[1].packet,p.packet)
        self.c.delivered(p)
        _,q = self.c.expand(self.keys[1:2])
        self.assertEqual(lines(q.packet),["丁戊"])
        self.assertIn("承接",encode(q.packet))
        self.c.delivered(q)
        self.assertFalse(lines(self.c.expand(self.keys[:2])[1].packet))

    def test_invalid_atomic(self):
        with self.assertRaises(KeyError):
            self.c.expand(self.keys+["invalid"])
        with self.assertRaises(ValueError):
            self.c.expand([])
        self.assertFalse(self.c.ctx.visible.coverage)

    def test_reset(self):
        _,p = self.c.expand(self.keys)
        self.c.reset()
        self.c.initial()
        with self.assertRaises(KeyError):
            self.c.expand(self.keys)
        with self.assertRaises(ValueError):
            self.c.delivered(p)
        self.assertEqual(self.c.expand(list(self.c.handles))[1].after.coverage,self.f.full.coverage)
