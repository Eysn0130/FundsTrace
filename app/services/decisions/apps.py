"""The running applications background decisions may be asked in.

A writer that changes a case's sources (an import, a withdrawal, a re-read)
runs on its own thread, without the application that serves the models and
the queue. The application registers itself once at start (`serve`); a
background trigger asks in each one registered (`served`). Runtime state only:
nothing here is persisted or packaged.
"""
import threading
import weakref

_apps = weakref.WeakSet()
_lock = threading.Lock()


def serve(app):
    """At application start: background decisions of this application may be asked."""
    with _lock:
        _apps.add(app)


def served():
    """The applications registered and still alive."""
    with _lock:
        return list(_apps)
