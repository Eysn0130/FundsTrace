"""Restore a case package in the background and report its stage.

One package restore runs at a time. The upload is copied to the job's own
folder before the request returns; validation, the single write transaction
and the ledger rebuild are those of ``case_packages.import_package``. The job
file records the case as soon as it is committed. A restore an earlier process
left is reported once by the next: done when its file names the committed
case, otherwise unfinished (it rolled back unless it committed just before
the process ended, so the user is asked to look at the case list first).
"""
import json
import os
import shutil
import tempfile
import threading
import time
import uuid

from fastapi import HTTPException

from .. import case_packages, db, diagnostics, disk_space

STAGES = ("queued", "validating", "writing", "rebuilding", "done", "failed")
INTERRUPTED = "上次导入未完成（程序已关闭）。请先在案件列表中查看是否已有该案件，没有再重新导入"
FAILED = "案件包导入失败，未写入案件，请重试"

_lock = threading.Lock()
_active = None
_last = None
_recovered = False


def _root():
    return db.DATA_DIR / "case-package-jobs"


def _public(job):
    if job is None:
        return None
    end = job.get("ended") or time.time()
    return {"job_id": job["job_id"], "stage": job["stage"], "elapsed_seconds": int(end - job["started"]),
            "case_id": job.get("case_id"), "name": job.get("name"), "flows": job.get("flows"),
            "error": job.get("error")}


def _record(job, stage=None):
    """Persist the job's identity and, once committed, its case. Caller holds _lock."""
    facts = {key: job.get(key) for key in ("job_id", "started", "stage", "case_id", "name", "flows")}
    if stage is not None:
        facts["stage"] = stage
    path = job["folder"] / "job.json"
    path.with_suffix(".tmp").write_text(json.dumps(facts, ensure_ascii=False), encoding="utf-8")
    os.replace(path.with_suffix(".tmp"), path)


def _recover():
    """Report the restore an earlier process left. Caller holds _lock."""
    global _recovered, _last
    if _recovered:
        return
    _recovered = True
    root = _root()
    earlier = []
    for folder in root.iterdir() if root.is_dir() else ():
        try:
            facts = json.loads((folder / "job.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            facts = None
        if isinstance(facts, dict) and isinstance(facts.get("job_id"), str):
            earlier.append(facts)
        shutil.rmtree(folder, ignore_errors=True)
    if earlier:
        facts = max(earlier, key=lambda item: item.get("started") or 0)
        started = facts.get("started") if isinstance(facts.get("started"), (int, float)) else time.time()
        job = {"job_id": facts["job_id"], "started": started, "ended": time.time()}
        if (facts.get("stage") == "done" and isinstance(facts.get("case_id"), int)
                and db.q_raw("select 1 from cases where id=?", [facts["case_id"]])):
            job.update(stage="done", case_id=facts["case_id"], name=facts.get("name"), flows=facts.get("flows"))
        else:
            job.update(stage="failed", error=INTERRUPTED)
        _last = job


def _progress(job, name, result=None):
    with _lock:
        if result is None:
            job["stage"] = name
            return
        # Committed: the file says so for a restart; the job reports done only as it
        # settles (_finish), so it is never done while still active.
        job.update(case_id=result["case_id"], name=result["name"], flows=result["flows"])
        _record(job, stage=name)


def _finish(job, outcome):
    """Settle the job and remove only its own folder, under the lock, before another may start."""
    global _active, _last
    with _lock:
        job.update(outcome, ended=time.time())
        shutil.rmtree(job["folder"], ignore_errors=True)
        _active, _last = None, job


def _run(job, path):
    try:
        with path.open("rb") as content:
            result = case_packages.import_package(content, progress=lambda name, result=None: _progress(job, name, result))
        outcome = {"stage": "done", "case_id": result["case_id"], "name": result["name"], "flows": result["flows"]}
    except BaseException as error:  # noqa: BLE001 - reported to the caller
        with _lock:
            committed = job.get("case_id") is not None
        if committed:
            # The case was committed; only removing temporary files failed afterwards.
            diagnostics.record("case_package_job_cleanup_failed", error=error, code="case_package_import")
            outcome = {"stage": "done"}
        elif isinstance(error, HTTPException):
            outcome = {"stage": "failed", "error": str(error.detail)}
        else:
            diagnostics.record("case_package_job_failed", error=error, code="case_package_import")
            explained = disk_space.explain(error)
            outcome = {"stage": "failed", "error": explained[2] if explained else FAILED}
    _finish(job, outcome)


def start(upload):
    """Copy ``upload`` (a readable binary file) privately and restore it in the background."""
    global _active
    with _lock:
        _recover()
        if _active is not None:
            raise HTTPException(409, {"message": "已有案件包正在导入，请等待其完成", **_public(_active)})
        job = {"job_id": uuid.uuid4().hex, "stage": "queued", "started": time.time()}
        job["folder"] = _root() / job["job_id"]
        job["folder"].mkdir(parents=True)
        _record(job)
        _active = job
    try:
        handle, name = tempfile.mkstemp(prefix="upload-", suffix=".fundcase", dir=job["folder"])
        with os.fdopen(handle, "wb") as target:
            copied = 0
            while chunk := upload.read(1024 * 1024):
                copied += len(chunk)
                if copied > case_packages.MAX_PACKAGE_BYTES:
                    raise HTTPException(400, "案件包无效：压缩文件不能超过 512MiB")
                target.write(chunk)
    except BaseException:
        with _lock:
            shutil.rmtree(job["folder"], ignore_errors=True)
            _active = None
        raise
    accepted = _public(job)
    threading.Thread(target=_run, args=(job, job["folder"] / os.path.basename(name)),
                     name="case-package-import", daemon=True).start()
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
