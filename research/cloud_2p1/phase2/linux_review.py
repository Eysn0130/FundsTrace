"""Verified official DSH CLI on Linux for local diagnostics only.

No replacement model or alternate provider. Node permissions and a connection
guard bound the CLI. This is not the shipped Windows or Mac containment receipt.
"""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
from threading import Lock
from time import monotonic
from types import SimpleNamespace

from app.services import official_review_runtime as dsh, official_review_wire as wire
from app.services.desktop_model_trial import ProviderError
from . import linux_pins as pins
from .engine import PRIVATE, require

GUARD = Path(__file__).resolve().with_name("loopback.cjs")
BUDGET = GUARD.with_name("review_budget.cjs")
UNAVAILABLE = "review_isolation_unavailable"


class LinuxReview:
    """Private transport for the unchanged registered profile and approved local gate."""
    protocol = wire.CHAT

    def __init__(self):
        receipt = pins.full_tree()
        self.cli = pins.TREE / dsh.CLI
        self.install = SimpleNamespace(revision="linux-diagnostic-" + receipt["manifestSha256"])
        self.inventory = json.loads((pins.TREE / "manifest.json").read_bytes())
        self.running = None
        self.lock = Lock()
        self.closed = False
        self.events = []
        self._verify()

    def _verify(self):
        pins.reviewed()
        require(self.cli.is_file() and not self.cli.is_symlink()
                and pins.digest(self.cli) == self.inventory["files"][dsh.CLI], "unapproved CLI")
        require({p.name for p in pins.PROFILE.iterdir()} == dsh.PROFILE_FILES.keys(), "profile layout changed")
        for name, digest in dsh.PROFILE_FILES.items():
            source = pins.PROFILE / name
            require(source.is_file() and not source.is_symlink() and pins.digest(source) == digest,
                    "unapproved profile")
        return True

    def available(self):
        try:
            if not self.closed and self._verify():
                return None
        except (OSError, ValueError, KeyError):
            pass
        return UNAVAILABLE

    def interrupt(self):
        with self.lock:
            if self.running is not None and self.running.poll() is None:
                self.running.terminate()

    def cancel(self):
        self.closed = True
        self.interrupt()

    def run(self, material, *, protocol, gate_port, client_key, page_choices, before_request, deadline):
        payload = material.encode()
        if (protocol != wire.CHAT or not 1 <= gate_port <= 65535 or not 1 <= len(payload) <= 65536
                or self.available() is not None):
            raise ProviderError("official review unavailable")
        end = min(deadline, monotonic() + wire.DECISION_SECONDS)
        path = Path(tempfile.mkdtemp(prefix="dsh-", dir=PRIVATE / "tmp"))
        home, cache, empty = path / "home", path / "cache", path / "empty"
        profile = home / "profiles" / dsh.PROFILE
        for folder in (profile, cache, empty):
            folder.mkdir(mode=0o700, parents=True)
        for name, expected in dsh.PROFILE_FILES.items():
            data = (pins.PROFILE / name).read_bytes()
            require(sha256(data).hexdigest() == expected, "profile changed")
            with (profile / name).open("xb") as target:
                target.write(data)
        command = [str(pins.NODE), "--permission", "--allow-addons", "--no-global-search-paths",
                   "--allow-fs-read=" + str(pins.TREE), "--allow-fs-read=" + str(GUARD),
                   "--allow-fs-read=" + str(path), "--allow-fs-write=" + str(path),
                   "--allow-fs-read=" + str(BUDGET),
                   "--require", str(GUARD), "--require", str(BUDGET), str(self.cli), "--profile", dsh.PROFILE]
        if before_request is not None:
            before_request()
        event = {"payload": sha256(payload).hexdigest(), "bytes": len(payload)}
        self.events.append(event)
        if end <= monotonic():
            raise ProviderError("model deadline reached")
        env = dict(HOME=str(empty), DSH_HOME=str(home), TMPDIR=str(cache), XDG_CACHE_HOME=str(cache),
                   PATH="/usr/bin:/bin", DSH_TELEMETRY_DISABLED="1", NARB_DISABLE_NATIVE_CACHE="1",
                   FUNDS_TRACE_REVIEW_GATE=str(gate_port),
                   FUNDS_TRACE_REVIEW_KEY=client_key, FUNDS_TRACE_REVIEW_MS=str(max(1, int(1000*(end-monotonic())))))
        event["sdk_and_http_ms"] = int(env["FUNDS_TRACE_REVIEW_MS"])
        with self.lock:
            if self.closed or self.running is not None:
                raise ProviderError("official review not available")
            process = self.running = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                      stderr=subprocess.PIPE, cwd=empty, env=env,
                                                      start_new_session=True)
        try:
            try:
                out, err = process.communicate(payload, timeout=max(0, end - monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                event["timeout"] = True
                raise ProviderError("model deadline reached") from None
            event.update(exit=process.returncode, stdout=sha256(out).hexdigest())
            if not process.returncode:
                try:
                    proposal = wire.proposal(out.decode("utf-8"))
                except (UnicodeError, ValueError, RecursionError):
                    proposal = None
                if (type(proposal) is dict and proposal.keys() == {"choice"}
                        and isinstance(proposal["choice"], str) and len(proposal["choice"]) <= 80):
                    event["reported_choice"] = proposal["choice"]
            if process.returncode:
                # No key, prompt, raw CLI session, authorization header or stack in the public report.
                with (path / "error.log").open("xb") as f:
                    f.write(err.replace(client_key.encode(), b"[redacted]"))
                event["private_error_log"] = path.name
            return subprocess.CompletedProcess(command, process.returncode, out, err)
        finally:
            with self.lock:
                self.running = None
