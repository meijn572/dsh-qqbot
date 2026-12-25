"""Small, public, synthetic replay. No network, provider or database is required."""
import argparse
from pathlib import Path

from ..retrieval_024.demo import example, token_meter
from ..retrieval_024.delivery import encode
from ..retrieval_024.search import Search
from .loop import Input, Loop


def play(loop, inputs, method, *, n=3, e=3, graph=2, resets=()):
    """inputs contains (public utterance, simulated completed response frame) pairs.

    Only yield model-side retrieval content and local counters. Do not publish
    the iterator output if running with real data.
    """
    for index,(utterance,output) in enumerate(inputs):
        if index in resets:
            loop.reset()
        t = loop.start(Input("user",utterance,str(index)),method,n,e,graph)
        before = t.plan.before
        # In this replay the frame is delivered exactly as produced.
        loop.delivered(t)
        answer,status = loop.finish(t,output)
        yield dict(
            frame=t.plan.packet,answer=answer,units=t.plan.tokens,status=status,
            state_units=loop.meter(t.state_frame or ""),
            metadata_units=loop.meter(output)-loop.meter(encode({"reply":answer})),
            searches_per_channel=len(t.rankings),retrieval_ms=t.retrieval_ms,
            repeated_nodes=sum(k in before.nodes for k in t.nodes),
            repeated_events=sum(i in before.coverage for i in t.events),
        )


def curve(factory, inputs, method, budgets, resets=()):
    """Each configuration starts with a clean owner and context."""
    inputs = tuple(inputs)
    for n,e,g in budgets:
        turns = list(play(factory(),inputs,method,n=n,e=e,graph=g,resets=resets))
        yield dict(n=n,e=e,graph=g,units=sum(t["units"] for t in turns),
                   empty=sum(not t["frame"] for t in turns))


def sample():
    focus = dict(state="在回想汛期绕行，青石桥附近那次改道的原因还要核对。",hint="青石桥汛期绕行")
    other = dict(state="转到夜路装备上，想确定临走时该带什么。",hint="夜路装备")
    return [
        ("青石桥",encode(dict(reply="我们上次走过那里。",memory=focus))),
        ("然后呢？",encode(dict(reply="改走了北门。"))),
        ("然后呢？",encode(dict(reply="已经到家。"))),
        ("夜路装备",encode(dict(reply="先看看上回的记录。",memory=other))),
        ("再说回汛期绕行",encode(dict(reply="好。",memory=focus))),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--o200k-cache",type=Path)
    args = parser.parse_args()
    meter = token_meter(args.o200k_cache)
    search = Search(example())
    def new_loop():
        return Loop(search,meter,namespace="p")
    print("o200k_base tokens" if args.o200k_cache else "characters")
    for mode in "ABCD":
        rows = curve(new_loop,sample(),mode,[(1,1,0),(1,1,2),(2,2,2)])
        print(mode,list(rows))
    for row in play(new_loop(),sample(),"C",resets=(2,)):
        print(encode(row))


if __name__=="__main__":
    main()
