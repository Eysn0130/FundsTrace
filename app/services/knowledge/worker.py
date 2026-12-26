"""One isolated admission, edit or question in its own process. The service owns publication, not this worker.

The payload arrives as one JSON object on stdin; progress leaves as one JSON
event per line on stdout. The last line is `candidate_done` (a staged edition the
service may activate), `answer`, or `failed` with a code from KNOWN. Everything
the worker needs (engine folder, workspace, relay port and key, model ids, the
Harness locations) is in the payload; the workspace and its revision are checked
again here.
"""
import base64
import json
from pathlib import Path
import sys

from .. import model_runtime
from . import agent, library, materials, notes, paths
from .engine import ApiFailure
from .models import fixed_params, open_upstream
from .relay import Relay

# Failure messages raised below this worker, by prefix, and the code the service reports.
KNOWN = {"Insufficient space": "capacity", "Stale review": "stale", "Changed source": "source",
         "No evidence-backed DSH reply": "no_evidence", "DSH exit": "harness_exit",
         "No generated Wiki page": "missing_wiki", "Manual note would change": "protected_note",
         "Incomplete model request": "model_budget", "Unanswered model request": "model_unanswered", "Ungraceful shutdown": "shutdown",
         "Source exceeds trial context": "length", "PDF needs OCR": "ocr",
         "Backlink not saved": "dangling_link", "Unexpected stored note": "note_changed",
         "Local model failed repeatedly": "model_failed", "Document failed": "not_indexed",
         "Wiki ingest timeout": "timeout", "Unexpected chunk count": "sections",
         "Not tried": "not_tried", "database or disk is full": "capacity", "[Errno 28]": "capacity"}

phase = "starting"
requests = []
relay = None


# What leaves the worker about each model request: numbers and codes only, never sizes, digests or text.
TIMING = ("code", "ms", "held", "failed", "tool_replies", "source_replies",
          "prompt_tokens", "completion_tokens", "prompt_ms", "predicted_ms")


def timeline(calls, last):
    result = []
    for call in calls[-last:]:
        row = {k: v for k, v in call.items() if k in TIMING and type(v) is int and v >= 0}
        if call.get("role") in ("wiki", "embedding", "dsh"):
            row["role"] = call["role"]
        if call.get("finish") in ("stop", "length", "tool_calls", "content_filter", "function_call"):
            row["finish"] = call["finish"]
        if call.get("cut") is True:
            row["cut"] = True
        result.append(row)
    return result


def cause(error):
    """The code of a failure for the page, and for the journal what the engine answered (codes only)."""
    code = next((key for text, key in KNOWN.items() if str(error).startswith(text)), "other")
    if isinstance(error, materials.SourceUnavailable):
        code = "source"
    elif isinstance(error, ApiFailure):
        code = "engine"
    elif code == "other" and getattr(error, "unreadable", False):
        code = "unreadable"
    return code, error.answer if isinstance(error, ApiFailure) else None


def left_out(rejected):
    """The files of a batch that could not be added. The service shows the names and keeps them out of the journal."""
    rows = []
    for name, error in rejected:
        code, answer = cause(error)
        rows.append({"name": name, "code": code, "kind": type(error).__name__, "answer": answer})
    return rows


def send(event, **info):
    global phase
    phase = event
    print(json.dumps({"event": event, **info}), flush=True)


def _relay(payload, *, generation=True):
    global requests, relay
    priority = "foreground" if payload["action"] == "ask" else "batch"
    relay = Relay(open_upstream(payload["upstream"], priority), payload["relay"]["key"], payload["relay"]["port"],
                  model=payload["chat_model"], embedding=payload.get("embedding_model"), generation=generation,
                  priority=priority, params=fixed_params(payload.get("params")))
    requests = relay.calls
    return relay


def review(payload, root, engine, before):
    head, change = library.resolve_page(root, before, payload["page_id"], payload["resolved"], send,
                                        engine=engine, operation=payload.get("operation"))
    send("candidate_done", head=head, counts={"reviews": 1}, change=change)


def note(payload, root, engine, before):
    head, change = notes.save(root, before, payload["note"], send, engine=engine, model=payload["chat_model"],
                              embedding=payload.get("embedding_model"), operation=payload.get("operation"))
    send("candidate_done", head=head, counts={"changes": 1}, change=change)


def upload(payload, root, engine, before):
    fast = payload.get("index_only") is True
    send("loading")
    with _relay(payload, generation=not fast) as provider:
        data = [(item["name"], base64.b64decode(item["data"], validate=True)) for item in payload["inputs"]]
        scans = {item["sha256"]: item["scans"] for item in payload["inputs"]}
        rejected = []
        try:
            head = library.add(root, data, provider, send, before, publish=False, engine=engine,
                               embedding=payload.get("embedding_model"), transcripts=scans, index_only=fast,
                               operation=payload.get("operation"), rejected=rejected)
        except Exception as error:
            if len(data) == 1:
                rejected.append((data[0][0], RuntimeError(library.MODEL_FAILED) if provider.model_failed else error))
            error.rejected = left_out(rejected)
            raise
        send("candidate_done", head=head, counts=provider.summarize(), mode="index" if fast else "wiki",
             rejected=left_out(rejected),
             requests=timeline(provider.calls, 60))


def compile_document(payload, root, engine, before):
    send("loading")
    with _relay(payload) as provider:
        head = library.add(root, [], provider, send, before, publish=False, engine=engine,
                           embedding=payload.get("embedding_model"), compile_id=payload["document"],
                           operation=payload.get("operation"))
        send("candidate_done", head=head, counts=provider.summarize(), mode="compile",
             requests=timeline(provider.calls, 60))


def ask(payload, root, engine, before):
    send("loading")
    cli = agent.check_runtime(payload["harness"])
    with _relay(payload) as provider:
        send("retrieving")
        with library.serve(root, before["head"], engine=engine) as store:
            answer, trace = agent.ask(store, provider, payload["question"], harness=payload["harness"], cli=cli,
                                      scratch=Path(payload["scratch"]), scope=payload["scope"])
            send("answer", text=answer, ids=provider.verified_ids, positions=provider.positions,
                 excerpts=provider.excerpts, trace=trace)


ACTIONS = {"review": review, "note": note, "upload": upload, "compile": compile_document, "ask": ask}


def run(payload):
    # Own this worker's descendants (engine, Harness) so a superseded task can be
    # cancelled without touching other processes. A no-op outside Windows.
    if not model_runtime._owned_job():
        raise RuntimeError("Cannot own worker process group")
    root = paths.check_workspace(Path(payload["root"]))
    before = library.state(root)
    if before != payload["base"]:
        raise RuntimeError("Stale request")
    ACTIONS[payload["action"]](payload, root, Path(payload["engine"]), before)


def main():
    try:
        run(json.loads(sys.stdin.buffer.read()))
    except Exception as error:
        code, answer = cause(error)
        if relay is not None and relay.model_failed:
            # Whatever the engine made of the refused request, the cause is the model process.
            code = "model_failed"
        # Private IPC diagnostics. The service filters them before writing the journal.
        log = {"engine_log": error.engine_log} if getattr(error, "engine_log", None) else {}
        if isinstance(error, agent.HarnessExit):
            log["harness"] = error.diagnostic
        if answer:
            log["answer"] = answer
        if getattr(error, "rejected", None):
            log["rejected"] = error.rejected
        send("failed", reason=type(error).__name__, stage=phase, code=code, detail=str(error)[:300], **log,
             requests=timeline(requests, 6))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
