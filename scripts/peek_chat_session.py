import asyncio
import os
import sys

sys.path.insert(0, r"D:\QQBot\dshbot")
os.environ.setdefault("DSH_HOME", r"C:\Users\12152\.dsh-qqbot")
import bridge  # noqa: E402


async def main():
    dsh = bridge.Dsh()
    try:
        ck = bridge.OWNER_CHAT_KEY
        e = bridge.state_entry(ck)
        sid = e["sid"]
        ph = await bridge.persona_fingerprint()
        used, win = await bridge._pressure_info(dsh, sid)
        proj = await dsh.projections(sid)
        print("chat_key", ck)
        print("sid", sid)
        print("state_ph", e.get("ph"), "now_ph", ph, "same" if e.get("ph") == ph else "DIFF")
        print("turns", ((proj.get("values") or {}).get("sessionStats") or {}).get("turns"))
        print("pressure", used, "/", win, f"{used / win * 100:.1f}%" if win else "")
    finally:
        await dsh.http.close()


asyncio.run(main())
