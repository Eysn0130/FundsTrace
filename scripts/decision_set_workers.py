"""Several cases of one question set beside each other, with one set of local models (`decision_set_run --workers`).

Most of a case's time is the program's own work on its database. Each worker process therefore has a program, a data
folder and a database of its own. The models are the starting process's alone: its product runtime starts, checks,
swaps and stops them as it does for one case after the other, and picks the review model's start once for all. A
worker leases them through it, one lease at a time over all workers, and asks the servers itself. It starts none.
"""
from contextlib import contextmanager
from multiprocessing import connection, get_context
import sys
from threading import Lock, Thread
from time import monotonic, sleep

# The models a lease names are loaded before it is given; asking for their ports again never takes long.
LOADED = 600
# Less than this left to commit, and a case waits for the others to end; with none beside it, this many seconds.
ROOM, PATIENCE = 1024 ** 3, 120
NO_ROOM = "too little memory is left to begin a case: the run is stopped. Start it again, with fewer workers"
LEFT = "a worker process ended before its case was finished: the run is stopped. Start it again"


def room():
    """The bytes this computer can still commit, or None where that is not limited so (it is on Windows)."""
    if sys.platform != "win32":
        return None
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32), *((name, ctypes.c_uint64) for name in (
            "total", "free", "commit_limit", "commit_free", "virtual", "virtual_free", "extended"))]

    status = Status()
    status.length = ctypes.sizeof(status)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GlobalMemoryStatusEx.argtypes = (ctypes.c_void_p,)
    return status.commit_free if kernel.GlobalMemoryStatusEx(ctypes.byref(status)) else None


class Models:
    """The starting process's side: its runtime, lent to one worker at a time."""

    def __init__(self, runtime):
        self._runtime, self._turn = runtime, Lock()

    def attach(self, leases, info):
        for serve, pipe in ((self._leases, leases), (self._info, info)):
            Thread(target=self._until_it_ends, args=(serve, pipe), daemon=True).start()

    @staticmethod
    def _until_it_ends(serve, pipe):
        try:
            while True:
                serve(pipe)
        except (EOFError, OSError):  # the worker is gone; what it held is free again
            pipe.close()

    def _info(self, pipe):
        what = pipe.recv()
        pipe.send(self._told(lambda: self._runtime.facts() if what == "facts" else self._runtime._reason()))

    def _leases(self, pipe):
        what, *roles = pipe.recv()
        if what == "end":
            return
        if what != "lease":
            pipe.send(("provider", "model lease ended", False))
            return
        from app.services.desktop_model_trial import ProviderError

        with self._turn:
            try:
                with self._runtime.lease(*roles):
                    pipe.send(("ok", None))
                    while (asked := pipe.recv())[0] == "port":
                        pipe.send(self._told(lambda: self._port(*asked[1:])))
            except ProviderError as error:
                pipe.send(self._failed(error))

    def _port(self, role, left):
        """(port, the server's key or None) of a model of the lease in hand, loaded if need be within ``left`` seconds."""
        _, port = self._runtime._endpoint(role, self._runtime._lease, monotonic() + (LOADED if left is None else left))
        slot = self._runtime._processes[role].slot
        return port, slot._secret if slot else None

    def _told(self, call):
        try:
            return "ok", call()
        except Exception as error:  # noqa: BLE001 - handed to the worker by its kind and fixed text
            return self._failed(error)

    def _failed(self, error):
        from app.services.desktop_model_trial import ProviderError
        from app.services.model_runtime import Unavailable

        yielded = self._runtime._was_preempted
        if isinstance(error, Unavailable):
            return "unavailable", error.reason, yielded
        return ("provider", str(error), yielded) if isinstance(error, ProviderError) else ("unavailable", "runtime_failed", yielded)


def shared(config, leases, info):
    """The worker's side: a product runtime with its own review host, whose models are the starting process's."""
    from app.services import inference_slot, model_runtime
    from app.services.desktop_model_trial import ProviderError

    class Shared(model_runtime.ModelRuntime):
        def __init__(self):
            super().__init__(config)
            self._one, self._asking, self._told = Lock(), Lock(), Lock()
            self._held, self._slot = False, None

        def _answer(self, pipe, asked):
            pipe.send(asked)
            while not pipe.poll(0.2):
                if self._closed:
                    raise model_runtime.Unavailable("runtime_failed")
            kind, *found = pipe.recv()
            if kind == "ok":
                return found[0]
            if found[1]:
                # The question is asked again, as where the runtime itself says so.
                self._was_preempted = True
            raise (model_runtime.Unavailable if kind == "unavailable" else ProviderError)(found[0])

        def _known(self, what):
            with self._told:
                return self._answer(info, what)

        def facts(self):
            return self._known("facts")

        def _reason(self, role=None):
            return super()._reason(role) or self._known("reason")

        @contextmanager
        def lease(self, roles=model_runtime.ROLES):
            roles = model_runtime._roles(roles)
            with self._one:
                with self._asking:
                    self._was_preempted = False
                    self._answer(leases, ("lease", roles))
                    # A new one per lease: the first request never builds on what another worker's question left.
                    self._held, self._slot = True, None
                try:
                    with super().lease(roles) as provider:
                        yield provider
                finally:
                    with self._asking:
                        self._held = False
                        leases.send(("end",))

        def _ensure(self, role, deadline=None, *, lease=None):
            with self._asking:
                if not self._held or lease is None or self._over(lease):
                    raise ProviderError("model lease ended")
                port, secret = self._answer(leases, ("port", role, None if deadline is None else deadline - monotonic()))
                if role == model_runtime.RECHECK and (self._slot is None or self._slot[:2] != (port, secret)):
                    slot = inference_slot.Slot() if secret else None  # a test's stand-in server has no key
                    if slot:
                        slot._secret = secret
                    self._slot = port, secret, slot
                return port

        def inference_slot(self, port):
            held = self._slot
            if held is None or held[0] != port or self._closed:
                raise model_runtime.Unavailable("runtime_failed")
            return held[2]

        # The starting process chooses the start, checks the first answers and unloads.
        def _select_device(self, deadline=None):
            pass

        def _check_answers(self, role, port, lease):
            pass

        def _arm_idle(self):
            pass

        def _start(self, role, deadline=None):
            raise model_runtime._StartFailed("spawn")

    return Shared()


def beside(count, target, given, jobs, record, models):
    """Give ``jobs``, each (position, question), to ``count`` processes that run ``target(*given, cases, leases, info)``.
    ``record(found)`` is called here, one finished case after the other, and says why the run must stop, or None. No
    case is begun before every worker is ready, nor after a stop; the cases in hand are finished. Returns why the run
    stopped, or None at its end."""
    context, lent, jobs = get_context("spawn"), Models(models), iter(jobs)
    crew, hands, waiting, stop, whole = [], {}, [], None, False
    try:
        for _ in range(count):
            # One after the other: each worker prepares the review's files and their access rights when it starts.
            near, far = zip(*(context.Pipe() for _ in range(3)))
            process = context.Process(target=target, args=(*given, *far), daemon=True)
            process.start()
            for pipe in far:
                pipe.close()
            crew.append(process)
            lent.attach(*near[1:])
            kind, what = _said(near[0])
            if kind != "next":
                return what
            hands[near[0]] = None

        def short():
            left = room()
            return left is not None and left < ROOM

        def give(pipes):
            """A case for each of them, or its end. Where memory is short it waits while another case is in hand."""
            nonlocal stop
            waiting.clear()
            for pipe in pipes:
                if not stop and short():
                    if any(hands.values()):
                        waiting.append(pipe)
                        continue
                    until = monotonic() + PATIENCE
                    while short() and monotonic() < until:
                        sleep(1)
                    stop = NO_ROOM if short() else None
                job = None if stop else next(jobs, None)
                hands[pipe] = job and job[1]["id"]
                pipe.send(job)

        give(list(hands))
        while hands:
            for pipe in connection.wait(list(hands)):
                kind, what = _said(pipe)
                if kind == "case":
                    if what["id"] != hands[pipe] or any(entry["id"] != what["id"] for _, entry in what["entries"]):
                        return "a worker handed over another case than it was given: nothing of it was written"
                    hands[pipe] = None
                    stop = record(what) or stop
                elif kind == "next":
                    give([*waiting, pipe])
                else:
                    del hands[pipe]
                    stop = stop or what
                    if left := [one for one in waiting if one in hands]:
                        give(left)
                    else:
                        waiting.clear()
        whole = True
        return stop
    finally:
        for process in crew:
            if whole:
                process.join(60)
            if process.is_alive():
                process.terminate()
            process.join(10)


def _said(pipe):
    try:
        return pipe.recv()
    except (EOFError, OSError):
        return "ended", LEFT
