"""The running applications background decisions may be asked in, and the threads that ask them.

A writer that changes a case's sources (an import, a withdrawal, a re-read)
runs on its own thread, without the application that serves the models and
the queue. The application registers itself once at start (`serve`); a
background trigger asks in each one registered (`served`), on a thread started
here (`start`), one per case at a time. Before the database closes, `stop`
ends them at their next step and waits. Runtime state only: nothing here is
persisted or packaged.
"""
import threading
import weakref

_apps = weakref.WeakSet()
_lock = threading.Lock()
_stopping = threading.Event()
# Per case: the running thread, and whether a later trigger asked for another round.
_running: dict[int, threading.Thread] = {}
_again: set[int] = set()


def serve(app):
    """At application start: background decisions of this application may be asked."""
    with _lock:
        _apps.add(app)
        _stopping.clear()


def served():
    """The applications registered and still alive."""
    with _lock:
        return list(_apps)


def stopping():
    """Whether the background threads should end now (the database is about to close)."""
    return _stopping.is_set()


def start(case_id, work, name):
    """Run `work(case_id)` on a thread of its own. While one runs for this case, a later trigger is merged
    into one more round after it. Returns the thread, or None when merged or stopping."""
    case_id = int(case_id)
    with _lock:
        if _stopping.is_set():
            return None
        if case_id in _running:
            _again.add(case_id)
            return None

        def run():
            try:
                while not _stopping.is_set():
                    work(case_id)
                    # Deciding to end and leaving the registry are one step: a trigger arriving after it
                    # starts a new thread, one arriving before it adds a round here.
                    with _lock:
                        if case_id not in _again:
                            _running.pop(case_id, None)
                            return
                        _again.discard(case_id)
            finally:
                # Only an error or a stop reaches here still registered.
                with _lock:
                    if _running.get(case_id) is threading.current_thread():
                        del _running[case_id]

        thread = _running[case_id] = threading.Thread(target=run, name=name, daemon=True)
        thread.start()
        return thread


def stop(timeout=None):
    """Before the database closes: end every background thread at its next step and wait for them;
    True when none is left running."""
    with _lock:
        _stopping.set()
        threads = list(_running.values())
    for thread in threads:
        thread.join(timeout)
    return not any(thread.is_alive() for thread in threads)
