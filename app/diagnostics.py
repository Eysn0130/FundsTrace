"""Value-free diagnostics for failures a user reports later, and how each preview read its rows.

A record names the event, a few whitelisted identifiers and, for an error,
the exception's class and the code locations it passed through (module,
function, line), following up to three chained causes. It never holds an
exception message, arguments, notes, local values, file names or paths,
source cells or session tokens, so the file can be shared for support
without exposing case data.
"""
import datetime as dt
import faulthandler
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
    # A count, then the first rows it is of.
    "rows": re.compile(r"\d{1,9}(?::\d{1,9}(?:,\d{1,9}){0,19})?"),
    # Rows by the reader that read them, or by the reason of their reader (row_readers).
    "rows_read": re.compile(r"[a-z_]{1,32}:\d{1,9}(?:,[a-z_]{1,32}:\d{1,9}){0,39}"),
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


# The database engine's own words for its budget, "(1.9 GiB/2.0 GiB used)": of its message only these two amounts.
_ENGINE_MEMORY = re.compile(r"\((\d{1,6}(?:\.\d)? (?:bytes|[KMGT]iB))/(\d{1,6}(?:\.\d)? (?:bytes|[KMGT]iB)) used\)")


def _memory(error):
    """What the engine held and might hold when it ran out of memory, and what the computer still had."""
    found = _ENGINE_MEMORY.search(str(error))
    if found is None:
        return None
    from . import write_resources
    available = write_resources.available_bytes()
    return {"used": found[1], "limit": found[2],
            **({} if available is None else {"available": f"{available // 1024**2} MiB"})}


def _describe(error):
    frames, omitted = _frames(error)
    described = {"error": _error_class(error), "frames": frames}
    if type(error).__name__ == "OutOfMemoryException" and (memory := _memory(error)):
        described["memory"] = memory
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
        _append(entry)
    except Exception:
        pass


def _append(entry):
    line = json.dumps(entry, ensure_ascii=True, sort_keys=True) + "\n"
    target = path()
    with _lock:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.stat().st_size + len(line) > _LIMIT_BYTES:
            target.replace(target.with_name(target.name + ".1"))
        with target.open("a", encoding="ascii", newline="\n") as stream:
            stream.write(line)


# A fatal error of the process (a crash in native code, such as the database engine) cannot be
# caught: faulthandler writes the stack of every thread to a file beside the diagnostics, and the
# next start turns the crashing thread's report into one value-free record, then deletes it.
_CRASH_FILE = "crash.txt"
_crash_stream = None
_FATAL = re.compile(r"Fatal Python error: ([A-Za-z ]{1,60})")
_FRAME = re.compile(r'\s*File "(?P<file>[^"]*)", line (?P<line>\d+) in (?P<function>[A-Za-z0-9_<>.]{1,80})')


def _module(source):
    """This program's module a crash frame names, from the real root of the app package; anything else is ?.

    A directory name of the user's (``…/app/…`` elsewhere) never enters a record."""
    from pathlib import Path, PurePosixPath
    named = source.replace("\\", "/")
    if not PurePosixPath(named).is_absolute() and not re.match(r"[A-Za-z]:/", named):
        # A relative file name (as a frozen build records it) is never resolved against the working
        # directory: only one under app/ names this program's module.
        relative = PurePosixPath(named)
        if relative.parts[:1] != ("app",) or ".." in relative.parts:
            return "?"
        relative = PurePosixPath(*relative.parts[1:])
    else:
        root = Path(__file__).resolve().parent
        try:
            relative = Path(source).resolve().relative_to(root)
        except (OSError, ValueError, RuntimeError):
            return "?"
    if relative.suffix != ".py":
        return "?"
    module = ".".join(("app", *relative.with_suffix("").parts))
    return module if re.fullmatch(r"[A-Za-z0-9_.]{1,120}", module) else "?"


def _crash_entry(text):
    """The kind of fatal error and the crashing thread's code locations (module, function, line); no paths."""
    fatal = _FATAL.search(text)
    code = re.sub(r"[^a-z0-9]+", "_", fatal.group(1).strip().lower()).strip("_")[:64] if fatal else "fatal_error"
    frames, current = [], False
    for line in text.splitlines():
        if line.startswith(("Current thread", "Thread ")):
            current = line.startswith("Current thread")
            continue
        found = _FRAME.match(line)
        if current and found and len(frames) < _FRAMES:
            frames.append({"module": _module(found["file"]), "function": found["function"], "line": int(found["line"])})
    return {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "event": "process_crashed",
            "code": code if _FIELDS["code"].fullmatch(code or "") else "fatal_error", "frames": frames}


def watch_crashes():
    """At start: record a crash of the previous run, then arm faulthandler for this one.

    Left alone when another owner already reports fatal errors (a test runner, or ``-X faulthandler``).
    """
    global _crash_stream
    try:
        target = path().with_name(_CRASH_FILE)
        if target.exists():
            text = target.read_text(encoding="utf-8", errors="replace")[:65536]
            if text.strip():
                _append(_crash_entry(text))
            target.unlink()
        if faulthandler.is_enabled() and _crash_stream is None:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        stream = target.open("w", encoding="utf-8")
        faulthandler.enable(stream, all_threads=True)
        if _crash_stream is not None:
            _crash_stream.close()
        _crash_stream = stream
    except Exception:
        pass
