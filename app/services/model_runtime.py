"""Local model processes for the ordinary desktop backend (2+1).

The desktop host hands the backend one llama-server executable and three
verified weight files. This module starts each model on demand, proves that the
loopback port it talks to belongs to the process it started, and hands callers
an `OfficialReviewProvider` bound to those processes. The background never hands
out an endpoint: the first answers use the provider's native requests, and a
review goes only through the review host. The foreground agent reaches Qwen only
through app.services.agent_model (front()).

Three kinds of work share Qwen, highest first: the foreground conversation, the
background 2+1, and batch work. A conversation cuts a review turn or a batch
request in flight; the interrupted 2+1 item keeps no receipt and is asked again.
With less than SPLIT_BYTES of physical memory the first-answer models and the
review model are never loaded together. A large database write may take all of
the models' memory while none is in use (hold_for_write()).
"""
from collections.abc import Mapping
from contextlib import contextmanager
import ctypes
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
from threading import Event, Lock, Thread, Timer
from time import monotonic, sleep
from types import MappingProxyType, SimpleNamespace
from weakref import ref

from .desktop_model_trial import ProviderError
from .. import diagnostics, write_resources
from . import answer_check, inference_slot, qwen_device


ROLES = ("d1-2b", "d3-nano", "qwen35-9b")
FIRST = ROLES[:2]
RECHECK = ROLES[2]
# The knowledge base's embedding model: a fourth weight when the manifest lists it. It is ready on its own (the
# three review weights never wait for it), never part of a review receipt, and lives in Qwen's memory group.
EMBED = "qwen3-embedding-06b"
REASONS = frozenset({"runtime_absent", "models_missing", "insufficient_memory", "runtime_failed",
                     "review_isolation_unavailable"})
# The llama.cpp release the host ships. /props must name it.
BUILD = "b12548"
# First load can read the weights from a cold disk cache.
LOAD_SECONDS = 120
IDLE_SECONDS = 300
STOP_SECONDS = 5
# Consecutive failed starts before the runtime reports itself failed until restart.
MAX_FAILED_STARTS = 2
CONTEXT = 8192
# The start-up parameters are a contract with the callers' measurements: one
# slot per model, no multi-prompt cache, no fitting to the memory found,
# no web UI or slot endpoint, no download switch. CPU is the fallback. A first-answer model evaluates a whole prompt in one batch,
# so its batch is the full context; a smaller batch rejects wide tables on
# /v1/systemone.
# Qwen also serves the foreground Harness. Its tool definitions alone can
# exceed 8192. The review profile and gate hold a review to 16384 of it (`official_review_wire.CONTEXT`).
AGENT_CONTEXT = 32768
# Who may use Qwen, highest first: the foreground conversation, the background 2+1, batch work.
KINDS = ("chat", "batch")
# After a conversation's request ends, the background waits this long before it takes Qwen again.
CHAT_GRACE_SECONDS = 20
# The same before a review that must load Qwen on the CPU while the conversation has it on the display adapter:
# the next question would wait for it to be loaded back.
SWITCH_GRACE_SECONDS = 60
# Below this much physical memory the two first-answer models and the review model are never
# loaded together: starting one group stops the other.
SPLIT_BYTES = 24 * 1024 ** 3


def _server_parameters(context):
    # --device none: with --op-offload on by default, a usable GPU would still
    # take host operations even with no layers on it.
    # Nothing is left to the server's own choice. --no-cache-prompt does not switch off the host-memory
    # prompt cache (--cache-ram, 8192 MiB by default for a model that is not a first-answer model): it is
    # set to none even for a same-task continuation. --fit would adjust unset arguments to the memory
    # it finds: off. --ctx-checkpoints is written out at the server's default and must stay there: with 0
    # the review model answers some prompts differently (measured on b12548, scripts/model_cache_probe.py),
    # and every measurement of this model was taken at 32.
    return ("--host", "127.0.0.1", "--offline", "--no-webui", "--no-slots", "--parallel", "1",
            "--no-cache-prompt", "--cache-ram", "0", "--ctx-checkpoints", "32", "--fit", "off",
            "--ctx-size", str(context), "--gpu-layers", "0", "--device", "none", "--log-disable")


# Writing an answer, b12548 attends one token to all earlier ones in as many slices as there are workers and adds
# the slices up: the worker count changes the last digits, and with them now and then a word of a long answer.
# It is therefore the same on every computer. Reading a prompt divides whole rows, which no count changes: that
# one follows the processor (`_qwen_workers`), and so do the first answers, which only read.
# Measured with scripts/model_portability_probe.py (docs/desktop-delivery.md).
ANSWER_THREADS = 4
PARAMETERS = MappingProxyType({
    "common": _server_parameters(CONTEXT),
    "recheck": ("--threads", str(ANSWER_THREADS), *_server_parameters(AGENT_CONTEXT)),
    "first": ("--batch-size", str(CONTEXT), "--ubatch-size", str(CONTEXT)),
    "per_start": ("--model", "--alias", "--port", "--threads", "--threads-batch"),
})
# Outside PARAMETERS, whose digest binds review receipts. Last-token pooling with the instruction prefix the knowledge
# base adds, as in its trial; a batch of 2048 is the longest chunk it embeds.
EMBED_PARAMETERS = (*_server_parameters(CONTEXT), "--embedding", "--pooling", "last",
                    "--batch-size", "2048", "--ubatch-size", "2048")


def _parameters_sha256(*keys):
    return sha256(json.dumps({key: list(PARAMETERS[key]) for key in keys},
                             sort_keys=True, separators=(",", ":")).encode()).hexdigest()


_PARAMETERS_SHA256 = _parameters_sha256(*PARAMETERS)
# What the two first answers are started with. Neither the review model's settings nor a display adapter,
# which only that model uses, is part of it.
_FIRST_PARAMETERS_SHA256 = _parameters_sha256("common", "first")
_REVIEW_PENDING = "review_isolation_unavailable"
_PROPS_BYTES = 1024 * 1024
_VERIFIED_BYTES = 64 * 1024
_CREATE_NO_WINDOW = 0x08000000
_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


class Unavailable(ProviderError):
    """The runtime cannot serve this lease. `reason` is one of REASONS."""

    def __init__(self, reason):
        if reason not in REASONS:
            raise ValueError("Unregistered model runtime reason")
        super().__init__(reason)
        self.reason = reason


class FrontBusy(Exception):
    """A higher kind of work has the model, or a large write holds the memory; retry shortly."""


class FrontLoading(Exception):
    """Qwen is still loading for the foreground; the load continues."""


class _StartFailed(Exception):
    """A start that did not prove itself. `stage` stays in memory for diagnosis."""

    def __init__(self, stage):
        super().__init__(stage)
        self.stage = stage


class _PendingReviewHost:
    """Stands in until the isolated review host is available on this platform."""

    install = SimpleNamespace(revision="review-isolation-pending")
    facts = MappingProxyType({})

    def available(self):
        return _REVIEW_PENDING

    def run(self, *_args, **_kwargs):
        raise ProviderError("official review unavailable")

    def cancel(self):
        pass


def _prepare_review(host):
    """Unpack and check the packaged review tree before the provider (and its time limit) exists.

    The provider may ask for a review at any point of the lease, so every lease prepares. `prepare`
    never raises: a failure is latched and `available()` then reports the review unavailable. Hosts
    without it (the pending host, test stand-ins) have nothing to prepare.
    """
    prepare = getattr(host, "prepare", None)
    if prepare is not None:
        prepare()


def _review_host(review):
    """The isolation line's host for this bootstrap, or the pending stand-in."""
    if review is None:
        return _PendingReviewHost()
    from . import official_review_host

    factory = getattr(official_review_host, "create_review_host", None)
    return _PendingReviewHost() if factory is None else factory(review)


def _provider(endpoints, host):
    from .official_review_gateway import OfficialReviewProvider
    from .official_review_wire import CHAT

    return OfficialReviewProvider(endpoints, host, getattr(host, "protocol", CHAT))


def _status(reason, review):
    if review is not None and review not in REASONS:
        review = _REVIEW_PENDING
    if reason is not None:
        review = reason
    return {"state": "ready" if reason is None else "unavailable", "reason": reason,
            "review": {"state": "ready" if review is None else "unavailable", "reason": review}}


def _call(callbacks):
    for callback in callbacks:
        try:
            callback()
        except Exception:
            pass


def _roles(roles):
    roles = tuple(roles)
    if not roles or len(set(roles)) != len(roles) or not set(roles) <= set(ROLES):
        raise ValueError("Unregistered model roles")
    return roles


# ---------------------------------------------------------------- platform

_JOB = None
_JOB_LOCK = Lock()


def _windows_job():
    """Put this backend in a kill-on-close job; every later child joins it.

    The handle is never closed: when the backend ends for any reason, Windows
    ends the models and the review host with it. No process count, memory
    limit or breakaway is set (the review host nests its own job inside).
    """
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Counters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", Counters),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        return None
    limits = Extended()
    limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            or not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        return None
    return job


def _owned_job():
    global _JOB
    with _JOB_LOCK:
        if _JOB is None and os.name == "nt":
            _JOB = _windows_job()
        return _JOB is not None or os.name != "nt"


def _windows_exclude_from_error_reporting(name):
    """Keep Windows Error Reporting from sending this server's crashes (and the
    case values in its memory) anywhere, for the current user."""
    import ctypes
    from ctypes import wintypes

    try:
        add = ctypes.WinDLL("wer").WerAddExcludedApplication
    except (OSError, AttributeError):
        return False
    add.argtypes = (wintypes.LPCWSTR, wintypes.BOOL)
    add.restype = ctypes.c_long  # HRESULT
    return add(name, False) == 0


def _exclude_from_error_reporting(name):
    return _windows_exclude_from_error_reporting(name) if os.name == "nt" else True


def _windows_listener(port, pid):
    """Exactly one IPv4 listener on `port`, at 127.0.0.1, owned by `pid`."""
    import ctypes
    from ctypes import wintypes

    table = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    table.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL, wintypes.ULONG,
                      ctypes.c_int, wintypes.ULONG)
    table.restype = wintypes.DWORD
    size = wintypes.DWORD(0)
    for _ in range(5):
        buffer = ctypes.create_string_buffer(max(size.value, 4096))
        size.value = len(buffer)
        code = table(buffer, ctypes.byref(size), False, socket.AF_INET, 3, 0)  # TCP_TABLE_OWNER_PID_LISTENER
        if code == 0:
            break
        if code != 122:  # ERROR_INSUFFICIENT_BUFFER
            return False
    else:
        return False
    raw = buffer.raw[:size.value]
    count = struct.unpack_from("<I", raw)[0]
    if 4 + 24 * count > len(raw):
        return False
    rows = [struct.unpack_from("<6I", raw, 4 + 24 * index) for index in range(count)]
    # dwLocalPort keeps the port in network byte order in its low 16 bits.
    found = [row for row in rows if socket.ntohs(row[2] & 0xFFFF) == port]
    return (len(found) == 1 and socket.inet_ntoa(struct.pack("<I", found[0][1])) == "127.0.0.1"
            and found[0][5] == pid)


def _mac_listener(port, pid):
    """Exactly one TCP listener (any family) on `port`, at 127.0.0.1, owned by `pid`."""
    try:
        result = subprocess.run(["/usr/sbin/lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpn"],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=5,
                                env={"PATH": "/usr/bin:/bin"}, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    owner, names = None, []
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("p") and line[1:].isdigit():
            owner = int(line[1:])
        elif line.startswith("n"):
            names.append((owner, line[1:]))
    return names == [(pid, f"127.0.0.1:{port}")]


def _default_owner_check():
    if os.name == "nt":
        return _windows_listener
    if sys.platform == "darwin":
        return _mac_listener
    return None


def _environment(directory):
    """Only what the server needs to load; no LLAMA_ARG_*, proxy or FUND_* value."""
    if os.name == "nt":
        root = os.environ.get("SystemRoot") or r"C:\Windows"
        return {"SystemRoot": root, "windir": root, "PATH": f"{directory};{Path(root) / 'System32'}"}
    return {"PATH": "/usr/bin:/bin"}


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _get(port, path, limit, timeout=2, headers=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path, headers=headers or {})
        with conn.getresponse() as response:
            return response.status, response.read(limit + 1)
    finally:
        conn.close()


# ---------------------------------------------------------------- runtime

class _Endpoints(Mapping):
    """The provider's view of the three roles, valid only during its lease.

    Looking up a role starts that model if needed; an unknown role is a
    KeyError before anything starts, so membership tests stay side-effect free.
    """

    def __init__(self, runtime, lease):
        self._runtime, self._lease = runtime, lease
        # Lazy Qwen loading must see the same current deadline as the
        # gateway. An explicit load cap can only shorten that grant.
        self.provider = None
        self.deadline = None

    def __getitem__(self, role):
        if role not in ROLES:
            raise KeyError(role)
        provider = self.provider() if self.provider else None
        if provider is None:
            raise Unavailable("runtime_failed")
        limit = provider.deadline if self.deadline is None else min(provider.deadline, self.deadline)
        return self._runtime._endpoint(role, self._lease, limit)

    def inference_slot(self, port):
        if self._runtime._lease is not self._lease or self._runtime._preempted is self._lease:
            raise ProviderError("model lease ended")
        return self._runtime.inference_slot(port)

    def inference_profile(self):
        facts = self._runtime.facts()
        return {name: facts[name] for name in ("parameters_sha256", "backend", "device", "offload_layers",
                                                "prefix", "build", "qwen_threads")}

    def values(self):
        # Would start every model; a caller asks for the role it needs.
        raise TypeError("Model endpoints are looked up one role at a time")

    items = values

    def __contains__(self, role):
        return role in ROLES

    def __iter__(self):
        return iter(ROLES)

    def __len__(self):
        return len(ROLES)


class _Process:
    def __init__(self, popen, port, build=None):
        self.popen, self.port, self.build = popen, port, build
        self.slot = self.device = None
        # Stopped to give the memory to a large write: a load it ends is not a failed start.
        self.yielded = False

    def alive(self):
        return self.popen.poll() is None

    def kill(self):
        try:
            if self.popen.poll() is None:
                self.popen.kill()
        except OSError:
            pass

    def wait(self):
        try:
            self.popen.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            pass

    def stop(self):
        self.kill()
        self.wait()


def _total_memory():
    """Physical memory usable by the process, or None when unavailable."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Status(ctypes.Structure):
            _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                        *((name, ctypes.c_uint64) for name in (
                            "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                            "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual"))]

        status = Status()
        status.dwLength = ctypes.sizeof(status)
        try:
            ok = ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status))
        except (OSError, AttributeError):
            return None
        return int(status.ullTotalPhys) if ok else None
    try:
        physical = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError):
        physical = None
    return write_resources.memory_capacity(physical)


def _windows_cores(kernel):
    """Physical cores of the fastest class: a slow core in the pool holds every other one up."""
    size = ctypes.c_uint32()
    kernel.GetLogicalProcessorInformationEx(0, None, ctypes.byref(size))
    if not 0 < size.value <= 1 << 20:
        return None
    buffer = ctypes.create_string_buffer(size.value)
    if not kernel.GetLogicalProcessorInformationEx(0, buffer, ctypes.byref(size)):
        return None
    return _fast_cores(buffer.raw[:size.value])


def _fast_cores(raw):
    """RelationProcessorCore records: DWORD kind, DWORD size, BYTE flags, BYTE efficiency class."""
    classes, at = [], 0
    while at + 10 <= len(raw):
        length = int.from_bytes(raw[at + 4:at + 8], "little")
        if length < 10:
            return None
        classes.append(raw[at + 9])
        at += length
    return classes.count(max(classes)) if classes else None


def _physical_cores():
    try:
        return _windows_cores(ctypes.windll.kernel32) if sys.platform == "win32" else None
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError):
        return None


def _qwen_workers(cpus, platform, physical=None):
    """The workers that read a prompt. Chosen once so the launch and its receipt describe the same process.

    Measured on an eight-core Windows processor: eight workers read a prompt about a quarter faster than four.
    Below eight cores one is left to the window. An unknown processor keeps four."""
    baseline = min(4, cpus)
    if platform != "win32" or not physical:
        return baseline
    return max(baseline, min(8, physical if physical >= 8 else physical - 1))


class ModelRuntime:
    """Starts, checks and stops the three local models for one backend process.

    `config` is the bootstrap's validated `modelRuntime` value. `owner_check`
    and `launcher` exist for tests: the first replaces the platform's listener
    ownership check, the second prefixes the server command (an interpreter
    for a stub server).
    """

    def __init__(self, config, *, review_host=None, owner_check=None, launcher=(),
                 exclude_from_error_reporting=None, total_memory=None):
        self._server = Path(config["server"])
        self._low_memory = config["lowMemory"]
        self._weights = {role: dict(config["weights"][role]) for role in (*ROLES, EMBED) if role in config["weights"]}
        self._host = review_host if review_host is not None else _review_host(config.get("review"))
        self._owner_check = owner_check if owner_check is not None else _default_owner_check()
        self._launcher = tuple(launcher)
        # The two first answers keep their measured batch and worker limits.
        cpus = write_resources.cpu_capacity()
        self._threads = min(4, cpus)
        self._qwen_threads = _qwen_workers(cpus, sys.platform, _physical_cores())
        self._lease_lock = Lock()
        self._start_lock = Lock()
        self._state = Lock()
        self._processes = {}
        self._lease = None
        self._idle = None
        self._closed = False
        self._failed_starts = 0
        self.last_start_failure = None
        # The foreground conversation, the background 2+1 and batch work share one Qwen process. The
        # conversation comes first: it cuts a review turn or a batch request in flight, and the
        # interrupted 2+1 item is asked again once the conversation has been quiet for a while.
        # A review that takes Qwen cuts batch work only.
        # The knowledge base's embedding model has the same two kinds of foreground work as Qwen.
        self._front_active = 0
        self._front = {(role, kind): 0 for role in (RECHECK, EMBED) for kind in KINDS}
        self._front_loading = {}
        # Whether a conversation is waiting for Qwen's load (it may have been told "loading" and come back).
        self._chat_loading = False
        self._background_qwen = False
        self._front_yield = {(role, kind): [] for role in (RECHECK, EMBED) for kind in KINDS}
        self._chat_until = 0.0
        self._provider = None
        self._preempted = None
        self._was_preempted = False
        # A large database write may hold the models' memory (hold_for_write).
        self._holds = 0
        # An upgrade re-read can be long. It may borrow the background models'
        # space, never the foreground's. Keep these counts independent: a
        # second writer can request memory before the first releases its loan.
        self._rereads = 0
        total = _total_memory() if total_memory is None else total_memory
        self._split = total is not None and total < SPLIT_BYTES
        exclude = exclude_from_error_reporting or _exclude_from_error_reporting
        # No model starts unless the job owns it and its crashes stay on this machine.
        self._contained = self._owner_check is not None and _owned_job() and exclude(self._server.name)

        # Per first-answer model asked so far, whether it answers here as where it was measured, and the models that
        # once gave no answer (`_check_answers`).
        self._answers_hold = {}
        self._answers_missed = set()
        self._checking = False
        self._device = None
        # The adapter of the Qwen start in progress (under _start_lock), or None for the CPU, and the lease it is for.
        self._starting_on = self._starting_for = None
        # On a fresh installation Main verifies the weights after backend
        # startup. Missing weights are not a negative hardware probe.
        self._device_pending = (os.name == "nt" and not self._launcher
                                and self._server.name == "funds-trace-llama-server.exe")
        self._device_lock = Lock()

    def _select_device(self, deadline=None):
        """Choose once when the models are ready, before binding a decision or launching Qwen."""
        if not self._device_pending:
            return
        with self._device_lock:
            if not self._device_pending or self._reason() is not None:
                return
            left = 6 if deadline is None else deadline - monotonic()
            if left <= 0:
                return
            choice = qwen_device.probe(self._server, _environment(self._server.parent), left)
            with self._state:
                if not self._closed:
                    self._device = choice
                    self._device_pending = False

    def inference_slot(self, port):
        if self._launcher:  # injected servers do not implement the private Qwen transport
            return None
        with self._state:
            process = self._processes.get(RECHECK)
            if (not process or process.port != port or not process.build or not process.alive()
                    or process.yielded or self._closed):
                raise Unavailable("runtime_failed")
            return process.slot

    # -- state

    def _weights_ready(self, roles=ROLES):
        cache = {}
        for role in roles:
            expected = self._weights.get(role)
            if expected is None:
                return False
            path = Path(expected["path"])
            try:
                entry = path.stat()
                folder = path.parent
                if folder not in cache:
                    with (folder / "verified.json").open("rb") as source:
                        raw = source.read(_VERIFIED_BYTES + 1)
                    cache[folder] = json.loads(raw) if len(raw) <= _VERIFIED_BYTES else None
                record = cache[folder]["files"][path.name]
                if (cache[folder]["version"] != 1 or entry.st_size != expected["bytes"]
                        or record["bytes"] != expected["bytes"] or record["sha256"] != expected["sha256"]
                        or abs(record["mtimeMs"] - entry.st_mtime_ns / 1e6) >= 2):
                    return False
            except (OSError, ValueError, KeyError, TypeError):
                return False
        return True

    def _reason(self, role=None):
        """Why no model (or, for EMBED, the embedding model) can run now, or None."""
        if self._owner_check is None or not self._server.is_file():
            return "runtime_absent"
        if self._closed or not self._contained or self._failed_starts >= MAX_FAILED_STARTS:
            return "runtime_failed"
        if self._low_memory:
            return "insufficient_memory"
        if not self._weights_ready((EMBED,) if role == EMBED else ROLES):
            return "models_missing"
        return None

    def status(self):
        """Never starts a process."""
        reason = self._reason()
        return _status(reason, None if reason else self._host.available())

    def review_locations(self):
        """The review's checked Harness tree {"files", "node", "profile"} for another reader of the same
        Harness (the knowledge base's questions), or None: the review is unavailable, or the tree is not
        ready yet (try again later).

        Never waits on a review: a ready tree is read without the lease lock. Otherwise the lock is tried
        briefly; when free, it is held while the tree is prepared (so no review starts beside it), and a
        lease that holds it (it can last many minutes) makes this return None at once."""
        locations = getattr(self._host, "locations", None)
        if locations is None or self._reason() is not None:
            return None
        if found := locations():
            return found
        if not self._lease_lock.acquire(timeout=0.3):
            return None
        try:
            if self._reason() is not None:
                return None
            _prepare_review(self._host)
            return locations()
        finally:
            self._lease_lock.release()

    def facts(self):
        """Read-only facts for the review receipt. `build` is the pinned release
        whether or not a model has started, so a new release invalidates old receipts.
        The backend is the one a review uses here (`_review_device`). Where the built-in check of the first
        answers found a difference, `unchecked` holds the facts without it: it can move a review to the adapter."""
        self._select_device()
        facts = self._facts(self._review_device())
        return ({**facts, "unchecked": self._facts(self._review_device(False), False)}
                if "answers_differ" in facts else facts)

    def _review_device(self, checked=True):
        """The display adapter a review runs on, or None for the CPU. The conversation always has the adapter;
        a review leaves it as soon as a measurement holds on the CPU and not on the adapter's backend."""
        from .decisions import calibration

        device = self._device
        if device is not None and device.layers > qwen_device.LAYERS:
            measured = qwen_device.Device(device.name, device.identity)
            if calibration.cpu_reviews_only(self._facts(measured, checked), self._facts(device, checked)):
                device = measured
        if device is not None and calibration.cpu_reviews_only(self._facts(None, checked), self._facts(device, checked)):
            return None
        return device

    def _switch_grace(self):
        """How much longer a review waits after a conversation where it would move Qwen off the adapter."""
        switches = self._device is not None and self._review_device() != self._device
        return SWITCH_GRACE_SECONDS - CHAT_GRACE_SECONDS if switches else 0

    def _facts(self, device, checked=True):
        with self._state:
            builds = {role: process.build for role, process in self._processes.items() if process.build}
            differ = sorted(role for role, held in self._answers_hold.items() if checked and not held)
        # Part of every calibration: the backend and its split, as with the CPU variants. The adapter itself is
        # only recorded, or no measurement would hold on another user's machine.
        profile = {"backend": "vulkan" if device else "cpu",
                   "offload_layers": device.layers if device else 0, "prefix": inference_slot.POLICY}
        if device:
            profile["library"] = qwen_device.DIGEST
        parameters = sha256((_PARAMETERS_SHA256 + json.dumps(profile, sort_keys=True)).encode()).hexdigest()
        profile |= {"device": device.name if device else "cpu", "adapter_sha256": device.identity if device else None}
        if differ:
            profile["answers_differ"] = differ
        # The worker counts are recorded, not part of any calibration: they do not change an answer.
        return {"parameters_sha256": parameters, "first_parameters_sha256": _FIRST_PARAMETERS_SHA256,
                "threads": self._threads,
                "qwen_threads": self._qwen_threads,
                "weights": {role: self._weights[role]["sha256"] for role in ROLES},
                "build": BUILD, "server_build": builds, **profile}

    # -- leases

    @contextmanager
    def lease(self, roles=ROLES):
        """An `OfficialReviewProvider` bound to these models for one unit of work.

        The listed roles are loaded and checked before the provider (and so its
        time limit) exists; another role loads only when the provider asks for
        it. One lease at a time; a later caller waits.
        """
        roles = _roles(roles)
        if reason := self._reason():
            raise Unavailable(reason)
        # A waiting caller gives up as soon as the runtime closes. Leases do not nest.
        while not self._lease_lock.acquire(timeout=0.2):
            if self._closed:
                raise Unavailable("runtime_failed")
        try:
            # A write that holds the memory finishes first; no model starts under it.
            while True:
                with self._state:
                    if self._closed:
                        raise Unavailable("runtime_failed")
                    if not (self._holds or self._rereads):
                        if self._idle is not None:
                            self._idle.cancel()
                            self._idle = None
                        token = object()
                        # A mark the last item left unread is not about this one: a conversation that came
                        # after its last model call must not turn this item's own timeout into "gave way".
                        self._lease, self._preempted, self._was_preempted = token, None, False
                        break
                sleep(0.2)
            try:
                if RECHECK in roles:
                    self._claim_qwen(token)
                for role in roles:
                    self._check_answers(role, self._ensure(role, lease=token), token)
                endpoints = _Endpoints(self, token)
                _prepare_review(self._host)
                provider = _provider(endpoints, self._host)
                endpoints.provider = ref(provider)
                with self._state:
                    self._provider = ref(provider)
                    if self._preempted is token:
                        # The conversation arrived while the models were loading.
                        raise ProviderError("model lease ended")
                yield provider
            finally:
                with self._state:
                    self._lease = None
                    self._provider = None
                    self._background_qwen = False
                    self._arm_idle()
        finally:
            self._lease_lock.release()

    def _arm_idle(self):
        # Under self._state. Foreground use counts as use: the idle clock restarts after it too.
        if self._idle is not None:
            self._idle.cancel()
            self._idle = None
        if not self._closed:
            self._idle = Timer(IDLE_SECONDS, self._unload_idle)
            self._idle.daemon = True
            self._idle.start()

    def preempt(self):
        """End the lease whose models are still being readied, if any: its question was dropped. Never waits."""
        with self._state:
            if self._provider is None:
                self._preempted = self._lease

    def _over(self, lease):
        # A provider's thread can outlive its lease.
        return lease is not None and (lease is not self._lease or self._preempted is lease)

    def _claim_qwen(self, lease=None):
        # The lease check and the claim are one step: a late provider thread cannot leave the claim
        # set after its lease ended.
        longer = self._switch_grace()
        with self._state:
            if self._over(lease):
                raise ProviderError("model lease ended")
            if self._background_qwen:
                return
            if self._front[(RECHECK, "chat")] or self._chat_loading or monotonic() < self._chat_until + longer:
                # A conversation is using Qwen, or is between two steps of an answer, where another prompt would
                # push what it has read out of the one slot: this item yields and is asked again later.
                self._preempted, self._was_preempted = self._lease, True
                raise ProviderError("model lease ended")
            self._background_qwen = True
            cut = list(self._front_yield[(RECHECK, "batch")])
        _call(cut)

    def _endpoint(self, role, lease, deadline):
        # A lease that gave way to the conversation says so, whatever its clock reads by now.
        if self._over(lease):
            raise ProviderError("model lease ended")
        # An expired review has no claim on the foreground's Qwen, even if warm.
        if monotonic() >= deadline:
            raise ProviderError("model deadline reached")
        if role == RECHECK:
            self._claim_qwen(lease)
        elif self._over(lease):
            raise ProviderError("model lease ended")
        port = self._ensure(role, deadline, lease=lease)
        self._check_answers(role, port, lease)
        return ("127.0.0.1", port)

    def _other_group(self, role):
        """With little memory, the group this role does not belong to must be gone before it loads.

        The groups are the two first-answer models, and Qwen with the embedding model. A lease reaches
        its review after both first answers are in, so they are no longer needed. A first-answer model
        never displaces the other group under a conversation: the item yields instead.
        """
        if not self._split:
            return ()
        with self._state:
            if role in FIRST and (self._front[(RECHECK, "chat")] or self._front[(EMBED, "chat")]):
                if self._lease is not None:
                    self._preempted, self._was_preempted = self._lease, True
                raise ProviderError("model lease ended")
            return tuple(other for other in self._processes if (other in FIRST) != (role in FIRST))

    def _ensure(self, role, deadline=None, *, lease=None):
        """The port of a running model, started if need be: for the review that holds `lease`, or for the foreground."""
        # A foreground cold start can still own the launcher when a review
        # asks for Qwen. Waiting for it spends the review's original grant.
        wait = -1 if deadline is None else max(0, deadline - monotonic())
        if not self._start_lock.acquire(timeout=wait):
            raise ProviderError("model deadline reached")
        try:
            if deadline is not None and monotonic() >= deadline:
                raise ProviderError("model deadline reached")
            wanted = None if role != RECHECK else self._review_device() if lease else self._device
            with self._state:
                if self._closed:
                    raise Unavailable("runtime_failed")
                if self._over(lease):
                    # The lease gave way or ended while it waited for the launcher: it must not stop the model
                    # the conversation has just loaded to start one nobody will use.
                    raise ProviderError("model lease ended")
                process = self._processes.get(role)
                alive = process is not None and process.alive()
                # Where a review stays on the CPU, Qwen is loaded again when it passes to or from the conversation.
                if alive and process.device == wanted:
                    return process.port
                # Taken out in the same step, so no conversation gets a port that is about to be stopped.
                self._processes.pop(role, None)
            if process is not None:
                if process.device and process.build and not process.yielded and not alive:
                    # It ended by itself while serving on the display adapter (a driver reset, no memory
                    # left): the next load is on the CPU, not on the same adapter again and again.
                    self._device = None
                process.stop()
            if reason := self._reason(role):
                raise Unavailable(reason)
            others = self._other_group(role)
            # Batch requests on a model stopped to make room were cut by a higher tier: marked as such first,
            # so they are sent again later rather than counted as a model that failed.
            with self._state:
                cut = [callback for other in others if other in (RECHECK, EMBED)
                       for callback in self._front_yield[(other, "batch")]]
            _call(cut)
            for other in others:
                self._stop(other)
            if deadline is not None and monotonic() >= deadline:
                raise ProviderError("model deadline reached")
            try:
                if role == RECHECK:
                    self._select_device(deadline)
                device = None if role != RECHECK else self._review_device() if lease else self._device
                if device:
                    # Recheck free VRAM and device numbering after a long idle.
                    left = 6 if deadline is None else deadline - monotonic()
                    current = qwen_device.probe(self._server, _environment(self._server.parent), left)
                    if current and device.supports(current) and current.layers < device.layers:
                        # Capacity can fall between discovery and loading.
                        # Keep the measured split on this same verified GPU.
                        self._device = current
                        device = self._review_device() if lease else current
                    elif current is None or not current.supports(device):
                        self._device = device = None
                if deadline is not None and monotonic() >= deadline:
                    raise _StartFailed("deadline")
                port = self._cold_start(role, deadline, device, lease)
            except BaseException as error:
                # Nothing unproven stays registered, whatever interrupted the checks.
                self._stop(role)
                if not isinstance(error, _StartFailed):
                    raise
                if error.stage == "deadline":
                    # The caller's time ran out; the model itself did not fail.
                    raise ProviderError("model deadline reached") from None
                if error.stage == "yielded":
                    # A large write took the memory mid-load. Not a failure of the model: never counted.
                    raise ProviderError("model lease ended") from None
                with self._state:
                    self._failed_starts += 1
                    self.last_start_failure = error.stage
                raise Unavailable("runtime_failed") from None
            with self._state:
                self._failed_starts = 0
            return port
        finally:
            self._start_lock.release()

    def _cold_start(self, role, deadline, device, lease):
        """Try a smaller verified split after a cold GPU capacity failure.

        Strictly descending, on the same adapter and original deadline.
        No request or prompt has been sent. Ownership, incompatible builds,
        lease cancellation and a server that died in use never enter a retry.
        """
        while True:
            # Stopping the old process or probing a device can take time.
            # Do not even spawn a now-revoked review's private load. A
            # shared Qwen load can still serve the waiting conversation.
            with self._state:
                if self._closed:
                    raise _StartFailed("closed")
                if self._holds or (self._over(lease) and (role in FIRST or device != self._device)):
                    raise _StartFailed("yielded")
                if deadline is not None and monotonic() >= deadline:
                    raise _StartFailed("deadline")
                self._starting_on, self._starting_for = device, lease
            try:
                return self._start(role, deadline)
            except _StartFailed as failure:
                if not device or failure.stage not in ("spawn", "health"):
                    raise
            self._stop(role)
            with self._state:
                if self._closed:
                    raise _StartFailed("closed")
                if self._over(lease) or self._holds:
                    raise _StartFailed("yielded")
            left = 6 if deadline is None else deadline - monotonic()
            if left <= 0:
                raise _StartFailed("deadline")
            smaller = None
            if device.layers > qwen_device.LAYERS:
                current = qwen_device.probe(self._server, _environment(self._server.parent), left)
                split = qwen_device.Device(device.name, device.identity)
                if current is not None and current.supports(split):
                    smaller = split
            with self._state:
                if self._closed:
                    raise _StartFailed("closed")
                if self._over(lease) or self._holds:
                    raise _StartFailed("yielded")
                if deadline is not None and monotonic() >= deadline:
                    raise _StartFailed("deadline")
                self._device = smaller
            device = self._review_device() if lease else smaller

    def _start(self, role, deadline=None):
        port = _free_port()
        weight = self._weights[role]["path"]
        settings = EMBED_PARAMETERS if role == EMBED else PARAMETERS["recheck" if role == RECHECK else "common"]
        environment = _environment(self._server.parent)
        slot = inference_slot.Slot() if role == RECHECK and not self._launcher else None
        if slot:
            environment.update(slot.environment())
        if role == RECHECK and self._starting_on:
            settings = self._starting_on.parameters(settings)
            environment["GGML_BACKEND_PATH"] = str(self._server.with_name(qwen_device.LIBRARY))
        workers = (("--threads-batch", self._qwen_threads) if role == RECHECK else ("--threads", self._threads))
        command = [*self._launcher, str(self._server), "--model", weight, "--alias", role,
                   "--port", str(port), workers[0], str(workers[1]), *settings]
        if role in FIRST:
            command += PARAMETERS["first"]
        directory = self._server.parent
        options = {"creationflags": _CREATE_NO_WINDOW | _BELOW_NORMAL_PRIORITY_CLASS} if os.name == "nt" else {}
        try:
            popen = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, cwd=directory, env=environment,
                                     **options)
        except OSError:
            raise _StartFailed("spawn") from None
        process = _Process(popen, port)
        process.slot = slot
        process.device = self._starting_on if role == RECHECK else None
        # Registered at once so that close() can end it mid-load; served only
        # after every check below has passed.
        with self._state:
            self._processes[role] = process
            closed = self._closed
            # A write took the memory while this load was on its way: it gives way like the others.
            process.yielded = process.yielded or bool(self._holds) or (
                role in FIRST and self._over(self._starting_for)) or (
                # So does a load on the CPU for a review that has meanwhile given way or ended: the conversation waits.
                role == RECHECK and process.device != self._device and self._over(self._starting_for))
        if closed:
            raise _StartFailed("closed")
        if process.yielded:
            raise _StartFailed("yielded")
        self._wait_healthy(process, deadline)
        # Before any material is sent: the port must be held by the process we started.
        if not self._owner_check(port, popen.pid):
            raise _StartFailed("owner")
        try:
            status, raw = _get(port, "/props", _PROPS_BYTES, headers=slot.headers() if slot else None)
            props = json.loads(raw) if status == 200 and len(raw) <= _PROPS_BYTES else None
        except (OSError, HTTPException, ValueError, RecursionError):
            props = None
        build = props.get("build_info") if isinstance(props, dict) else None
        if (not isinstance(build, str) or build != BUILD and not build.startswith(BUILD + "-")
                or props.get("model_alias") != role or props.get("total_slots") != 1 or not process.alive()):
            raise _StartFailed("props")
        process.build = build
        return port

    def _check_answers(self, role, port, lease):
        """Where a calibrated threshold could apply, the first use of a first-answer model waits until it has
        answered the built-in questions as it did where it was measured. Otherwise, or when it twice has no answer
        in time, neither model is checked again and nothing they say is adopted here (`first_revision`): their
        answers stay suggestions. Each time this lease ends and the queue asks the same question again, under the
        revision that then holds. A conversation interrupts the check, and does not wait for it: this never holds
        the launcher."""
        from .decisions import calibration

        if (role not in FIRST or role in self._answers_hold or False in self._answers_hold.values()
                or not calibration.ENTRIES):
            return
        stopped = lambda: self._closed or self._over(lease)
        with self._state:
            if self._front[(RECHECK, "chat")] or self._chat_loading:
                # It came while the model was loading. Reading beside it, the model could miss its time.
                self._preempted, self._was_preempted = lease, True
            else:
                self._checking = True
        try:
            held = None if stopped() else answer_check.holds(
                port, self._weights[role]["sha256"], calibration.DRIFT / 2, stopped)
        except (OSError, HTTPException, ValueError, RecursionError):
            held = None
        finally:
            with self._state:
                self._checking = False
        if held is None and stopped():
            raise ProviderError("model lease ended")
        if not held:
            diagnostics.record("first_answers_missing" if held is None else "first_answers_differ",
                               code=role.replace("-", "_"))
        with self._state:
            if held is None and role not in self._answers_missed:
                self._answers_missed.add(role)
            else:
                self._answers_hold[role] = bool(held)
            if not held:
                self._was_preempted = True
        if not held:
            raise ProviderError("model lease ended")

    def _wait_healthy(self, process, limit=None):
        deadline = monotonic() + LOAD_SECONDS
        stage = "health"
        if limit is not None and limit < deadline:
            deadline, stage = limit, "deadline"
        while monotonic() < deadline:
            if process.yielded:
                raise _StartFailed("yielded")
            if self._closed or not process.alive():
                raise _StartFailed("health")
            try:
                status, _ = _get(process.port, "/health", 4096, timeout=1)
            except (OSError, HTTPException):
                status = None
            if status == 200:
                return
            sleep(0.1)
        raise _StartFailed(stage)

    def _stop(self, role):
        with self._state:
            process = self._processes.pop(role, None)
        if process is not None:
            process.stop()

    def _unload_idle(self):
        if not self._lease_lock.acquire(blocking=False):
            return
        try:
            # The launcher too: a model that is starting never overlaps the ones being stopped.
            if not self._start_lock.acquire(blocking=False):
                return
            try:
                with self._state:
                    # Taken in the same step as the foreground check, so no foreground request gets a port
                    # that is about to be stopped.
                    if self._front_active or self._front_loading:
                        return
                    processes = list(self._processes.values())
                    self._processes.clear()
                for process in processes:
                    process.stop()
            finally:
                self._start_lock.release()
        finally:
            self._lease_lock.release()

    # -- the foreground agent's channel (app.services.agent_model)

    def front_reason(self, kind="chat", role=RECHECK):
        """Why foreground work of this kind cannot use this model (Qwen or EMBED), or None. Never starts a process."""
        _front_role(kind, role)
        return self._reason(role)

    def on_front_yield(self, callback, kind="chat", role=RECHECK):
        """`callback()` runs when requests of this kind to this model must give it up: it cuts those in flight.

        Batch requests to Qwen yield to a conversation and to a review that takes Qwen; batch requests
        to the embedding model yield to a conversation's own embedding requests. Nothing takes a model
        from a conversation.
        """
        _front_role(kind, role)
        with self._state:
            self._front_yield[(role, kind)].append(callback)

    def background_blocked(self):
        """Whether the 2+1 queue should wait: a conversation is using Qwen or has only just ended, a
        conversation's embedding request needs the first answers' memory, or a write holds the memory.
        Never starts a process."""
        longer = self._switch_grace()
        with self._state:
            return bool(self._holds or self._rereads or self._front[(RECHECK, "chat")] or monotonic() < self._chat_until + longer
                        or self._chat_loading or self._split and self._front[(EMBED, "chat")])

    def take_preempted(self):
        """Whether a lease gave way to a conversation, or ended with the built-in check, since the last call. The
        queue asks such an item again."""
        with self._state:
            found, self._was_preempted = self._was_preempted, False
            return found

    def front(self, wait, kind="chat"):
        """Qwen's loopback port for one request of the conversation ("chat") or of batch work ("batch").

        Loads Qwen if needed and waits up to `wait` seconds; a slower load continues in the background
        (FrontLoading). A conversation takes Qwen from a review turn in flight and from batch work.
        Batch work is refused (FrontBusy) while a lease is held or a conversation is active or has only
        just ended. A background re-read defers batches only. An exclusive
        hold defers both. The request counts as use for the idle unload."""
        return self._serve(wait, kind, RECHECK)

    def embed(self, wait, kind="chat"):
        """The embedding model's loopback port for one request of the conversation or of batch work.

        As `front`, with the embedding model: a conversation's request (a knowledge search) cuts batch
        embedding in flight and, with little memory, takes the first answers' memory from a lease; batch
        embedding (indexing) is the lowest tier and is refused while anything else runs."""
        return self._serve(wait, kind, EMBED)

    @contextmanager
    def _serve(self, wait, kind, role):
        _front_role(kind, role)
        if reason := self._reason(role):
            raise Unavailable(reason)
        cut, provider = [], None
        with self._state:
            if self._holds:
                raise FrontBusy()
            chat = self._front[(RECHECK, "chat")] or self._front[(EMBED, "chat")]
            if kind == "batch":
                if self._rereads or self._lease is not None or chat or monotonic() < self._chat_until:
                    raise FrontBusy()
            else:
                # The conversation comes first. With little memory even the first answers give way, and with any
                # their built-in check does; the embedding model shares the memory of a lease that has reached Qwen.
                takes = ((self._background_qwen or self._split or self._checking) if role == RECHECK
                         else self._split and not self._background_qwen)
                if self._lease is not None and self._preempted is not self._lease and takes:
                    self._preempted, self._was_preempted = self._lease, True
                    if role == RECHECK:
                        self._background_qwen = False
                    provider = self._provider() if self._provider is not None else None
                cut = list(self._front_yield[(role, "batch")])
            process = self._processes.get(role)
            # A conversation has the display adapter also after a review that was kept on the CPU. Batch work
            # takes what is there: between two reviews it would only load the model back and forth.
            suits = process is not None and (role != RECHECK or kind == "batch" or process.device == self._device)
            ready = suits and process.alive() and process.build is not None
            if process is not None and not suits and process.build is None:
                process.yielded = True  # Still loading for that review: it gives way now, not once loaded.
            loading = self._front_loading.get(role)
            if not ready and loading is None:
                loading = self._front_loading[role] = Event()
                Thread(target=self._front_load, args=(loading, role), daemon=True, name="agent-model-load").start()
            if not ready and kind == "chat" and role == RECHECK:
                self._chat_loading = True
            self._front_active += 1
            self._front[(role, kind)] += 1
        try:
            _call(cut)
            if provider is not None:
                provider.preempt()
            if not ready and not loading.wait(wait):
                raise FrontLoading()
            with self._state:
                if self._holds or kind == "batch" and (
                        self._rereads or self._front[(role, "chat")]
                        or (self._background_qwen if role == RECHECK else self._lease is not None)):
                    raise FrontBusy()
                process = self._processes.get(role)
                port = process.port if process is not None and process.alive() and process.build else None
            if port is None:
                if reason := self._reason(role):
                    raise Unavailable(reason)
                raise FrontLoading()
            yield port
        finally:
            with self._state:
                self._front_active -= 1
                self._front[(role, kind)] -= 1
                # A search with little memory displaced the first answers: the same grace keeps a run of searches
                # from loading and unloading the two groups in turn.
                if kind == "chat" and (role == RECHECK or self._split):
                    self._chat_until = monotonic() + CHAT_GRACE_SECONDS
                if self._lease is None:
                    self._arm_idle()

    def hold_for_write(self):
        """Give the models' memory to a large database write. Yields whether it is held.

        A large write comes after the foreground conversation and before background work: held unless a
        conversation is using Qwen, has only just ended or waits for Qwen's load (then nothing is
        interrupted and the writer writes in smaller parts or later). When held, a background lease is cut (its item is asked again
        later and keeps no receipt), batch requests are cut, the review host's run ends and every model
        process stops. Until the block ends no lease starts a model (it waits) and foreground requests
        are refused (FrontBusy).
        """
        return self._hold(reread=False)

    @contextmanager
    def hold_for_reread(self):
        """Yield space to reserve for the assistant before growing the database budget.

        A working conversation retains its checked processes. Reserve a cold
        CPU start even on Vulkan: a driver failure can still cause a CPU start.
        Include the embedding model used by a foreground lookup and 2 GiB for
        the 32k context, compute buffers and the local host. Only a loan can
        shrink here, never an existing database budget.
        """
        with self._hold(reread=True) as held:
            reserve = 0
            if held and self._reason() is None:
                reserve = 2 * 1024**3 + sum(self._weights.get(role, {}).get("bytes", 0)
                                             for role in (RECHECK, EMBED))
            yield reserve

    @contextmanager
    def _hold(self, *, reread):
        # Never waits for a lease, a request or a thread: any of them may itself be waiting on the
        # database the writer holds. It marks, cuts connections, kills and returns; the only wait is each
        # stopped process's exit, at most STOP_SECONDS each.
        held, cut, provider, lease, processes = False, [], None, None, []
        with self._state:
            # A conversation that was told "loading" is still in use while that load runs: stopping it would
            # turn the user's next try into a refusal.
            chatting = (self._front[(RECHECK, "chat")] or self._front[(EMBED, "chat")] or monotonic() < self._chat_until
                        or self._chat_loading)
            # A second writer can be waiting for the first one's memory
            # loan while an automatic re-read still owns it. It must not
            # make the foreground unavailable for the entire wait.
            if not self._closed and (reread or not self._rereads and (self._holds or not chatting)):
                held = True
                if reread:
                    self._rereads += 1
                else:
                    self._holds += 1
                if (self._rereads if reread else self._holds) == 1:
                    if self._idle is not None:
                        self._idle.cancel()
                        self._idle = None
                    if self._lease is not None and self._preempted is not self._lease:
                        lease = self._preempted = self._lease
                        self._was_preempted = True
                        self._background_qwen = False
                        provider = self._provider() if self._provider is not None else None
                    cut = list(self._front_yield[(RECHECK, "batch")] + self._front_yield[(EMBED, "batch")])
                    roles = FIRST if reread else tuple(self._processes)
                    processes = [self._processes.pop(role) for role in roles if role in self._processes]
                    for process in processes:
                        process.yielded = True
        try:
            if held:
                _call(cut)
                if provider is not None:
                    # Its requests in flight are cut and the review host's run ends with them.
                    _call([provider.preempt])
                elif lease is not None:
                    # Still loading: no request is out yet, but a review host may be preparing.
                    interrupt = getattr(self._host, "interrupt", None)
                    if interrupt is not None:
                        _call([interrupt])
                for process in processes:
                    process.stop()
            yield held
        finally:
            if held:
                with self._state:
                    if reread:
                        self._rereads -= 1
                    else:
                        self._holds -= 1
                    if not self._holds and not self._rereads and self._lease is None:
                        self._arm_idle()

    def background_wait(self):
        """What background work is waiting for now: "conversation", "write" or None. Never starts a process."""
        longer = self._switch_grace()
        with self._state:
            if (self._front[(RECHECK, "chat")] or monotonic() < self._chat_until + longer or self._chat_loading
                    or self._split and self._front[(EMBED, "chat")]):
                return "conversation"
            return "write" if self._holds or self._rereads else None

    def _front_load(self, done, role):
        try:
            # With little memory, _ensure first stops the first-answer models a preempted lease left.
            self._ensure(role)
        except Exception:
            pass
        finally:
            with self._state:
                self._front_loading.pop(role, None)
                if role == RECHECK:
                    self._chat_loading = False
            done.set()

    def close(self):
        """End every model process now; later leases are refused. Safe from any thread."""
        with self._state:
            self._closed = True
            if self._idle is not None:
                self._idle.cancel()
                self._idle = None
            processes = list(self._processes.values())
            self._processes.clear()
        for process in processes:
            process.kill()
        try:
            self._host.cancel()
        except Exception:
            pass
        for process in processes:
            process.wait()


def _front_role(kind, role):
    if kind not in KINDS or role not in (RECHECK, EMBED):
        raise ValueError("Unregistered kind of foreground work")


class _AbsentRuntime:
    """No models were handed to this backend (source run, CI, synthetic)."""

    def status(self):
        return _status("runtime_absent", None)

    @contextmanager
    def lease(self, roles=ROLES):
        _roles(roles)
        raise Unavailable("runtime_absent")
        yield  # pragma: no cover

    def facts(self):
        return {}

    def background_blocked(self):
        return False

    def take_preempted(self):
        return False

    def background_wait(self):
        return None

    @contextmanager
    def hold_for_write(self):
        # No model holds memory here.
        yield True

    def close(self):
        pass


ABSENT = _AbsentRuntime()


class StubRuntime:
    """For synthetic regressions: no processes, the caller's loopback stubs as models."""

    def __init__(self, endpoints, *, review_host=None):
        if set(endpoints) != set(ROLES) or any(host != "127.0.0.1" for host, _ in endpoints.values()):
            raise ValueError("Stub runtime needs three loopback endpoints")
        self._endpoints = dict(endpoints)
        self._host = review_host if review_host is not None else _PendingReviewHost()
        self._lock = Lock()
        self._closed = False

    def status(self):
        reason = "runtime_failed" if self._closed else None
        return _status(reason, None if reason else self._host.available())

    @contextmanager
    def lease(self, roles=ROLES):
        _roles(roles)
        with self._lock:
            if self._closed:
                raise Unavailable("runtime_failed")
            _prepare_review(self._host)
            yield _provider(dict(self._endpoints), self._host)

    def facts(self):
        return {"parameters_sha256": _PARAMETERS_SHA256, "build": BUILD, "backend": "stub"}

    def background_blocked(self):
        return False

    def take_preempted(self):
        return False

    def background_wait(self):
        return None

    @contextmanager
    def hold_for_write(self):
        yield True

    def close(self):
        self._closed = True
        self._host.cancel()


def from_bootstrap(config):
    return ModelRuntime(config)


def current(app):
    return getattr(app.state, "model_runtime", None) or ABSENT
