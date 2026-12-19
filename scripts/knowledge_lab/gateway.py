"""Loopback-only, serial OpenAI-compatible relay for two pinned local inference roles."""
import contextlib
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import time

from runtime import ALIAS, EMBED, LOOP
from review import model_evidence


class Provider:
    def __init__(self, chat_port, embed_port, key, listen=0, model=ALIAS):
        self.chat, self.embed, self.key, self.model = chat_port, embed_port, key, model
        self.calls = []
        self.tool_evidence = []
        self.verified_ids = []
        self.positions = {}
        self.pages = []
        self.serial = threading.Lock()
        self.server = ThreadingHTTPServer((LOOP, listen), _Handler)
        self.server.owner = self
        self.port = self.server.server_port
        self.dsh_key = secrets.token_hex(24)
        self.question_start = 0
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start_question(self, pages):
        self.pages = pages
        self.dsh_key = secrets.token_hex(24)
        self.tool_evidence = []
        self.verified_ids = []
        self.positions = {}
        self.question_start = len(self.calls)
        return self.question_start

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def summarize(self):
        return {"count": len(self.calls), "failed": sum(c.get("code", 0) >= 400 for c in self.calls),
                "inflight": sum("ms" not in c for c in self.calls),
                "embedding": sum(c["role"] == "embedding" for c in self.calls),
                "wiki": sum(c["role"] == "wiki" for c in self.calls),
                "dsh": sum(c["role"] == "dsh" for c in self.calls)}


@contextlib.contextmanager
def completion(owner, embedding, params, event):
    if embedding or isinstance(owner.chat, int):
        port = owner.embed if embedding else owner.chat
        path = "/v1/embeddings" if embedding else "/v1/chat/completions"
        with contextlib.closing(http.client.HTTPConnection(LOOP, port, timeout=540)) as conn:
            conn.request("POST", path, json.dumps(params, ensure_ascii=False).encode(),
                         {"Content-Type": "application/json"})
            yield conn.getresponse()
    else:
        # Only cloud_run.py supplies this provider, with a new, fixture-only KB.
        allowed = {"model", "messages", "temperature", "stream", "tools", "tool_choice", "max_tokens", "response_format"}
        cloud = {k: v for k, v in params.items() if k in allowed}
        cloud["thinking"] = {"type": "disabled"}
        if cloud.get("stream"):
            cloud["stream_options"] = {"include_usage": True}
        data = json.dumps(cloud, ensure_ascii=False).encode()
        connection, response = owner.chat.send("POST", "/chat/completions", data)
        try:
            yield response
        finally:
            owner.chat.consumed += event.get("prompt_tokens", 0) + event.get("completion_tokens", 0)
            connection.close()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        owner = self.server.owner
        auth = self.headers.get("Authorization", "")
        dsh = secrets.compare_digest(auth, "Bearer " + owner.dsh_key)
        if not dsh and not secrets.compare_digest(auth, "Bearer " + owner.key):
            return self.send_error(401)
        embedding = self.path == "/v1/embeddings" and not dsh
        if not embedding and self.path != "/v1/chat/completions":
            return self.send_error(404)
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 4 * 1024 * 1024:
            return self.send_error(413)
        raw = self.rfile.read(length)
        params = json.loads(raw)
        role = "embedding" if embedding else "dsh" if dsh else "wiki"
        event = {"role": role, "size": length, "sha256": hashlib.sha256(raw).hexdigest()}
        owner.calls.append(event)
        if not embedding and owner.chat is None:
            event.update(code=403, ms=0)
            return self.send_error(403, "Indexing does not allow generation")
        start = time.monotonic()
        try:
            if embedding:
                params["model"] = EMBED["id"]
            else:
                params["model"] = owner.model
                params["chat_template_kwargs"] = {"enable_thinking": False}
                requested = params.pop("max_completion_tokens", params.get("max_tokens")) or 2048
                params["max_tokens"] = min(requested, 2048)
                params["temperature"] = 0
                params["seed"] = 20261122
                event.update(requested=requested, max_tokens=params["max_tokens"],
                             stream=bool(params.get("stream")))
                if dsh:
                    event["tools"] = [t["function"]["name"] for t in params.get("tools", [])]
                    event["invoked"] = [c["function"]["name"] for m in params["messages"]
                                        for c in m.get("tool_calls", [])]
                    owner.tool_evidence, event["tool_replies"] = model_evidence(params["messages"], owner.pages)
                    event["source_replies"] = len(owner.tool_evidence)
                    if event["tool_replies"] >= 2:
                        # Final response after the retrieval budget. A third tool
                        # round cannot add evidence under this read-only profile.
                        params["tool_choice"] = "none"
                        event["final_only"] = True
                    if len([x for x in owner.calls[owner.question_start:] if x["role"] == "dsh"]) > 3:
                        event["code"] = 422
                        return self.send_error(422, "Retrieval budget exceeded")
            with owner.serial, completion(owner, embedding, params, event) as res:
                event["code"] = res.status
                self.send_response(res.status)
                self.send_header("Content-Type", res.getheader("Content-Type", "application/json"))
                self.send_header("Connection", "close")
                self.end_headers()
                stream = "text/event-stream" in res.getheader("Content-Type", "")
                for line in res if stream else [res.read()]:
                    self.wfile.write(line)
                    payload = line[5:].strip() if stream and line.startswith(b"data:") else b"" if stream else line
                    if not payload or payload == b"[DONE]":
                        continue
                    try:
                        obj = json.loads(payload)
                    except ValueError:
                        continue
                    usage = obj.get("usage") or {}
                    for key in ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens"):
                        if key in usage:
                            event[key] = usage[key]
                    for choice in obj.get("choices") or []:
                        if choice.get("finish_reason"):
                            event["finish"] = choice["finish_reason"]
                    if isinstance(obj.get("error"), dict):
                        event["error_type"] = str(obj["error"].get("type", "unknown"))[:60]
        except (OSError, http.client.HTTPException) as exc:
            event["transport"] = type(exc).__name__
            if "code" not in event:
                event["code"] = 502
                self.send_error(502)
        finally:
            event["ms"] = round(1000 * (time.monotonic() - start))
