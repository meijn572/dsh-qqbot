"""subject 拆掉之后，写得进、搜得到、搬得走 —— 用临时库跑，不碰线上。"""
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from memory_core import MemoryInput, MemoryStore  # noqa: E402

SRC = r"C:\Users\12152\.dsh-qqbot\remembers-data\memories.db"


def main() -> None:
    tmp = os.path.join(tempfile.mkdtemp(prefix="cmem-smoke-"), "memories.db")
    shutil.copy2(SRC, tmp)
    store = MemoryStore(tmp)

    now = time.time()
    mid = store.add(MemoryInput(
        text="他喜欢在凌晨改代码，说那时候没人打扰。",
        tier="L1",
        tags=["extracted"],
        ts=now,
        emotion_label="放松",
        emotion_valence=0.4,
        emotion_arousal=0.2,
    ))
    print("add ->", mid)

    row = store.conn.execute("SELECT * FROM memory WHERE id=?", (mid,)).fetchone()
    print("写回字段 ok：",
          row["text"][:10], "|", row["emotion_label"], "|", row["tags"])

    hits = store.search("改代码", tiers=["L1"], min_fused=0.0, log=False)
    print("search ->", [(h.tier, h.text[:14]) for h in hits[:3]])
    assert hits, "新写的记忆搜不到"
    assert not hasattr(hits[0], "subject"), "Hit 上还有 subject"

    listed = store.list_memories(tier="L1", limit=3)["items"]
    print("list_memories ->", len(listed), "条；keys 含 subject:", "subject" in listed[0])

    cands = store.candidates("改代码", top_k=3)
    print("candidates ->", len(cands))
    assert not hasattr(cands[0], "subject")

    before = store.fingerprint()
    records = store.export_records()
    again = MemoryStore(os.path.join(tempfile.mkdtemp(prefix="cmem-smoke2-"), "m.db"))
    again.import_records(records, mode="replace")
    after = again.fingerprint()
    print("export/import 指纹一致:", before["sha256"] == after["sha256"])
    assert before["sha256"] == after["sha256"]

    store.close()
    again.close()
    print("\n全部通过")


if __name__ == "__main__":
    main()
