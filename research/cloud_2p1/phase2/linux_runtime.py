"""Linux-only adapter to FundsTrace's ModelRuntime. No alternate endpoints or weights."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
import sys
from time import monotonic
from pathlib import Path

from . import linux_pins as pins
from .engine import PRIVATE, require


def owns_loopback(port, pid):
    """Match this exact server child, its fd and its IPv4 listening socket before any material."""
    try:
        proc = Path("/proc") / str(pid)
        if ((proc / "exe").resolve(strict=True) != pins.SERVER
                or (proc / "status").read_text().split("PPid:", 1)[1].split()[0] != str(os.getpid())):
            return False
        fds = set()
        for fd in (proc / "fd").iterdir():
            try:
                target = os.readlink(fd)
            except FileNotFoundError:
                continue
            if target.startswith("socket:["):
                fds.add(target)
        address = f"0100007F:{port:04X}"
        for line in (proc / "net/tcp").read_text().splitlines()[1:]:
            row = line.split()
            if row[1] == address and row[3] == "0A" and ("socket:[" + row[9] + "]") in fds:
                return True
    except (OSError, IndexError):
        pass
    return False


def verified_config():
    """Recheck full pins once per product process, then the product checks its file receipt on leases."""
    require(PRIVATE.resolve() == PRIVATE, "private installation only")
    pins.validate_llama()
    weights = pins.verified_weights()
    total = int(Path("/sys/fs/cgroup/memory.max").read_text())
    require(total >= 14 * 1024**3, "below desktop memory floor")
    return {"server": str(pins.SERVER), "weights": weights, "lowMemory": False}, total


@contextmanager
def engine(*, review_host=None):
    from app.services import model_runtime
    cfg, memory = verified_config()
    runtime = model_runtime.ModelRuntime(cfg, owner_check=owns_loopback, total_memory=memory, review_host=review_host)
    try:
        yield runtime
    finally:
        runtime.close()


def exchange(provider, packet, *, pair=None):
    from app.services import desktop_model_trial as native, model_runtime
    expected = native._first_packet(packet.text, packet.question, packet.options)
    pair = pair or provider._first_review.pair
    require(expected == pair.request and set(pair.responses) == set(model_runtime.FIRST), "request or roles")
    body = json.loads(pair.request)
    require(body == {"state": packet.text, "questions": {"choice": {
        "type": "choice", "instructions": packet.question, "criteria": dict(packet.options)}}}, "wire schema")
    requests = native._transport_receipts(provider.first_transport, sha256(expected).hexdigest(), len(expected))
    for role in model_runtime.FIRST:
        raw = pair.responses[role]
        reply = json.loads(raw, object_pairs_hook=native._distinct_keys)
        checked = native._checked_response(role, reply, frozenset(packet.options))
        require(checked == pair.answers[role], "first response mismatch")
        requests[role].update(response_sha256=sha256(raw.encode()).hexdigest(),
                              choice=checked.choice, confidence=checked.confidence)
    return requests


def _dispatch(event, args):
    current = WireLog.current
    if current is not None and event == "http.client.send":
        current.observe(event, args)


class WireLog:
    """Observe POST bodies sent on the actual loopback connections, never HTTP headers or keys."""

    current = None
    installed = False

    def __init__(self):
        require(WireLog.current is None, "one exchange at a time")
        self.open = {}
        self.posts = []
        self.started = monotonic()
        self.active = True
        if not WireLog.installed:
            sys.addaudithook(_dispatch)
            WireLog.installed = True
        WireLog.current = self

    def observe(self, event, args):
        if not self.active or event != "http.client.send":
            return
        conn, data = args
        if conn.host != "127.0.0.1" or not isinstance(data, bytes):
            return
        if data.startswith(b"POST "):
            path = data.split(b" ", 2)[1].decode("ascii")
            if path in ("/v1/systemone", "/v1/chat/completions", "/tokenize"):
                self.open[conn] = path
        elif conn in self.open:
            self.posts.append((self.open.pop(conn), conn.port, data, round(monotonic()-self.started, 3)))

    def close(self):
        self.active = False
        self.open.clear()
        if WireLog.current is self:
            WireLog.current = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def summary(self):
        return [dict(path=path, sent_s=t, bytes=len(body), sha256=sha256(body).hexdigest())
                for path, _, body, t in self.posts]

    def check_first(self, packet, ports):
        from app.services import desktop_model_trial as native
        first = [(port, body) for path, port, body, _ in self.posts if path == "/v1/systemone"]
        expected = native._first_packet(packet.text, packet.question, packet.options)
        require(len(ports) == len(set(ports)) and first == [(p, expected) for p in ports], "first delivery")


def smoke():
    from app.services import desktop_model_trial as native, model_runtime
    from .. import holdout, mapping
    # Separate synthetic development question. Never any blinded evaluation position.
    sample = next(iter(holdout.decks(seed=501821)[0].values()))
    packet = mapping.material(sample)
    require(not isinstance(packet, str), "invalid development packet")
    with engine() as runtime:
        print("ready for first judges", flush=True)
        try:
            with runtime.lease(model_runtime.FIRST) as provider:
                provider.begin_decision()
                ports = [provider.endpoints[r][1] for r in model_runtime.FIRST]
                wire = WireLog()
                try:
                    answers = native.first_answers(provider, packet.text, packet.question, packet.options, None)
                    require(answers is not None, "first exchange unavailable")
                    wire.check_first(packet, ports)
                    print(json.dumps(exchange(provider, packet), sort_keys=True), flush=True)
                finally:
                    print(json.dumps(dict(seconds=round(monotonic()-wire.started, 2), posts=wire.summary(),
                                          transport=provider.first_transport), sort_keys=True), flush=True)
                    wire.close()
        finally:
            if runtime.last_start_failure:
                print("start failure", runtime.last_start_failure, flush=True)


if __name__ == "__main__":
    smoke()
