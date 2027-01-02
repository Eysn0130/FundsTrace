"""A full disk, said as one: asked about before an import or a restored package writes, and named where a write failed for it.

DuckDB gives up its connection when it cannot merge its log into the database file: every later request fails until
FundsTrace is opened again. What was committed is in the log and is read back then (docs/import-lifecycle.md)."""
import errno
import re
import shutil
import sqlite3

import duckdb

# Kept free for the engine to merge its log, which it does at 16 MB, and for the copies a read makes of an original.
RESERVE = 128 * 1024**2
_FULL = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}
_FULL_WINDOWS = {39, 112}  # ERROR_HANDLE_DISK_FULL, ERROR_DISK_FULL

FULL = "磁盘空间不足，操作没有完成。请先腾出磁盘空间，再重试。"
REFUSED = f"磁盘剩余空间不足 {RESERVE // 1024**2} MB，本次没有写入。请先腾出磁盘空间，再重试。"
_REOPEN = "已经保存的数据还在，最后一次操作是否完成请重新打开后核对。"
STOPPED = f"数据库写入失败后已停止工作。{_REOPEN}请关闭并重新打开 FundsTrace。"
STOPPED_FULL = f"磁盘空间不足，数据库写入失败后已停止工作。{_REOPEN}请先腾出磁盘空间，再关闭并重新打开 FundsTrace。"

# What reads an original or a package and books it. Asked before the body of the request is read, which is spooled to
# the same disk. Reading, answering, withdrawing and deleting go on.
_WRITES = re.compile(r"""/api/v1/cases/[^/]+/(?:imports/(?:directory/)?preview|imports/selections/[^/]+/preview
        |imports/[^/]+/(?:preview|commit|answers|row-directions|column-decisions/apply|layout-review/apply)
        |reread/apply|reread/sources/[^/]+/preview)
    |/api/import/(?:directory/preview|preview|repreview|commit)|/api/cases/import(?:-jobs)?""", re.X)


def low():
    """Whether the disk of the cases holds less than ``RESERVE``. One that cannot be asked is not called full."""
    from . import db
    try:
        return shutil.disk_usage(db.DATA_DIR).free < RESERVE
    except OSError:
        return False


def refuses(method, path):
    """Whether this request is not begun for want of space. Nothing of it was written, and the answer is a certain no (409)."""
    return method == "POST" and _WRITES.fullmatch(path) is not None and low()


def _chain(error):
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


def _names_it(error):
    if isinstance(error, sqlite3.Error):  # The plan an original is read into. Its cap of 8 GB reads the same.
        return getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL or "disk is full" in str(error) \
            or "disk budget exhausted" in str(error)
    if isinstance(error, OSError):
        return error.errno in _FULL or getattr(error, "winerror", None) in _FULL_WINDOWS
    return isinstance(error, duckdb.Error) and "No space left on device" in str(error)


def explain(error):
    """(HTTP status, code, message) where a full disk or the engine's end is why a request failed, else None."""
    full = False
    for one in _chain(error):
        if isinstance(one, duckdb.FatalException):
            return 503, "database_stopped", STOPPED_FULL if "No space left on device" in str(one) or low() else STOPPED
        # The engine passes on the system's own words, which Windows writes in its own language.
        full = full or _names_it(one) or isinstance(one, duckdb.IOException) and "Could not write" in str(one) and low()
    return (507, "disk_full", FULL) if full else None
