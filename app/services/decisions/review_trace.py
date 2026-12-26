"""A tester's local trace of one review: what the model asked, what it was told and why the review ended.

A wrong answer can be traced only if its queries and their results are kept. The receipt keeps digests, counts
and codes, never contents, and stays so. This module writes the contents apart, for a development or acceptance
run, and only where the tester asked for it:

- Off unless the environment variable `FUNDS_TRACE_REVIEW_TRACE_DIR` names a folder: an absolute path of a folder
  that already exists, outside the data folder and outside the program's own folder. Nothing is created under
  the case's data, so no case deletion and no case package has anything of it to remove or to leave out.
- Never in a distributed build: the desktop passes no `FUNDS_TRACE_*` setting to the program
  (`desktop/host-policy.cjs`), and a frozen program is refused here as well.
- One file per investigation of the import queue and of the card queue (same transaction and tracing), named by
  its time, its queue and a random id, never by a case or a file of the case. A blind answer is not traced. Its lines hold cell text of
  the case and the model's reasoning: they go nowhere else (no log, receipt, count, export or later turn), and
  the folder is the tester's to keep on the authorised computer and to remove.
- Nothing is written once the review is no longer the current one (`active`), and a trace that cannot be written
  never fails or changes a review.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading

from ... import db, paths

ENV = "FUNDS_TRACE_REVIEW_TRACE_DIR"
# The most one review may write, and the most the folder may hold before new reviews are no longer traced.
REVIEW_BYTES = 1024 ** 2
FOLDER_BYTES = 512 * 1024 ** 2
# Kept free of a full trace for the line that says how the review ended.
_END_BYTES = 4096
_DOMAIN = re.compile(r"[a-z][a-z0-9_]{0,31}")


def _inside(path, root):
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def folder(environ=None):
    """The folder the tester named, or None: not set, not usable, or a distributed build."""
    if getattr(sys, "frozen", False):
        return None
    value = (os.environ if environ is None else environ).get(ENV)
    if not value:
        return None
    try:
        named = Path(value)
        if not named.is_absolute() or not named.is_dir():
            return None
        named = named.resolve(strict=True)
        # The data folder as the paths module names it and as the database uses it: the same in a running program.
        roots = [Path(root).resolve() for root in (paths.DATA_DIR, db.DATA_DIR, paths.ROOT)]
    except (OSError, RuntimeError, ValueError):
        return None
    # Neither inside the case data or the program, nor holding either of them.
    if any(_inside(named, root) or _inside(root, named) for root in roots):
        return None
    return named


def _held(named):
    try:
        return sum(item.stat().st_size for item in named.iterdir() if item.is_file())
    except OSError:
        return FOLDER_BYTES


def sink(domain, active, *, environ=None):
    """A function `trace(event, **fields)` that appends one JSON line to this review's own file, or None where
    nothing is traced. `active` says whether the review is still the current one."""
    if type(domain) is not str or not _DOMAIN.fullmatch(domain):
        raise ValueError("a trace names its domain")
    named = folder(environ)
    if named is None or _held(named) >= FOLDER_BYTES:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = named / f"review-{stamp}-{domain}-{secrets.token_hex(8)}.jsonl"
    lock, state = threading.Lock(), {"bytes": 0, "full": False, "step": 0}

    def trace(event, **fields):
        try:
            if not active():
                return
            with lock:
                last = event == "end"
                if state["full"] and not last:
                    return
                state["step"] += 1
                line = json.dumps({"step": state["step"], "event": event, **fields}, ensure_ascii=False,
                                  separators=(",", ":"), default=repr).encode() + b"\n"
                if last and len(line) > _END_BYTES:
                    # How it ended is always said, without what does not fit.
                    line = json.dumps({"step": state["step"], "event": event, "shortened": True,
                                       **{key: fields[key] for key in ("answer", "reason", "stage", "raised")
                                          if key in fields}}, ensure_ascii=False, default=repr).encode() + b"\n"
                elif not last and state["bytes"] + len(line) > REVIEW_BYTES - _END_BYTES:
                    state["full"] = True
                    line = json.dumps({"step": state["step"], "event": "trace_full"}).encode() + b"\n"
                state["bytes"] += len(line)
                # Opened for each line: a review that ends abruptly leaves what it wrote, and no handle. The file
                # is the tester's alone and is never written through a link planted under its name.
                handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
                try:
                    os.write(handle, line)
                finally:
                    os.close(handle)
        except Exception:  # noqa: BLE001 - a trace never fails a review
            return

    return trace
