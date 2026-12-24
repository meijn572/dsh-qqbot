"""Run offline from a pre-authorized, local JSON export or a synthetic example."""
import argparse
from collections import Counter
import json
from pathlib import Path

from benchmark import evaluate
from prototype import Key, Snapshot, Version


def example():
    return dict(
        nodes=[
            ["a", 1, "雨夜步行路线", [["u","r"]], None, []],
            ["b", 1, "河岸旧桥", [], None, []],
            ["c", 1, "那晚桥面在施工", [["r"]], None, []],
            ["p", 1, "散步安排", [], None, []],
        ],
        heads={"a":1,"b":1,"c":1,"p":1},
        edges=[["p","a"],["p","b"],["b","c"]],
        events={"u":{"text":"走河边吗？"}, "r":{"text":"旧桥在修，沿街走。"}},
        # Fixture scores exercise the interface, not any measured model.
        queries=[dict(text="雨夜走哪条路", scores=[["a",1,.8],["b",1,.7],["p",1,.6],["c",1,.1]],
                      marks=[["c",1,"reason","施工"]])],
    )


def trials(dataset, meter, method, sweep=False):
    versions = {Key(n,r): Version(body, tuple(map(tuple, groups)), base,
                                  tuple(Key(*ref) for ref in refs))
                for n,r,body,groups,base,refs in dataset["nodes"]}
    snapshot = Snapshot(versions, dataset["heads"], dataset["edges"], dataset["events"],
                        [Key(*ref) for ref in dataset.get("selected", [])])
    for q in dataset["queries"]:
        scores = {Key(n,r):v for n,r,v in q["scores"]}
        marks = {}
        for n,r,f,marker in q.get("marks", []):
            key = Key(n,r)
            if marker and marker not in versions[key].text:
                raise ValueError("fact marker missing in source")
            marks.setdefault(key, []).append((f,marker))
        yield from evaluate(snapshot, q["text"], scores, marks, meter, method, sweep)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="local JSON in the example format")
    parser.add_argument("--sweep", action="store_true", help="also compare larger K and preview budgets")
    parser.add_argument("--method", choices=["alternate","rrf"], default="alternate")
    parser.add_argument("--o200k-cache", type=Path, help="existing local tiktoken cache directory")
    parser.add_argument("--details", type=Path, help="new private JSONL file, never commit")
    args = parser.parse_args()
    if args.input:
        data = json.loads(args.input.read_text(encoding="utf-8"))
    else:
        data = example()
    meter, unit = len, "characters"
    if args.o200k_cache:
        import hashlib
        import os
        import tiktoken
        vocab = args.o200k_cache / "fb374d419588a4632f3f557e76b4b70aebbca790"
        digest = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
        if not vocab.is_file() or hashlib.sha256(vocab.read_bytes()).hexdigest() != digest:
            parser.error("missing or invalid local o200k_base file")
        os.environ["TIKTOKEN_CACHE_DIR"] = str(args.o200k_cache.resolve())
        encoding = tiktoken.get_encoding("o200k_base")
        def count_tokens(text):
            return len(encoding.encode_ordinary(text))
        meter, unit = count_tokens, "o200k_base tokens"
    print("Unit:", unit, "Input:", "local" if args.input else "synthetic")
    totals = {}
    output = args.details.open("x", encoding="utf-8") if args.details else None
    try:
        for index, row in enumerate(trials(data, meter, args.method, args.sweep)):
            budget = row["plan"]["budget"]
            key = (row["k"],row["variant"],budget["graph_limit"],budget["graph_tokens"],row["preview"])
            stats = totals.setdefault(key,Counter())
            stats.update(direct=len(row["base"]), graph_only=row["unique"],
                         hints=row["graph"]["count"], extra=len(row["graph"]["visible"]),
                         extra_input=row["graph"]["tokens"], paired_graph=len(row["matched_graph"]["visible"]),
                         paired_direct=len(row["matched_direct"]["visible"]))
            if output:
                output.write(json.dumps(dict(index=index, **row), ensure_ascii=False)+"\n")
    finally:
        if output:
            output.close()
    for key, stats in totals.items():
        print(*key, dict(stats))


if __name__ == "__main__":
    main()
