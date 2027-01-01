"""An incomplete payment is an event competitor, never a new unit inferred from the letters of its channel."""
from decimal import Decimal

import pytest

from app import event_resolution, table_import
from app.services import upgrade_reread
from test_folder_evidence import preview
from test_cross_source_support import cold_reopen
from test_incremental_ledger_113 import csv_rows, payment
from test_printed_clock_118 import _before_hour_reading
from test_table_currency_region_lifecycle import receipt
from test_table_structure_reading import committed
from test_api_v1 import poll
from test_upgrade_reread import status


def full_reference(first=True, **changes):
    originals = [dict(item, 付款人开户行="", 收款人开户行="", 本方开户银行="") for item in payment(1)]
    disputed = dict(originals[0], 交易金额="unreadable")
    disputed.update(changes)
    return csv_rows([disputed, *originals] if first else [*originals, disputed])


def read(data, version):
    return table_import.parse(data, suffix=".csv", _structure_reading=version, _amount_sign=True)


@pytest.mark.parametrize("first", [True, False])
def test_plain_channel_words_do_not_introduce_a_new_heading(first):
    source = full_reference(first)
    plan = read(source, True)
    assert len(plan["rows"]) == 2
    assert [(r["payer_account"], r["payee_account"], r["amount"], r["currency"]) for r in plan["rows"]] == [
        ("SYN-A", "SYN-B", Decimal("10.01"), "CNY")] * 2
    assert [(row["source_row"], row["reason_code"]) for row in plan["records"]] == [
        (i, "invalid_amount" if i == (2 if first else 4) else "transaction_valid") for i in (2, 3, 4)]
    for version in (25, 26, 28, 29, 30, 31, 32):
        previous = read(source, version)
        assert len(previous["rows"]) == (0 if first else 2)
        assert len(previous["records"]) == 3


@pytest.mark.parametrize("change", [
    {"参考号渠道": "USD millions"}, {"参考号渠道": "CNY'000"}, {"参考号渠道": "单位：万元"},
    {"参考号渠道": "USD(K)"}, {"交易时间": "时间"}, {"跨账簿事件参考号": ""}, {"付款账号": ""},
])
def test_an_actual_unit_or_an_unproved_payment_keeps_the_original_hold(change):
    data = full_reference(**change)
    before, after = read(data, 32), read(data, True)
    assert not after["rows"] and not before["rows"]
    assert [row["reason_code"] for row in after["records"]] == [row["reason_code"] for row in before["records"]]


def test_conflicting_unit_on_a_new_heading_requires_the_original():
    for version in (32, True):
        with pytest.raises(table_import.TableImportError, match="计量说明"):
            read(full_reference(参考号渠道="单位：千元", 交易时间="时间"), version)


def test_registered_reading_keeps_the_original_until_a_checked_reassessment(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic event reference channel")
    with monkeypatch.context() as old:
        _before_hour_reading(old, 32, 114)
        supported = preview(client, cid, [("untyped.csv", full_reference())], scope_bank=None)
        job, _, stats = committed(client, cid, supported)
    saved = job["result"]
    assert saved["readings"]["table_structure"] == "table-structure-reading-v32"
    source = supported["import_id"]
    assert stats["flows"] == 0
    assert receipt(client, cid, source) == saved
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    cold_reopen(database)
    state = status(client, cid)
    # The prior all-held mapping cannot gain a payment without an explicit
    # confirmation. Check the old receipt both before and after review.
    assert (state["generation"], state["state"]) == (123, "none")
    [request] = state["needs_review"]
    assert (request["source_id"], request["reason"]) == (source, "reread_needs_review")
    assert state["revert_available"] is False and receipt(client, cid, source) == saved
    base = f"/api/v1/cases/{cid}"
    assert client.get(base + "/stats").raise_for_status().json()["flows"] == 0
    review = client.post(f"{base}/reread/sources/{source}/preview").raise_for_status().json()
    assert review["table_summary"]["accepted"] == 2 and review["table_summary"]["unresolved"] == 1
    body = {"mode": review["mode"], "mapping": review["mapping"]}
    if proof := review.get("layout_review") or review.get("ready_evidence"):
        body["ready_revision"] = proof["revision"]
    client.post(f"{base}/imports/{review['import_id']}/commit", json=body).raise_for_status()
    current = poll(client, cid, review["import_id"])
    assert current["stage"] == "done"
    assert current["result"]["readings"]["table_structure"] == "table-structure-reading-v35"
    cold_reopen(database)
    assert not upgrade_reread.run_pending()["reread"] and not status(client, cid)["needs_review"]
    summary = event_resolution.summary(cid)
    assert (summary["unresolved_reference_observations"], summary["conflict_entries"]) == (1, 2)
    assert summary["confirmed_events"] == 0 and not summary["confirmed_amount_totals"]
    assert receipt(client, cid, source) == saved
