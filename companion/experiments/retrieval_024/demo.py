"""Synthetic examples. Run as a module from the repository root. Never downloads."""
import argparse
import hashlib
import os
from pathlib import Path

from .sources import Archive, Event, Key, Ref, Revision
from .search import Search
from .delivery import encode, expand, pack, originals


def token_meter(folder):
    if folder is None:
        return len
    vocab = folder / "fb374d419588a4632f3f557e76b4b70aebbca790"
    expected = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
    if not vocab.is_file() or hashlib.sha256(vocab.read_bytes()).hexdigest()!=expected:
        raise ValueError("expected a verified local o200k_base vocabulary")
    os.environ["TIKTOKEN_CACHE_DIR"] = str(folder.resolve())
    import tiktoken
    encoding = tiktoken.get_encoding("o200k_base")
    return lambda text:len(encoding.encode_ordinary(text))


def example():
    events = {
        "e1":Event("walk",0,0,"user",20,"到青石桥了，水涨了。"),
        "e2":Event("walk",1,0,"assistant",22,"改走北门。"),
        "e3":Event("walk",2,0,"user",24,"已经到家。"),
        "e4":Event("later",0,0,"assistant",85,"请带手电。"),
    }
    versions = {
        Key("a",1):Revision("汛期绕行方案",(Ref("walk","e1","e2"),)),
        Key("b",1):Revision("夜路装备",(Ref("walk","e2","e3"),Ref("later","e4","e4"))),
    }
    return Archive(events,versions,{"a":1,"b":1},[("a","b")])


def sizes(meter):
    middle = "傍晚改走北门，桥面正在检修。"
    prefix, suffix = "沿路记下花期。"*150, "下回再来拍照。"*150
    events = {"long":Event("x",1,0,"user",1,prefix+middle+suffix)}
    for i in range(8):
        events[str(i)] = Event("y",i,0,"user" if i%2==0 else "assistant",
                               10+i,"到了吗？" if i%2==0 else "还差一站。")
    cases = {
        "whole":Ref("x","long","long"),
        "part":Ref("x","long","long",len(prefix),len(prefix)+len(middle)),
        "eight":Ref("y","0","7"),
    }
    for name,ref in cases.items():
        k = Key("a",1)
        db = Archive(events,{k:Revision("出行记录",(ref,))},{"a":1})
        body = originals(db,[k])[0]["messages"]
        text_cost = sum(meter(piece[2]) for r in body for piece in r[6])
        packet = pack(db,Search(db).walk([k]),[],meter)
        yield name,text_cost,packet["cost"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--o200k-cache",type=Path)
    args = parser.parse_args()
    meter = token_meter(args.o200k_cache)
    print("o200k_base tokens" if args.o200k_cache else "characters")
    db = example()
    s = Search(db)
    # Deliberately no vector inputs. These probes exercise complementary wording.
    for q in ["青石桥","汛期绕行"]:
        (nodes,_),(events,_) = s.query(q)
        page = pack(db,s.walk(nodes),events,meter)
        print(q,encode(page["packet"]),page["cost"])
        if page["packet"]["graph"]:
            requested = [Key(*row[:2]) for row in page["packet"]["graph"]]
            ext = expand(db,requested,page["coverage"],meter)
            print(encode(ext["call"]),encode(ext["packet"]),ext["output"],ext["input"])
    for row in sizes(meter):
        print(*row)


if __name__=="__main__":
    main()
