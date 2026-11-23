"""同一段素材跑三次，看条数是稳定还是随机。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import llm as llm_mod  # noqa: E402
from extractor import Extractor  # noqa: E402
from memory_core import MemoryStore  # noqa: E402

DB = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"
IDS = [2089, 2090, 2096, 2095, 2097, 2098]
NARRATION = ("心里", "没问出口", "搁着")


def main() -> None:
    store = MemoryStore(DB)
    marks = ",".join("?" for _ in IDS)
    rows = [
        {"id": int(r["id"]), "tier": "L0", "text": str(r["text"]),
         "ts": float(r["ts"] or 0)}
        for r in store.conn.execute(
            f"SELECT id,text,ts FROM memory WHERE id IN ({marks}) ORDER BY id", IDS
        ).fetchall()
    ]
    client = llm_mod.LLM(
        base_url=os.environ.get("CMEM_LLM_BASE", ""),
        api_key=os.environ.get("CMEM_LLM_KEY", ""),
        model=os.environ.get("CMEM_LLM_MODEL", ""),
    )
    ex = Extractor(client, store)
    for i in range(3):
        facts = ex._extract("", "", source_rows=rows) or []
        bad = [
            f for f in facts
            if any(w in str(f.get("text")) for w in NARRATION)
        ]
        print(f"第 {i + 1} 次：{len(facts)} 条，旁白 {len(bad)} 处")
        for f in facts:
            print("   ·", str(f.get("text"))[:90])
        print()
    store.close()


if __name__ == "__main__":
    main()
