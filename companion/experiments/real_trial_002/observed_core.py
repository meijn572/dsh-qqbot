"""Trial-only entry for startHost(coreEntry=...). No change to Core ranking or storage."""
from pathlib import Path
import json
import os
import sys
from threading import Thread
from time import monotonic

start = monotonic()
model = Path(os.environ["COMPANION_BGE_DIR"]).resolve(strict=True)
# The existing offline test installation keeps its Python dependencies here.
# DSH intentionally drops inherited PYTHONPATH.
if (model/"deps").is_dir():
    sys.path.append(str(model/"deps"))
os.environ["OPENBLAS_NUM_THREADS"]="1"
# Load native extensions before the Windows main thread blocks on RPC stdin.
import numpy
import tokenizers
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"core"))
import main
from local_bge import LocalBGE

directory = Path(next(a.split("=",1)[1] for a in sys.argv if a.startswith("--database="))).parent
serve = main.serve


def observe(core):
    warm = core.recall.warm

    def watch():
        with warm.cv:
            warm.cv.wait_for(lambda: warm.failed or warm.closed or not warm.pending,timeout=900)
            ok = (not warm.failed and not warm.closed and not warm.pending and
                  bool(warm.ready) and warm.version==LocalBGE.version)
            status = dict(vector="ready" if ok else "blocked",readyCount=len(warm.ready),
                          pendingCount=len(warm.pending),vectorVersion=warm.version,
                          seconds=monotonic()-start,pid=os.getpid())
        temp = directory/"vector.tmp"
        temp.write_text(json.dumps(status),encoding="utf8")
        temp.replace(directory/"vector.json")

    Thread(target=watch,daemon=True).start()
    automatic = core.recall.plan

    def trace(*args,**kwargs):
        then = monotonic()
        result = automatic(*args,**kwargs)
        with (directory/"plans.jsonl").open("a",encoding="utf8") as f:
            print(json.dumps(dict(seconds=monotonic()-then,stats=result["stats"],frame=result["text"]),
                             ensure_ascii=False),file=f)
        return result

    core.recall.plan = trace
    serve(core)


main.serve = observe
main.main()
