"""Local transport for approved original-source reviews in the official host."""
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import secrets
from threading import Lock, Thread, Timer

from . import desktop_model_trial as models, official_review_wire as wire
from .cases import ServiceError


_WITNESS_PATH = "/read_source_witness"


def _digest(value):
    return sha256(value).hexdigest()


class _ReviewExchange:
    def __init__(self, provider, prompt, offers, read, before_request, binding):
        self.provider = provider
        self.prompt = prompt
        self.pages = tuple(offers)
        self.read = read
        self.before_request = before_request
        self.binding = binding
        self.path = wire.PATHS[provider.protocol]
        self.requests = []
        self.call = None
        self.witness = None
        self.read_attempted = False
        self.tool_receipt = None
        self.answer = None
        self.failed = False
        self.terminal_failure = None

    allowed_request = staticmethod(wire.allowed_request)

    def accept(self, path, raw):
        if self.failed or self.answer is not None:
            raise ValueError("Review is closed")
        data = wire.decode(raw)
        if path == _WITNESS_PATH:
            return "application/json", self._witness(data)
        if path != self.path:
            raise ValueError("Unexpected review endpoint")
        return "text/event-stream", self._native(data, raw)

    def _native(self, data, raw):
        # Calls after a direct answer, a failed turn, or the follow-up cannot
        # open another native request. The tool result must already exist.
        if (len(self.requests) > 1 or self.requests and self.witness is None
                or not self.allowed_request(data, self.provider.protocol, self.prompt, self.pages, self.call, self.witness)):
            raise ValueError("Unapproved native review body")
        self.before_request()
        self.requests.append({"request_sha256": _digest(raw)})
        body = self.provider._forward(self.path, raw)
        self.requests[-1]["response_sha256"] = _digest(body)
        try:
            result = wire.terminal(body, self.provider.protocol)
        except wire.TerminalFailure as exc:
            self.terminal_failure = exc.stage
            raise
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            self.terminal_failure = "native_stream_rejected"
            raise
        if isinstance(result, wire.WitnessCall):
            if self.call is not None or result.page not in self.pages or self.read is None:
                raise ValueError("Review tool outside its budget or original scope")
            self.call = result
        else:
            self.answer = result
        return body

    def _witness(self, payload):
        if (self.call is None or self.read_attempted or len(self.requests) != 1
                or payload != {"page": self.call.page, "tool_call_id": self.call.tool_id}):
            raise ValueError("No matching native witness call")
        self.read_attempted = True
        self.before_request()
        answer = self.read(self.call.page)
        scope = answer["范围"]
        if (answer["列页"] != self.call.page or self.binding is None
                or not all(scope.get(key) == value for key, value in self.binding.items())):
            raise ValueError("Witness source scope changed")
        columns, rows = answer["表头"], answer["原行"]
        evidence = {"page": self.call.page, "source_sha256": scope["sha256"],
                    "revision_sha256": _digest(scope["revision"].encode()), "header_cells": columns,
                    "original_cells": rows}
        self.witness = models._json(evidence)
        data = self.witness.encode()
        if len(data) > 64 * 1024:
            raise ValueError("Witness page exceeds its output allowance")
        self.tool_receipt = {"page": self.call.page, "call_id_sha256": _digest(self.call.call_id.encode()),
                             "result_sha256": _digest(data), "headers": len(columns),
                             "data_cells": sum(cell is not None for row in rows.values() for cell in row.values()),
                             "source_sha256": scope["sha256"], "revision_sha256": evidence["revision_sha256"]}
        return data

    def receipt(self, result):
        self.before_request()
        if self.failed or self.answer is None:
            raise ValueError("Incomplete review exchange")
        if result.returncode != 0:
            raise wire.TerminalFailure("host_terminal_unavailable")
        try:
            host_answer = wire.proposal(result.stdout.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError):
            raise wire.TerminalFailure("host_terminal_invalid") from None
        if self.answer != host_answer:
            raise wire.TerminalFailure("host_terminal_mismatch", "Incomplete or unmatched review terminal")
        proof = {"runtime_revision": self.provider.host.install.revision, "protocol": self.provider.protocol,
                 "source_prompt_sha256": _digest(self.prompt.encode()), "native_http": 200,
                 "native_wire_sha256": self.requests[0]["request_sha256"],
                 "native_response_sha256": self.requests[-1]["response_sha256"], "native_turns": self.requests,
                 "native_and_host_proposal_identical": True, "tool_count": int(self.tool_receipt is not None),
                 "firsts": self.provider.first_transport}
        if self.tool_receipt is not None:
            proof["witness"] = self.tool_receipt
        return proof


class OfficialReviewProvider(models._LoopbackProvider):
    """First answers stay native. The official host handles only the approved review."""

    def __init__(self, endpoints, host, protocol):
        super().__init__(endpoints)
        self.host = host
        self.protocol = protocol
        self.first_transport = {}
        self.official_review_receipt = None
        self.last_review_stage = None

    def _request(self, tag, route, payload):
        result = super()._request(tag, route, payload)
        if route == "/v1/systemone":
            raw = models._json(payload).encode()
            proof = {"request_sha256": _digest(raw), "request_bytes": len(raw)}
            usage = result.get("usage")
            if isinstance(usage, dict):
                for key in ("input_tokens", "output_tokens"):
                    if type(usage.get(key)) is int and usage[key] >= 0:
                        proof[key] = usage[key]
            self.first_transport[tag] = proof
        return result

    def _completion(self, material, schema, *, before_request):
        return self._review(material + "\n请按上面字段原样给一个JSON对象。", {}, None, before_request, None)

    def review_counterparty(self, prompt, offers, read, fresh, binding):
        return self._review(prompt, offers, read, fresh, binding)

    exchange_type = _ReviewExchange

    def _review(self, prompt, offers, read, fresh, binding):
        self.official_review_receipt = None
        self.last_review_stage = "review_unavailable"
        session = self.exchange_type(self, prompt, offers, read, fresh, binding)
        secret = secrets.token_hex(24)
        guard = Lock()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                status, mime, data = 409, "application/json", b'{"error":"review_gateway_refused"}'
                if self.client_address[0] == "127.0.0.1" and hmac.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + secret
                ):
                    with guard:
                        try:
                            amount = int(self.headers.get("Content-Length", "0"))
                            if not 1 <= amount <= models._MAX_BYTES:
                                raise ValueError("Review request outside size allowance")
                            mime, data = session.accept(self.path, self.rfile.read(amount))
                            status = 200
                        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OSError,
                                HTTPException, ServiceError, models.ProviderError):
                            session.failed = True
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    with guard:
                        session.failed = True

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = self.host.run(prompt, protocol=self.protocol, gate_port=server.server_port,
                                       client_key=secret, page_choices=session.pages, before_request=fresh)
            finally:
                server.shutdown()
                thread.join()
                with guard:
                    if session.terminal_failure is not None:
                        self.last_review_stage = session.terminal_failure
        with guard:
            try:
                self.official_review_receipt = session.receipt(result)
            except wire.TerminalFailure as exc:
                self.last_review_stage = exc.stage
                raise models.ProviderError("official review unavailable") from None
            except (UnicodeError, ValueError, RecursionError):
                raise models.ProviderError("official review unavailable") from None
        self.last_review_stage = "terminal_matched"
        return session.answer

    def _native_headers(self):
        return {"Content-Type": "application/json"}

    def _forward(self, path, raw):
        host, port = self.endpoints[models._RECHECK]
        conn = HTTPConnection(host, port, timeout=self._remaining())
        try:
            conn.connect()
            if conn.sock.getpeername() != ("127.0.0.1", port):
                raise models.ProviderError("official review endpoint is not local")
            timer = Timer(self._remaining(), models._shutdown, args=(conn.sock,))
            timer.daemon = True
            timer.start()
            try:
                conn.request("POST", path, raw, self._native_headers())
                with conn.getresponse() as response:
                    body = response.read(models._MAX_BYTES + 1)
                    if (len(body) > models._MAX_BYTES or response.status != 200
                            or "text/event-stream" not in response.getheader("Content-Type", "")):
                        raise models.ProviderError("official review response rejected")
                    return body
            finally:
                timer.cancel()
        finally:
            conn.close()
