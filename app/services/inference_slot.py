"""Exclusive access to b12548's one in-memory Qwen sequence.

A scope is an opaque, per-investigation or, on the canvas, per-case object minted by
the owner. It carries no messages or identifiers. The slot retains only a
weak reference. A new process always starts empty. An unrelated or failed
request cannot enable cache_prompt on the next call.
"""
from contextlib import contextmanager
import secrets
from threading import Lock
from time import monotonic
from weakref import ref


POLICY = "single-task-token-prefix-v1"


class Scope:
    pass


class Turn:
    def __init__(self, reuse):
        self.reuse = reuse
        self.complete = False


class Slot:
    def __init__(self):
        self._lock = Lock()
        self._previous = None
        self._secret = secrets.token_hex(32)

    def environment(self):
        return {"LLAMA_API_KEY": self._secret}

    def headers(self):
        return {"Authorization": "Bearer " + self._secret}

    @contextmanager
    def turn(self, scope, timeout, *, check_waiter=None):
        # A review can end while another owner is using the sequence. Stop
        # waiting on cancellation, and check again *before* consuming the
        # previous turn. A waiter that never got a turn cannot evict it.
        left = max(0, timeout)
        end = monotonic() + left
        while not self._lock.acquire(timeout=left if check_waiter is None else min(left, 0.1)):
            if check_waiter is not None and monotonic() < end:
                check_waiter()
            left = end - monotonic()
            if check_waiter is None or left <= 0:
                raise TimeoutError("Local inference busy")
        try:
            if check_waiter is not None:
                check_waiter()
            previous, self._previous = self._previous, None
            turn = Turn(scope is not None and previous is not None and previous() is scope)
            yield turn
            if turn.complete and scope is not None:
                self._previous = ref(scope)
        finally:
            self._lock.release()
