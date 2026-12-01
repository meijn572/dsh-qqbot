"""把一个会话最近的记录摊开，看一轮里到底发生了什么。"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bridge  # noqa: E402

SID = sys.argv[1] if len(sys.argv) > 1 else ""


async def main():
    dsh = bridge.Dsh()
    try:
        proj = await dsh.projections(SID)
        as_of = int(proj.get("asOfSeq") or 0)
        recs = await dsh.page(SID, as_of)
        for rec in recs:
            ev = (rec or {}).get("event") or {}
            typ = ev.get("type")
            data = ev.get("data") or {}
            brief = json.dumps(data, ensure_ascii=False)
            if len(brief) > 700:
                brief = brief[:700] + "…"
            print(f"[{ev.get('seq')}] {typ}: {brief}")
    finally:
        await dsh.http.close()


asyncio.run(main())
