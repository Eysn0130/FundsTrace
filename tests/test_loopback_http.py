"""The product's loopback HTTP servers never ask DNS for the host's name (no PTR query for 127.0.0.1)."""
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import re
import socket

from app.services import agent_model
from app.services.knowledge.relay import Relay
from app.services.loopback_http import LoopbackHTTPServer

ROOT = Path(__file__).resolve().parents[1]


def _no_lookup(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("reverse name lookup")
    for name in ("getfqdn", "gethostbyaddr", "gethostname"):
        monkeypatch.setattr(socket, name, refuse)


def test_servers_bind_without_a_name_lookup(monkeypatch):
    _no_lookup(monkeypatch)
    with LoopbackHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        assert server.server_name == "127.0.0.1" and server.server_port == server.socket.getsockname()[1] > 0
    with Relay(lambda *_: None, "k", model="m") as relay:
        assert relay.server.server_name == "127.0.0.1"
    server = agent_model._Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
    server.server_close()


def test_no_other_http_server_class_is_used_in_the_application():
    # Every server goes through LoopbackHTTPServer (the review gateway builds its own inside a function).
    found = [str(path.relative_to(ROOT)) for path in (ROOT / "app").rglob("*.py")
             if path.name != "loopback_http.py" and re.search(r"\b(Threading)?HTTPServer\b",
                                                                path.read_text(encoding="utf8"))]
    assert found == []
