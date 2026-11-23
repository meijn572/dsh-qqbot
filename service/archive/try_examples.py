"""新示例回归：三段真实素材，看形态对不对。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import llm as llm_mod  # noqa: E402
from extractor import Extractor  # noqa: E402
from memory_core import MemoryStore  # noqa: E402

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"

CASES = [
    ("甲 兔女郎六条", [2089, 2090, 2096, 2095, 2097, 2098]),
    ("乙 做动作三条", [1876, 1877, 1878]),
    ("丙 单条（揉头铁盆）", [1998]),
    ("丁 她自己的事", [1816, 1817]),
]


def main() -> None:
    store = MemoryStore(DB)
    client = llm_mod.LLM(
        base_url=os.environ.get("CMEM_LLM_BASE", ""),
        api_key=os.environ.get("CMEM_LLM_KEY", ""),
        model=os.environ.get("CMEM_LLM_MODEL", ""),
    )
    ex = Extractor(client, store)

    for name, ids in CASES:
        marks = ",".join("?" for _ in ids)
        rows = [
            {"id": int(r["id"]), "tier": "L0", "text": str(r["text"]),
             "ts": float(r["ts"] or 0)}
            for r in store.conn.execute(
                f"SELECT id,text,ts FROM memory WHERE id IN ({marks}) ORDER BY id", ids
            ).fetchall()
        ]
        if not rows:
            print(f"\n=== {name}: 找不到来源")
            continue
        facts = ex._extract("", "", source_rows=rows) or []
        print(f"\n=== {name}  →  {len(facts)} 条")
        for f in facts:
            print("  ·", str(f.get("text")))
    store.close()


if __name__ == "__main__":
    main()
