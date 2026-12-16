"""Background case package restores report their stage and survive a closed window."""
import json
import threading
import time

import pytest

from app import case_packages
from app.services import case_package_jobs as jobs


@pytest.fixture(autouse=True)
def fresh_jobs(monkeypatch):
    monkeypatch.setattr(jobs, "_active", None)
    monkeypatch.setattr(jobs, "_last", None)
    monkeypatch.setattr(jobs, "_recovered", False)


def _wait(client, job_id):
    for _ in range(600):
        job = client.get(f"/api/cases/import-jobs/{job_id}").json()
        if job["stage"] in ("done", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError("restore did not finish")


def test_a_package_restores_in_the_background_through_every_stage(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic background restore")
    package, _ = case_packages.export_package(cid)
    seen = []
    original = jobs._stage
    monkeypatch.setattr(jobs, "_stage", lambda job, name: (seen.append(name), original(job, name)))
    started = client.post("/api/cases/import-jobs", files={"file": ("synthetic.fundcase", package)})
    assert started.status_code == 202 and started.json()["stage"] == "queued"
    job = _wait(client, started.json()["job_id"])
    assert job["error"] is None, job["error"]
    assert job["stage"] == "done" and seen == ["validating", "writing", "rebuilding"]
    assert database.q_raw("select name from cases where id=?", [job["case_id"]]) == [{"name": job["name"]}]
    assert job["flows"] == 0
    listed = client.get("/api/cases/import-jobs").json()
    assert listed["active"] is None and listed["last"]["job_id"] == job["job_id"]
    assert client.delete(f"/api/cases/import-jobs/{job['job_id']}").json() == {"ok": True}
    assert client.get("/api/cases/import-jobs").json() == {"active": None, "last": None}
    assert not (database.DATA_DIR / "case-package-jobs").exists()


def test_an_invalid_package_fails_without_a_case_and_a_second_restore_waits(client, database, monkeypatch):
    before = database.q_raw("select * from cases order by id")
    gate = threading.Event()
    original = case_packages.import_package

    def slow(content, progress=None):
        gate.wait(10)
        return original(content, progress)

    monkeypatch.setattr(case_packages, "import_package", slow)
    first = client.post("/api/cases/import-jobs", files={"file": ("bad.fundcase", b"not a zip")}).json()
    busy = client.post("/api/cases/import-jobs", files={"file": ("other.fundcase", b"x")})
    assert busy.status_code == 409 and busy.json()["detail"]["job_id"] == first["job_id"]
    assert busy.json()["detail"]["stage"] in ("queued", "validating")
    gate.set()
    job = _wait(client, first["job_id"])
    assert job["stage"] == "failed" and job["error"].startswith("案件包无效")
    assert database.q_raw("select * from cases order by id") == before


def test_a_restore_the_closed_process_left_is_reported_failed_once(client, database):
    folder = database.DATA_DIR / "case-package-jobs"
    folder.mkdir()
    (folder / "active.json").write_text(json.dumps({"job_id": "earlier", "started": time.time() - 60}))
    (folder / "upload-x.fundcase").write_bytes(b"partial")
    listed = client.get("/api/cases/import-jobs").json()
    assert listed["active"] is None
    assert listed["last"]["stage"] == "failed" and listed["last"]["error"] == jobs.INTERRUPTED
    assert listed["last"]["elapsed_seconds"] >= 60
    assert not folder.exists()
    client.delete("/api/cases/import-jobs/earlier")
    assert client.get("/api/cases/import-jobs").json()["last"] is None
    assert client.get("/api/cases/import-jobs/unknown").status_code == 404
