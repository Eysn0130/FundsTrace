"""The polarity of a card balance needs independent evidence from the same book."""
import csv
import io
import json
import threading

import pytest

from app import account_identity
from app.api.models import CommitRequest
from app.services import imports
from app.services.cases import ServiceError


OWN, OTHER = "6200000000000001", "6200000000000002"
PAIR = ("交易前账面余额", "交易后账面余额")
# Separate extracts. No two neighboring after-balances give the movement of either row.
GAPS = [
    ("消费", "10.15", "100.00", "110.15"),
    ("消费", "10.15", "200.00", "210.15"),
    ("还款", "7.05", "300.00", "292.95"),
    ("还款", "7.05", "400.00", "392.95"),
]
JOINED = [
    ("还款", "7.05", "107.05", "100.00"),
    ("消费", "10.15", "100.00", "110.15"),
    ("消费", "10.15", "110.15", "120.30"),
    ("还款", "7.05", "120.30", "113.25"),
    ("消费", "10.15", "113.25", "123.40"),
    ("还款", "7.05", "123.40", "116.35"),
]


def statement(rows, *, title="银行卡", pair=PAIR, accounts=None, currencies=None):
    data = io.StringIO(newline="")
    writer = csv.writer(data)
    writer.writerow([title])
    writer.writerow(["交易时间", "交易金额", "摘要", "账号", "对方账号", *pair, "币种"])
    for i, (memo, amount, before, after) in enumerate(rows):
        writer.writerow([f"2025-02-{i + 3:02d} 09:00:00", amount, memo, accounts[i] if accounts else OWN, OTHER,
                         before, after, currencies[i] if currencies else "CNY"])
    return io.BytesIO(data.getvalue().encode("utf-8-sig"))


def read(rows, **options):
    parsed = imports._parse(statement(rows, **options), suffix=".csv", table_profile=imports.TABLE_PROFILE,
                            source_name="card.csv")
    try:
        records = parsed[0].attrs["table_plan"]["records"]
        by_record = {r["record_no"]: r["source_row"] for r in records}
        return {by_record[r["_source_row"]]: r["payer_account"] for r in parsed[4]}, {
            r["source_row"]: (r["disposition"], dict(r["details"])) for r in records if r["source_row"] >= 3}
    finally:
        imports._close_staging(parsed)


def test_disconnected_pairs_prove_card_spending_and_repayment(make_case, database):
    case = make_case()
    original = statement(GAPS)
    contents = original.getvalue()
    preview = imports._upload_sync(threading.Event(), case, original, "card.csv", "v1")
    totals = {"CNY": {"in": "14.10", "out": "20.30"}}
    assert preview["table_summary"]["currency_direction_totals"] == totals
    request = CommitRequest(mode=preview["mode"], mapping=preview["mapping"],
                            ready_revision=preview["ready_evidence"]["revision"])
    uid = preview["import_id"]
    assert imports._commit(case, uid, request, "v1", start=False)["started"]
    imports._run(uid)
    assert account_identity.wait_idle(30)
    job = imports.progress(case, uid)
    assert job["stage"] == "done"
    assert job["result"]["table_summary"]["currency_direction_totals"] == totals
    source = job["result"]["source_id"]
    with pytest.raises(ServiceError) as refused:
        imports.list_records(make_case("Other synthetic case"), source)
    assert (refused.value.status, refused.value.code) == (404, "import_not_found")
    retained, name = imports.get_source_file(case, source)
    with retained:
        assert name == "card.csv" and retained.read() == contents
    entries = imports.list_records(case, source, include_preview=True)["items"][1:]
    assert [(r["source_row"], r["preview"]["payer_account"], r["preview"]["amount"]) for r in entries] == [
        (3, OWN, "10.15"), (4, OWN, "10.15"), (5, OTHER, "7.05"), (6, OTHER, "7.05")]
    for r in entries:
        assert r["details"]["source_book_kind"] == "liability"
        assert not {"source_book_named_by", "direction_asked_by", "amount_sign_question"} & r["details"].keys()
    cash = database.q_raw("select payer_account, payee_account, amount, balance from case_effective_flows(?) order by trade_time", [case])
    assert [(r["payer_account"], r["payee_account"], str(r["amount"]), str(r["balance"])) for r in cash] == [
        (OWN, OTHER, "10.15", "110.15"), (OWN, OTHER, "10.15", "210.15"),
        (OTHER, OWN, "7.05", "292.95"), (OTHER, OWN, "7.05", "392.95")]
    imports.withdraw_source(case, source, job["result"]["batch_id"])
    assert account_identity.wait_idle(30)
    assert imports.progress(case, uid)["withdrawn"]
    assert database.q_raw("select id from case_effective_flows(?)", [case]) == []


def test_first_row_can_supply_a_printed_pair_but_a_single_repayment_is_only_one_vote():
    assert read(JOINED[:4])[0] == {3: OTHER, 4: OWN, 5: OWN, 6: OTHER}
    # The last repayment is both a same-row pair and an adjacent step. Never count it twice.
    assert read(JOINED[1:4])[0] == {}


@pytest.mark.parametrize("row,before", [(0, "92.95"), (2, "130.45")])
def test_an_exact_opposite_pair_vetoes_the_generic_card_reading(row, before):
    entries = JOINED.copy()
    memo, amount, _, after = entries[row]
    entries[row] = memo, amount, before, after
    paid, records = read(entries)
    assert not paid
    assert set(records) == set(range(3, 9))
    for pos, (disposition, details) in records.items():
        assert disposition == "unresolved"
        assert "source_book_kind" not in details
        assert json.loads(details["row_direction_open"])["amount"] == entries[pos - 3][1]


@pytest.mark.parametrize("options", [
    {"title": "交易流水"},
    {"pair": ("交易前余额", "交易后余额")},
    {"pair": ("交易前账面余额", "可用余额")},
    {"pair": ("交易前账面余额", "交易后金额")},
    {"accounts": [OWN, "6200000000000003"] * 2},
    {"currencies": ["CNY", "USD"] * 2},
])
def test_no_card_authority_from_another_quantity_title_or_book(options):
    paid, records = read(GAPS, **options)
    assert paid == {}
    assert [r[0] for r in records.values()] == ["unresolved"] * 4
    assert all("source_book_kind" not in details for _, details in records.values())
