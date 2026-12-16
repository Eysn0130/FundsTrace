"""Restore a case package in the background and report its stage.

One package restore runs at a time. The upload is copied to a private file
before the request returns; validation, the single write transaction and the
ledger rebuild are those of ``case_packages.import_package``. A restore the
process did not finish (closed or crashed) rolled back whole: the next process
reports it as failed and removes its file.
"""
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

from fastapi import HTTPException

from .. import case_packages, db, diagnostics

STAGES = ("queued", "validating", "writing", "rebuilding", "done", "failed")
INTERRUPTED = "上次导入未完成（程序已关闭），未写入案件，请重新导入"
FAILED = "案件包导入失败，未写入案件，请重试"

_lock = threading.Lock()
_active = None
_last = None
_recovered = False


def _folder():
    return db.DATA_DIR / "case-package-jobs"


def _marker():
    return _folder() / "active.json"


def _public(job):
    if job is None:
        return None
    end = job.get("ended") or time.time()
    return {"job_id": job["job_id"], "stage": job["stage"], "elapsed_seconds": int(end - job["started"]),
            "case_id": job.get("case_id"), "name": job.get("name"), "flows": job.get("flows"),
            "error": job.get("error")}


def _recover():
    """Report a restore an earlier process left unfinished. Caller holds _lock."""
    global _recovered, _last
    if _recovered:
        return
    _recovered = True
    marker = _marker()
    try:
        earlier = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        earlier = None
    if isinstance(earlier, dict) and isinstance(earlier.get("job_id"), str):
        started = earlier.get("started")
        _last = {"job_id": earlier["job_id"], "stage": "failed", "error": INTERRUPTED,
                 "started": started if isinstance(started, (int, float)) else time.time(), "ended": time.time()}
    shutil.rmtree(_folder(), ignore_errors=True)


def _stage(job, name):
    with _lock:
        job["stage"] = name


def _run(job, path):
    global _active, _last
    try:
        with path.open("rb") as content:
            result = case_packages.import_package(content, progress=lambda name: _stage(job, name))
        outcome = {"stage": "done", "case_id": result["case_id"], "name": result["name"], "flows": result["flows"]}
    except HTTPException as error:
        outcome = {"stage": "failed", "error": str(error.detail)}
    except BaseException as error:  # noqa: BLE001 - reported to the caller as a failed restore
        diagnostics.record("case_package_job_failed", error=error, code="case_package_import")
        outcome = {"stage": "failed", "error": FAILED}
    with _lock:
        job.update(outcome, ended=time.time())
        _active, _last = None, job
    shutil.rmtree(_folder(), ignore_errors=True)


def start(upload):
    """Copy ``upload`` (a readable binary file) privately and restore it in the background."""
    global _active
    with _lock:
        _recover()
        if _active is not None:
            raise HTTPException(409, {"message": "已有案件包正在导入，请等待其完成", **_public(_active)})
        folder = _folder()
        folder.mkdir(parents=True, exist_ok=True)
        job = {"job_id": uuid.uuid4().hex, "stage": "queued", "started": time.time()}
        _active = job
    try:
        handle, name = tempfile.mkstemp(prefix="upload-", suffix=".fundcase", dir=folder)
        path = Path(name)
        with os.fdopen(handle, "wb") as target:
            copied = 0
            while chunk := upload.read(1024 * 1024):
                copied += len(chunk)
                if copied > case_packages.MAX_PACKAGE_BYTES:
                    raise HTTPException(400, "案件包无效：压缩文件不能超过 512MiB")
                target.write(chunk)
        _marker().write_text(json.dumps({"job_id": job["job_id"], "started": job["started"]}), encoding="utf-8")
    except BaseException:
        with _lock:
            _active = None
        shutil.rmtree(_folder(), ignore_errors=True)
        raise
    accepted = _public(job)
    threading.Thread(target=_run, args=(job, path), name="case-package-import", daemon=True).start()
    return accepted


def status(job_id=None):
    with _lock:
        _recover()
        if job_id is None:
            return {"active": _public(_active), "last": _public(_last)}
        for job in (_active, _last):
            if job is not None and job["job_id"] == job_id:
                return _public(job)
    raise HTTPException(404, "没有这个导入任务")


def dismiss(job_id):
    """Forget the last finished restore once the user has seen its outcome."""
    global _last
    with _lock:
        _recover()
        if _last is not None and _last["job_id"] == job_id:
            _last = None
    return {"ok": True}
