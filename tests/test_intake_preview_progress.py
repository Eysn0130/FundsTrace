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


def zip_of(count, rows):
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for n in range(count):
            archive.writestr(f"m{n}.csv", rows_csv(rows))
    return buffer.getvalue()


def test_an_archive_reports_an_increasing_share_and_then_summarizing(client, make_case, monkeypatch):
    cid = make_case("SYN archive share")
    sinks, install = [], import_progress.reporting

    def capture(sink):
        sinks.append(sink)
        return install(sink)

    shares, summarized = [], []
    original_next, original_summary = import_progress.next_member, import_progress.summarizing

    def next_member(size=None):
        if sinks:
            shares.append(sinks[0].percent)
        original_next(size)

    def summarizing():
        original_summary()
        summarized.append((sinks[0].summarizing, sinks[0].percent))

    monkeypatch.setattr(import_progress, "reporting", capture)
    monkeypatch.setattr(import_progress, "next_member", next_member)
    monkeypatch.setattr(import_progress, "summarizing", summarizing)
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("pack.zip", zip_of(4, 2000))},
                           headers={"X-FundsTrace-Preview-Id": uuid.uuid4().hex})
    assert response.status_code == 200, response.text
    # Measured against the members' expanded bytes, never the compressed archive.
    assert shares[0] == 0 and all(later > earlier for earlier, later in zip(shares, shares[1:]))
    assert 60 <= shares[-1] <= 80
    assert summarized and summarized[0][0] is True and summarized[0][1] >= 95


def test_a_repreview_reports_through_its_own_preview_id(client, make_case, monkeypatch):
    from app.services import imports

    cid = make_case("SYN repreview progress")
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("a.csv", rows_csv(5000))}).json()
    preview_id, seen = uuid.uuid4().hex, []
    original = imports._repreview

    def observed(*args, **kwargs):
        result = original(*args, **kwargs)
        seen.append(imports.progress(cid, preview_id))
        return result

    monkeypatch.setattr(imports, "_repreview", observed)
    response = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview",
                           json={"mode": view["mode"], "mapping": view["mapping"],
                                 "ready_revision": view["ready_evidence"]["revision"]},
                           headers={"X-FundsTrace-Preview-Id": preview_id})
    assert response.status_code == 200, response.text
    [job] = seen
    assert (job["stage"], job["done"], job["message"]) == ("previewing", 5001, imports.SUMMARIZING_MESSAGE)
    assert 0 <= job["percent"] <= 99
    assert client.get(f"/api/v1/cases/{cid}/imports/{preview_id}").status_code == 404


def test_the_share_never_reaches_one_hundred_before_the_preview_returns():
    rows = import_progress.Rows()
    assert rows.percent is None
    rows.bytes_total, rows.member_bytes, rows.member_share = 100, 100, 1.0
    assert rows.percent == 99


def test_a_second_reading_pass_neither_summarizes_nor_moves_the_share_back():
    sink = import_progress.Rows()
    with import_progress.reporting(sink):
        import_progress.expect(1000)
        import_progress.rows_interpreted(800, 1000)
        assert sink.percent == 80
        import_progress.summarizing()
        assert sink.summarizing and sink.percent == 99
        # Another pass over the same original (a retry or a reference check).
        import_progress.reading()
        import_progress.rows_interpreted(100, 1000)
        assert not sink.summarizing and sink.percent == 99
