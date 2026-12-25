import unittest

from companion.experiments.retrieval_024.sources import Archive, Event, Ref, Revision, Key
from companion.experiments.retrieval_024.delivery import encode
from companion.experiments.retrieval_024.search import Search
from companion.experiments.retrieval_025.delivery import Context
from companion.experiments.retrieval_025.state import State, Owner, decode
from companion.experiments.retrieval_025.loop import Loop, Input, retrieve


def response(text="好",**meta):
    return encode({"reply":text,"memory":meta})


def history():
    def ref(first,last):
        return Ref("private-room","db"+str(first),"db"+str(last))
    events = {"db"+str(i):Event("private-room",78900+i,0,"user" if i%2 else "assistant",
                               1700000000000+i,"雨夜，第"+str(i)+"句") for i in range(1,15)}
    events["unlinked"] = Event("other-room",0,0,"assistant",1,"午餐面馆")
    return Archive(events,{
        Key("alpha",1):Revision("旧路线",(ref(1,1),)),
        Key("alpha",2):Revision("雨夜车站"*60,(ref(1,12),),1),
        Key("beta",1):Revision("桥面施工"*60,(ref(3,14),)),
        Key("gamma",1):Revision("午餐面馆",(ref(1,12),)),
    },{"alpha":2,"beta":1,"gamma":1},[("alpha","beta")])


a,b,c = Key("alpha",2),Key("beta",1),Key("gamma",1)


def direct(s,ctx,keys,events=()):
    return ctx.plan(s.walk(keys,0,False,False),events,len,0)


def lines(p):
    return [t[2] for _,_,rows in p.packet.get("对话",[]) for t in rows]


class Contract(unittest.TestCase):
    def test_first_keep_patch_switch_resume(self):
        o = Owner()
        start = response(state="讨论雨夜怎么回家，还没选路线",hint="雨夜回家")
        o.complete(o.state,"下雨",start)
        first = o.state
        self.assertEqual(first.revision,1)
        self.assertEqual(o.complete(first,"嗯",'{"reply":"好"}')[1],"unchanged")
        self.assertIs(o.state,first)
        o.complete(first,"桥呢",response(state={"old":"路线","new":"过桥路线"},hint=first.hint))
        self.assertIn("过桥",o.state.semantic_state)
        o.complete(o.state,"午餐",response(state="午餐吃面，之后再说回家"))
        self.assertEqual(o.state.hint,"")
        o.complete(o.state,"说回去的路",start)
        self.assertEqual(o.state.semantic_state,first.semantic_state)
        o.complete(o.state,"清除",response(state=""))
        self.assertEqual(o.state,State(5,"",""))

    def test_conflict(self):
        o = Owner()
        base = o.state
        o.complete(base,"一个窗口",response(state="先更新"))
        text,status = o.complete(base,"另一窗口",response("知道了",state="过期的写入"))
        self.assertEqual((text,status),("知道了","conflict"))
        self.assertEqual(o.state.semantic_state,"先更新")

    def test_fail_closed(self):
        o = Owner()
        invalid = ['{"reply":"ok","memory":','plain [[state:...]]',
                   '{"reply":"ok","reply":"secret"}','null',
                   '{"reply":"ok","memory":{"state":"a","state":"b"}}',
                   response(state="雪",hint="比原文长"),response(state=2),
                   response(state={"old":"x","new":"y"}),response(state="x"*2001),
                   response(hint="背景"),response(extra=True)]
        for raw in invalid:
            with self.assertRaises(ValueError):
                o.complete(o.state,"问",raw)
        self.assertEqual(o.dialogue,[])
        self.assertEqual(o.state,State())
        with self.assertRaises(ValueError):
            decode(response(state={"old":"aa","new":""}),State(1,"aaa"))

    def test_no_l0_metadata_or_marker_collision(self):
        o = Owner()
        answer="原标记示例 [[mood:平静]] [[state:无]] [[wake:无]]"
        raw = response(answer,state="不要进入普通消息的私有内容",hint="短投影")
        reply,_ = o.complete(o.state,"输入",raw)
        self.assertEqual(answer,reply)
        self.assertEqual(o.dialogue,[("user","输入"),("assistant",answer)])


class Retrieval(unittest.TestCase):
    def test_separate_and_joint_queries(self):
        s=Search(history())
        for mode in "ABCD":
            nodes,events,trace,_ = retrieve(s,"午餐面馆","雨夜",mode,3,3)
            expected = {"A":["current"],"B":["joint"],"C":["current","hint"],"D":["current","hint"]}
            self.assertEqual(list(trace),expected[mode])
            if mode!="B":
                self.assertEqual((nodes[0],events[0]),(c,"unlinked"))
            self.assertEqual(len(set(nodes)),len(nodes))
            self.assertEqual(len(set(events)),len(events))
            if mode in "CD":
                self.assertEqual(trace["hint"][0][1][a]["bm25_rank"],1)
                self.assertIn("db1",trace["hint"][1][1])
                self.assertNotIn("db1",trace["current"][1][1])
            for hint in ("",None,"  "):
                self.assertEqual(list(retrieve(s,"雨夜",hint,mode,2,2)[2]),["current"])

    def test_admission_no_extra_request(self):
        class Spy(Search):
            calls=0
            def query(self,*args):
                self.calls+=1
                return super().query(*args)
        s=Spy(history())
        loop=Loop(s,len)
        for kind in ("assistant","tool","review","wake","companion-recall","plugin"):
            self.assertIsNone(loop.start(Input(kind,"雨夜","x")))
        for field in ("admitted","trusted","ordinary"):
            self.assertIsNone(loop.start(Input("user","雨夜","x",**{field:False})))
        self.assertIsNone(loop.start(Input("user","雨夜")))
        self.assertEqual(s.calls,0)
        for i,query in enumerate(["雨夜","雨夜","😂","","好"]):
            msg=Input("user",query,str(i))
            t=loop.start(msg,graph=0)
            if i==1:
                self.assertEqual(t.plan.tokens,0)
            self.assertIn("current",t.rankings)
            self.assertEqual(len(t.rankings["current"]),2)
            loop.delivered(t)
            loop.finish(t,response())
            self.assertIsNone(loop.start(msg))
        self.assertEqual(s.calls,5)

    def test_malformed_completion_and_retry(self):
        loop=Loop(Search(history()),len)
        m=Input("user","雨夜","rpc")
        t=loop.start(m)
        loop.delivered(t)
        with self.assertRaises(ValueError):
            loop.finish(t,'{"reply":"好","memory":{"state":"hidden')
        self.assertFalse(loop.owner.dialogue)
        loop.abandon()
        retry=loop.start(m)
        self.assertEqual(retry.plan.tokens,0)
        loop.delivered(retry)
        loop.finish(retry,response())
        self.assertEqual(loop.owner.dialogue,[("user","雨夜"),("assistant","好")])

    def test_state_only_survives_handoff(self):
        owner=Owner()
        one=Loop(Search(history()),len,owner=owner)
        t=one.start(Input("user","车站","1"))
        one.delivered(t)
        one.finish(t,response(state="正在回想雨夜车站的经历",hint="雨夜车站"))
        two=Loop(one.search,len,owner=owner)
        u=two.start(Input("user","继续","1"),"D")
        self.assertEqual(u.state_frame,owner.state.semantic_state)
        self.assertEqual(list(u.rankings),["current","hint"])
        self.assertTrue(u.plan.tokens)
        self.assertNotEqual(t.plan.after.nodes[a],u.plan.after.nodes[a])
        self.assertNotIn("hint",encode(u.plan.packet))

    def test_prior_hint_and_lifecycle(self):
        loop=Loop(Search(history()),len)
        t=loop.start(Input("user","车站","1"),"C")
        self.assertEqual(list(t.rankings),["current"])
        with self.assertRaises(ValueError):
            loop.finish(t,response())
        loop.delivered(t)
        loop.finish(t,response(state="正商量雨夜怎么回家",hint="雨夜车站"))
        t=loop.start(Input("user","那边呢","2"),"C")
        self.assertIn("hint",t.rankings)
        self.assertIn("回家",t.state_frame)
        loop.abandon()
        retry=loop.start(Input("user","那边呢","2"),"C")
        self.assertEqual(retry.plan.packet,t.plan.packet)
        loop.reset(True)
        with self.assertRaises(ValueError):
            loop.delivered(retry)
        self.assertEqual(loop.start(Input("user","继续","1"),"C").state_frame,t.state_frame)


class Projection(unittest.TestCase):
    def setUp(self):
        self.s=Search(history())
        self.ctx=Context(self.s.data,namespace="t")

    def test_overlap_and_handoff(self):
        first=direct(self.s,self.ctx,[a])
        self.assertEqual(len(lines(first)),12)
        old=first.packet["对话"][0][0]
        handle=first.after.nodes[a]
        self.ctx.accept(first)
        second=direct(self.s,self.ctx,[b])
        self.assertEqual(lines(second),["雨夜，第13句","雨夜，第14句"])
        self.assertIn(["承接",old],second.packet["对话"][0][1])
        self.assertIn(old+"（部分）",second.packet["出处"][0][1])
        self.ctx.accept(second)
        self.assertEqual(direct(self.s,self.ctx,[a,b]).packet,{})
        for _ in ("new","compressed","transferred"):
            self.ctx.reset()
            full=direct(self.s,self.ctx,[b])
            self.assertEqual(len(lines(full)),12)
            self.assertNotEqual(full.packet["对话"][0][0],old)
            with self.assertRaises(KeyError):
                self.ctx.expand([handle],len)
            self.ctx.accept(full)

    def test_multiple_owners(self):
        p=direct(self.s,self.ctx,[a,c],["db1"])
        self.assertEqual(len(lines(p)),12)
        self.assertEqual(len(p.packet["出处"]),2)
        self.assertEqual(p.packet["出处"][0][1],p.packet["出处"][1][1])
        self.ctx.accept(p)
        q=direct(self.s,self.ctx,[],["db1","unlinked"])
        self.assertEqual(lines(q),["午餐面馆"])

    def test_disjoint_and_bridge(self):
        data0={"event":Event("chat",0,0,"user",100,"甲🙂间隔乙！")}
        db=Archive(data0,{
            a:Revision("首句",(Ref("chat","event","event",0,2),)),
            b:Revision("末句",(Ref("chat","event","event",4,6),)),
        },{"alpha":2,"beta":1})
        s=Search(db)
        ctx=Context(db)
        pair=direct(s,ctx,[a,b])
        self.assertEqual(lines(pair),["甲🙂","乙！"])
        self.assertEqual(len(pair.packet["对话"]),2)
        ctx.accept(pair)
        rest=direct(s,ctx,[],["event"])
        self.assertEqual(lines(rest),["间隔"])
        self.assertEqual([kind for kind,_ in rest.packet["对话"][0][1]],["承接","后接"])

    def test_hidden_backend_and_expansion(self):
        walk=self.s.walk([a])
        p=self.ctx.plan(walk,[],len,5)
        text=encode(p.packet)
        for secret in ("private-room","db1","alpha","beta","78900","offset","revision","hash","score"):
            self.assertNotIn(secret,text)
        self.assertIn("桥面施工"*60,text)
        self.assertIn("雨夜车站"*60,text)
        self.assertIn("子",text)
        self.assertEqual(len(lines(p)),12)
        self.ctx.accept(p)
        prior=self.ctx.expand([p.after.nodes[Key("alpha",1)]],len)
        self.assertEqual(lines(prior),[])
        self.assertIn("部分",encode(prior.packet))
        ext=self.ctx.expand([p.after.nodes[b]],len)
        self.assertEqual(len(lines(ext)),2)
        self.ctx.accept(ext)
        self.assertEqual(self.ctx.expand([p.after.nodes[b]],len).packet,{})
        self.assertEqual(self.ctx.plan(walk,[],len,5).packet,{})

    def test_graph_promoted_no_body_repeat(self):
        p=self.ctx.plan(self.s.walk([a]),[],len,6)
        self.ctx.accept(p)
        q=direct(self.s,self.ctx,[b])
        self.assertNotIn("记忆",q.packet)
        self.assertIn("出处",q.packet)
        self.assertEqual(len(lines(q)),2)

    def test_staging_and_budget(self):
        w=self.s.walk([a])
        p=self.ctx.plan(w,[],len,graph_limit=0)
        other=self.ctx.plan(w,[],len,graph_tokens=0)
        self.assertEqual(p.packet,other.packet)
        self.assertEqual(self.ctx.visible.nodes,{})
        costs=[self.ctx.plan(w,[],len,i).tokens for i in range(5)]
        self.assertEqual(costs,sorted(costs))
        self.assertGreater(costs[-1],costs[0])
        with self.assertRaises(ValueError):
            self.ctx.plan(w,[],len,total=p.tokens-1)
        self.ctx.accept(other)
        with self.assertRaises(ValueError):
            self.ctx.accept(p)


if __name__=="__main__":
    unittest.main()
