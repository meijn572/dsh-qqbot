"""验四个复盘的 /task/next：出的题目对不对（不走模型）。

只看三件事：
  一、第一个字是「（」          —— INTERNAL_HEAD 认得出，整轮不进 L0
  二、尾段有没有「原话就在上面」 —— in_main 的措辞
  三、还有没有 read_window      —— 有就说明这个任务没改干净
"""
import json
import urllib.request

BASE = "http://127.0.0.1:8081"


def post(path, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


for task in ("profile", "relationship", "style", "review"):
    out = post("/task/next", {"name": task, "force": True})
    if out.get("skipped"):
        print(f"{task:<13} skipped={out['skipped']}")
        continue
    p = str(out.get("prompt") or "")
    print(f"{task:<13} ok={out.get('ok')} 字数={len(p)} "
          f"首字={p[:4]!r} 原话就在上面={'原话就在上面' in p} "
          f"read_window={'read_window' in p} expect={out.get('expect')}")
