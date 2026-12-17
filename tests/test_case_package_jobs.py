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
    original = jobs._progress
    monkeypatch.setattr(jobs, "_progress", lambda job, name, result=None: (seen.append(name), original(job, name, result)))
    started = client.post("/api/cases/import-jobs", files={"file": ("synthetic.fundcase", package)})
    assert started.status_code == 202 and started.json()["stage"] == "queued"
    job = _wait(client, started.json()["job_id"])
    assert job["error"] is None, job["error"]
    assert job["stage"] == "done" and seen == ["validating", "writing", "rebuilding", "done"]
    assert database.q_raw("select name from cases where id=?", [job["case_id"]]) == [{"name": job["name"]}]
    assert job["flows"] == 0
    listed = client.get("/api/cases/import-jobs").json()
    assert listed["active"] is None and listed["last"]["job_id"] == job["job_id"]
    assert client.delete(f"/api/cases/import-jobs/{job['job_id']}").json() == {"ok": True}
    assert client.get("/api/cases/import-jobs").json() == {"active": None, "last": None}
    assert not any((database.DATA_DIR / "case-package-jobs").iterdir())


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
    folder = database.DATA_DIR / "case-package-jobs" / "earlier"
    folder.mkdir(parents=True)
    (folder / "job.json").write_text(json.dumps({"job_id": "earlier", "started": time.time() - 60, "stage": "writing"}))
    (folder / "upload-x.fundcase").write_bytes(b"partial")
    listed = client.get("/api/cases/import-jobs").json()
    assert listed["active"] is None
    assert listed["last"]["stage"] == "failed" and listed["last"]["error"] == jobs.INTERRUPTED
    assert listed["last"]["elapsed_seconds"] >= 60
    assert not folder.parent.exists() or not any(folder.parent.iterdir())
    client.delete("/api/cases/import-jobs/earlier")
    assert client.get("/api/cases/import-jobs").json()["last"] is None
    assert client.get("/api/cases/import-jobs/unknown").status_code == 404


def test_a_restore_committed_before_the_process_ended_is_reported_done(client, database, make_case):
    cid = make_case("Synthetic committed restore")
    folder = database.DATA_DIR / "case-package-jobs" / "committed"
    folder.mkdir(parents=True)
    (folder / "job.json").write_text(json.dumps({"job_id": "committed", "started": time.time() - 5, "stage": "done",
                                                 "case_id": cid, "name": "Synthetic committed restore", "flows": 0}))
    last = client.get("/api/cases/import-jobs").json()["last"]
    assert last["stage"] == "done" and last["case_id"] == cid and last["error"] is None
    assert not folder.exists()


def test_a_restore_started_as_the_previous_one_settles_completes(client, database, make_case, monkeypatch):
    package, _ = case_packages.export_package(make_case("Synthetic back to back"))
    original = jobs._finish
    follow = []

    def finish_then_start(job, outcome):
        original(job, outcome)
        if not follow:
            follow.append(jobs.start(__import__("io").BytesIO(package)))

    monkeypatch.setattr(jobs, "_finish", finish_then_start)
    first = client.post("/api/cases/import-jobs", files={"file": ("a.fundcase", package)}).json()
    assert _wait(client, first["job_id"])["stage"] == "done"
    for _ in range(200):
        if follow:
            break
        time.sleep(0.05)
    assert _wait(client, follow[0]["job_id"])["stage"] == "done"


def test_a_failure_to_record_completion_keeps_the_case_and_its_photos(client, database, make_case, monkeypatch):
    from app import diagnostics

    cid = make_case("Synthetic completion record fails")
    photos = database.DATA_DIR / "photos" / f"c{cid}"
    photos.mkdir(parents=True)
    database.x("insert into account_photos(case_id,account,fname) values (?,?,?)", [cid, "SYN-PHOTO", "synthetic.png"])
    (photos / "synthetic.png").write_bytes(b"\x89PNG synthetic")
    package, _ = case_packages.export_package(cid)
    monkeypatch.setattr(jobs, "_record", lambda job: (_ for _ in ()).throw(OSError("synthetic disk full"))
                        if job.get("case_id") else None)
    monkeypatch.setattr(diagnostics, "record", lambda *args, **kwargs: None)
    job = _wait(client, client.post("/api/cases/import-jobs", files={"file": ("p.fundcase", package)}).json()["job_id"])
    assert job["stage"] == "done" and job["error"] is None
    assert database.q_raw("select count(*) n from cases where id=?", [job["case_id"]]) == [{"n": 1}]
    restored = database.DATA_DIR / "photos" / f"c{job['case_id']}"
    assert [path.name for path in restored.iterdir()] == ["synthetic.png"]


def test_a_completion_naming_a_case_no_longer_present_is_not_reported_done(client, database):
    folder = database.DATA_DIR / "case-package-jobs" / "gone"
    folder.mkdir(parents=True)
    (folder / "job.json").write_text(json.dumps({"job_id": "gone", "started": time.time(), "stage": "done",
                                                 "case_id": 987654, "name": "Synthetic", "flows": 0}))
    last = client.get("/api/cases/import-jobs").json()["last"]
    assert last["stage"] == "failed" and last["error"] == jobs.INTERRUPTED


def test_a_committed_restore_is_not_done_while_it_is_still_active(client, database, make_case, monkeypatch):
    package, _ = case_packages.export_package(make_case("Synthetic settling restore"))
    settling, release = threading.Event(), threading.Event()
    original = jobs._finish

    def slow_finish(job, outcome):
        settling.set()
        release.wait(10)
        original(job, outcome)

    monkeypatch.setattr(jobs, "_finish", slow_finish)
    job_id = client.post("/api/cases/import-jobs", files={"file": ("s.fundcase", package)}).json()["job_id"]
    assert settling.wait(30)
    listed = client.get("/api/cases/import-jobs").json()
    assert listed["active"]["job_id"] == job_id and listed["active"]["stage"] != "done"
    release.set()
    assert _wait(client, job_id)["stage"] == "done"
    assert client.get("/api/cases/import-jobs").json()["active"] is None


def test_a_committed_restore_whose_cleanup_fails_is_still_done(client, database, make_case, monkeypatch):
    from app import diagnostics

    package, _ = case_packages.export_package(make_case("Synthetic cleanup fails"))
    original = case_packages.import_package

    def committed_then_cleanup_fails(content, progress=None):
        original(content, progress)
        raise OSError("synthetic temporary folder held")

    monkeypatch.setattr(case_packages, "import_package", committed_then_cleanup_fails)
    monkeypatch.setattr(diagnostics, "record", lambda *args, **kwargs: None)
    job = _wait(client, client.post("/api/cases/import-jobs", files={"file": ("c.fundcase", package)}).json()["job_id"])
    assert job["stage"] == "done" and job["error"] is None and job["case_id"] is not None
    assert database.q_raw("select count(*) n from cases where id=?", [job["case_id"]]) == [{"n": 1}]
