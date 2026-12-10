"""A stand-in llama-server for model runtime tests. Synthetic only.

It reads its behaviour from `modes.json` beside itself (the runtime gives a
server no environment to carry switches) and records its argv and environment
in `started-<alias>-<pid>.json` there.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import select
import socket
import socketserver
import os
from pathlib import Path
import sys
import threading
import time

HERE = Path(__file__).resolve().parent


def main():
    args = sys.argv[1:]
    alias, port = args[args.index("--alias") + 1], int(args[args.index("--port") + 1])
    try:
        mode = json.loads((HERE / "modes.json").read_text()).get(alias, {})
    except FileNotFoundError:
        mode = {}
    (HERE / f"started-{alias}-{os.getpid()}.json").write_text(json.dumps({"argv": args, "env": dict(os.environ)}))
    if mode.get("fail"):
        sys.exit(3)
    ready_at = time.monotonic() + mode.get("load_seconds", 0)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def reply(self, status, value):
            data = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if time.monotonic() < ready_at:
                return self.reply(503, {"error": "loading"})
            if self.path == "/health":
                return self.reply(200, {"status": "ok"})
            if self.path == "/props":
                return self.reply(200, {"model_alias": mode.get("alias", alias),
                                        "build_info": mode.get("build", "b12548-f8caa5ea3"),
                                        "total_slots": mode.get("slots", 1)})
            self.reply(404, {})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if mode.get("hang"):
                # Busy reading a long prompt. Like llama-server (its HTTP thread polls the connection every
                # second), it notices a client that went away, answers an empty 200 and closes. Only that
                # ends the wait on Windows, where shutting a socket down does not wake a reader blocked
                # on it in another thread.
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    readable, _, _ = select.select([self.connection], [], [], 1)
                    if readable and self.connection.recv(1, socket.MSG_PEEK) == b"":
                        (HERE / f"cut-{os.getpid()}.json").write_text("{}")
                        self.close_connection = True
                        try:
                            self.send_response(200)
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                        except OSError:
                            pass
                        return
            if self.path == "/v1/systemone":
                answers = {key: {"choice": next(iter(question["criteria"])), "confidence": 0.75,
                                 "probabilities": {code: 0.5 for code in question["criteria"]}}
                           for key, question in body["questions"].items()}
                return self.reply(200, {"answers": answers, "usage": {"input_tokens": 9, "output_tokens": 0}})
            if self.path == "/v1/chat/completions":
                # The headers the forwarder passed on, for the agent channel's tests.
                (HERE / f"chat-{os.getpid()}.json").write_text(json.dumps(
                    {"headers": {k.lower(): v for k, v in self.headers.items()}, "body": body}))
                if not body.get("stream"):
                    return self.reply(200, {"object": "chat.completion", "model": alias, "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": "合成回答"}, "finish_reason": "stop"}]})
                # close_delimited: no framing, the end of the stream is the connection's close.
                framed = not mode.get("close_delimited")
                frame = (lambda data: b"%x\r\n%s\r\n" % (len(data), data)) if framed else (lambda data: data)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding" if framed else "Connection", "chunked" if framed else "close")
                self.end_headers()
                self.close_connection = not framed
                try:
                    for index in range(mode.get("stream_chunks", 3)):
                        event = json.dumps({"choices": [{"index": 0, "delta": {"content": f"片{index}"}}]})
                        self.wfile.write(frame(f"data: {event}\n\n".encode()))
                        self.wfile.flush()
                        time.sleep(mode.get("chunk_seconds", 0))
                    self.wfile.write(frame(b"data: [DONE]\n\n") + (b"0\r\n\r\n" if framed else b""))
                except OSError:
                    # The client went away: stop generating, as llama-server does.
                    (HERE / f"cut-{os.getpid()}.json").write_text("{}")
                return
            self.reply(404, {})

    class Server(ThreadingHTTPServer):
        # HTTPServer.server_bind resolves the host name, which can take half a
        # minute on a hosted macOS runner. The stub needs only the socket.
        def server_bind(self):
            socketserver.TCPServer.server_bind(self)

    server = Server(("127.0.0.1", port), Handler)
    if "die_after" in mode:
        threading.Timer(mode["die_after"], os._exit, args=(4,)).start()
    server.serve_forever()


if __name__ == "__main__":
    main()
