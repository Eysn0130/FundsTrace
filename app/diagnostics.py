"""Value-free diagnostics for failures a user reports later.

A record names the event, a few whitelisted identifiers and, for an error,
the exception's class and the code locations it passed through (module,
function, line), following up to three chained causes. It never holds an
exception message, arguments, notes, local values, file names or paths,
source cells or session tokens, so the file can be shared for support
without exposing case data.
"""
import datetime as dt
import json
import re
import sys
import threading

from . import paths

_LIMIT_BYTES = 1024 * 1024
_FRAMES = 16
_OUTER_FRAMES = 4
_CAUSES = 3
# Keys and value shapes a record may carry; anything else is dropped.
_FIELDS = {
    "import_id": re.compile(r"[0-9a-f]{32}"),
    "code": re.compile(r"[a-z][a-z0-9_]{0,63}"),
    "stage": re.compile(r"[a-z][a-z_]{0,23}"),
    "method": re.compile(r"GET|POST|PUT|PATCH|DELETE"),
    # Only route templates under the API prefix, never a request path.
    "route": re.compile(r"/api/[A-Za-z0-9_{}/.\-]{0,123}"),
}
_lock = threading.Lock()


def path():
    """Beside the case database; the database module's directory wins once it is loaded."""
    database = sys.modules.get(f"{__package__}.db")
    return getattr(database, "DATA_DIR", paths.DATA_DIR) / "logs" / "diagnostics.jsonl"


def _frames(error):
    """The outermost frames (where the application called in) and the innermost (where it failed)."""
    frames, trace = [], error.__traceback__
    while trace is not None:
        frames.append({"module": str(trace.tb_frame.f_globals.get("__name__", "?")),
                       "function": trace.tb_frame.f_code.co_name, "line": trace.tb_lineno})
        trace = trace.tb_next
    if len(frames) <= _FRAMES:
        return frames, 0
    inner = _FRAMES - _OUTER_FRAMES
    return frames[:_OUTER_FRAMES] + frames[-inner:], len(frames) - _FRAMES


def _error_class(error):
    kind = type(error)
    return kind.__qualname__ if kind.__module__ == "builtins" else f"{kind.__module__}.{kind.__qualname__}"


def _describe(error):
    frames, omitted = _frames(error)
    described = {"error": _error_class(error), "frames": frames}
    if omitted:
        described["frames_omitted"] = omitted
    code = getattr(error, "code", None)
    if isinstance(code, str) and _FIELDS["code"].fullmatch(code):
        described["error_code"] = code
    return described


def _causes(error):
    # A wrapped failure (raise ... from None included) still keeps its context.
    causes, seen, current = [], {id(error)}, error
    while len(causes) < _CAUSES:
        current = current.__cause__ or current.__context__
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        causes.append(_describe(current))
    return causes


def record(event, *, error=None, **fields):
    """Append one record; any failure to write is ignored and never changes the caller's outcome."""
    try:
        entry = {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "event": str(event)}
        for key, value in fields.items():
            shape = _FIELDS.get(key)
            if shape is not None and isinstance(value, str) and shape.fullmatch(value):
                entry[key] = value
        if error is not None:
            entry.update(_describe(error))
            if causes := _causes(error):
                entry["causes"] = causes
        line = json.dumps(entry, ensure_ascii=True, sort_keys=True) + "\n"
        target = path()
        with _lock:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.stat().st_size + len(line) > _LIMIT_BYTES:
                target.replace(target.with_name(target.name + ".1"))
            with target.open("a", encoding="ascii", newline="\n") as stream:
                stream.write(line)
    except Exception:
        pass
