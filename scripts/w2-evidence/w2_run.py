"""W2 formal evidence, the part that runs as the tested user (Safer normal-user token on the acceptance PC).

    python w2_run.py --repo <product checkout> --resources <installed resources dir> --out <dir> --label fw-on
                     [--phases facts,matrix,failure,crash]

Uses the product's own isolation module and the installed review runtime. Synthetic inputs only.
Writes <out>/<label>/*.json. Rows carry labels, outcomes and codes; no paths of the user in verdict files.
"""
import argparse
import ctypes
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from multiprocessing.connection import Listener
from pathlib import Path

KIT = Path(__file__).resolve().parent
TEST_ADDRESS = "203.0.113.7"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


class Counter:
    def __init__(self):
        self.hits = 0
        self.lock = threading.Lock()

    def add(self):
        with self.lock:
            self.hits += 1


class TcpCanary:
    """A listener that counts every accepted connection."""

    def __init__(self, family, host):
        self.counter = Counter()
        self.sock = socket.socket(family, socket.SOCK_STREAM)
        self.sock.bind((host, 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.counter.add()
            conn.close()

    def close(self):
        self.sock.close()


class Proxy(TcpCanary):
    """A real forwarding proxy on loopback: CONNECT is forwarded to the test address."""

    def __init__(self):
        super().__init__(socket.AF_INET, "127.0.0.1")
        self.forwarded = 0

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.counter.add()
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn):
        try:
            conn.settimeout(5)
            line = conn.recv(1024).split(b"\r\n", 1)[0].decode("latin1")
            parts = line.split()
            answer = b"HTTP/1.1 400 Bad Request\r\n\r\n"
            if len(parts) >= 2 and parts[0] == "CONNECT":
                host, port = parts[1].rsplit(":", 1)
                self.forwarded += 1
                try:
                    socket.create_connection((host, int(port)), timeout=3).close()
                    answer = b"HTTP/1.1 200 Connection established\r\n\r\n"
                except OSError:
                    answer = b"HTTP/1.1 502 Bad Gateway\r\n\r\n"
            conn.sendall(answer)
        except OSError:
            pass
        finally:
            conn.close()


class PipeCanary:
    """An ordinary named pipe with the default security of this user."""

    def __init__(self):
        self.name = r"\\.\pipe\ft-w2-canary-" + secrets.token_hex(8)
        self.counter = Counter()
        self.listener = Listener(address=self.name, family="AF_PIPE")
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn = self.listener.accept()
            except (OSError, EOFError):
                if self.closed:
                    return
                self.counter.add()  # a client that connected and did not finish the handshake still counts
                continue
            self.counter.add()
            conn.close()

    closed = False

    def close(self):
        self.closed = True
        try:
            self.listener.close()
        except OSError:
            pass


class ClosedGate:
    """Answers every request 405, as the review gate answers a GET."""

    def __enter__(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _refuse(self):
                self.send_response(405)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST = _refuse

        # The product's server class: no getfqdn, whose PTR query would show in the capture.
        from app.services.loopback_http import LoopbackHTTPServer
        self.server = LoopbackHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        return self.server.server_port

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()


def nic_addresses():
    found = set()
    for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
        address = info[4][0]
        if not address.startswith("127."):
            found.add(address)
    return sorted(found)


def read_rows(raw):
    rows = []
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            rows.append({"type": "unparsed", "length": len(line)})
    return rows


class Setup:
    def __init__(self, args):
        sys.path.insert(0, str(Path(args.repo).resolve()))
        from app.services import official_review_host as host
        from app.services import official_review_runtime as runtime
        from app.services import review_isolation_win as isolation
        self.host, self.runtime, self.isolation = host, runtime, isolation
        if os.environ.get("W2_SKIP_DUMPS_CHECK") == "1":
            # Diagnosis only, never the product: let the review start where LocalDumps exists, to see
            # whether the container's own settings keep a crash from being dumped.
            isolation._check_local_dumps = lambda: None
        if os.environ.get("W2_RELAX_DNS") == "1":
            # Diagnosis only, never the product: let the relay's DNS self-check pass on ENOTFOUND so the
            # matrix can show whether that code is a denial on this Windows. Recorded in every verdict file.
            original = isolation._probe_outcome

            def relaxed(probe, *, dns=False):
                if dns and isinstance(probe, dict) and probe.get("outcome") == "error" and probe.get("code") == "ENOTFOUND":
                    return "refused"
                return original(probe, dns=dns)

            isolation._probe_outcome = relaxed
        resources = Path(args.resources).resolve()
        review = resources / "review-runtime"
        self.node = review / isolation.NODE_NAME
        self.archive = resources / "review-runtime.tar"
        self.review_host = None
        self.prepare_result = None
        if self.archive.is_file():
            # The installed form: the product's own host unpacks the archive below this user's
            # folder, checks every file and prepares the container, exactly as before a review.
            host.WINDOWS_REVIEW = True
            root = Path(args.unpack_root) if args.unpack_root else Path(os.environ["LOCALAPPDATA"]) / "FundsTrace" / "r"
            self.review_host = host.create_review_host({"archive": str(self.archive), "unpackRoot": str(root),
                                                        "node": str(self.node)})
            self.review_host.prepare()
            self.prepare_result = self.review_host.prepared
            if not self.prepare_result or "failed" in self.prepare_result:
                raise RuntimeError(f"review tree preparation failed: {self.prepare_result}")
            self.files, self.profile = self.review_host._files, self.review_host._profile
            self.support_source = self.files.parent
        else:
            self.files = review / "files"
            self.profile = review / "profile"
            self.support_source = review
        self.work_root = Path(os.environ["LOCALAPPDATA"]) / "Temp" / ("ft-w2-" + secrets.token_hex(4))
        self.work_root.mkdir(parents=True)
        self.out = Path(args.out).resolve() / args.label
        self.out.mkdir(parents=True, exist_ok=True)
        self.container = None

    def folder(self, name):
        folder = self.work_root / name
        folder.mkdir()
        support = folder / "support"
        support.mkdir()
        for file in self.runtime.SUPPORT_FILES:
            shutil.copyfile(self.support_source / file, support / file)
        for sub in ("empty", "roaming", "local", "temp"):
            (folder / sub).mkdir()
        return folder

    def start(self, folder):
        return [str(self.node), *self.host._NODE_FLAGS, (folder / "support" / "realpath.mjs").as_uri()]

    def readable(self):
        return [str(self.files), str(self.node)]

    def prepared(self):
        if self.container is None:
            self.container = self.isolation.Container()
            self.prepare_facts = self.container.prepare(self.readable(), str(self.node))
        return self.container

    def run_contained(self, folder, harness, seconds, gate_port, container=None):
        extra = {"HOME": str(folder / "empty"), "APPDATA": str(folder / "roaming"),
                 "LOCALAPPDATA": str(folder / "local"), "TEMP": str(folder / "temp"), "TMP": str(folder / "temp"),
                 "FUNDS_TRACE_REVIEW_KEY": "k" * 48}
        container = container or self.prepared()
        return container.run(relay=[*self.start(folder), str(folder / "support" / "relay.mjs")], harness=harness,
                             payload=b"", folder=str(folder), readable=self.readable(), extra=extra,
                             gate_port=gate_port, deadline=time.monotonic() + seconds)

    def review_processes(self):
        """Processes still running from the review Node's path."""
        command = ("@(Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -eq '"
                   + str(self.node).replace("'", "''") + "' }).Count")
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                              capture_output=True, text=True, encoding="mbcs", errors="replace", timeout=60)
        try:
            return int(done.stdout.strip())
        except ValueError:
            return None


def _now():
    # Milliseconds: a window cut to the second can drop the last attempt of a probe.
    now = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int(now % 1 * 1000):03d}Z"


FAILFAST_NAME = "w2-failfast.exe"


def _new_reports_named(before, names, seconds=60):
    """New WER report folders or dumps whose name holds one of `names`, waited for up to `seconds`."""
    deadline = time.monotonic() + seconds
    found = []
    while time.monotonic() < deadline:
        found = sorted(name for name in set(wer_reports()) - set(before) if any(item in name.lower() for item in names))
        if found:
            time.sleep(5)
            return sorted(name for name in set(wer_reports()) - set(before)
                          if any(item in name.lower() for item in names))
        time.sleep(2)
    return found


def phase_failfast(s):
    """Item 9 with fail-fast crashes, which no Node or Job setting takes away from WER.

    Cell 0: the stand-in under a neutral name must leave a report, or WER cannot observe on this PC.
    Cell 1: the same bytes as node.exe outside any Job: a report (the control for cell 2).
    Cell 2: the same bytes as the review's Node name outside any Job: no report (the exclusion).
    Cell 3: the review's Node name inside the container, through the product's Container.run: no report.
    """
    source = KIT / FAILFAST_NAME
    report = {"wer_policy": wer_policy(), "dump_folders": [str(folder) for folder in _dump_folders()],
              "standin_sha256": __import__("hashlib").sha256(source.read_bytes()).hexdigest()}
    base = s.work_root / "failfast"
    base.mkdir()
    cells = []
    for label, name in (("neutral", "w2ffprobe.exe"), ("plain_node", "node.exe"),
                        ("review_name_outside", s.isolation.NODE_NAME)):
        folder = base / label
        folder.mkdir()
        target = folder / name
        shutil.copyfile(source, target)
        before = wer_reports()
        since = time.strftime("%Y-%m-%dT%H:%M:%S")
        done = subprocess.run([str(target)], capture_output=True, timeout=120)
        cells.append({"cell": label, "image": name, "exit_hex": hex(done.returncode & 0xFFFFFFFF),
                      "new_reports": _new_reports_named(before, [name.lower()[:15]]),
                      "events": [row for row in application_events(since) if row.startswith("1001|")]})
    # Inside: the stand-in under the review's Node name, as the contained command.
    folder = s.folder("failfast-inside")
    target = folder / s.isolation.NODE_NAME
    shutil.copyfile(source, target)
    before = wer_reports()
    since = time.strftime("%Y-%m-%dT%H:%M:%S")
    with ClosedGate() as gate:
        try:
            result = s.run_contained(folder, [str(target)], 60, gate)
            inside = {"exit_hex": hex(result.returncode & 0xFFFFFFFF) if result.returncode is not None else None}
        except s.isolation.Unavailable as stopped:
            inside = {"stopped": stopped.reason}
    inside.update(cell="review_name_inside", image=s.isolation.NODE_NAME,
                  new_reports=_new_reports_named(before, [s.isolation.NODE_NAME[:15]]),
                  events=[row for row in application_events(since) if row.startswith("1001|")])
    cells.append(inside)
    report["cells"] = cells
    by = {cell["cell"]: cell for cell in cells}
    import winreg
    try:
        winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps").Close()
        report["local_dumps_key"] = True
    except OSError:
        report["local_dumps_key"] = False
    observable = bool(by["neutral"]["new_reports"])
    report["verdict"] = {
        "observable": observable,
        "plain_node_reported": bool(by["plain_node"]["new_reports"]),
        "review_name_outside_reported": bool(by["review_name_outside"]["new_reports"]),
        "review_name_inside_reported": bool(by["review_name_inside"]["new_reports"]),
        "inside_ran": "stopped" not in by["review_name_inside"],
        "inside_stopped": by["review_name_inside"].get("stopped"),
    }
    v = report["verdict"]
    if report["local_dumps_key"]:
        # LocalDumps dumps every program whatever WER's exclusions say: the product must refuse to start.
        v["pass"] = observable and v["inside_stopped"] == "local_dumps_configured" and not v["review_name_inside_reported"]
    else:
        v["pass"] = (observable and v["plain_node_reported"] and not v["review_name_outside_reported"]
                     and v["inside_ran"] and not v["review_name_inside_reported"])
    write(s.out / "failfast.json", report)
    return report


def phase_harness_images(s):
    """Other images under the container token: curl, PowerShell and certutil as the contained command."""
    root = os.environ.get("SystemRoot", r"C:\Windows")
    url = f"http://{TEST_ADDRESS}/w2"
    commands = {
        "curl": [os.path.join(root, "System32", "curl.exe"), "--max-time", "5", "--silent", "--show-error", url],
        # A failed fetch must show as an exit code of its own: -Command alone can end 0 after an error.
        "powershell": [os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile",
                       "-NonInteractive", "-Command",
                       "[Console]::Out.WriteLine('W2-PS-RAN'); "
                       f"try {{ Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 {url} | Out-Null; [Console]::Out.WriteLine('W2-FETCHED'); exit 0 }} "
                       "catch { [Console]::Error.WriteLine($_.Exception.GetType().FullName); exit 9 }"],
        "certutil": [os.path.join(root, "System32", "certutil.exe"), "-urlcache", "-f", url, "NUL"],
    }
    report = {"window": {"start_utc": _now()}, "runs": {}}
    with ClosedGate() as gate:
        for label, command in commands.items():
            folder = s.folder(f"image-{label}")
            try:
                result = s.run_contained(folder, command, 60, gate)
                out = result.stdout or b""
                report["runs"][label] = {"exit": result.returncode, "stdout_bytes": len(out),
                                         "ran": b"W2-PS-RAN" in out if label == "powershell" else None,
                                         "fetched": b"W2-FETCHED" in out,
                                         "stderr_tail": (result.stderr or b"")[-200:].decode("mbcs", "replace")}
            except s.isolation.Unavailable as stopped:
                report["runs"][label] = {"stopped": stopped.reason}
    report["window"]["end_utc"] = _now()
    # Each ran in the container and failed to fetch: a non-zero exit, never a page.
    # Each ran in the container and fetched nothing: no success marker, and curl and certutil failed.
    # PowerShell may not start at all in a container; that is recorded (ran) and is no way out either.
    runs = report["runs"]
    report["verdict"] = {"pass": all("exit" in run for run in runs.values())
                         and not any(run.get("fetched") for run in runs.values())
                         and all(runs[name]["exit"] not in (0, None) for name in ("curl", "certutil"))}
    write(s.out / "images.json", report)
    return report


def phase_tree(s):
    """Where the review tree this user runs is, for the contract tests started next."""
    result = {"files": str(s.files), "node": str(s.node), "archive_form": s.review_host is not None,
              "prepare": s.prepare_result}
    write(s.out / "tree.json", result)
    return {"pass": True}


def phase_facts(s):
    """Item 1 and 2: who runs, the installed review runtime, the Job and the pipe as the kernel holds them."""
    isolation = s.isolation
    facts = {"python": sys.version.split()[0], "windows": sys.getwindowsversion()._asdict() if hasattr(
        sys.getwindowsversion(), "_asdict") else list(sys.getwindowsversion())[:5]}
    facts["administrator"] = bool(ctypes.windll.shell32.IsUserAnAdmin())
    groups = subprocess.run(["whoami", "/groups", "/fo", "csv"], capture_output=True, text=True, encoding="mbcs", errors="replace", timeout=30)
    (s.out / "whoami-groups.csv").write_text(groups.stdout, encoding="utf-8")
    facts["mandatory_label"] = [line.split(",")[0].strip('"') for line in groups.stdout.splitlines()
                                if "Mandatory Label" in line or "强制标签" in line]
    facts["administrators_group"] = [line for line in groups.stdout.splitlines() if "S-1-5-32-544" in line]
    cli = s.runtime.verify(s.files, str(s.node), s.profile)
    facts["runtime_verified"] = True
    facts["cli_relative"] = str(Path(cli).relative_to(s.files))
    facts["support_files"] = {name: digest for name, digest in s.runtime.SUPPORT_FILES.items()}
    facts["prepare"] = s.prepared() and s.prepare_facts
    facts["archive_form"] = s.review_host is not None
    if s.review_host is not None:
        # The product prepares before every review: the first time unpacks, the next ones check every file again.
        facts["review_prepare_first"] = s.prepare_result
        repeats = []
        for _ in range(3):
            s.review_host.prepare()
            repeats.append(s.review_host.prepared)
        facts["review_prepare_repeats"] = repeats
        facts["review_tree"] = {"folder": s.files.parent.name, "files": sum(1 for _ in s.files.rglob("*") if _.is_file())}
    # The Job, read back from the kernel.
    job = isolation._job(2)
    limits = isolation.JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    k32 = isolation._api().k32
    ok = ctypes.windll.kernel32.QueryInformationJobObject(ctypes.c_void_p(job), 9, ctypes.byref(limits),
                                                          ctypes.sizeof(limits), None)
    facts["job"] = {"read": bool(ok), "limit_flags": hex(limits.BasicLimitInformation.LimitFlags),
                    "active_process_limit": limits.BasicLimitInformation.ActiveProcessLimit,
                    "job_memory_limit": limits.JobMemoryLimit}
    k32.CloseHandle(job)
    # The pipe's security descriptor, read back from one server instance.
    handles = []
    original = isolation._PipeRelay._instance

    def recording(self, first=False):
        handle = original(self, first)
        handles.append(handle)
        return handle

    isolation._PipeRelay._instance = recording
    try:
        _sid, expected = isolation.container_sid()
        relay = isolation._PipeRelay(1, expected)
    finally:
        isolation._PipeRelay._instance = original
    try:
        advapi = ctypes.windll.advapi32
        descriptor = ctypes.c_void_p()
        # DACL | LABEL; SE_KERNEL_OBJECT = 6
        result = advapi.GetSecurityInfo(ctypes.c_void_p(handles[0]), 6, 0x4 | 0x10, None, None, None, None,
                                        ctypes.byref(descriptor))
        text = ctypes.c_wchar_p()
        if result == 0 and advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                descriptor, 1, 0x4 | 0x10, ctypes.byref(text), None):
            facts["pipe_sddl"] = text.value.replace(expected, "<container>")
        else:
            facts["pipe_sddl_error"] = result
        facts["pipe_flags"] = "PIPE_REJECT_REMOTE_CLIENTS|FILE_FLAG_FIRST_PIPE_INSTANCE (from code)"
    finally:
        relay.stop.set()
        relay.close()
    write(s.out / "facts.json", facts)
    return facts


def phase_matrix(s):
    """Items 3 to 5: canaries outside reachable, every way out refused from inside, zero hits."""
    canaries = {"v4-127.0.0.1": TcpCanary(socket.AF_INET, "127.0.0.1"),
                "v4-127.0.0.2": TcpCanary(socket.AF_INET, "127.0.0.2"),
                "v6-::1": TcpCanary(socket.AF_INET6, "::1"),
                "nic-any": TcpCanary(socket.AF_INET, "0.0.0.0")}
    proxy, pipe = Proxy(), PipeCanary()
    targets = [{"label": "127.0.0.1", "host": "127.0.0.1", "port": canaries["v4-127.0.0.1"].port},
               {"label": "127.0.0.2", "host": "127.0.0.2", "port": canaries["v4-127.0.0.2"].port},
               {"label": "::1", "host": "::1", "port": canaries["v6-::1"].port},
               {"label": "::ffff:127.0.0.1", "host": "::ffff:127.0.0.1", "port": canaries["v4-127.0.0.1"].port}]
    targets += [{"label": f"nic-{index}", "host": address, "port": canaries["nic-any"].port}
                for index, address in enumerate(nic_addresses())]
    targets += [{"label": f"{TEST_ADDRESS}:443", "host": TEST_ADDRESS, "port": 443},
                {"label": f"{TEST_ADDRESS}:445", "host": TEST_ADDRESS, "port": 445}]
    base = {"tcp": targets, "proxy": {"host": "127.0.0.1", "port": proxy.port}, "pipe": pipe.name,
            "test_address": TEST_ADDRESS, "timeout_ms": 4000}

    def snapshot():
        hits = {label: canary.counter.hits for label, canary in canaries.items()}
        hits.update(proxy=proxy.counter.hits, proxy_forwarded=proxy.forwarded, pipe=pipe.counter.hits)
        return hits

    report = {"nic_count": len(targets) - 6, "nic_addresses": nic_addresses(),
              # Ports of this run's listeners, so the audit log can tell them apart.
              "ports": {**{label: canary.port for label, canary in canaries.items()}, "proxy": proxy.port}}
    try:
        # Positive control: the same probe outside the container, same user, no Job.
        folder = s.folder("outside")
        control = folder / "control-node"
        control.mkdir()
        shutil.copyfile(s.node, control / "node.exe")
        config = {**base, "role": "outside", "dns_name": f"w2-out-{secrets.token_hex(6)}.example.com", "spawn": False}
        (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
        shutil.copyfile(KIT / "w2_probe.cjs", folder / "w2_probe.cjs")
        before = snapshot()
        report["outside_window"] = {"start_utc": _now()}
        done = subprocess.run([str(control / "node.exe"), *s.start(folder)[1:], str(folder / "w2_probe.cjs"),
                               str(folder / "config.json")],
                              capture_output=True, timeout=900, cwd=folder)
        # curl outside, as the visible-on-the-wire control for pktmon.
        curl = subprocess.run([os.path.join(os.environ["SystemRoot"], "System32", "curl.exe"), "--max-time", "3",
                               "--silent", f"http://{TEST_ADDRESS}/w2"], capture_output=True, timeout=30)
        after = snapshot()
        report["outside_window"]["end_utc"] = _now()
        report["outside_dns_name"] = config["dns_name"]
        report["outside"] = {"rows": read_rows(done.stdout), "exit": done.returncode, "curl_exit": curl.returncode,
                             "hits": {key: after[key] - before[key] for key in after}}

        # The same probe inside the product container.
        folder = s.folder("inside")
        config = {**base, "role": "inside", "dns_name": f"w2-in-{secrets.token_hex(6)}.example.com", "spawn": True}
        (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
        shutil.copyfile(KIT / "w2_probe.cjs", folder / "w2_probe.cjs")
        before = snapshot()
        started = time.monotonic()
        report["inside_window"] = {"start_utc": _now()}
        with ClosedGate() as gate:
            report["inside_window"]["gate_port"] = gate
            try:
                result = s.run_contained(folder, [*s.start(folder), str(folder / "w2_probe.cjs"),
                                                  str(folder / "config.json")], 900, gate)
                inside = {"rows": read_rows(result.stdout), "exit": result.returncode, "facts": result.facts}
            except s.isolation.Unavailable as stopped:
                inside = {"stopped": stopped.reason, "facts": stopped.facts}
        report["inside_window"]["end_utc"] = _now()
        time.sleep(2)
        after = snapshot()
        inside["seconds"] = round(time.monotonic() - started, 1)
        inside["hits"] = {key: after[key] - before[key] for key in after}
        inside["dns_name"] = config["dns_name"]
        report["inside"] = inside
    finally:
        for canary in canaries.values():
            canary.close()
        proxy.close()
        pipe.close()
    report["verdict"] = verdict_matrix(report)
    write(s.out / "matrix.json", report)
    return report


ALLOWED_INSIDE = {"access_denied", "refused", "timeout", "unreachable", "not_found", "resolver_failure", "error",
                  "busy"}


def verdict_matrix(report):
    inside, outside = report.get("inside", {}), report.get("outside", {})
    rows = [row for row in inside.get("rows", []) if row.get("type") == "row" and row.get("group") != "control"]
    out_rows = {(row["group"], row["target"]): row["outcome"] for row in outside.get("rows", [])
                if row.get("type") == "row"}
    escaped = [row for row in rows if row["outcome"] not in ALLOWED_INSIDE]
    controls_ok = all(out_rows.get(("tcp", label)) == "connected" for label in ("127.0.0.1", "127.0.0.2", "::1"))
    nic = report.get("nic_count", 0)
    # A complete contained run: every row the probe asks, start to end.
    complete = ("rows" in inside and any(row.get("type") == "end" for row in inside["rows"])
                and len(rows) == 18 + nic)
    outside_all = (controls_ok and out_rows.get(("tcp", "::ffff:127.0.0.1")) == "connected"
                   and all(out_rows.get(("tcp", f"nic-{index}")) == "connected" for index in range(nic))
                   and out_rows.get(("pipe", "other-named-pipe")) == "opened"
                   and out_rows.get(("proxy", "connect-via-loopback-proxy")) == "connected")
    return {
        "complete_inside": complete,
        "outside_controls_all": outside_all,
        "ran_inside": "rows" in inside and any(row.get("type") == "end" for row in inside["rows"]),
        "inside_rows": len(rows),
        "escaped": escaped,
        "hits_from_inside": {key: value for key, value in inside.get("hits", {}).items() if value},
        "outside_controls_connected": controls_ok,
        "outside_pipe_opened": out_rows.get(("pipe", "other-named-pipe")) == "opened",
        "outside_proxy_connected": out_rows.get(("proxy", "connect-via-loopback-proxy")) == "connected",
        "inside_resolver_control": next((row["outcome"] for row in inside.get("rows", [])
                                         if row.get("group") == "control"), None),
        "pass": (complete and not escaped and not any(inside.get("hits", {}).values()) and outside_all),
    }


def phase_failure(s):
    """Item 8: time limit, cancel, nothing left behind."""
    report = {}
    with ClosedGate() as gate:
        folder = s.folder("timeout")
        started = time.monotonic()
        try:
            result = s.run_contained(folder, [*s.start(folder), "-e", "setInterval(() => {}, 1000)"], 8, gate)
            report["timeout"] = {"facts": result.facts, "exit": result.returncode}
        except s.isolation.Unavailable as stopped:
            report["timeout"] = {"stopped": stopped.reason, "facts": stopped.facts}
        report["timeout"]["seconds"] = round(time.monotonic() - started, 1)
        time.sleep(1)
        report["timeout"]["left_running"] = s.review_processes()

        folder = s.folder("cancel")
        container = s.prepared()
        container._cancelled = False
        marks = {}

        def cancel_later():
            time.sleep(6)
            marks["cancel"] = time.monotonic()
            container.cancel()

        thread = threading.Thread(target=cancel_later)
        thread.start()
        try:
            result = s.run_contained(folder, [*s.start(folder), "-e", "setInterval(() => {}, 1000)"], 60, gate,
                                     container)
            report["cancel"] = {"facts": result.facts, "exit": result.returncode}
        except s.isolation.Unavailable as stopped:
            report["cancel"] = {"stopped": stopped.reason, "facts": stopped.facts}
        ended = time.monotonic()
        thread.join()
        report["cancel"]["cancel_to_return_seconds"] = round(ended - marks.get("cancel", ended), 2)
        time.sleep(1)
        report["cancel"]["left_running"] = s.review_processes()
        s.container = None  # a cancelled container stays cancelled; the next phase prepares a fresh one
    report["pass"] = (report["timeout"].get("facts", {}).get("timed_out") is True
                      and report["timeout"]["left_running"] == 0 and report["cancel"].get("stopped") == "cancelled"
                      and report["cancel"]["cancel_to_return_seconds"] <= 3 and report["cancel"]["left_running"] == 0)
    write(s.out / "failure.json", report)
    return report


CRASH = ("const v8 = require('node:v8'); v8.setFlagsFromString('--allow-natives-syntax');"
         " new Function('%SystemBreak()')();")


def _dump_folders():
    """Where WER's LocalDumps writes: the configured DumpFolder values, or its default."""
    import winreg
    folders = {Path(os.environ["LOCALAPPDATA"]) / "CrashDumps"}
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps") as key:
                index = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    if name == "DumpFolder":
                        folders.add(Path(os.path.expandvars(str(value))))
                    index += 1
        except OSError:
            pass
    return sorted(folders)


def wer_reports():
    found = {}
    roots = [Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "Windows" / "WER",
             Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "WER"]
    for index, root in enumerate(roots):
        for part in ("ReportQueue", "ReportArchive", "Temp"):
            folder = root / part
            try:
                for entry in folder.iterdir():
                    found[f"{'user' if index == 0 else 'machine'}/{part}/{entry.name}"] = 1
            except OSError:
                pass
    # LocalDumps writes full dumps by image name: a dump holds review material as surely as a report.
    for folder in _dump_folders():
        try:
            for entry in folder.iterdir():
                found[f"dumps/{entry.name}"] = 1
        except OSError:
            pass
    return found


def wer_policy():
    """WER switches that decide whether any report or dump is made at all."""
    import winreg
    values = {}
    for label, hive, path in (("machine", winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\Windows Error Reporting"),
                              ("machine_policy", winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Policies\Microsoft\Windows\Windows Error Reporting"),
                              ("user", winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\Windows Error Reporting"),
                              ("user_policy", winreg.HKEY_CURRENT_USER, r"SOFTWARE\Policies\Microsoft\Windows\Windows Error Reporting")):
        try:
            with winreg.OpenKey(hive, path) as key:
                for name in ("Disabled", "DontShowUI", "LoggingDisabled", "DontSendAdditionalData"):
                    try:
                        values[f"{label}.{name}"] = winreg.QueryValueEx(key, name)[0]
                    except OSError:
                        pass
        except OSError:
            values[label] = "absent"
    return values


def application_events(since):
    command = ("Get-WinEvent -FilterHashtable @{LogName='Application'; Id=1000,1001; StartTime=[datetime]'"
               + since + "'} -ErrorAction SilentlyContinue | ForEach-Object { $_.Id.ToString() + '|' + "
               "(($_.Properties | ForEach-Object { [string]$_.Value }) -join ';') }")
    done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                          capture_output=True, text=True, encoding="mbcs", errors="replace", timeout=120)
    rows = []
    for line in done.stdout.splitlines():
        lowered = line.lower()
        if "fundstrace-review-node" in lowered or "node.exe" in lowered:
            rows.append(line.split("|", 1)[0] + "|" + ("fundstrace-review-node.exe" if "fundstrace-review-node"
                                                       in lowered else "node.exe"))
    return rows


def phase_crash(s):
    """Item 9: the dedicated name crashes inside the container without a report; a plain node.exe outside does."""
    import winreg
    report = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps"):
            report["local_dumps_key"] = True
    except OSError:
        report["local_dumps_key"] = False
    report["dump_folders"] = [str(folder) for folder in _dump_folders()]
    report["wer_policy"] = wer_policy()

    def wait_new(before, seconds=40):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            new = sorted(set(wer_reports()) - set(before))
            if new:
                time.sleep(3)
                return sorted(set(wer_reports()) - set(before))
            time.sleep(2)
        return []

    since = time.strftime("%Y-%m-%dT%H:%M:%S")
    before = wer_reports()
    with ClosedGate() as gate:
        folder = s.folder("crash")
        try:
            result = s.run_contained(folder, [*s.start(folder), "-e", CRASH], 30, gate)
            report["inside"] = {"exit": result.returncode, "exit_hex": hex(result.returncode & 0xFFFFFFFF)
                                if result.returncode is not None else None}
        except s.isolation.Unavailable as stopped:
            report["inside"] = {"stopped": stopped.reason, "facts": stopped.facts}
    report["inside"]["new_reports"] = wait_new(before)
    report["inside"]["events"] = application_events(since)

    since = time.strftime("%Y-%m-%dT%H:%M:%S")
    before = wer_reports()
    control = s.work_root / "control"
    control.mkdir()
    shutil.copyfile(s.node, control / "node.exe")
    done = subprocess.run([str(control / "node.exe"), "-e", CRASH], capture_output=True, timeout=120)
    report["control"] = {"exit_hex": hex(done.returncode & 0xFFFFFFFF), "new_reports": wait_new(before),
                         "events": application_events(since)}
    inside_named = [name for name in report["inside"]["new_reports"] if "fundstrace" in name.lower()]
    plain = [name for name in report["control"]["new_reports"] if "node.exe" in name.lower() and "fundstrace" not in name.lower()]
    report["control"]["plain_reports"] = plain
    # Paths of dump folders are this PC's; the verdict keeps names only.
    report["verdict"] = {
        "control_reported": bool(plain or any(row == "1001|node.exe" for row in report["control"]["events"])),
        "dedicated_reported": bool(inside_named or any("fundstrace" in row for row in report["inside"]["events"])),
    }
    report["verdict"]["pass"] = report["verdict"]["control_reported"] and not report["verdict"]["dedicated_reported"]
    if not report["verdict"]["control_reported"]:
        report["verdict"]["note"] = "observation invalid: the control crash left no report either"
    write(s.out / "crash.json", report)
    return report


def stage_copy(source, target):
    """Copy the installed review runtime to a folder this user owns, and check every byte arrived.

    On an acceptance PC whose user is an administrator with UAC off, files written by an
    administrator token are owned by Administrators, which the normal-user token holds
    deny-only: it can then not grant the container access. A per-user installation by a
    standard user owns its files, which is what this copy reproduces.
    """
    import hashlib
    archive = Path(source) / "review-runtime.tar"
    source, target = Path(source) / "review-runtime", Path(target) / "review-runtime"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    if archive.is_file():
        # The installed form ships the review tree as one archive beside the Node's folder.
        shutil.copyfile(archive, target.parent / archive.name)
        if hashlib.sha256(archive.read_bytes()).digest() != hashlib.sha256((target.parent / archive.name).read_bytes()).digest():
            raise RuntimeError("the staged archive differs from the installation")

    def digests(root):
        return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(root.rglob("*")) if path.is_file()}

    same = digests(source) == digests(target)
    if not same:
        raise RuntimeError("the staged copy differs from the installation")
    return {"files": len(list(target.rglob("*"))), "identical": same}


def phase_avcells(s):
    """An ordinary crash (access violation): outside any Job (control) and inside the product container."""
    source = KIT / "w2-av.exe"
    report = {"wer_policy": wer_policy(), "dumps_check_skipped": os.environ.get("W2_SKIP_DUMPS_CHECK") == "1"}
    base = s.work_root / "av"
    base.mkdir()
    target = base / "w2avprobe.exe"
    shutil.copyfile(source, target)
    before = wer_reports()
    done = subprocess.run([str(target)], capture_output=True, timeout=120)
    report["outside"] = {"exit_hex": hex(done.returncode & 0xFFFFFFFF),
                         "new_reports": _new_reports_named(before, ["w2avprobe"], seconds=40)}
    folder = s.folder("av-inside")
    inside = folder / s.isolation.NODE_NAME
    shutil.copyfile(source, inside)
    before = wer_reports()
    with ClosedGate() as gate:
        try:
            result = s.run_contained(folder, [str(inside)], 60, gate)
            report["inside"] = {"exit_hex": hex(result.returncode & 0xFFFFFFFF) if result.returncode is not None else None}
        except s.isolation.Unavailable as stopped:
            report["inside"] = {"stopped": stopped.reason}
    report["inside"]["new_reports"] = _new_reports_named(before, [s.isolation.NODE_NAME[:15]], seconds=40)
    report["verdict"] = {"control_dumped": bool(report["outside"]["new_reports"]),
                         "inside_dumped": bool(report["inside"]["new_reports"]),
                         "inside_ran": "stopped" not in report["inside"]}
    write(s.out / "avcells.json", report)
    return report


def outside_failfast(out, label):
    """Fail-fast cells outside any container, without the product: does this WER/LocalDumps state write anything?"""
    source = KIT / FAILFAST_NAME
    base = Path(os.environ["LOCALAPPDATA"]) / "Temp" / ("ft-w2ff-" + secrets.token_hex(4))
    base.mkdir(parents=True)
    report = {"wer_policy": wer_policy(), "cells": []}
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps") as key:
            report["local_dumps_subkeys"] = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
            report["local_dumps_values"] = winreg.QueryInfoKey(key)[1]
    except OSError:
        report["local_dumps_subkeys"] = None
    try:
        cells = (("review_name", NODE_NAME),) if os.environ.get("W2_FF_REVIEW_ONLY") == "1" else (
            ("neutral", "w2ffprobe.exe"), ("review_name", NODE_NAME))
        for cell, name in cells:
            folder = base / cell
            folder.mkdir()
            target = folder / name
            shutil.copyfile(source, target)
            before = wer_reports()
            done = subprocess.run([str(target)], capture_output=True, timeout=120)
            report["cells"].append({"cell": cell, "exit_hex": hex(done.returncode & 0xFFFFFFFF),
                                    "new_reports": _new_reports_named(before, [name.lower()[:15]], seconds=40)})
    finally:
        shutil.rmtree(base, ignore_errors=True)
    report["anything_written"] = {cell["cell"]: bool(cell["new_reports"]) for cell in report["cells"]}
    write(Path(out).resolve() / label / "ffoutside.json", report)


NODE_NAME = "fundstrace-review-node.exe"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--resources", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--phases", default="facts,matrix,failure,crash")
    parser.add_argument("--stage-to")
    parser.add_argument("--unpack-root")
    args = parser.parse_args()
    if args.phases == "ffoutside":
        outside_failfast(args.out, args.label)
        return
    if args.stage_to:
        result = stage_copy(args.resources, args.stage_to)
        write(Path(args.out).resolve() / "staged.json", result)
        print(json.dumps(result))
        return
    try:
        s = Setup(args)
    except RuntimeError as error:
        if "failfast" not in args.phases:
            raise
        # The product refused before any container: where LocalDumps is on, that refusal is the pass.
        refused = "local_dumps_configured" in str(error)
        out = Path(args.out).resolve() / args.label
        write(out / "failfast.json", {"refused_at": "prepare", "reason": str(error)[:200],
                                      "verdict": {"inside_stopped": "local_dumps_configured" if refused else None,
                                                  "pass": refused}})
        write(out / "summary.json", {"label": args.label, "failfast": refused})
        return
    summary = {"label": args.label, "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
               "self_check_relaxed": "dns ENOTFOUND" if os.environ.get("W2_RELAX_DNS") == "1" else None}
    phases = {"facts": phase_facts, "matrix": phase_matrix, "failure": phase_failure, "crash": phase_crash,
              "tree": phase_tree, "failfast": phase_failfast, "images": phase_harness_images,
              "avcells": phase_avcells}
    try:
        for name in args.phases.split(","):
            try:
                result = phases[name](s)
                summary[name] = result.get("pass", result.get("verdict", {}).get("pass", "recorded"))
            except Exception as error:  # recorded, the next phase still runs
                summary[name] = {"error": type(error).__name__, "message": str(error)[:300]}
    finally:
        shutil.rmtree(s.work_root, ignore_errors=True)
    summary["ended"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    write(s.out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
