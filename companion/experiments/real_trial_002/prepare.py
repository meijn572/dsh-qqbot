"""Offline REAL-TRIAL-002. Only open files placed in the dedicated inbox."""
import argparse
from contextlib import closing
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core"))
from main import Core
from store import open_store, SCHEMA_VERSION

BASE = "6d14745bc795bc6aa913400e9f521b6105072a9d"
PRIVATE = ROOT / ".state" / "real-trial-002"
FILENAME = re.compile(r"conversations(?:[-_]\d+)?\.json", re.I)
LIMIT = 512 * 1024 * 1024


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def write(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)


def load(path):
    return json.loads(path.read_text("utf-8-sig"))


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def sources(inbox):
    files = [p for p in inbox.iterdir() if p.is_file() and
             (p.suffix.lower() == ".zip" or FILENAME.fullmatch(p.name))]
    check(files and all(not p.is_symlink() for p in files), "Missing export or linked input")
    if any(p.suffix.lower() == ".zip" for p in files):
        check(len(files) == 1, "Use one ZIP or JSON shards, never both")
        with zipfile.ZipFile(files[0]) as z:
            parts = [p for p in z.infolist() if FILENAME.fullmatch(Path(p.filename).name)]
            check(parts and sum(p.file_size for p in parts) <= LIMIT, "Unsupported archive or size")
            for p in parts:
                yield z.read(p)
    else:
        check(sum(p.stat().st_size for p in files) <= LIMIT, "Export too large")
        for p in sorted(files):
            yield p.read_bytes()


def ms(t):
    check(type(t) in (int, float) and 0 < t < 100_000_000_000, "Missing or invalid timestamp")
    return int(Decimal(str(t)) * 1000)


def identity(c):
    return c.get("conversation_id") or c.get("id")


def read_export(inbox):
    result = {}
    for data in sources(inbox):
        block = json.loads(data.decode("utf-8-sig"))
        if isinstance(block, dict):
            block = block.get("conversations")
        check(isinstance(block, list), "Unsupported JSON root")
        for c in block:
            key = identity(c)
            check(isinstance(key, str) and key and key not in result, "Missing or repeated session")
            result[key] = c
    check(result, "Empty export")
    return {f"C{i:05d}": result[k] for i,k in enumerate(sorted(result), 1)}


def path_rows(c):
    tree = c["mapping"]
    key = c["current_node"]
    chain, seen = [], set()
    check(key, "No active branch")
    while key is not None:
        check(key in tree and key not in seen, "Broken conversation path")
        seen.add(key)
        node = tree[key]
        check(node.get("id", key) == key, "Mismatched tree identifier")
        chain.append((key,node.get("message")))
        key = node["parent"]
    rows = []
    for seq,(key,m) in enumerate(reversed(chain),1):
        if not m:
            continue
        role = m["author"]["role"]
        meta = m.get("metadata") or {}
        if role not in ("user","assistant") or meta.get("is_visually_hidden_from_conversation"):
            continue
        if m.get("recipient") not in (None,"all") or meta.get("is_user_system_message"):
            continue
        content = m["content"]
        kind = content.get("content_type")
        if kind in ("thoughts","reasoning_recap","model_editable_context","user_editable_context","code"):
            continue
        parts = content.get("parts",[])
        check(kind in ("text","multimodal_text") and isinstance(parts,list) and
              all(isinstance(p,str) for p in parts) and not meta.get("attachments"),
              "Select a plain text conversation")
        text = "".join(parts)
        if not text.strip():
            continue
        mid = m.get("id") or key
        check(isinstance(mid,str) and mid, "Missing message identity")
        stamp = ms(m.get("create_time"))
        updated = m.get("update_time")
        rows.append(dict(mid=mid, role=role, text=text, time=stamp, seq=seq,
                         last=max(stamp,ms(updated)) if updated is not None else stamp))
    check(rows and len({r["mid"] for r in rows}) == len(rows), "Empty or ambiguous conversation")
    return rows


def catalog(data):
    out = {}
    for code,c in data.items():
        try:
            rows = path_rows(c)
            users = [r for r in rows if r["role"]=="user"]
            out[code] = dict(start=rows[0]["time"], users=len(users),
                             opening=users[0]["text"][:100] if users else "")
        except (KeyError,ValueError,TypeError,AttributeError):
            out[code] = {"unavailable":True}
    return out


def split(data, test, histories, turns):
    check(1 <= turns <= 10 and histories and len(set(histories)) == len(histories)
          and test not in histories, "Invalid selection")
    c = data[test]
    rows = path_rows(c)
    cutoff = min(ms(c["create_time"]), min(r["time"] for r in rows))
    blocked = set(c["mapping"])
    for node in c["mapping"].values():
        blocked.add((node.get("message") or {}).get("id"))
    chosen, seen = [], set()
    for code in histories:
        h = data[code]
        check(ms(h["create_time"]) < cutoff, "Session starts after cutoff")
        for row in path_rows(h):
            if row["last"] >= cutoff:
                break
            check(row["mid"] not in blocked and row["mid"] not in seen, "Shared branch or repeated message")
            seen.add(row["mid"])
            chosen.append(dict(row,session=identity(h),code=code))
        check(chosen and chosen[-1]["code"]==code, "Empty pre-cutoff selection")
    questions, answers = [], []
    for row in rows:
        if row["role"]=="user":
            if len(questions)==turns:
                break
            check(not answers or answers[-1], "Missing historical answer")
            questions.append(row)
            answers.append([])
        else:
            check(answers, "Holdout starts with assistant")
            answers[-1].append(row)
    check(len(questions)==turns and all(answers), "Choose a shorter complete prefix")
    return chosen,questions,answers,cutoff


def freeze(root, data, test, histories, turns):
    history,questions,answers,cutoff = split(data,test,histories,turns)
    path = root/"split"
    path.mkdir()
    for name,rows in [("history",history),("questions",questions),("reference",answers)]:
        write(path/(name+".json"),rows)
    write(path/"manifest.json", dict(base=BASE,cutoff=cutoff,test=test,session=identity(data[test]),
          history=histories,turns=turns,sha256={p.name:digest(p) for p in path.glob("*.json")},
          settings=dict(N=3,E=3,G=3,ratio=.25,K=32,cap=4096,model="GPT-6.2 Sol",effort="low")))
    return len(history)


def seed(core, history, plan):
    by_code = {}
    for r in history:
        code = r["code"]
        conv = "export:"+r["session"]
        entries = by_code.setdefault(code,[])
        entries.append(dict(event_id="export:"+r["mid"],conversation=conv,role=r["role"],
                            text=r["text"],attachments=[],occurred_at_ms=r["time"],
                            source_seq=r["seq"],source_index=0))
    for entries in by_code.values():
        conv = entries[0]["conversation"]
        core.open_session("companion",conv)
        core.capture("companion",conv,entries,entries[-1]["source_seq"])
    caller = core.caller("companion",conv,1)
    nodes = {}
    for item in plan["nodes"]:
        check(item["key"] not in nodes and item["ranges"], "Duplicate key or missing evidence")
        segments,expected = [],[]
        for code,first,last in item["ranges"]:
            entries = by_code[code]
            check(type(first)==type(last)==int and 1<=first<=last<=len(entries) and last-first<=20,
                  "Invalid evidence range")
            ids = [r["event_id"] for r in entries[first-1:last]]
            view = core.memory.read(caller, ids[0], after=len(ids)-1)
            check([m["event_id"] for m in view["messages"]]==ids, "Split long evidence into smaller ranges")
            segments.append(dict(view=view["view"],first=ids[0],last=ids[-1]))
            expected.append(ids)
        made = core.cognition.create(caller,item["text"],segments)
        check(made["evidence"]==expected, "Evidence mismatch")
        nodes[item["key"]] = made["node_id"]
    for a,b in plan["edges"]:
        expected = [dict(node_id=nodes[k],revision=1) for k in (a,b)]
        result = core.graph.link(nodes[a],nodes[b],core.graph.revision(),expected)
        check(result["inserted"], "Repeated edge")
    return nodes


def build(root):
    part = root/"split"
    manifest = load(part/"manifest.json")
    check(manifest["base"]==BASE and digest(part/"history.json")==manifest["sha256"]["history.json"],
          "History changed")
    rows = load(part/"history.json")
    check(all(r["last"] < manifest["cutoff"] and r["session"] != manifest["session"] for r in rows),
          "Holdout contamination")
    plan = load(root/"nodes.json")
    check(plan["nodes"],"No supported cognition yet")
    dest = root/"initial"
    check(not dest.exists(), "Initial snapshot already frozen")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)/"seed"
        folder.mkdir()
        file = folder/"companion.sqlite3"
        with closing(open_store(file)) as db:
            core = Core(db,"companion","请用中文自然交流。","",None)
            try:
                nodes = seed(core,rows,plan)
                check(SCHEMA_VERSION==db.execute("pragma user_version").fetchone()[0]==10,"Unexpected schema")
                check(db.execute("pragma integrity_check").fetchone()[0]=="ok" and
                      not db.execute("pragma foreign_key_check").fetchall(), "Invalid database")
                check(db.execute("select count(*) from dialogue").fetchone()[0]==len(rows),"Wrong event count")
            finally:
                core.close()
        write(folder/"seed.json",dict(events=len(rows),nodes=nodes,edges=len(plan["edges"]),
              db=digest(file),plan=digest(root/"nodes.json"),split=digest(part/"manifest.json")))
        folder.rename(dest)
    return {"events":len(rows),"nodes":len(nodes),"edges":len(plan["edges"])}


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="action",required=True)
    sub.add_parser("catalog")
    select = sub.add_parser("freeze")
    select.add_argument("--test",required=True)
    select.add_argument("--history",nargs="+",required=True)
    select.add_argument("--turns",type=int,default=6)
    sub.add_parser("build")
    args = p.parse_args()
    if args.action=="build":
        print(build(PRIVATE))
        return
    data = read_export(PRIVATE/"inbox")
    if args.action=="catalog":
        write(PRIVATE/"catalog.json",catalog(data))
        print("Local catalog created",len(data))
    else:
        check(catalog(data)==load(PRIVATE/"catalog.json"),"Export catalog changed")
        print("Frozen events",freeze(PRIVATE,data,args.test,args.history,args.turns))


if __name__=="__main__":
    try:
        main()
    except (OSError,KeyError,IndexError,TypeError,ValueError,AttributeError,zipfile.BadZipFile,sqlite3.Error) as exc:
        sys.exit("Stopped before replay. Check private inputs and selection. "+type(exc).__name__)
