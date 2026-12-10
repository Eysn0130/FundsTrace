"""The foreground agent's default model: the background's Qwen, through a narrow loopback forwarder.

The desktop panel's Harness talks OpenAI-compatible HTTP. It never gets Qwen's own port: this
forwarder listens on 127.0.0.1, answers only `GET /v1/models` and `POST /v1/chat/completions`
(streaming included), and needs a key made at each backend start that only Electron Main
receives (`GET /__desktop/agent-model`). Every other path is 404, so /props, /completion,
/tokenize and /slots stay out of reach. The background review keeps its own direct use of Qwen.

The background has priority. When a lease needs Qwen, foreground requests in flight are cut
(the connection closes with no normal end), and new ones get 429 with Retry-After until the
lease ends. A cold start that outlasts the wait gets 503 with Retry-After while the load goes
on; the Harness's own retry picks the request up again.
"""
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import secrets
import socket
import sys
from threading import Lock, Thread

from . import model_runtime

MODEL = model_runtime.RECHECK
# A cold Qwen start can take longer than a client should hang: answer 503 before 30 seconds.
LOAD_WAIT_SECONDS = 25
BUSY_RETRY_SECONDS = 2
LOADING_RETRY_SECONDS = 5
MAX_BODY = 16 * 1024 * 1024
# Generation can run for minutes; a silent model is not waited on forever.
UPSTREAM_TIMEOUT = 600
UNAVAILABLE = ("models_missing", "insufficient_memory", "runtime_absent", "runtime_failed")


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # No reverse lookup of the host name (slow on some machines); loopback only.
        socket.socket.bind(self.socket, self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

    def handle_error(self, request, client_address):
        # A client that drops its connection is normal here; nothing about requests goes to the logs.
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


class AgentModel:
    def __init__(self, runtime):
        self._runtime = runtime
        self.key = secrets.token_urlsafe(32)
        self._lock = Lock()
        self._upstreams = set()
        self._server = _Server(("127.0.0.1", 0), _handler(self))
        self.port = self._server.server_port
        self._hosts = {f"127.0.0.1:{self.port}".encode(), f"localhost:{self.port}".encode()}
        runtime.on_front_yield(self._cut)
        Thread(target=self._server.serve_forever, daemon=True, name="agent-model").start()

    def describe(self):
        reason = self._runtime.front_reason()
        if reason is not None:
            return {"available": False, "reason": reason if reason in UNAVAILABLE else "runtime_failed"}
        return {"available": True, "baseUrl": f"http://127.0.0.1:{self.port}/v1", "model": MODEL, "apiKey": self.key}

    def close(self):
        self._cut()
        self._server.shutdown()
        self._server.server_close()

    def _cut(self):
        with self._lock:
            upstreams = list(self._upstreams)
        for connection in upstreams:
            _abort(connection.sock)

    def _track(self, connection, add):
        with self._lock:
            (self._upstreams.add if add else self._upstreams.discard)(connection)


def _abort(sock):
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def _handler(gateway):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "FundsTrace"
        sys_version = ""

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

        def _allowed(self):
            host = (self.headers.get("Host") or "").encode()
            key = self.headers.get("Authorization") or ""
            # A browser page has an Origin; the Harness does not. The key keeps other local programs out.
            if host not in gateway._hosts or self.headers.get("Origin") is not None:
                self._error(403, "forbidden", "Forbidden")
                return False
            if not hmac.compare_digest(key.encode(), f"Bearer {gateway.key}".encode()):
                self._error(401, "invalid_api_key", "Invalid API key")
                return False
            return True

        def do_GET(self):
            if self.path.split("?", 1)[0] != "/v1/models":
                self.close_connection = True
                return self._error(404, "not_found", "Not found")
            if self._allowed():
                self._reply(200, {"object": "list", "data": [
                    {"id": MODEL, "object": "model", "owned_by": "fundstrace"}]})

        def do_POST(self):
            if self.path.split("?", 1)[0] != "/v1/chat/completions":
                self.close_connection = True
                return self._error(404, "not_found", "Not found")
            if not self._allowed():
                self.close_connection = True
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
            try:
                with gateway._runtime.front(LOAD_WAIT_SECONDS) as port:
                    self._forward(port, body)
            except model_runtime.FrontBusy:
                self._error(429, "rate_limit", "The local model is busy with a background review",
                            BUSY_RETRY_SECONDS)
            except model_runtime.FrontLoading:
                self._error(503, "loading", "The local model is loading", LOADING_RETRY_SECONDS)
            except model_runtime.Unavailable as error:
                self._error(503, "unavailable", error.reason)

        def _forward(self, port, body):
            upstream = HTTPConnection("127.0.0.1", port, timeout=UPSTREAM_TIMEOUT)
            headers = {"Content-Type": self.headers.get("Content-Type", "application/json"),
                       "Accept": self.headers.get("Accept", "*/*")}
            gateway._track(upstream, True)
            started = False
            try:
                upstream.request("POST", "/v1/chat/completions", body=body, headers=headers)
                response = upstream.getresponse()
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
                self.wfile.write(b"0\r\n\r\n")
            except (OSError, HTTPException):
                # Cut for the background, or the model went away: end the client's connection with no
                # normal end of the stream, so the client sees an interrupted response and retries.
                self.close_connection = True
                if not started:
                    try:
                        self._error(503, "interrupted", "The local model request was interrupted",
                                    BUSY_RETRY_SECONDS)
                    except OSError:
                        pass
                else:
                    _abort(self.connection)
            finally:
                gateway._track(upstream, False)
                upstream.close()

    return Handler


_LOCK = Lock()


def describe(app):
    """Main's view (GET /__desktop/agent-model). Starts the forwarder on first use, never a model."""
    runtime = model_runtime.current(app)
    if not hasattr(runtime, "front"):
        return {"available": False, "reason": "runtime_absent"}
    with _LOCK:
        gateway = getattr(app.state, "agent_model", None)
        if gateway is None:
            reason = runtime.front_reason()
            if reason is not None:
                return {"available": False, "reason": reason if reason in UNAVAILABLE else "runtime_failed"}
            gateway = app.state.agent_model = AgentModel(runtime)
    return gateway.describe()


def close(app):
    gateway = getattr(app.state, "agent_model", None)
    if gateway is not None:
        gateway.close()
