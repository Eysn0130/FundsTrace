"""A retry is not a decision on a retained original. All inputs are synthetic."""
import json
from decimal import Decimal

import pytest

from app import analysis_snapshot, unit_statement_reading as units
from app.services import upgrade_reread as reread
from test_automatic_table_import import preview
from test_confirmed_totals import read, shown
from test_cross_source_support import cold_reopen
from test_feedback_import_api import complete


def _entry(source, reason, *records):
    return {"source_id": source, "filename": "SYN.csv", "reason": reason,
            **({"_affected_records": list(records)} if records else {})}


@pytest.mark.parametrize("extra", [False, True])
def test_no_automatic_row_does_not_certify_the_previous_amount(client, database, make_case, monkeypatch, extra):
    cid = make_case("Re-read refusal and zero accepted")
    base = f"/api/v1/cases/{cid}"
    data = ("交易时间,本方账号,收付标志,交易金额(万元),币种\n"
            "2031-02-01 10:02:00,SYN-OWN,付,0.04元,CNY\n")
    if extra:
        data += "2031-02-01 10:03:00,SYN-OWN,收,1.25,CNY\n"
    with monkeypatch.context() as old:
        old.setattr(units, "version", lambda: 4)
        old.setattr(reread, "REREAD_GENERATION", 99)
        first = preview(client, cid, data.encode())
        result = complete(client, cid, first)
    assert result["stage"] == "done" and result["result"]["ok"] == 1 + extra
    assert database.q_raw("select amount from flows where case_id=? order by amount", [cid])[0]["amount"] == Decimal("400")
    assert reread.run_pending() == {"reread": 1, "skipped": 0}
    for step in (0, 1):
        if step:
            cold_reopen(database)
        [review] = read(client, base + "/reread")["needs_review"]
        assert "_affected_records" not in review
        assert review["source_id"] == first["import_id"]
        assert shown(read(client, base + "/stats")["certainty"]) == (
            int(extra), "12500.00" if extra else "0.00", 1, "400.00"), review
        assert len(reread.disputed_payments(cid)) == 1


@pytest.mark.parametrize("reverse", [False, True])
def test_review_rows_union_per_registration_and_unknown_coverage_dominates(reverse):
    entries = [_entry("A", reread.LOSES, 7, 8), _entry("A", reread.MISSING, 4, 7),
               _entry("B", reread.LOSES), _entry("B", reread.LOSES, 2), _entry("C", reread.UNJUDGED)]
    if reverse:
        entries.reverse()
    assert reread._money_reviews({"review_json": json.dumps(entries)}) == {"A": [4, 7, 8], "B": []}


def test_unmentioned_active_original_stays_open_through_an_unrelated_retry(client, database, make_case):
    cid = make_case("Two isolated active sources")
    base = f"/api/v1/cases/{cid}"
    items = []
    for index in (1, 2):
        text = ("交易时间,本方账号,收付标志,交易金额,币种\n"
                f"2031-02-01 10:0{index}:00,SYN-{index},付,{index}.00,CNY\n")
        view = preview(client, cid, text.encode())
        key = view["import_id"]
        saved = complete(client, cid, view)
        assert saved["stage"] == "done"
        [item] = database.q_raw("select record_no from import_records where case_id=? and source_id=? and disposition='imported'", [cid, key])
        items.append((key, item["record_no"], saved["result"]["batch_id"]))
    first, second = items
    holds = [_entry(key, reread.LOSES, n) for key, n, _ in items]
    with database.transaction():
        reread._set(cid, generation=reread.REREAD_GENERATION, state="none", review_json=json.dumps(holds))
    assert len(reread.disputed_payments(cid)) == 2
    revision = analysis_snapshot.revision(cid)
    with database.transaction():
        reread._set(cid, review_json=json.dumps([_entry(second[0], reread.MISSING)]))
    assert len(reread.disputed_payments(cid)) == 2
    assert analysis_snapshot.revision(cid) == revision
    cold_reopen(database)
    assert {entry["source_id"] for entry in read(client, base + "/reread")["needs_review"]} == {first[0], second[0]}
    assert shown(read(client, base + "/stats")["certainty"]) == (0, "0.00", 2, "3.00")
    for i, (_, _, batch) in enumerate(items):
        assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200
        assert len(reread.disputed_payments(cid)) == 1 - i
