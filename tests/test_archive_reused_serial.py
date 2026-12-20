"""A mapped local serial reused on two equal payments is not an independent identifier."""
import pytest

from app import import_preview_cache
from app.services import import_posting_overlap as overlap
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_folder_evidence import archive, complete
from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _table
from test_source_ledger import add_source
from test_table_contract_lifecycle import source_records


def export(number, serial="SYN-LOCAL-1"):
    return _table([[*PAYMENT_HEAD, "支付唯一编号", "交易流水号"], [*PAYMENT_ROW, number, serial]], "csv")


def original(client, case):
    first, job = add_source(client, case, archive([("one/a.csv", export("SYN-P1")),
                                                   ("two/b.csv", export("SYN-P2"))]), "ledger.zip")
    assert job["result"]["ok"] == 2
    sid = first["import_id"]
    ids = {r["member_path"]: r["flow_id"] for r in source_records(client, case, sid)}
    return sid, ids["one/a.csv"], ids["two/b.csv"]


@pytest.mark.parametrize("kind", ["csv", "zip"])
@pytest.mark.parametrize("number", ["SYN-P3", "SYN_P1"])
def test_partial_group_never_uses_the_shared_serial(
        client, database, make_case, monkeypatch, kind, number):
    case = make_case()
    base = f"/api/v1/cases/{case}"
    sid, a, b = original(client, case)
    # Only member A kept its number evidence. B cannot be excluded even
    # when A matches, or declared a match just because A does not.
    for table in ("source_number_cells", "source_number_members", "source_number_unnamed"):
        database.x(f"delete from {table} where case_id=? and source_id=? and member_path='two/b.csv'", [case, sid])
    raw = export(number)
    payload = archive([("selection.csv", raw)]) if kind == "zip" else raw
    with monkeypatch.context() as fault:
        read = overlap._decode_table
        fault.setattr(overlap, "_decode_table", lambda data, *args: [] if data == export("SYN-P2") else read(data, *args))
        view = preview(client, case, payload, "selection." + kind)
        assert view["table_summary"]["reason_counts"] == {"registered_original_unreadable": 1}
        import_preview_cache.discard(view["import_id"])
        job = complete(client, case, view)
        assert job["stage"] == "done"
        assert (job["result"]["ok"], job["result"]["rows_dup"]) == (0, 0)
        cold_reopen(database)
        [row] = source_records(client, case, view["import_id"])
        assert (row["disposition"], row["reason_code"], row["flow_id"]) == (
            "unresolved", "registered_original_unreadable", None)
        assert client.get(base + "/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": "200.00"}]
        for fid in (a, b):
            assert [s["source_id"] for s in client.get(f"{base}/flows/{fid}/sources").json()["items"]] == [sid]
        client.delete(f"{base}/sources/{view['import_id']}/operation",
                      params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()

    again, done = add_source(client, case, payload, "selection." + kind)
    [row] = source_records(client, case, again["import_id"])
    if number == "SYN-P3":
        assert (row["disposition"], done["result"]["ok"], done["result"]["rows_dup"]) == ("imported", 1, 0)
        assert row["flow_id"] not in (None, a, b)
        total = "300.00"
    else:
        assert (row["disposition"], row["flow_id"], done["result"]["rows_dup"]) == ("duplicate", a, 1)
        total = "200.00"
    assert client.get(base + "/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": total}]


@pytest.mark.parametrize("kind", ["zip", "csv"])
def test_old_duplicate_cannot_override_its_owners_independent_number(client, database, make_case, kind):
    case = make_case()
    _, a, b = original(client, case)
    raw = export("SYN_P1")
    payload = archive([("selection.csv", raw)]) if kind == "zip" else raw
    view, _ = add_source(client, case, payload, "selection." + kind)
    sid = view["import_id"]
    assert source_records(client, case, sid)[0]["flow_id"] == a
    # Frozen v43 failure: the excerpt's link went to B, while A and B
    # still have their own physical originals. No amounts were changed.
    database.x("update flow_sources set flow_id=? where case_id=? and source_id=?", [b, case, sid])
    cold_reopen(database)
    again, job = add_source(client, case, payload, "selection." + kind)
    [record] = source_records(client, case, again["import_id"])
    assert (record["disposition"], record["flow_id"]) == ("unresolved", None)
    assert (job["result"]["ok"], job["result"]["rows_dup"]) == (0, 0)
    copy, _ = add_source(client, case, export("SYN-P2"), "copy.csv")
    assert source_records(client, case, copy["import_id"])[0]["flow_id"] == b


@pytest.mark.parametrize("independent", [True, False])
def test_missing_old_row_only_allows_independently_decisive_serial(client, database, make_case, independent):
    case = make_case()
    heading = [*PAYMENT_HEAD, "交易流水号"]
    same = [*PAYMENT_ROW, "SYN-LOCAL-1"]
    source = export("SYN-P1") if independent else _table([heading, same], "csv")
    first, _ = add_source(client, case, archive([("ledger.csv", source)]), "ledger.zip")
    sid = first["import_id"]
    for table in ("source_number_cells", "source_number_members", "source_number_unnamed"):
        database.x(f"delete from {table} where case_id=? and source_id=?", [case, sid])
    database.x("update import_sessions set source_state='cleaned' where case_id=? and import_id=?", [case, sid])
    # A different local serial is a distinct posting. A matching serial
    # alone cannot answer an independent column left in the old receipt.
    other = [*PAYMENT_ROW, "SYN-LOCAL-2"]
    raw = _table([[*heading, "柜员代码"], [*same, "X01"], [*other, "X02"]], "csv")
    view, job = add_source(client, case, raw, "candidate.csv")
    match, distinct = source_records(client, case, view["import_id"])
    assert (job["result"]["ok"], job["result"]["rows_dup"]) == (1, 0 if independent else 1)
    assert distinct["disposition"] == "imported"
    if independent:
        assert (match["reason_code"], match["flow_id"]) == ("overlap_number_unknown", None)
    else:
        assert match["disposition"] == "duplicate"
        assert match["flow_id"] == source_records(client, case, sid)[0]["flow_id"]
