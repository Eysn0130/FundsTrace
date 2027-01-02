"""A full disk, said as one: asked about before an import or a restored package writes, and named where a write failed for it.

DuckDB gives up its connection when it cannot merge its log into the database file: every later request fails until
FundsTrace is opened again. What was committed is in the log and is read back then (docs/import-lifecycle.md)."""
import errno
import shutil

import duckdb
from fastapi import HTTPException

# Kept free for the engine to merge its log, which it does at 16 MB, and for the copies a read makes of an original.
RESERVE = 128 * 1024**2
_FULL = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}
_FULL_WINDOWS = {39, 112}  # ERROR_HANDLE_DISK_FULL, ERROR_DISK_FULL

FULL = "磁盘空间不足，操作没有完成。请先腾出磁盘空间，再重试。"
STOPPED = "数据库写入失败后已停止工作，多半是磁盘空间不足。已经保存的数据还在。请先腾出磁盘空间，再关闭并重新打开 FundsTrace。"


class DiskFull(HTTPException):
    code = "disk_full"

    def __init__(self, message=FULL):
        super().__init__(507, message)


def low():
    """Whether the disk of the cases holds less than ``RESERVE``. One that cannot be asked is not called full."""
    from . import db
    try:
        return shutil.disk_usage(db.DATA_DIR).free < RESERVE
    except OSError:
        return False


def require():
    """Before an original or a package is read and written. A route depends on it."""
    if low():
        raise DiskFull(f"磁盘剩余空间不足 {RESERVE // 1024**2} MB，本次没有写入。请先腾出磁盘空间，再重试。")


def _chain(error):
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


def explain(error):
    """(HTTP status, code, message) where a full disk or the engine's end is why a request failed, else None."""
    full = None
    for one in _chain(error):
        if isinstance(one, DiskFull):
            return one.status_code, one.code, one.detail
        if isinstance(one, duckdb.FatalException):
            return 503, "database_stopped", STOPPED
        if isinstance(one, OSError) and (one.errno in _FULL or getattr(one, "winerror", None) in _FULL_WINDOWS):
            full = 507, "disk_full", FULL
        # The engine passes on the system's own words, which Windows writes in its own language.
        elif isinstance(one, duckdb.Error) and not isinstance(one, duckdb.OutOfMemoryException) and (
                "No space left on device" in str(one) or isinstance(one, duckdb.IOException) and low()):
            full = 507, "disk_full", FULL
    return full
