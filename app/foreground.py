"""Whether the user is at work, for background work that would hold the write lock.

A background worker that takes the lock again as soon as it let it go keeps a
waiting request out: the lock is not handed over in turn. The worker asks here
first. Known in this process only, and nothing here takes the write lock.
"""
import re
import threading
import time

# A user's action is several requests, one after another; between them nobody waits.
AFTER_WRITE = 2.0
# Between the files of one import, and while its preview is on screen to be confirmed.
AFTER_IMPORT = 30.0

_WRITES = frozenset(("POST", "PUT", "PATCH", "DELETE"))
_IMPORT_PATH = re.compile(r"/api/(v1/cases/[^/]+/(imports|reread/sources)|import)/")
# The threads that write what the user committed or restores (services.imports, services.case_package_jobs).
_WRITERS = re.compile(r"import-[0-9a-f]{8}|case-package-import")

_guard = threading.Lock()
_open = 0
_quiet_from = 0.0  # the monotonic time from which the user's last write no longer holds background work back
imported_at = 0.0  # when an import was last seen at work


class request:
    """Around one request, until its response begins."""

    def __init__(self, method, path):
        self._after = 0.0 if method not in _WRITES else AFTER_IMPORT if _IMPORT_PATH.match(path) else AFTER_WRITE

    def __enter__(self):
        global _open
        with _guard:
            _open += 1

    def __exit__(self, *exc):
        global _open
        with _guard:
            _open -= 1
            _ended(self._after)


def _ended(after):
    global _quiet_from, imported_at
    now = time.monotonic()
    if after:
        _quiet_from = max(_quiet_from, now + after)
    if after == AFTER_IMPORT:
        imported_at = now


def busy():
    """A request is being answered, an import or a restore is being written, or one of them only just ended."""
    writing = any(_WRITERS.fullmatch(thread.name) for thread in threading.enumerate())
    with _guard:
        if writing:
            _ended(AFTER_IMPORT)
        return writing or _open > 0 or time.monotonic() < _quiet_from


def reset():
    """A new start (tests): no request or import of before is remembered."""
    global _quiet_from, imported_at
    with _guard:
        _quiet_from = imported_at = 0.0
