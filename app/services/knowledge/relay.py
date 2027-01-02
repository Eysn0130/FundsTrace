"""Loopback-only, serial OpenAI-compatible relay between the engine or the Harness and the local models.

Two bearer keys: the workspace's engine key (Wiki synthesis and embeddings) and a
key made for each question (the Harness). Every request is accounted by role. The
relay never talks to a model port itself: it forwards through an injected
`upstream(role, path, body) -> response` (see models.open_upstream).
"""
import hashlib
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler
import json
import math
import secrets
import threading
import time

from ..loopback_http import LoopbackHTTPServer
from .models import LOOP, PRIORITIES, Yield, fixed_params
from .review import model_evidence

MAX_BODY = 4 * 1024 * 1024
# Tool replies after which the Harness gets one final answer without tools, and
# the number of Harness requests one question may make.
FINAL_AFTER = 2
DSH_REQUESTS = 3
# Model process failures in a row (no cut by a higher tier) after which a batch task stops instead of
# reloading the model and sending the same request again.
MODEL_FAILURES = 3
# How long a question's request waits, before anything was answered, while the host says the model is
# loading or held by a large write. The Harness gives up on its first refusal, and a cold Qwen start
# outlasts the host's own wait. Below the Harness's request limit and the question's own limit.
FOREGROUND_WAIT = 240


class Relay:
    def __init__(self, upstream, key, listen=0, *, model, embedding=None, generation=True,
                 priority="foreground", params=None):
        if priority not in PRIORITIES:
            raise ValueError("Unknown priority")
        self.upstream, self.key, self.model, self.embedding = upstream, key, model, embedding
        # An index-only task may embed but never generate.
        self.generation = generation
        # A batch relay holds a refused or cut request and sends the same body again later; a question's request
        # waits only for a refusal before anything was answered (FOREGROUND_WAIT).
        self.priority = priority
        self.params = params or fixed_params()
        self.calls = []
        # Consecutive model process failures; set to fail the task at MODEL_FAILURES.
        self.failures = 0
        self.model_failed = False
        self.held = 0  # requests of this task held right now because other work has the model
        self.counting = threading.Lock()
        self.tool_evidence = []
        self.verified_ids = []
        self.positions = {}
        self.excerpts = None
        self.pages = []
        self.serial = threading.Lock()
        self.turn = threading.Event()  # set once the engine that sent the requests in hand is gone: abandon, or closing
        self.server = LoopbackHTTPServer((LOOP, listen), _Handler)
        self.server.daemon_threads = True
        self.server.owner = self
        self.port = self.server.server_port
        self.dsh_key = secrets.token_hex(24)
        self.question_start = 0
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def waiting(self):
        return self.held > 0

    def hold(self, change):
        with self.counting:
            self.held += change

    def start_question(self, pages):
        self.pages = pages
        self.dsh_key = secrets.token_hex(24)
        self.tool_evidence = []
        self.verified_ids = []
        self.positions = {}
        self.excerpts = None
        self.question_start = len(self.calls)
        return self.question_start

    def __enter__(self):
        self.thread.start()
        return self

    def abandon(self):
        """Settle every request of an engine that has been stopped, before another one starts.

        A request that waits for the model is given up. One the model is working on has to end first: it would hold up
        the next file and count against it."""
        turn, self.turn = self.turn, threading.Event()
        turn.set()
        while any("ms" not in call for call in list(self.calls)):
            time.sleep(.05)
        self.failures, self.model_failed = 0, False

    def __exit__(self, *_):
        self.turn.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def summarize(self):
        return {"count": len(self.calls), "failed": sum(c.get("code", 0) >= 400 for c in self.calls),
                "inflight": sum("ms" not in c for c in self.calls),
                "embedding": sum(c["role"] == "embedding" for c in self.calls),
                "wiki": sum(c["role"] == "wiki" for c in self.calls),
                "dsh": sum(c["role"] == "dsh" for c in self.calls)}


def unanswered(calls):
    """Why the engine lacks a model answer: "length" (cut at the token limit), "request" (never answered) or None.

    The engine repeats a request that broke off with the same body, so only a body without any whole answer counts.
    A cut answer has reached the engine and disqualifies the batch, whatever else came back for the same body."""
    if any(call.get("finish") == "length" for call in calls):
        return "length"
    asked = {(call["role"], call.get("sha256")) for call in calls}
    whole = {(call["role"], call.get("sha256")) for call in calls if call.get("code") == 200 and not call.get("transport")}
    return "request" if asked - whole else None


def _observe(event, payload):
    try:
        obj = json.loads(payload, parse_int=lambda s: int(s) if len(s) <= 19 else None)
    except ValueError:
        return
    if not isinstance(obj, dict):
        return
    # A truncated response disqualifies the whole batch, even if later chunks report
    # a different finish reason or contain malformed optional counters.
    choices = obj.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            reason = choice.get("finish_reason") if isinstance(choice, dict) else None
            if reason and event.get("finish") != "length":
                event["finish"] = reason
    usage = obj.get("usage")
    if isinstance(usage, dict):
        for key in ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens"):
            value = usage.get(key)
            if type(value) is int and value >= 0:
                event[key] = value
    timings = obj.get("timings")
    if isinstance(timings, dict):
        for key in ("prompt_ms", "predicted_ms"):
            value = timings.get(key)
            if type(value) in (int, float) and 0 <= value < math.inf:
                event[key] = round(value)
    if isinstance(obj.get("error"), dict):
        event["error_type"] = str(obj["error"].get("type", "unknown"))[:60]


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        owner = self.server.owner
        turn = owner.turn
        auth = self.headers.get("Authorization", "")
        dsh = secrets.compare_digest(auth, "Bearer " + owner.dsh_key)
        if not dsh and not secrets.compare_digest(auth, "Bearer " + owner.key):
            return self.send_error(401)
        embedding = self.path == "/v1/embeddings" and not dsh
        if not embedding and self.path != "/v1/chat/completions":
            return self.send_error(404)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send_error(400)
        if not 0 < length <= MAX_BODY:
            return self.send_error(413)
        raw = self.rfile.read(length)
        try:
            params = json.loads(raw)
        except ValueError:
            params = None
        if not isinstance(params, dict):
            return self.send_error(400)
        role = "embedding" if embedding else "dsh" if dsh else "wiki"
        event = {"role": role, "size": length, "sha256": hashlib.sha256(raw).hexdigest()}
        owner.calls.append(event)
        if embedding and owner.embedding is None or not embedding and not owner.generation:
            event.update(code=403, ms=0)
            return self.send_error(403, "Indexing does not allow generation")
        start = time.monotonic()
        try:
            if embedding:
                params["model"] = owner.embedding
            else:
                params["model"] = owner.model
                requested = params.get("max_completion_tokens", params.get("max_tokens"))
                owner.params(role, params)
                event.update(requested=requested, max_tokens=params.get("max_tokens"),
                             stream=bool(params.get("stream")))
                if dsh:
                    event["tools"] = [t["function"]["name"] for t in params.get("tools", [])]
                    event["invoked"] = [c["function"]["name"] for m in params["messages"]
                                        for c in m.get("tool_calls", [])]
                    owner.tool_evidence, event["tool_replies"] = model_evidence(params["messages"], owner.pages)
                    event["source_replies"] = len(owner.tool_evidence)
                    if event["tool_replies"] >= FINAL_AFTER:
                        # Final response after the retrieval budget. A third tool
                        # round cannot add evidence under this read-only profile.
                        params["tool_choice"] = "none"
                        event["final_only"] = True
                    if len([x for x in owner.calls[owner.question_start:] if x["role"] == "dsh"]) > DSH_REQUESTS:
                        event["code"] = 422
                        return self.send_error(422, "Retrieval budget exceeded")
            self._forward(owner, role, params, event, turn)
        except (OSError, HTTPException) as exc:
            event["transport"] = type(exc).__name__
            if "code" not in event:
                event["code"] = 502
                self.send_error(502)
        finally:
            event["ms"] = round(1000 * (time.monotonic() - start))

    def _forward(self, owner, role, params, event, turn):
        batch = owner.priority == "batch"
        began = time.monotonic()
        if owner.model_failed:
            # The task already failed on the model: the engine's further requests are answered at once
            # instead of starting a model that keeps failing again.
            event["code"] = 502
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        while True:
            with owner.serial:
                if turn.is_set():
                    event["code"] = 503
                    return self.send_error(503)
                try:
                    res = owner.upstream(role, self.path, params)
                    try:
                        kind = res.getheader("Content-Type", "application/json")
                        stream = "text/event-stream" in kind
                        body = res if stream else [res.read()]
                        if batch:
                            # Nothing reaches the engine until the whole answer is in, so a
                            # cut answer can be requested again with the same body.
                            body = list(body)
                        owner.failures = 0
                        self._reply(event, res.status, kind, body, stream)
                    finally:
                        getattr(res, "close", lambda: None)()
                    return
                except Yield as yielded:
                    wait = yielded.retry_after
                    busy = yielded.busy
                    if yielded.failed:
                        owner.failures += 1
                        event["failed"] = event.get("failed", 0) + 1
                        if owner.failures >= MODEL_FAILURES:
                            owner.model_failed = True
                            event["code"] = 502
                            self.send_response(502)
                            self.send_header("Content-Length", "0")
                            self.send_header("Connection", "close")
                            self.end_headers()
                            return
            if "code" in event:
                # A foreground answer cut after it started: the connection ends without a normal end.
                event["cut"] = True
                self.close_connection = True
                return
            owner.hold(busy)
            try:
                ended = not batch and time.monotonic() - began + wait > FOREGROUND_WAIT or turn.wait(wait)
            finally:
                owner.hold(-busy)
            if ended:
                event["code"] = 503
                self.send_response(503)
                self.send_header("Retry-After", str(max(1, round(wait))))
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            event["held"] = event.get("held", 0) + 1

    def _reply(self, event, status, kind, body, stream):
        event["code"] = status
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Connection", "close")
        self.end_headers()
        for line in body:
            self.wfile.write(line)
            payload = line[5:].strip() if stream and line.startswith(b"data:") else b"" if stream else line
            if payload and payload != b"[DONE]":
                _observe(event, payload)
