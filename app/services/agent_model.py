"""The foreground agent's default model: the background's Qwen, through a narrow loopback forwarder.

The desktop panel's Harness talks OpenAI-compatible HTTP. It never gets Qwen's own port: this
forwarder listens on 127.0.0.1, answers only `GET /v1/models` and `POST /v1/chat/completions`
(streaming included), and needs a key made at each backend start that only Electron Main
receives (`GET /__desktop/agent-model`). Every other path is 404, so /props, /completion,
/tokenize and /slots stay out of reach. The background review keeps its own direct use of Qwen.

The conversation has priority over the background. A request that arrives while a review turn is
using Qwen cuts that turn; the 2+1 item is asked again once the conversation has been quiet for a
while (model_runtime.front). Requests are refused with 429 and Retry-After only while a large
database write holds the models' memory. A cold start that outlasts the wait gets 503 with
Retry-After while the load goes on; the Harness's own retry picks the request up again.

The knowledge base has forwarders of its own, one per tier (`route(app, kind, knowledge=True)`): "chat" for its
questions and "batch" for indexing and Wiki extraction, below the 2+1 review (kind "batch" is model_runtime's lowest tier). They also answer
`POST /v1/embeddings` from the embed role. Each has its own port and key.
"""
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler
import hmac
import json
import secrets
from select import select
import socket
import sys
from threading import Event, Lock, Thread

from . import model_runtime
from .loopback_http import LoopbackHTTPServer

MODEL = model_runtime.RECHECK
EMBED_MODEL = model_runtime.EMBED
KINDS = ("chat", "batch")
# A cold Qwen start can take longer than a client should hang: answer 503 before 30 seconds.
LOAD_WAIT_SECONDS = 25
BUSY_RETRY_SECONDS = 2
LOADING_RETRY_SECONDS = 5
MAX_BODY = 16 * 1024 * 1024
# Generation can run for minutes; a silent model is not waited on forever.
UPSTREAM_TIMEOUT = 600
UNAVAILABLE = ("models_missing", "insufficient_memory", "runtime_absent", "runtime_failed")


class _Server(LoopbackHTTPServer):
    daemon_threads = True
    # As before: a fresh port each time, never reused.
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        # A client that drops its connection is normal here; nothing about requests goes to the logs.
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


class AgentModel:
    def __init__(self, runtime, kind="chat", knowledge=False, *, state=None):
        if kind not in KINDS:
            raise ValueError("Unknown tier")
        self._runtime = runtime
        self._state = state
        self.kind, self.knowledge = kind, knowledge
        self.key = secrets.token_urlsafe(32)
        self._lock = Lock()
        self._flights = set()
        self._server = _Server(("127.0.0.1", 0), _handler(self))
        self.port = self._server.server_port
        self._hosts = {f"127.0.0.1:{self.port}".encode(), f"localhost:{self.port}".encode()}
        # Each model cuts only its own requests in flight.
        runtime.on_front_yield(lambda: self._cut(MODEL), kind=kind)
        if knowledge:
            runtime.on_front_yield(lambda: self._cut(EMBED_MODEL), kind=kind, role=model_runtime.EMBED)
        Thread(target=self._server.serve_forever, daemon=True, name="agent-model").start()

    def describe(self):
        unavailable = _unavailable(self._runtime, self.kind)
        # The embed role is ready on its own (its weights are the fourth download): a knowledge forwarder
        # serves embeddings even while Qwen cannot run, and says so with "available": False.
        embedding = self.knowledge and _unavailable(self._runtime, self.kind, EMBED_MODEL) is None
        if unavailable and not embedding:
            return unavailable
        result = {**(unavailable or {"available": True}), "baseUrl": f"http://127.0.0.1:{self.port}/v1",
                  "model": MODEL, "apiKey": self.key}
        if self.knowledge:
            result["embedding"] = EMBED_MODEL if embedding else None
        return result

    def front(self, wait, embedding=False):
        if embedding:
            return self._runtime.embed(wait, kind=self.kind)
        return self._runtime.front(wait, kind=self.kind)

    def close(self):
        self._cut()
        self._server.shutdown()
        self._server.server_close()

    # A foreground request is registered before it asks for Qwen, so a cut reaches it at any point:
    # waiting, connecting, or streaming. Its socket is held here, not through http.client, which drops
    # its own reference once a response is read to the connection's close.

    def _begin(self, role=MODEL):
        flight = _Flight(role)
        with self._lock:
            self._flights.add(flight)
        return flight

    def _attach(self, flight, sock):
        with self._lock:
            flight.sock = sock
            return flight.cut

    def _end(self, flight):
        with self._lock:
            self._flights.discard(flight)

    def _cut(self, role=None):
        with self._lock:
            flights = [flight for flight in self._flights if role is None or flight.role == role]
            for flight in flights:
                flight.cut = True
            sockets = [flight.sock for flight in flights]
        for sock in sockets:
            _abort(sock)


class _Flight:
    __slots__ = ("sock", "cut", "role")

    def __init__(self, role=MODEL):
        self.sock, self.cut, self.role = None, False, role


class _WaitCancelled(Exception):
    """Leave the slot before replying to a cancelled request."""


def _unavailable(runtime, kind="chat", role=None):
    reason = runtime.front_reason(kind=kind, role=role or MODEL)
    if reason is None:
        return None
    return {"available": False, "reason": reason if reason in UNAVAILABLE else "runtime_failed"}


def _abort(sock):
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def _disconnected(client):
    # Only the local Host opts in: other clients may half-close and still wait for a reply.
    # Peek so a subsequent request on the same connection stays with the HTTP handler.
    try:
        readable, _, _ = select([client], [], [], 0)
        return bool(readable) and not client.recv(1, socket.MSG_PEEK)
    except OSError:
        return True


def _watch_client(client, flight, finished, task=None):
    # The relay may be blocked reading response headers or the next chunk for minutes.
    while not finished.wait(0.25):
        if (task is not None and not task.active()) or _disconnected(client):
            flight.cut = True
            _abort(flight.sock)
            return


def _handler(gateway):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "FundsTrace"
        sys_version = ""
        # A half-open local connection cannot hold a thread for long.
        timeout = 60

        def log_message(self, *_args):
            # No request lines, paths or bodies in the backend's logs.
            pass

        def _reply(self, status, body, retry=None):
            payload = json.dumps(body, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            if retry is not None:
                self.send_header("Retry-After", str(retry))
            self.end_headers()
            self.wfile.write(payload)

        def _error(self, status, kind, message, retry=None):
            self._reply(status, {"error": {"type": kind, "message": message}}, retry)

        def _refuse(self, status, kind, message):
            # Read a small body first, so the client sees the answer rather than a reset connection.
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = MAX_BODY + 1
            if 0 < length <= 1024 * 1024 and self.headers.get("Transfer-Encoding") is None:
                self.rfile.read(length)
            else:
                self.close_connection = True
            self._error(status, kind, message)

        def _not_found(self):
            self._refuse(404, "not_found", "Not found")

        do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _not_found

        def _allowed(self):
            host = (self.headers.get("Host") or "").encode()
            key = self.headers.get("Authorization") or ""
            # A browser page has an Origin; the Harness does not. The key keeps other local programs out.
            if host not in gateway._hosts or self.headers.get("Origin") is not None:
                self._refuse(403, "forbidden", "Forbidden")
                return False
            if not hmac.compare_digest(key.encode(), f"Bearer {gateway.key}".encode()):
                self._refuse(401, "invalid_api_key", "Invalid API key")
                return False
            return True

        def do_GET(self):
            if self.path.split("?", 1)[0] != "/v1/models":
                return self._not_found()
            if self._allowed():
                models = [MODEL, EMBED_MODEL] if gateway.knowledge else [MODEL]
                self._reply(200, {"object": "list", "data": [
                    {"id": name, "object": "model", "owned_by": "fundstrace"} for name in models]})

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            embedding = gateway.knowledge and path == "/v1/embeddings"
            if path != "/v1/chat/completions" and not embedding:
                return self._not_found()
            if not self._allowed():
                return
            if self.headers.get("Transfer-Encoding") is not None:
                self.close_connection = True
                return self._error(411, "invalid_request", "Content-Length required")
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self.close_connection = True
                return self._error(413 if length > MAX_BODY else 400, "invalid_request", "Request body size")
            body = self.rfile.read(length)
            flight = gateway._begin(EMBED_MODEL if embedding else MODEL)
            try:
                with gateway.front(LOAD_WAIT_SECONDS, embedding) as port:
                    self._dispatch(port, body, flight, path, embedding)
            except model_runtime.FrontBusy:
                self._error(429, "rate_limit", "The local model is in use by higher-priority work or a large write",
                            BUSY_RETRY_SECONDS)
            except model_runtime.FrontLoading:
                self._error(503, "loading", "The local model is loading", LOADING_RETRY_SECONDS)
            except model_runtime.Unavailable as error:
                self._error(503, "unavailable", error.reason)
            finally:
                gateway._end(flight)

        def _dispatch(self, port, body, flight, path, embedding):
            tickets = self.headers.get_all("X-FundsTrace-Inference", [])
            task = None
            if tickets:
                queries = getattr(gateway._state, "canvas_queries", None)
                if (len(tickets) != 1 or gateway.knowledge or gateway.kind != "chat" or embedding
                        or queries is None or (task := queries.consume(tickets[0])) is None):
                    return self._error(403, "forbidden", "Canvas request no longer available")
            if embedding:
                return self._forward(port, body, flight, path)
            try:
                payload = json.loads(body)
                if not isinstance(payload, dict):
                    raise ValueError
                # Only the local service controls this sequence. Never pass
                # through a caller's slot, shifting or prefix settings.
                for key in ("id_slot", "slot_id", "cache_prompt", "cache_reuse", "n_cache_reuse"):
                    payload.pop(key, None)
                body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
            except (ValueError, RecursionError):
                return self._error(400, "invalid_request", "Expected a JSON object")
            lookup = getattr(gateway._runtime, "inference_slot", None)
            slot = lookup(port) if lookup else None
            if not slot:
                return self._forward(port, body, flight, path, task=task)
            watch = self._watch_disconnect(task)

            def check_waiter():
                # Also called at handoff, before the previous owner's prefix is consumed.
                # Keep the full source check on the connected socket, out of the polling loop.
                disconnected = watch and _disconnected(self.connection)
                if flight.cut:
                    raise model_runtime.FrontBusy()
                if disconnected or (task is not None and not task.active()):
                    raise _WaitCancelled()

            try:
                with slot.turn(task.prefix if task else None, UPSTREAM_TIMEOUT, check_waiter=check_waiter) as turn:
                    if lookup(port) is not slot or flight.cut:
                        raise model_runtime.FrontBusy()
                    if turn.reuse:
                        payload["cache_prompt"] = True
                        body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
                    ok = self._forward(port, body, flight, path, task=task, internal=slot.headers())
                    # An answer the person or the time limit stopped once it had begun leaves the case's prompt in the
                    # sequence like a whole one. Another case has another scope and never reads on from it.
                    turn.complete = bool(task and (ok == "stopped" or ok and task.active()))
            except _WaitCancelled:
                if task is not None and not task.active():
                    task.closed.set()
                    return self._error(403, "forbidden", "Canvas request no longer available")
                self.close_connection = True
                self._interrupted(flight)
            except TimeoutError:
                self._error(504, "timeout", "The local model was busy")

        def _watch_disconnect(self, task):
            return task is not None or self.headers.get("X-FundsTrace-Cancel-On-Disconnect") == "1"

        def _interrupted(self, flight):
            try:
                if gateway.kind == "batch" and not flight.cut:
                    self._error(502, "model_failed", "The local model process ended during the request")
                else:
                    self._error(503, "interrupted", "The local model request was interrupted", BUSY_RETRY_SECONDS)
            except OSError:
                pass

        def _forward(self, port, body, flight, path, *, task=None, internal=None):
            upstream = HTTPConnection("127.0.0.1", port, timeout=UPSTREAM_TIMEOUT)
            headers = {"Content-Type": self.headers.get("Content-Type", "application/json"),
                       "Accept": self.headers.get("Accept", "*/*")}
            if internal:
                headers.update(internal)
            started = False
            watcher = None
            try:
                upstream.connect()
                if gateway._attach(flight, upstream.sock):
                    raise ConnectionAbortedError("cut before the request")
                if task:
                    try:
                        task.verify()
                    except Exception:
                        task.closed.set()
                        return self._error(403, "forbidden", "Canvas request no longer available")
                if self._watch_disconnect(task):
                    if _disconnected(self.connection):  # cancelled during a cold start
                        raise ConnectionAbortedError("client disconnected")
                    finished = Event()
                    thread = Thread(target=_watch_client, args=(self.connection, flight, finished, task),
                                    daemon=True, name="agent-model-client")
                    thread.start()
                    watcher = thread
                if task and not task.active():
                    return self._error(403, "forbidden", "Canvas request no longer available")
                upstream.request("POST", path, body=body, headers=headers)
                response = upstream.getresponse()
                # llama-server answers an empty 200 to a client that went away: after a cut, that is not an answer.
                if flight.cut:
                    raise ConnectionAbortedError("cut before the answer")
                if gateway.kind == "batch":
                    # Batch work is used only whole, so its answer is read whole first: whatever ends it early is
                    # answered before any header, and a cut (a higher tier took the model) tells itself apart from
                    # a model process that ended on its own.
                    data = response.read()
                    if flight.cut:
                        raise ConnectionAbortedError("cut")
                    self.send_response(response.status)
                    if response.getheader("Content-Type"):
                        self.send_header("Content-Type", response.getheader("Content-Type"))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(response.status)
                for name in ("Content-Type",):
                    if response.getheader(name):
                        self.send_header(name, response.getheader(name))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                started = True
                while chunk := response.read1(65536):
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                # An end of data is a normal end only if nothing cut it and the response was complete.
                if flight.cut or response.length:
                    raise ConnectionAbortedError("cut")
                self.wfile.write(b"0\r\n\r\n")
                return response.status == 200
            except (OSError, HTTPException):
                # Cut for the background, or the model went away: end the client's connection with no
                # normal end of the stream, so the client sees an interrupted response and retries.
                self.close_connection = True
                if not started:
                    self._interrupted(flight)
                else:
                    # The model has read the prompt whole and was only stopped from writing on. The end of the
                    # client may show in a failed write before the watcher sees it.
                    stopped = response.status == 200 and (flight.cut or _disconnected(self.connection))
                    _abort(self.connection)
                    return "stopped" if stopped else None
            finally:
                if watcher is not None:
                    finished.set()
                    watcher.join()  # stop peeking before the handler can read its next request
                upstream.close()

    return Handler


_LOCK = Lock()


def route(app, kind="chat", knowledge=True):
    """The knowledge base's forwarder for one tier, {available, baseUrl, model, apiKey, embedding}. Started on
    first use, never a model; each tier has its own port and key."""
    runtime = model_runtime.current(app)
    if not hasattr(runtime, "front"):
        return {"available": False, "reason": "runtime_absent"}
    with _LOCK:
        routes = app.state.__dict__.setdefault("knowledge_models", {})
        gateway = routes.get((kind, knowledge))
        if gateway is None:
            unavailable = _unavailable(runtime, kind)
            if unavailable and not (knowledge and _unavailable(runtime, kind, EMBED_MODEL) is None):
                return unavailable
            gateway = routes[(kind, knowledge)] = AgentModel(runtime, kind, knowledge)
    return gateway.describe()


def describe(app):
    """Main's view (GET /__desktop/agent-model). Starts the forwarder on first use, never a model."""
    runtime = model_runtime.current(app)
    if not hasattr(runtime, "front"):
        return {"available": False, "reason": "runtime_absent"}
    with _LOCK:
        gateway = getattr(app.state, "agent_model", None)
        if gateway is None:
            if unavailable := _unavailable(runtime):
                return unavailable
            gateway = app.state.agent_model = AgentModel(runtime, state=app.state)
    return gateway.describe()


def close(app):
    gateway = getattr(app.state, "agent_model", None)
    if gateway is not None:
        gateway.close()
    for gateway in getattr(app.state, "knowledge_models", {}).values():
        gateway.close()
