"""An archive over a package limit is imported in batches of whole members.

Every batch keeps the existing limits; the totals are the literal synthetic
values written here.
"""
import hashlib
import io
import json
import warnings
import zipfile
from decimal import Decimal

import pytest

from app import table_archive, table_import
from app.services import imports
from test_folder_evidence import complete
from test_intake_resilience import csv_bytes, directory, upload, xlsx_bytes, zipped


def all_flows(client, cid):
    items, page = [], 1
    while True:
        body = client.get(f"/api/v1/cases/{cid}/flows",
                          params={"granularity": "observations", "page_size": 200, "page": page}).json()
        items.extend(body["items"])
        if len(items) >= body["total"] or not body["items"]:
            return items
        page += 1


def batches(view):
    return [view, *view.get("next_batches", [])]


def commit_all(client, cid, views):
    for view in views:
        job = complete(client, cid, view)
        assert job["stage"] == "done", job
        assert job["result"]["ok"] == view["table_summary"]["accepted"], job


def test_zip_over_the_member_limit_is_imported_in_batches(client, make_case):
    cid = make_case("SYN many members")
    members = [(f"m{n:03d}.csv", csv_bytes(f"M{n:03d}", (f"{n}.01",))) for n in range(300)]
    response = upload(client, cid, "many.zip", zipped(members))
    assert response.status_code == 200, response.text
    views = batches(response.json())
    assert len(views) == 2
    assert [view["batch"]["index"] for view in views] == [1, 2]
    assert all(view["batch"]["original_filename"] == "many.zip" for view in views)
    assert all(len(view["table_summary"]["members"]) <= table_archive.MAX_MEMBERS for view in views)
    paths = [member["member_path"] for view in views for member in view["table_summary"]["members"]]
    assert sorted(paths) == [name for name, _ in members]
    assert sum(view["table_summary"]["accepted"] for view in views) == 300
    commit_all(client, cid, views)
    flows = all_flows(client, cid)
    assert len(flows) == 300
    assert sum(Decimal(flow["amount"]) for flow in flows) == sum(Decimal(f"{n}.01") for n in range(300))


def test_batches_split_further_until_each_keeps_the_record_limit(client, make_case, monkeypatch):
    for name in ("MAX_RECORDS", "EVIDENCE_MAX_RECORDS"):
        monkeypatch.setattr(table_archive, name, 5)
    cid = make_case("SYN record batches")
    members = [(f"r{n}.csv", csv_bytes(f"R{n}", ("1.00", "2.00", "3.00"))) for n in range(4)]
    views = batches(upload(client, cid, "rows.zip", zipped(members)).json())
    assert len(views) == 4
    assert all(view["table_summary"]["record_total"] <= 5 for view in views)
    commit_all(client, cid, views)
    flows = all_flows(client, cid)
    assert len(flows) == 12 and sum(Decimal(flow["amount"]) for flow in flows) == Decimal("24.00")


def test_directory_over_the_record_limit_is_imported_in_batches(client, make_case, monkeypatch):
    monkeypatch.setattr(table_archive, "EVIDENCE_MAX_RECORDS", 5)
    cid = make_case("SYN directory batches")
    members = [(f"folder/r{n}.csv", csv_bytes(f"D{n}", ("1.00", "2.00", "3.00"))) for n in range(3)]
    response = directory(client, cid, members)
    assert response.status_code == 200, response.text
    views = batches(response.json())
    assert len(views) == 3
    commit_all(client, cid, views)
    assert len(all_flows(client, cid)) == 9


def test_a_member_that_alone_exceeds_a_limit_still_refuses(client, database, make_case, monkeypatch):
    monkeypatch.setattr(table_archive, "MAX_MEMBER_BYTES", 400)
    cid = make_case("SYN oversized member")
    response = upload(client, cid, "big.zip", zipped([("a.csv", csv_bytes()), ("b.xlsx", xlsx_bytes())]))
    assert response.status_code == 400, response.text
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


def test_a_single_table_over_the_row_limit_stays_refused_with_a_clear_message(client, make_case, monkeypatch):
    monkeypatch.setattr(table_import, "MAX_RECORDS", 2)
    cid = make_case("SYN oversized table")
    response = upload(client, cid, "big.csv", csv_bytes())
    assert response.status_code == 400
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
    message = response.json()["error"]["message"]
    assert "行" in message and "拆分" in message


def test_failed_batch_leaves_no_ready_session_behind(client, database, make_case, monkeypatch):
    monkeypatch.setattr(table_archive, "MAX_MEMBERS", 2)
    monkeypatch.setattr(table_archive, "EVIDENCE_MAX_MEMBERS", 2)
    cid = make_case("SYN batch rollback")
    too_deep = zipped([("one.zip", zipped([("two.zip", zipped([("x.csv", csv_bytes("C"))]))]))])
    members = [("a.csv", csv_bytes("A")), ("b.csv", csv_bytes("B")), ("deep.zip", too_deep)]
    response = upload(client, cid, "unsafe.zip", zipped(members))
    assert response.status_code == 400, response.text
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0
    assert not list((database.DATA_DIR / "uploads").glob("*"))


def ledger(prefix, preamble=""):
    # No currency column: the CNY default holds only if no member of the
    # same upload states a foreign currency.
    lines = ["交易时间,本方账号,对方账号,借贷标志,交易金额,余额"] + [
        f"2026-01-0{n + 1} 10:00:00,{prefix}-OWN,{prefix}-PEER{n},借,{amount},{1000 - n}.00"
        for n, amount in enumerate(("10.00", "20.00", "30.00"))]
    return (preamble + "\n".join(lines) + "\n").encode()


NOTED = [("a.csv", ledger("A")), ("b.csv", ledger("B")), ("c.csv", ledger("C", "本账户为英镑账户\n"))]


def noted_currency_is_open(client, cid, rows, total):
    """Rows of an upload whose note names a foreign currency count as written, and none is taken as CNY."""
    flows = all_flows(client, cid)
    assert (len(flows), sum(Decimal(row["amount"]) for row in flows)) == (rows, Decimal(total))
    assert {row["currency"] for row in flows} == {""}
    return flows


def summaries(views):
    return [(view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) for view in views]


@pytest.mark.parametrize("route", ["zip", "directory"])
def test_batches_keep_another_members_currency_note(client, database, make_case, monkeypatch, route):
    # Review B4: c states a foreign currency, so a and b (no currency
    # column) must not default to CNY, batched or not. They count, the currency open (ruling of 2026-12-24).
    cid = make_case("SYN unbatched note")
    whole = upload(client, cid, "noted.zip", zipped(NOTED)) if route == "zip" else directory(client, cid, NOTED)
    assert summaries([whole.json()]) == [(9, 0)]
    for name in ("MAX_MEMBERS", "EVIDENCE_MAX_MEMBERS"):
        monkeypatch.setattr(table_archive, name, 2)
    cid = make_case("SYN batched note")
    response = upload(client, cid, "noted.zip", zipped(NOTED)) if route == "zip" else directory(client, cid, NOTED)
    assert response.status_code == 200, response.text
    views = batches(response.json())
    assert [view["batch"]["index"] for view in views] == [1, 2]
    assert summaries(views) == [(6, 0), (3, 0)]
    # A later reading of the same batch keeps the upload-wide note.
    first = views[0]
    again = client.post(f"/api/v1/cases/{cid}/imports/{first['import_id']}/preview",
                        json={"mode": first["mode"], "mapping": first["mapping"]})
    assert again.status_code == 200, again.text
    assert summaries([again.json()]) == [(6, 0)]
    commit_all(client, cid, views)
    noted_currency_is_open(client, cid, 9, "180.00")
    said = []
    for view in views:
        records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
        said += [(r["member_path"].rsplit("/", 1)[-1], r["details"]) for r in records if r["disposition"] == "imported"]
    # The sheet that writes the note asks about it; the other members say which member keeps their currency open.
    assert {name for name, details in said if "currency_question" in details} == {"c.csv"}
    assert all("c.csv" in details["reason"] and "币种待定" in details["reason"]
               for name, details in said if name != "c.csv")


def test_each_batch_records_the_original_upload_and_its_place(client, database, make_case, monkeypatch):
    # Review M7: atomicity is per batch; every batch names the original upload.
    for name in ("MAX_MEMBERS", "EVIDENCE_MAX_MEMBERS"):
        monkeypatch.setattr(table_archive, name, 2)
    cid = make_case("SYN batch provenance")
    raw = zipped([(f"m{n}.csv", csv_bytes(f"M{n}", ("1.00",))) for n in range(3)])
    views = batches(upload(client, cid, "many.zip", raw).json())
    names = ["many（第1批，共2批）.zip", "many（第2批，共2批）.zip"]
    origin = {"original_filename": "many.zip", "original_sha256": hashlib.sha256(raw).hexdigest(), "count": 2}
    assert [view["filename"] for view in views] == names
    assert [view["batch"] for view in views] == [{**origin, "index": 1}, {**origin, "index": 2}]
    for index, view in enumerate(views, 1):
        job = complete(client, cid, view)
        assert job["stage"] == "done" and job["result"]["batch"] == {**origin, "index": index}, job
    assert [row["filename"] for row in database.q_raw(
        "select filename from import_sources where case_id=? order by filename", [cid])] == names
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("batches.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert [row["filename"] for row in database.q_raw(
        "select filename from import_sources where case_id=? order by filename", [restored.json()["case_id"]])] == names


@pytest.mark.parametrize("members, accepted, total", [
    ([("a.csv", csv_bytes("A")), ("b.xlsx", xlsx_bytes()), ("c.csv", csv_bytes("C"))], 9, "127.50"),
    ([("a.csv", csv_bytes("A")), ("b.csv", csv_bytes("B")), ("z-说明.pdf", b"%PDF-1.4\nsynthetic note\n%%EOF\n")], 6, "120.00"),
], ids=["csv-xlsx-csv", "csv-csv-pdf"])
def test_a_mixed_upload_over_the_reading_budget_keeps_its_reading_in_batches(client, make_case, monkeypatch, members, accepted, total):
    # Review N3: over one reading's budget, the reading of a mixed upload was
    # chosen as CSV-only and every batch was refused.
    for name in ("MAX_MEMBERS", "EVIDENCE_MAX_MEMBERS"):
        monkeypatch.setattr(table_archive, name, 2)
    cid = make_case("SYN mixed batches")
    response = upload(client, cid, "mixed.zip", zipped(members))
    assert response.status_code == 200, response.text[:300]
    views = batches(response.json())
    assert len(views) == 2
    assert sum(view["table_summary"]["accepted"] for view in views) == accepted
    commit_all(client, cid, views)
    flows = all_flows(client, cid)
    assert len(flows) == accepted and sum(Decimal(flow["amount"]) for flow in flows) == Decimal(total)


@pytest.mark.parametrize("members, accepted", [
    ([("a.csv", csv_bytes("A")), ("b.csv", csv_bytes("B")), ("c.csv", b""), ("d.csv", b"")], 6),
    ([("a.csv", csv_bytes("A")), ("b.csv", csv_bytes("B")), ("__MACOSX/._a.csv", b"\x00\x05\x16\x07" + b"\x00" * 60),
      ("__MACOSX/._b.csv", b"\x00\x05\x16\x07" + b"\x00" * 60)], 6),
], ids=["empty-batch", "mac-metadata-batch"])
def test_a_batch_with_nothing_readable_is_kept_when_the_upload_has_something(client, make_case, monkeypatch, members, accepted):
    # Review N1: decided once for the whole upload, not per batch.
    for name in ("MAX_MEMBERS", "EVIDENCE_MAX_MEMBERS"):
        monkeypatch.setattr(table_archive, name, 2)
    cid = make_case("SYN kept batch")
    response = upload(client, cid, "kept.zip", zipped(members))
    assert response.status_code == 200, response.text[:300]
    views = batches(response.json())
    assert len(views) == 2 and [view["table_summary"]["accepted"] for view in views] == [accepted, 0]
    commit_all(client, cid, views)
    assert len(all_flows(client, cid)) == accepted


def test_an_upload_with_nothing_to_keep_in_any_batch_is_refused(client, database, make_case, monkeypatch):
    for name in ("MAX_MEMBERS", "EVIDENCE_MAX_MEMBERS"):
        monkeypatch.setattr(table_archive, name, 2)
    cid = make_case("SYN nothing in batches")
    response = upload(client, cid, "empty.zip", zipped([(f"e{n}.csv", b"") for n in range(4)]))
    assert response.status_code == 400, response.text[:300]
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
    assert "e0.csv（空文件）" in response.json()["error"]["message"]
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


def test_a_seven_zip_lists_as_many_members_as_batching_takes():
    # Review L1: the 7z listing stopped at 2048 members, below the batching bound.
    from app import rar_archive
    assert rar_archive.MAX_MEMBERS == table_archive.MAX_BATCHED_MEMBERS


@pytest.mark.skipif(__import__("sys").platform not in {"darwin", "win32"}, reason="The vendored 7-Zip decoder targets macOS and Windows x64")
def test_a_seven_zip_over_one_readings_member_budget_is_batched(client, make_case, monkeypatch, tmp_path):
    from test_intake_formats import seven_zip
    for name in ("MAX_MEMBERS", "EVIDENCE_MAX_MEMBERS"):
        monkeypatch.setattr(table_archive, name, 2)
    raw = seven_zip(tmp_path, [(f"m{n}.csv", csv_bytes(f"M{n}", ("1.00",))) for n in range(5)])
    cid = make_case("SYN batched 7z")
    response = upload(client, cid, "many.7z", raw)
    assert response.status_code == 200, response.text[:300]
    views = batches(response.json())
    assert len(views) == 3 and sum(view["table_summary"]["accepted"] for view in views) == 5
    commit_all(client, cid, views)
    assert len(all_flows(client, cid)) == 5


@pytest.mark.skipif(__import__("sys").platform not in {"darwin", "win32"}, reason="The vendored 7-Zip decoder targets macOS and Windows x64")
@pytest.mark.parametrize("carrier", ["zip", "7z"])
def test_over_the_batching_member_bound_both_formats_say_so(client, database, make_case, monkeypatch, tmp_path, carrier):
    from app import rar_archive
    from test_intake_formats import seven_zip
    for name in ("MAX_MEMBERS", "EVIDENCE_MAX_MEMBERS"):
        monkeypatch.setattr(table_archive, name, 2)
    monkeypatch.setattr(table_archive, "MAX_BATCHED_MEMBERS", 3)
    monkeypatch.setattr(rar_archive, "MAX_MEMBERS", 3)
    members = [(f"m{n}.csv", csv_bytes(f"M{n}", ("1.00",))) for n in range(4)]
    raw = zipped(members) if carrier == "zip" else seven_zip(tmp_path, members)
    cid = make_case("SYN over batching bound")
    response = upload(client, cid, f"many.{carrier}", raw)
    assert response.status_code == 400, response.text[:300]
    assert "成员数超过 3 个" in response.json()["error"]["message"]
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


def interrupted_batch(client, database, make_case, monkeypatch):
    """Batch 1 of a noted upload, its commit frozen and left by a stopped process."""
    from types import SimpleNamespace
    from app.services import imports
    from test_import_auto_resume import idle_thread
    for name in ("MAX_MEMBERS", "EVIDENCE_MAX_MEMBERS"):
        monkeypatch.setattr(table_archive, name, 2)
    cid = make_case("SYN interrupted batch")
    first = batches(upload(client, cid, "noted.zip", zipped(NOTED)).json())[0]
    assert summaries([first]) == [(6, 0)]
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", idle_thread)
        submitted = SimpleNamespace(mode=first["mode"], mapping=first["mapping"], self_accounts=[], mark_accounts=None)
        assert imports.commit(str(cid), first["import_id"], submitted)["started"]
    database.x("update import_sessions set owner_token='previous-process' where import_id=?", [first["import_id"]])
    return cid, first["import_id"]


def test_after_an_update_a_batch_is_never_redone_as_a_plain_upload(client, database, make_case, monkeypatch):
    # Review H1: a batch read alone would lose the whole upload's currency note
    # and book a and b as CNY; it waits for the user instead, nothing written.
    from app.services import imports
    from test_import_auto_resume import frozen, tamper_identity
    from test_import_tasks import poll
    cid, iid = interrupted_batch(client, database, make_case, monkeypatch)
    tamper_identity(database, iid)
    imports.recover_interrupted()
    job = poll(cid, iid)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", "import_interrupted", True), job
    assert database.q("select count(*) n from flows where case_id=?", [cid])[0]["n"] == 0
    assert frozen(database, iid)[imports._BATCH]["currency_notes"] == ["c.csv"]


def test_a_batch_redone_by_the_same_version_keeps_the_whole_uploads_reading(client, database, make_case, monkeypatch):
    from app.services import imports
    from test_import_auto_resume import frozen
    from test_import_tasks import poll
    cid, iid = interrupted_batch(client, database, make_case, monkeypatch)
    assert imports.recover_interrupted()["resumed"] == 1
    job = poll(cid, iid)
    # As without the interruption: a and b count, their currency open.
    assert job["stage"] == "done" and job["result"]["ok"] == 6, job
    noted_currency_is_open(client, cid, 6, "120.00")
    assert frozen(database, iid)[imports._BATCH]["currency_notes"] == ["c.csv"]


def test_a_preview_queued_behind_a_redo_says_so_in_its_progress(client, make_case):
    # Review L1: the queue replaced the busy refusal; the wait is named instead.
    import threading
    import uuid
    from app.services import imports
    cid = make_case("SYN waits behind redo")
    preview_id, results = uuid.uuid4().hex, []

    def send():
        results.append(client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("a.csv", csv_bytes())},
                                   headers={"X-FundsTrace-Preview-Id": preview_id}))

    with imports._redo_preview():
        waiting = threading.Thread(target=send, daemon=True)
        waiting.start()
        for _ in range(100):
            progress = client.get(f"/api/v1/cases/{cid}/imports/{preview_id}")
            if progress.status_code == 200:
                break
            __import__("time").sleep(0.05)
        assert progress.json()["message"] == imports.REDO_WAIT_MESSAGE
    waiting.join(30)
    assert results and results[0].status_code == 200


def test_discarded_batches_are_queued_for_registered_deletion(client, database, make_case, monkeypatch):
    # Review L2: a stop between removing the sessions and their files leaves the
    # files registered (import_file_gc), so a later purge removes them.
    from app.services import imports
    for name in ("MAX_RECORDS", "EVIDENCE_MAX_RECORDS"):
        monkeypatch.setattr(table_archive, name, 5)
    cid = make_case("SYN failing batch")
    # a and b are previewed as batches; the last member alone is over the record limit.
    members = [("a.csv", csv_bytes("A")), ("b.csv", csv_bytes("B")), ("big.csv", csv_bytes("Z", tuple("1.00" for _ in range(10))))]
    with monkeypatch.context() as patch:
        patch.setattr(imports, "purge_deleted_case_uploads", lambda *args, **kwargs: None)  # the stop
        response = upload(client, cid, "fails.zip", zipped(members))
    assert response.status_code == 400, response.text[:200]
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0
    queued = database.q_raw("select import_id,suffix from import_file_gc")
    assert len(queued) == 2 and all(imports._path(row["import_id"], row["suffix"]).exists() for row in queued)
    imports.purge_deleted_case_uploads()
    assert not any(imports._path(row["import_id"], row["suffix"]).exists() for row in queued)


def raw_zip(members, *, folders=0, edit=None):
    """A ZIP of the members after as many empty folders; ``edit`` changes its bytes afterwards."""
    stream = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        warnings.simplefilter("ignore")
        for number in range(folders):
            archive.writestr(f"空{number}/", b"")
        for name, content in members:
            archive.writestr(name, content)
    raw = bytearray(stream.getvalue())
    if edit:
        edit(raw)
    return bytes(raw)


def listed(raw, member):
    """Where the listing describes the member."""
    place = -1
    for _ in range(member + 1):
        place = raw.index(b"PK\x01\x02", place + 1)
    return place


def flag_encrypted(member):
    def edit(raw):
        raw[listed(raw, member) + 8] |= 1
    return edit


def damaged(member):
    def edit(raw):
        place = listed(raw, member) + 42
        start = int.from_bytes(raw[place:place + 4], "little")
        raw[start + 60] ^= 0xFF
    return edit


def broken_stream(member):
    """The compressed bytes themselves are no longer a stream."""
    def edit(raw):
        place = listed(raw, member)
        packed = int.from_bytes(raw[place + 20:place + 24], "little")
        start = int.from_bytes(raw[place + 42:place + 46], "little")
        start += 30 + int.from_bytes(raw[start + 26:start + 28], "little")
        raw[start + packed // 2:start + packed] = b"\xff" * (packed - packed // 2)
    return edit


def false_size(member, size):
    def edit(raw):
        place = listed(raw, member) + 24
        raw[place:place + 4] = size.to_bytes(4, "little")
    return edit


TABLES = [(f"m{n}.csv", csv_bytes(f"M{n}", (f"{n}.01", "2.00"))) for n in range(5)]
DEEP = zipped([("two.zip", zipped([("three.zip", zipped([("x.csv", csv_bytes("C"))]))]))])
ARCHIVES = {
    "tables": raw_zip(TABLES),
    "folders count": raw_zip(TABLES[:2], folders=3),
    "folders and one table": raw_zip(TABLES[:1], folders=4),
    "folders alone": raw_zip([], folders=5),
    "nested": raw_zip([*TABLES[:2], ("in.zip", zipped(TABLES[2:4])), TABLES[4]]),
    "nested over the limit": raw_zip([*TABLES[:3], ("in.zip", zipped(TABLES))]),
    "nested too deep": raw_zip([TABLES[0], ("deep.zip", DEEP), *TABLES[1:]]),
    "nested too deep at the end": raw_zip([*TABLES, ("deep.zip", DEEP)]),
    "unreadable table": raw_zip([TABLES[0], ("b.xlsx", b"no workbook"), *TABLES[1:]]),
    "nothing readable": raw_zip([(f"b{n}.csv", b"") for n in range(5)]),
    "same path twice": raw_zip([*TABLES, TABLES[0]]),
    "unsafe path": raw_zip([*TABLES, ("../x.csv", csv_bytes())]),
    "encrypted at the end": raw_zip(TABLES, edit=flag_encrypted(4)),
    "too deep and encrypted": raw_zip([("deep.zip", DEEP), *TABLES], edit=flag_encrypted(5)),
    "damaged first": raw_zip(TABLES, edit=damaged(0)),
    "damaged last": raw_zip(TABLES, edit=damaged(4)),
    "listed too large": raw_zip(TABLES, edit=false_size(1, 200_000_000)),
    "listed too large, few": raw_zip(TABLES[:3], edit=false_size(1, 200_000_000)),
    "listed too small": raw_zip(TABLES, edit=false_size(1, 3)),
    "listed beyond a member": raw_zip(TABLES, edit=false_size(1, 0xFFFFFFF0)),
    "cut": raw_zip(TABLES)[:-30],
    "broken table": raw_zip(TABLES, edit=broken_stream(4)),
    "broken picture": raw_zip([TABLES[0], ("p.jpg", bytes(range(256)) * 80), *TABLES[1:]], edit=broken_stream(1)),
    "path met again in a later batch": raw_zip([("in.zip", zipped([("x.csv", csv_bytes("Q"))])), *TABLES,
                                                ("in.zip/x.csv", csv_bytes("Z"))]),
    "path met again where the size ends": raw_zip([("in.zip", zipped([("x.csv", csv_bytes("Q"))])), ("__MACOSX/a", b"0" * 200),
                                                   ("in.zip/x.csv", csv_bytes("Z", ("1.00",) * 9)), *TABLES]),
    "table and workbook, path met again": raw_zip([("in.zip", zipped([("x.csv", csv_bytes("Q"))])), ("a.xlsx", xlsx_bytes()),
                                                   *TABLES[:3], ("in.zip/x.csv", csv_bytes("Z")), *TABLES[3:]]),
}


@pytest.mark.parametrize("limit", ["members", "bytes"])
@pytest.mark.parametrize("name, filename", [*((name, "many.zip") for name in ARCHIVES), ("tables", "many.rar"), ("tables", "many.7z")])
def test_the_listing_only_chooses_the_way(client, database, make_case, monkeypatch, name, filename, limit):
    """Every archive ends as it does when it is first read up to the limit."""
    # One reading of a directory takes more than a batch holds.
    if limit == "members":
        monkeypatch.setattr(table_archive, "MAX_MEMBERS", 3)
        monkeypatch.setattr(table_archive, "EVIDENCE_MAX_MEMBERS", 7)
    else:
        monkeypatch.setattr(table_archive, "MAX_EXPANDED_BYTES", len(TABLES[0][1]) * 3)
        monkeypatch.setattr(table_archive, "EVIDENCE_MAX_EXPANDED_BYTES", len(TABLES[0][1]) * 6)

    def kept_files():
        return sorted(path.name for path in imports._directory(create=True).iterdir())

    def outcome(title):
        cid = make_case(title)
        before = kept_files()
        response = upload(client, cid, filename, ARCHIVES[name])
        assert database.q_raw("select count(*) n from import_upload_staging")[0]["n"] == 0
        left = database.q_raw("select filename,stage,request_json from import_sessions where case_id=? order by filename", [cid])
        if response.status_code != 200:
            assert kept_files() == before
            error = response.json()["error"]
            return (response.status_code, error["code"], error["message"],
                    response.headers.get("X-FundsTrace-Import-Failure-Kind"), len(left))
        views = batches(response.json())
        parts = [(view["filename"], view.get("batch"), view["stats"], view["preview"], view["mapping"], view["table_summary"]) for view in views]
        return json.loads(json.dumps(parts)), [(row["filename"], row["stage"], json.loads(row["request_json"]).get("_batch")) for row in left]

    chosen = outcome("SYN listing")
    monkeypatch.setattr(table_archive, "listed_over_limit", lambda *_: False)
    assert chosen == outcome("SYN reading")


def test_an_archive_listed_over_the_limit_is_read_once(client, make_case, monkeypatch):
    monkeypatch.setattr(table_archive, "MAX_MEMBERS", 3)
    opened, read = [], table_archive.parse
    monkeypatch.setattr(table_archive, "parse", lambda source, **options: opened.append(1) or read(source, **options))
    views = batches(upload(client, make_case("SYN once"), "many.zip", ARCHIVES["tables"]).json())
    assert len(views) == len(opened) == 2
