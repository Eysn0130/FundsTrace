"""Start actual document ingestion on the isolated desktop; keep a cold-reopenable case."""
import json
import re
from pathlib import Path
import secrets
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime as rt
from gateway import Provider
from fixtures import FIRST, SECOND
import library

rt.check_target()
root = rt.ROOT / sys.argv[1]
if not re.fullmatch(r"test[a-z0-9]+", root.name) or root.parent != rt.ROOT:
    raise ValueError("Expected a unique isolated test directory")
keys = rt.read(root / "private.json") if root.exists() else library.seed(root)
owner = library.own(root)
start = time.monotonic()
p = None
model = rt.NINE if "9b" in sys.argv else None


def progress(event, **extra):
    info = {"stage": event, "elapsed": round(time.monotonic() - start, 1), **extra}
    if p:
        rt.write(root / "calls.json", p.calls)
    with (root / "events.jsonl").open("a", encoding="utf8") as out:
        out.write(json.dumps(info) + "\n")
    print(info, flush=True)


try:
    progress("starting", model=model["id"] if model else rt.ALIAS)
    with rt.inference(root, model) as chat, rt.inference(root, rt.EMBED) as emb, \
            Provider(chat, emb, keys["key"], keys["port"], model["id"] if model else rt.ALIAS) as p:
        result = rt.request(p.port, "/v1/embeddings", {"input": ["测试向量"], "model": rt.EMBED["id"]}, keys["key"])
        size = len(result["data"][0]["embedding"])
        if size != 1024:
            raise ValueError("Unexpected embedding dimension")
        progress("inference", dimensions=size)
        library.add(root, [SECOND if "second" in sys.argv else FIRST], p, progress)
    progress("done")
except Exception as exc:
    progress("error", error=type(exc).__name__)
    if isinstance(exc, rt.ApiFailure):
        print("HTTP response length", len(exc.body))
    raise
