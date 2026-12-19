"""One isolated admission or question. The desktop owns publication, not this worker."""
from contextlib import nullcontext
import base64
import json
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent
from gateway import Provider
import library
import runtime as rt


phase = "starting"
requests = []


def send(event, **info):
    global phase
    phase = event
    print(json.dumps({"event": event, **info}), flush=True)


def run(payload):
    global requests
    rt.check_target()
    # Own this worker's descendants so a superseded case can be cancelled without touching other processes.
    from app.services.model_runtime import _owned_job
    if not _owned_job():
        raise RuntimeError("Cannot own worker process group")
    label = payload["label"]
    if not re.fullmatch(r"test[a-z0-9]+", label):
        raise ValueError("Invalid workspace")
    root = rt.ROOT / label
    keys = rt.read(root / "private.json")
    before = library.state(root)
    if before != payload["base"]:
        raise RuntimeError("Stale request")
    operation = payload.get("operation")
    if payload["action"] == "review":
        head, change = library.resolve_page(root, before, payload["page_id"], payload["resolved"], send, operation=operation)
        send("candidate_done", head=head, counts={"reviews":1}, change=change)
        return
    if payload["action"] == "note":
        import notes
        head, change = notes.save(root, before, payload["note"], send, operation=operation)
        send("candidate_done", head=head, counts={"changes": 1}, change=change)
        return
    spec = rt.NINE if payload["model"] == "9b" else None
    model = spec["id"] if spec else rt.ALIAS
    send("loading")
    if payload["action"] == "ask":
        agent.check_runtime()
    fast = payload["action"] == "upload" and payload.get("index_only") is True
    with (nullcontext(None) if fast else rt.inference(root, spec)) as chat, rt.inference(root, rt.EMBED) as emb, \
            Provider(chat, emb, keys["key"], keys["port"], model) as provider:
        requests = provider.calls
        if payload["action"] == "upload":
            data = [(item["name"], base64.b64decode(item["data"], validate=True)) for item in payload["inputs"]]
            scans = {item["sha256"]:item["scans"] for item in payload["inputs"]}
            head = library.add(root, data, provider, send, before, publish=False, transcripts=scans, index_only=fast, operation=operation)
            send("candidate_done", head=head, counts=provider.summarize(), mode="index" if fast else "wiki")
        elif payload["action"] == "compile":
            head = library.add(root, [], provider, send, before, publish=False, compile_id=payload["document"], operation=operation)
            send("candidate_done", head=head, counts=provider.summarize(), mode="compile")
        else:
            send("retrieving")
            with library.serve(root, before["head"]) as store:
                answer, trace = agent.ask(store, provider, payload["question"], scope=payload["scope"])
                send("answer", text=answer, ids=provider.verified_ids, positions=provider.positions, trace=trace)


if __name__ == "__main__":
    try:
        run(json.loads(sys.stdin.buffer.read()))
    except Exception as error:
        known = {"Insufficient space":"capacity","Stale review":"stale","Changed source":"source",
                 "No evidence-backed DSH reply": "no_evidence", "DSH exit": "harness_exit",
                 "No generated Wiki page": "missing_wiki", "Manual note would change": "protected_note",
                 "Incomplete model request": "model_budget", "Ungraceful shutdown": "shutdown",
                 "Source exceeds trial context": "length", "PDF needs OCR": "ocr",
                 "Backlink not saved": "dangling_link", "Unexpected stored note": "note_changed"}
        code = next((key for text,key in known.items() if str(error).startswith(text)), "other")
        send("failed", reason=type(error).__name__, stage=phase, code=code,
             requests=[{k:v for k,v in x.items() if k in ("role","code","finish","ms","tool_replies",
                       "source_replies","prompt_tokens","completion_tokens")} for x in requests[-6:]])
        raise SystemExit(1)
