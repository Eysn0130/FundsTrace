"""A first preview reports the rows it has read through the import progress channel."""
import threading
import uuid

from app import import_progress
from test_intake_resilience import HEADER


def rows_csv(count):
    lines = [",".join(HEADER)] + [f"2026-01-01 10:00:00,P-OWN,P-PEER{n},1.00,出,CNY" for n in range(count)]
    return ("\n".join(lines) + "\n").encode()


def test_preview_progress_reports_increasing_rows_read(client, make_case, monkeypatch):
    cid, other = make_case("SYN preview progress"), make_case("SYN other case")
    preview_id = uuid.uuid4().hex
    reported, polled = threading.Event(), threading.Event()
    original = import_progress.rows_read

    marks = [4096, 8192, 10_001]

    def observed(position):
        original(position)
        if marks and position >= marks[0]:
            while marks and position >= marks[0]:
                marks.pop(0)
            # Hold the reader until the test has read the channel once.
            reported.set()
            assert polled.wait(20)
            polled.clear()

    monkeypatch.setattr(import_progress, "rows_read", observed)
    outcome = {}

    def send():
        outcome["response"] = client.post(f"/api/v1/cases/{cid}/imports/preview",
                                          files={"file": ("rows.csv", rows_csv(10_000))},
                                          headers={"X-FundsTrace-Preview-Id": preview_id})

    worker = threading.Thread(target=send)
    worker.start()
    seen = []
    while worker.is_alive() or reported.is_set():
        if not reported.wait(0.2):
            continue
        reported.clear()
        progress = client.get(f"/api/v1/cases/{cid}/imports/{preview_id}")
        assert progress.status_code == 200, progress.text
        job = progress.json()
        assert (job["case_id"], job["import_id"], job["stage"]) == (str(cid), preview_id, "previewing")
        seen.append(job["done"])
        # Another case never sees this preview.
        assert client.get(f"/api/v1/cases/{other}/imports/{preview_id}").status_code == 404
        polled.set()
    worker.join(30)
    assert outcome["response"].status_code == 200, outcome["response"].text
    assert seen[0] > 0 and len(set(seen)) >= 2
    assert all(later >= earlier for earlier, later in zip(seen, seen[1:]))
    # Header plus 10,000 rows; reading the table again never counts it twice.
    assert seen[-1] == 10_001
    # The preview is over: the channel now speaks only for real imports.
    assert client.get(f"/api/v1/cases/{cid}/imports/{preview_id}").status_code == 404


def test_a_preview_id_never_shadows_an_existing_import(client, make_case):
    cid = make_case("SYN preview id reuse")
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("a.csv", rows_csv(3))}).json()
    again = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("b.csv", rows_csv(3))},
                        headers={"X-FundsTrace-Preview-Id": view["import_id"]})
    assert again.status_code == 200, again.text
    assert again.json()["import_id"] != view["import_id"]
    # A ready import still reports as not started, never as a running preview.
    assert client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}").status_code == 404


def test_folder_progress_adds_the_rows_of_each_member_once(client, make_case, monkeypatch):
    cid = make_case("SYN folder progress")
    sinks, install = [], import_progress.reporting

    def capture(sink):
        sinks.append(sink)
        return install(sink)

    monkeypatch.setattr(import_progress, "reporting", capture)
    files = [("files", (f"folder/m{n}.csv", rows_csv(50), "text/csv")) for n in range(2)]
    response = client.post(f"/api/v1/cases/{cid}/imports/directory/preview", files=files,
                           headers={"X-FundsTrace-Preview-Id": uuid.uuid4().hex})
    assert response.status_code == 200, response.text
    assert [sink.total for sink in sinks] == [2 * 51]
