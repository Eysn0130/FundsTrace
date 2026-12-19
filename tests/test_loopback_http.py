"""The product's loopback HTTP servers never ask DNS for the host's name (no PTR query for 127.0.0.1)."""
from http.client import HTTPConnection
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


def test_a_relay_on_a_fixed_port_can_be_bound_again_at_once():
    # The knowledge relay keeps its port across tasks: the next task binds it right after the last one closed,
    # with a connection of the last one still in TIME_WAIT.
    with Relay(lambda *_: None, "k", model="m") as relay:
        port = relay.port
        conn = HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", "/")
        assert conn.getresponse().status in (404, 501)
        conn.close()
    with Relay(lambda *_: None, "k", port, model="m") as again:
        assert again.port == port


def test_no_other_http_server_class_is_used():
    # Every server of the application and of its evidence scripts goes through LoopbackHTTPServer; the knowledge
    # smoke check cannot import the application before its arguments are read and repeats the same bind.
    found = [path.relative_to(ROOT).as_posix() for folder in ("app", "scripts") for path in (ROOT / folder).rglob("*.py")
             if path.name != "loopback_http.py" and re.search(r"\b(Threading)?HTTPServer\b",
                                                                path.read_text(encoding="utf8"))]
    assert found == ["scripts/knowledge/smoke_engine.py"]
    smoke = (ROOT / "scripts/knowledge/smoke_engine.py").read_text(encoding="utf8")
    assert "socketserver.TCPServer.server_bind(self)" in smoke
