"""Carry a refused import confirmation across a process stop during a writer.

Each empty file names one exact case, upload and revision by a digest. The
only possible replay retires a still-current permission. No statement text,
source path, row content or executable request is read from the directory.
"""
from hashlib import sha256
import os
import re
import stat
import threading

from . import db


_lock = threading.Lock()
_pending = set()


def _token(case, upload, revision):
    identity = sha256(upload.encode()).hexdigest()
    return sha256(f"{int(case)}:{identity}:{revision}".encode()).hexdigest()


def _directory():
    return db.DB_PATH.with_name(db.DB_PATH.name + ".retirements-v1")


def _checked(folder, *, create=False):
    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    try:
        entry = folder.lstat()
    except FileNotFoundError:
        if create:
            raise
        return False
    if (not stat.S_ISDIR(entry.st_mode)
            or getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError("Invalid grant retirement directory")
    return True


def _sync(folder):
    if os.name == "posix":
        handle = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
        try:
            os.fsync(handle)
        finally:
            os.close(handle)


def _empty(path):
    entry = path.lstat()
    if not stat.S_ISREG(entry.st_mode) or entry.st_size:
        raise OSError("Invalid grant retirement entry")


def _forget(folder, tokens):
    # A stop here is harmless. The revision-conditional update can run again.
    if _checked(folder):
        for token in tokens:
            path = folder / token
            try:
                _empty(path)
                path.unlink()
            except FileNotFoundError:
                pass


def _clear(folder, tokens):
    _pending.difference_update((folder, token) for token in tokens)


class Notice:
    def __init__(self, case, pairs):
        self.folder = _directory()
        self.tokens = tuple(_token(case, key, rev) for key, rev in pairs)

    def record(self):
        with _lock:
            _pending.update((self.folder, token) for token in self.tokens)
            _checked(self.folder, create=True)
            for token in self.tokens:
                path = self.folder / token
                try:
                    handle = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
                except FileExistsError:
                    _empty(path)
                else:
                    os.close(handle)
            _sync(self.folder)
            _sync(self.folder.parent)

    def applied(self):
        with _lock:
            _clear(self.folder, self.tokens)
            try:
                _forget(self.folder, self.tokens)
            except OSError:
                # Already durable. A remaining token will be checked at open.
                pass


def waiting():
    return bool(_pending)


def pending(session, revision):
    if not revision:
        return False
    token = _token(session["case_id"], session["import_id"], revision)
    with _lock:
        return (_directory(), token) in _pending


def recover(connection):
    """Before admitting the first reader. A new revision must survive."""
    folder = _directory()
    if not _checked(folder):
        return
    from .services import imports

    _, revision = imports._grant_target()
    statement = f"""update import_sessions set revoked_revision={revision}
            where surface='v1' and case_id is not null and revoked_revision is distinct from ({revision})
              and sha256(case_id::varchar || ':' || sha256(import_id) || ':' || ({revision}))
                  in (select unnest(?::varchar[]))"""

    while True:
        # Close the iterator before removing entries. An interrupted batch
        # may be repeated, including on a different connection after restart.
        batch = []
        with os.scandir(folder) as entries:
            for entry in entries:
                if not re.fullmatch("[0-9a-f]{64}", entry.name):
                    continue
                _empty(folder / entry.name)
                batch.append(entry.name)
                if len(batch) == 512:
                    break
        if not batch:
            return
        connection.execute(statement, [batch])
        with _lock:
            _forget(folder, batch)
            _clear(folder, batch)
