"""I7 (coordinator ruling 2026-12-10, "I7 提前"): rows of one own ledger repeated at one moment.

One own ledger (one file, one own account and currency), one booking moment,
rows equal in every mapped fact whose net balance movement covers one row
only: the balance proves them one posting, written once (the others as
duplicates of its flow, kept and traceable). Every row here is synthetic
(SYN-), one own account; each repeated row differs from its twin only in a
cell no heading names, which ruling D3 alone reads as two payments.
"""
from decimal import Decimal
import json

import pytest

from app import db, same_ledger_repeat as repeat
from test_folder_evidence import accepted
from test_identity_dedup_p0 import _commit, _flows, _send, _table
from test_mirror_pending_groups import export_import
from test_reading_gate import _saved_readings
from test_recheck_carriers import _paid, _zip
from test_same_side_pending import _upload

HEAD = ["交易时间", "本方账号", "本方户名", "借贷标志", "交易金额", "余额", "对方账号", "对方户名", "摘要", "币种", ""]


def _row(clock, side, amount, balance, counterparty="SYN-Y", unnamed="", *, summary="转账", serial=None):
    row = [f"2026-03-04 {clock}", "SYN-OWN-1", "SYN甲", side, amount, balance, counterparty, "SYN乙", summary, "CNY",
           unnamed]
    return row if serial is None else [*row[:-1], serial, row[-1]]


def _file(*rows, head=HEAD):
    return _table([list(head), *rows], "csv")


OPENING = _row("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", "U1")
CLOSING = _row("11:00:00", "借", "50.00", "1050.00", "SYN-Z", "U9")
# Rows 3 and 4 repeat one posting: 1000 + 100 + 100 is not 1100, 1000 + 100 is.
TWICE = _file(OPENING, _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2"),
              _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U3"), CLOSING)


def _put(client, case_id, carrier, name, blob):
    if carrier == "zip":
        return _upload(client, case_id, name.replace(".csv", ".zip"), _zip([(name, blob)]))
    if carrier == "directory":
        return accepted(client, case_id, [(name, blob)], scope_bank=None)
    return _upload(client, case_id, name, blob)


def _records(case_id, source_id):
    return {row["source_row"]: row for row in db.q_raw(
        "select source_row,disposition,reason_code,details_json from import_records where case_id=? and source_id=?",
        [case_id, source_id])}


def _effective(case_id):
    return db.q_raw("select count(*) n from effective_flows where case_id=?", [case_id])[0]["n"]


@pytest.mark.parametrize("carrier", ["table", "zip", "directory"])
def test_two_rows_the_balance_proves_one_posting_are_written_once_in_every_carrier(client, make_case, carrier):
    case_id = make_case(f"Synthetic I7 two rows {carrier}")
    view, receipt = _put(client, case_id, carrier, "SYN-L.csv", TWICE)
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 1)
    assert _paid(client, case_id) == (3, "1150.00", [])
    assert _effective(case_id) == 3
    assert receipt["readings"][repeat.RECEIPT_KEY] == repeat.POLICY
    # The repeat keeps its original row: a duplicate of the kept row's flow,
    # stating its proof.
    records = _records(case_id, view["import_id"])
    left_out = [row for row in records.values() if repeat.DETAIL_FIELD in json.loads(row["details_json"])]
    assert [(row["source_row"], row["disposition"], row["reason_code"]) for row in left_out] == [
        (4, "duplicate", "transaction_valid")]
    details = json.loads(left_out[0]["details_json"])
    assert json.loads(details[repeat.DETAIL_FIELD]) == {
        "policy": repeat.POLICY, "entry_balance": "1000.00", "exit_balance": "1100.00", "kept_row": 3}
    assert "同账本同刻重复" in details["reason"]
    [kept] = [item for item in _flows(client, case_id) if item["amount"] == "100.00"]
    sources = client.get(f"/api/v1/cases/{case_id}/flows/{kept['id']}/sources").json()["items"]
    assert sorted(source["member_row"] for source in sources) == [3, 4]
    # The same bytes again add nothing; a package round trip keeps it.
    _, again = _put(client, case_id, carrier, "SYN-L.csv", TWICE)
    assert again["ok"] == 0
    assert _paid(client, case_id) == (3, "1150.00", [])
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == (3, "1150.00", [])


def test_three_rows_of_one_posting_keep_one(client, make_case):
    case_id = make_case("Synthetic I7 three rows")
    rows = [_row("10:00:00", "贷", "100.00", "1100.00", unnamed=f"U{n}") for n in (2, 3, 4)]
    view, receipt = _upload(client, case_id, "SYN-L.csv", _file(OPENING, *rows, CLOSING))
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 2)
    assert _paid(client, case_id) == (3, "1150.00", [])
    records = _records(case_id, view["import_id"])
    assert sorted(number for number, row in records.items()
                  if repeat.DETAIL_FIELD in json.loads(row["details_json"])) == [4, 5]


# Rows of each case that stay a payment each (D3), with what the balance lacks.
NOT_PROVED = {
    # 1000 + 100 + 100 = 1200: the balance moved for both.
    "both-moved": (_file(OPENING, _row("10:00:00", "贷", "100.00", "1200.00", unnamed="U2"),
                         _row("10:00:00", "贷", "100.00", "1200.00", unnamed="U3"),
                         _row("11:00:00", "借", "50.00", "1150.00", "SYN-Z", "U9")), 4, "1250.00"),
    # No balance at all.
    "no-balance": (_file(*[[*row[:5], "", *row[6:]] for row in (
        OPENING, _row("10:00:00", "贷", "100.00", "", unnamed="U2"), _row("10:00:00", "贷", "100.00", "", unnamed="U3"),
        CLOSING)]), 4, "1250.00"),
    # The repeat is the first moment of the ledger: no entry balance.
    "first-moment": (_file(_row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2"),
                           _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U3"), CLOSING), 3, "250.00"),
    # The moment before states two balances.
    "entry-disagrees": (_file(OPENING, _row("09:00:00", "贷", "10.00", "1010.00", "SYN-W", "U5"),
                              _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2"),
                              _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U3"), CLOSING), 5, "1260.00"),
    # Another payment at the moment could close it as well (leave out it, or a repeat).
    "ambiguous": (_file(OPENING, _row("10:00:00", "贷", "100.00", "1200.00", unnamed="U2"),
                        _row("10:00:00", "贷", "100.00", "1200.00", unnamed="U3"),
                        _row("10:00:00", "贷", "100.00", "1200.00", "SYN-W", "U4"),
                        _row("11:00:00", "借", "50.00", "1150.00", "SYN-Z", "U9")), 5, "1350.00"),
}


@pytest.mark.parametrize("case", sorted(NOT_PROVED))
def test_rows_the_balance_does_not_prove_one_posting_stay_apart(client, make_case, case):
    blob, payments, total = NOT_PROVED[case]
    case_id = make_case(f"Synthetic I7 {case}")
    view, receipt = _upload(client, case_id, "SYN-L.csv", blob)
    assert (receipt["ok"], receipt["rows_dup"]) == (payments, 0)
    assert _paid(client, case_id) == (payments, total, [])
    assert repeat.RECEIPT_KEY not in receipt.get("readings", {})
    assert not any(repeat.DETAIL_FIELD in json.loads(row["details_json"])
                   for row in _records(case_id, view["import_id"]).values())


def test_a_cell_of_content_or_a_differing_number_is_another_posting(client, make_case):
    """The summary differs, or the transaction numbers do: never a repeat, whatever the balance says."""
    case_id = make_case("Synthetic I7 summary")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(
        OPENING, _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2"),
        _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U3", summary="转账2"), CLOSING))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)
    head = [*HEAD[:-1], "交易流水号", ""]
    case_id = make_case("Synthetic I7 serials")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(
        _row("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", "U1", serial="SYN-S1"),
        _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2", serial="SYN-S2"),
        _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U3", serial="SYN-S3"),
        _row("11:00:00", "借", "50.00", "1050.00", "SYN-Z", "U9", serial="SYN-S4"), head=head))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)
    assert repeat.RECEIPT_KEY not in receipt.get("readings", {})


def test_another_payment_at_the_moment_still_closes_by_one_repeat(client, make_case):
    """1000 + 100 + 100 + 50 is not 1150; leaving one 100 out is the only way it closes."""
    case_id = make_case("Synthetic I7 mixed moment")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(
        OPENING, _row("10:00:00", "贷", "100.00", "1150.00", unnamed="U2"),
        _row("10:00:00", "贷", "100.00", "1150.00", unnamed="U3"),
        _row("10:00:00", "贷", "50.00", "1150.00", "SYN-W", "U4"),
        _row("11:00:00", "借", "50.00", "1100.00", "SYN-Z", "U9")))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 1)
    assert _paid(client, case_id) == (4, "1200.00", [])


def test_rows_of_two_sources_are_never_repeats_of_one_another(client, make_case):
    """Each file holds the moment once: the reading reads one file, D3 aligns the two."""
    case_id = make_case("Synthetic I7 two sources")
    _, first = _upload(client, case_id, "SYN-L1.csv", _file(
        OPENING, _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2")))
    _, second = _upload(client, case_id, "SYN-L2.csv", _file(
        _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U3"), CLOSING))
    assert repeat.RECEIPT_KEY not in first.get("readings", {})
    assert repeat.RECEIPT_KEY not in second.get("readings", {})
    assert not any(repeat.DETAIL_FIELD in (row["details_json"] or "") for row in db.q_raw(
        "select details_json from import_records where case_id=?", [case_id]))


def test_a_ready_from_before_the_reading_is_previewed_again(client, make_case):
    case_id = make_case("Synthetic I7 gate")
    view = _send(client, case_id, "SYN-L.csv", TWICE)
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    readings = dict(json.loads(stored["request_json"])["_readings"])
    readings.pop(repeat.RECEIPT_KEY)
    _saved_readings(view, readings)
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    started = client.post(f"{base}/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []})
    assert started.status_code == 200, started.text
    import time
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert (job["stage"], job["error_code"]) == ("error", repeat.REPREVIEW), job
    assert _flows(client, case_id) == []
    # A source the reading reads alike commits under the older session.
    other = make_case("Synthetic I7 gate alike")
    view = _send(client, other, "SYN-L.csv", NOT_PROVED["both-moved"][0])
    _saved_readings(view, readings)
    assert _commit(client, other, view)["ok"] == 4


def _stream(*rows):
    """Rows (moment minute, movement, balance, content) of one ledger in physical order; None is a breakpoint."""
    built = []
    for position, item in enumerate(rows, 1):
        if item is None:
            built.append(repeat.BREAK)
            continue
        minute, change, balance, content = item
        built.append(repeat.Row(position, position + 1, ("wall", __import__("datetime").datetime(2026, 3, 4, 9, minute)),
                                False, Decimal(change), None if balance is None else Decimal(balance),
                                content, ("posting", position)))
    return built


def test_the_proof_reads_either_booking_order_and_stops_at_a_breakpoint():
    rising = _stream((0, "1000", "1000", "a"), (1, "100", "1100", "r"), (1, "100", "1100", "r"))
    assert set(repeat.repeats(rising)) == {3}
    falling = _stream((1, "100", "1100", "r"), (1, "100", "1100", "r"), (0, "1000", "1000", "a"))
    assert set(repeat.repeats(falling)) == {2}
    broken = _stream((0, "1000", "1000", "a"), None, (1, "100", "1100", "r"), (1, "100", "1100", "r"))
    assert repeat.repeats(broken) == {}
    # A running balance with the repeat leaving it unchanged closes too.
    running = _stream((0, "1000", "1000", "a"), (1, "100", "1100", "r"), (1, "100", "1100", "r"),
                      (1, "-30", "1070", "b"))
    assert set(repeat.repeats(running)) == {3}
    # A clock that goes both ways proves no order.
    mixed = _stream((0, "1000", "1000", "a"), (1, "100", "1100", "r"), (1, "100", "1100", "r"), (0, "5", "1105", "c"))
    assert repeat.repeats(mixed) == {}
