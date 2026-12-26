"""I7 (coordinator ruling 2026-12-10, "I7 提前"): rows of one own ledger repeated at one moment.

One own ledger (one file, one own account and currency), one booking moment,
rows equal in every mapped fact whose net balance movement covers one row
only: the balance proves them one posting, written once (the others as
duplicates of its flow, kept and traceable). Every row here is synthetic
(SYN-). Only original rows equal cell for cell may be folded on balance evidence.
"""
from decimal import Decimal
import json

import pytest

from app import db, same_ledger_repeat as repeat
from test_upgrade_reread import revert_current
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
              _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2"), CLOSING)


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


def _row_facts(case_id):
    """{physical row: the facts of the flow its active record names} (one original per case)."""
    return {row["source_row"]: (row["trade_time"], row["amount"], row["balance"], row["payer_account"], row["payee_account"],
                                row["n"])
            for row in db.q_raw("""select r.source_row, cast(f.trade_time as varchar) trade_time, cast(f.amount as varchar) amount,
                    cast(f.balance as varchar) balance, f.payer_account, f.payee_account,
                    (select count(*) from flow_sources x where x.case_id=f.case_id and x.flow_id=f.id) > 0 n
                from import_records r join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
                join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
                join flows f on f.case_id=fs.case_id and f.id=fs.flow_id where r.case_id=?""", [case_id])}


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


@pytest.mark.parametrize("carrier", ["table", "zip", "directory"])
@pytest.mark.parametrize("heading,left,right", [
    ("", "SYN-A", "SYN-B"), ("Unnamed: 10", "SYN-A", "SYN-B"),
    ("柜员代码", "SYN-A", "SYN-B"), ("", "", "SYN-B"),
])
def test_one_differing_original_cell_vetoes_a_balance_fold(client, make_case, carrier, heading, left, right):
    case_id = make_case(f"Synthetic I7 literal {carrier} {heading}")
    first = _row("10:00:00", "贷", "100.00", "1100.00", unnamed=left)
    other = [*first[:-1], right]
    data = _file(OPENING, first, other, CLOSING, head=[*HEAD[:-1], heading])
    view, receipt = _put(client, case_id, carrier, "SYN-L.csv", data)
    # Both count. One balance after both, at one second, is asked about (ruling of 2026-12-24, 3b).
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)
    assert _paid(client, case_id) == (4, "1250.00", [1])
    assert repeat.RECEIPT_KEY not in receipt.get("readings", {})
    records = _records(case_id, view["import_id"])
    assert [records[n]["disposition"] for n in (3, 4)] == ["imported", "imported"]
    assert _effective(case_id) == 4


@pytest.mark.parametrize("carrier", ["table", "zip", "directory"])
@pytest.mark.parametrize("heading,left,right", [
    ("客户备注", "甲", "乙"), ("摘要", "甲", "乙"), ("备注", "转账", "转账 "), ("", "SYN-A", " SYN-A"), ("序号", "1", "2")])
def test_a_text_a_place_in_the_list_or_a_way_of_writing_is_no_other_posting(client, make_case, carrier, heading, left, right):
    """Rulings of 2026-12-24: a remark or summary decides no posting, and cells are compared without what the
    export adds. The balances around the second have room for one (posting-identity-v14)."""
    case_id = make_case(f"Synthetic v14 literal {carrier} {heading}")
    first = _row("10:00:00", "贷", "100.00", "1100.00", unnamed=left)
    _, receipt = _put(client, case_id, carrier, "SYN-L.csv", _file(
        OPENING, first, [*first[:-1], right], CLOSING, head=[*HEAD[:-1], heading]))
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 1)
    assert _paid(client, case_id) == (3, "1150.00", [])


def test_a_way_of_writing_an_amount_is_no_other_posting(client, make_case):
    case_id = make_case("Synthetic v14 literal amount")
    rows = [_row("10:00:00", "贷", amount, "1100.00") for amount in ("100", "100.00")]
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(OPENING, *rows, CLOSING))
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 1)
    assert _paid(client, case_id) == (3, "1150.00", [])


def test_three_rows_of_one_posting_keep_one(client, make_case):
    case_id = make_case("Synthetic I7 three rows")
    rows = [_row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2") for _ in range(3)]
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
    # Both count. One balance after both, at one second, is asked about (ruling of 2026-12-24, 3b).
    assert _paid(client, case_id) == (payments, total, [] if case == "no-balance" else [1])
    assert repeat.RECEIPT_KEY not in receipt.get("readings", {})
    assert not any(repeat.DETAIL_FIELD in json.loads(row["details_json"])
                   for row in _records(case_id, view["import_id"]).values())


def test_a_cell_of_content_or_a_differing_number_is_another_posting(client, make_case):
    """A cell under no heading differs, or the transaction numbers do: never a repeat, whatever the balance says."""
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
        _row("10:00:00", "贷", "100.00", "1150.00", unnamed="U2"),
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
    rising = _stream((0, "1000", "1000", "a"), (1, "100", "1100", "r"), (1, "100", "1100", "r"), (2, "-5", "1095", "z"))
    assert set(repeat.repeats(rising)) == {3}
    falling = _stream((2, "-5", "1095", "z"), (1, "100", "1100", "r"), (1, "100", "1100", "r"), (0, "1000", "1000", "a"))
    assert set(repeat.repeats(falling)) == {3}
    broken = _stream((0, "1000", "1000", "a"), None, (1, "100", "1100", "r"), (1, "100", "1100", "r"), (2, "-5", "1095", "z"))
    assert repeat.repeats(broken) == {}
    # The group's moment may go on past a breakpoint: never proved without the next group.
    cut = _stream((0, "1000", "1000", "a"), (1, "100", "1100", "r"), (1, "100", "1100", "r"), None, (2, "-5", "1095", "z"))
    assert repeat.repeats(cut) == {}
    last = _stream((0, "1000", "1000", "a"), (1, "100", "1100", "r"), (1, "100", "1100", "r"))
    assert repeat.repeats(last) == {}
    # The next group must read on from the exit balance.
    astray = _stream((0, "1000", "1000", "a"), (1, "100", "1100", "r"), (1, "100", "1100", "r"), (2, "-5", "1195", "z"))
    assert repeat.repeats(astray) == {}
    # A running balance with the repeat leaving it unchanged closes too.
    running = _stream((0, "1000", "1000", "a"), (1, "100", "1100", "r"), (1, "100", "1100", "r"),
                      (1, "-30", "1070", "b"), (2, "-5", "1065", "z"))
    assert set(repeat.repeats(running)) == {3}
    # A clock that goes both ways proves no order.
    mixed = _stream((0, "1000", "1000", "a"), (1, "100", "1100", "r"), (1, "100", "1100", "r"), (0, "5", "1105", "c"))
    assert repeat.repeats(mixed) == {}


LOG_HEAD = [*HEAD[:-1], "日志号", "传票号", ""]


def _logged(clock, side, amount, balance, counterparty="SYN-Y", log="", voucher=""):
    return [*_row(clock, side, amount, balance, counterparty)[:-1], log, voucher, ""]


# An issuer's log or voucher number may name an independent posting. A
# balance cannot establish that either column is only a print counter.
@pytest.mark.parametrize("carrier", ["table", "zip", "directory"])
@pytest.mark.parametrize("cells", [("SYN-LOG-1", "SYN-LOG-2", "", ""), ("", "", "SYN-V-1", "SYN-V-2")],
                         ids=["log-number", "voucher-number"])
def test_prints_differing_only_in_log_numbers_stay_apart(client, make_case, carrier, cells):
    first_log, second_log, first_voucher, second_voucher = cells
    blob = _file(_logged("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", "SYN-LOG-0"),
                 _logged("10:00:00", "贷", "100.00", "1100.00", log=first_log, voucher=first_voucher),
                 _logged("10:00:00", "贷", "100.00", "1100.00", log=second_log, voucher=second_voucher),
                 _logged("11:00:00", "借", "50.00", "1050.00", "SYN-Z", "SYN-LOG-9"), head=LOG_HEAD)
    case_id = make_case(f"Synthetic I7 log numbers {carrier}")
    _, receipt = _put(client, case_id, carrier, "SYN-L.csv", blob)
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)
    assert _paid(client, case_id) == (4, "1250.00", [])
    # The balance moved for both: two payments, as D3 reads them.
    other = make_case(f"Synthetic I7 log numbers moved {carrier}")
    _, receipt = _put(client, other, carrier, "SYN-L.csv", _file(
        _logged("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", "SYN-LOG-0"),
        _logged("10:00:00", "贷", "100.00", "1200.00", log=first_log, voucher=first_voucher),
        _logged("10:00:00", "贷", "100.00", "1200.00", log=second_log, voucher=second_voucher),
        _logged("11:00:00", "借", "50.00", "1150.00", "SYN-Z", "SYN-LOG-9"), head=LOG_HEAD))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)


def test_an_unmapped_serial_number_that_differs_is_another_posting(client, make_case):
    head = [*HEAD[:-1], "资金流水单号", ""]
    case_id = make_case("Synthetic I7 unmapped serial")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(
        _row("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", serial="SYN-F0"),
        _row("10:00:00", "贷", "100.00", "1100.00", serial="SYN-F1"),
        _row("10:00:00", "贷", "100.00", "1100.00", serial="SYN-F2"),
        _row("11:00:00", "借", "50.00", "1050.00", "SYN-Z", serial="SYN-F3"), head=head))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)


def test_the_stream_keeps_only_what_a_candidate_needs_and_reads_no_unreadable_value():
    import datetime as dt
    reader = repeat.Stream()
    for minute in range(10000):
        reader.feed(repeat.Row(minute + 1, minute + 2, ("wall", dt.datetime(2026, 1, 1) + dt.timedelta(minutes=minute)),
                               False, Decimal("1"), Decimal(minute + 1), ("row", minute), ("row", minute), False))
        assert len(reader.windows) == 0 and len(reader.group) == 1
    assert reader.finish() == {}
    assert [repeat.decimal(value) for value in ("NaN", "sNaN", "Infinity", "-1.50", None, "", object())] == [
        None, None, None, Decimal("-1.50"), None, None, None]
    assert repeat.moment({"trade_time": "not a time"}) is None and repeat.moment({"trade_time": None}) is None
    assert repeat.movement({"self_account": "SYN-A", "payer_account": "SYN-A", "payee_account": "SYN-A",
                            "amount": "1"}) is None


def _committed(client, case_id, view):
    """The finished job of a commit of ``view`` as previewed."""
    import time
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    started = client.post(f"{base}/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []})
    assert started.status_code == 200, started.text
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    return job


def test_a_defect_of_the_reading_fails_the_import_and_writes_nothing(client, make_case, monkeypatch):
    """Review of 01cc5d6f, M2: an unreadable value is a breakpoint where it is read; anything
    raising inside the reading is a defect, never read as "nothing folded"."""
    def broken(previous, group, following):
        raise TypeError("synthetic")
    prove = repeat._prove
    monkeypatch.setattr(repeat, "_prove", broken)
    case_id = make_case("Synthetic I7 failure")
    response = client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": ("SYN-L.csv", TWICE)})
    assert response.status_code == 500, response.text
    assert _flows(client, case_id) == []
    # Unreadable values read on as breakpoints, without an error.
    monkeypatch.setattr(repeat, "_prove", prove)
    case_id = make_case("Synthetic I7 unreadable")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(
        OPENING, _row("10:00:00", "贷", "100.00", "NaN", unnamed="U2"), _row("10:00:00", "贷", "100.00", "NaN", unnamed="U3"),
        CLOSING))
    assert receipt["rows_dup"] == 0


@pytest.mark.parametrize("tamper", ["preview-showed-none", "preview-showed-other"])
def test_a_confirmation_reading_other_repeats_than_its_preview_is_previewed_again(client, make_case, tamper):
    """Review of 01cc5d6f, M2: the preview records the repeats it showed; the confirmation reads them again."""
    case_id = make_case(f"Synthetic I7 repreview {tamper}")
    view = _send(client, case_id, "SYN-L.csv", TWICE)
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    # Records 3 and 2 (physical rows 4 and 3): record 3 repeats record 2.
    assert request[repeat.SESSION_KEY] == [[3, 2]]
    request[repeat.SESSION_KEY] = [] if tamper == "preview-showed-none" else [[2, 3]]
    db.x("update import_sessions set request_json=? where import_id=?",
         [json.dumps(request, ensure_ascii=False), view["import_id"]])
    job = _committed(client, case_id, view)
    assert (job["stage"], job["error_code"]) == ("error", repeat.REPREVIEW), job
    assert _flows(client, case_id) == []
    # A preview that showed none, read alike, commits.
    other = make_case(f"Synthetic I7 repreview alike {tamper}")
    view = _send(client, other, "SYN-L.csv", NOT_PROVED["both-moved"][0])
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    assert json.loads(stored["request_json"])[repeat.SESSION_KEY] == []
    assert _committed(client, other, view)["stage"] == "done"


# A directory entry is not a managed upload the re-read reads (its state stays none).
@pytest.mark.parametrize("carrier", ["table", "zip"])
def test_an_upgrade_reread_writes_the_repeats_of_a_source_imported_before_the_reading(client, make_case, monkeypatch, carrier):
    from app.services import import_posting_overlap, import_reprints, upgrade_reread
    reading, relisted = import_posting_overlap._same_ledger_repeats, import_reprints.relisted
    # Nor did the readings of that time know a row listed again (posting-identity-v14).
    monkeypatch.setattr(import_reprints, "relisted", lambda *args: {})
    monkeypatch.setattr(import_posting_overlap, "_same_ledger_repeats", lambda *args, **options: None)
    case_id = make_case(f"Synthetic I7 reread {carrier}")
    _, receipt = _put(client, case_id, carrier, "SYN-L.csv", TWICE)
    assert (receipt["ok"], _paid(client, case_id)) == (4, (4, "1250.00", [1]))
    before = _row_facts(case_id)
    monkeypatch.setattr(import_posting_overlap, "_same_ledger_repeats", reading)
    monkeypatch.setattr(import_reprints, "relisted", relisted)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread.run_pending()
    state = client.get(f"/api/v1/cases/{case_id}/reread").json()
    assert state["state"] == "current", state
    # The flow the repeat used is reported as removed, with its amount.
    assert (state["summary"]["removed"], state["summary"]["by_currency"][0]["removed_amount"]) == (1, "100.00")
    assert _paid(client, case_id) == (3, "1150.00", [])
    # Every other original row keeps its flow's facts.
    assert _row_facts(case_id) == {**before, 4: before[3]}
    [source] = db.q_raw("""select s.readings_json from import_sources s join import_source_operations o
        on o.case_id=s.case_id and o.source_id=s.source_id and o.active where s.case_id=?""", [case_id])
    assert json.loads(source["readings_json"])[repeat.RECEIPT_KEY] == repeat.POLICY


# Coordinator review of 3b76c034: a whole export W containing a
# pair of distinct log numbers, an excerpt E holding one print, a superset
# S adding a later row. Distinct logs stay apart, and each excerpt replays
# its own posting, regardless of order or carrier.
W_ROWS = [_logged("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", "SYN-LOG-0"),
          _logged("10:00:00", "贷", "100.00", "1100.00", log="SYN-LOG-1"),
          _logged("10:00:00", "贷", "100.00", "1100.00", log="SYN-LOG-2"),
          _logged("11:00:00", "借", "50.00", "1050.00", "SYN-Z", "SYN-LOG-9")]
EXPORTS = {"W": _file(*W_ROWS, head=LOG_HEAD),
           "E1": _file(W_ROWS[1], head=LOG_HEAD),
           "E2": _file(W_ROWS[2], head=LOG_HEAD),
           "S": _file(*W_ROWS, _logged("12:00:00", "借", "5.00", "1045.00", "SYN-Q", "SYN-LOG-10"), head=LOG_HEAD)}
EXPECTED = {frozenset({"W", "E1"}): (4, "1250.00"), frozenset({"W", "E2"}): (4, "1250.00"),
            frozenset({"W", "E1", "S"}): (5, "1255.00"), frozenset({"S", "E2"}): (5, "1255.00")}


@pytest.mark.parametrize("carrier", ["table", "zip", "directory"])
@pytest.mark.parametrize("order", ["W E1", "E1 W", "W E2", "E2 W", "W E1 S", "E1 S W", "S W E1", "E2 S"])
def test_an_excerpt_whole_or_superset_aligns_with_the_repeat_in_any_order(client, make_case, carrier, order):
    names = order.split()
    case_id = make_case(f"Synthetic I7 overlap {carrier} {order}")
    for index, name in enumerate(names):
        _, receipt = _put(client, case_id, carrier, f"SYN-{name}.csv", EXPORTS[name])
        if name.startswith("E") and index:
            assert receipt["ok"] == 0, (name, receipt["ok"])
    assert _paid(client, case_id)[:2] == EXPECTED[frozenset(names)]


@pytest.mark.parametrize("carrier", ["zip", "directory"])
@pytest.mark.parametrize("together", [True, False], ids=["one-upload", "separate-uploads"])
def test_exports_holding_both_prints_never_write_more_than_the_former_reading(client, make_case, monkeypatch,
                                                                              carrier, together):
    """Review of 01cc5d6f, M1: E2, W, E1, S in one upload, or one upload each in that order. Each
    excerpt holds one print; neither print may consume the other one, in any order."""
    from app.services import import_posting_overlap
    members = [(f"SYN-{name}.csv", EXPORTS[name]) for name in ("E2", "W", "E1", "S")]
    results, reading = [], import_posting_overlap._same_ledger_repeats
    for enabled in (False, True):
        monkeypatch.setattr(import_posting_overlap, "_same_ledger_repeats",
                            reading if enabled else lambda *args, **options: None)
        case_id = make_case(f"Synthetic I7 several {carrier} {together} {enabled}")
        for batch in ([members] if together else [[member] for member in members]):
            if carrier == "zip":
                _upload(client, case_id, "SYN-ALL.zip" if together else batch[0][0].replace(".csv", ".zip"), _zip(batch))
            else:
                accepted(client, case_id, batch, scope_bank=None)
        results.append(_paid(client, case_id)[:2])
    (without_count, without_total), (count, total) = results
    assert (without_count, without_total) == (5, "1255.00")
    assert count <= without_count and Decimal(total) <= Decimal(without_total)
    assert (count, total) == (5, "1255.00")


IDENTICAL = [W_ROWS[0], _logged("10:00:00", "贷", "100.00", "1100.00"),
             _logged("10:00:00", "贷", "100.00", "1100.00"), W_ROWS[3]]


def test_a_row_of_another_own_account_between_the_groups_stops_only_that_reading(client, make_case):
    """I7 reads neighbouring rows. The two of the account are weighed against its own balances, 1000 before and
    1050 after, wherever the rows of another account stand (posting-identity-v14)."""
    other = [*_logged("09:30:00", "贷", "7.00", "7.00", "SYN-X", "SYN-LOG-5")]
    other[1] = "SYN-OWN-2"
    case_id = make_case("Synthetic I7 other ledger")
    view, receipt = _upload(client, case_id, "SYN-L.csv", _file(IDENTICAL[0], other, *IDENTICAL[1:], head=LOG_HEAD))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 1)
    assert not any(repeat.DETAIL_FIELD in json.loads(row["details_json"]) for row in _records(case_id, view["import_id"]).values())


@pytest.mark.parametrize("rows,booked,repeated,disposition", [(W_ROWS, 3, 0, "imported"), (IDENTICAL, 2, 1, "duplicate")],
                         ids=["distinct-logs", "terminal-copies"])
def test_a_breakpoint_after_the_group_leaves_it_unproved(client, make_case, rows, booked, repeated, disposition):
    broken = [*rows[3]]
    broken[4] = "not an amount"
    case_id = make_case("Synthetic I7 break after")
    view, receipt = _upload(client, case_id, "SYN-L.csv", _file(*rows[:3], broken, head=LOG_HEAD))
    assert (receipt["ok"], receipt["rows_dup"]) == (booked, repeated)
    record = _records(case_id, view["import_id"])[4]
    assert record["disposition"] == disposition
    # I7 proves nothing. Of two rows alike the balance before them has room for one alone (posting-identity-v14).
    assert repeat.DETAIL_FIELD not in json.loads(record["details_json"])


def test_an_available_balance_or_a_date_only_moment_proves_nothing(client, make_case):
    head = [*LOG_HEAD]
    head[5] = "可用余额"
    case_id = make_case("Synthetic I7 available balance")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(*IDENTICAL, head=head))
    assert receipt["rows_dup"] == 0
    midnight = [[f"2026-03-0{day} 00:00:00", *row[1:]] for day, row in zip((3, 4, 4, 5), IDENTICAL)]
    case_id = make_case("Synthetic I7 dates")
    view, receipt = _upload(client, case_id, "SYN-L.csv", _file(*midnight, head=LOG_HEAD))
    # Nothing moved the amount back on the day, and the days around it have room for one (ruling of 2026-12-24,
    # posting-identity-v14). I7 itself reads no date.
    assert receipt["rows_dup"] == 1
    assert not any(repeat.DETAIL_FIELD in json.loads(row["details_json"]) for row in _records(case_id, view["import_id"]).values())


@pytest.mark.parametrize("seed", range(40))
def test_genuine_postings_printed_with_the_moment_balance_are_never_folded(seed):
    """Fuzz: every group prints its closing balance (or the running one) on each row, equal postings
    included, with random breakpoints: every posting moved the balance, so nothing is a repeat."""
    import datetime as dt
    import random
    rng = random.Random(seed)
    balance, rows, position = Decimal("1000"), [], 0
    for minute in range(rng.randint(3, 12)):
        group = [rng.choice([Decimal("100"), Decimal("-40"), Decimal("7")]) for _ in range(rng.randint(1, 4))]
        closing, running = balance + sum(group), balance
        style = rng.choice(["closing", "running"])
        for index, change in enumerate(group):
            running += change
            position += 1
            rows.append(repeat.Row(position, position + 1, ("wall", dt.datetime(2026, 1, 1, 9, minute)), False, change,
                                   closing if style == "closing" else running, ("kind", change), ("posting", position)))
        balance = closing
        if rng.random() < .2:
            rows.append(repeat.BREAK)
    if seed % 2:
        rows.reverse()
    assert repeat.repeats(rows) == {}


def _source_facts(case_id):
    return {(row["source_name"], row["source_row"]): (row["trade_time"], row["amount"], row["balance"])
            for row in db.q_raw("""select s.filename || '/' || r.member_path source_name, r.source_row,
                    cast(f.trade_time as varchar) trade_time, cast(f.amount as varchar) amount, cast(f.balance as varchar) balance
                from import_records r join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
                join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
                join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
                join flows f on f.case_id=fs.case_id and f.id=fs.flow_id where r.case_id=?""", [case_id])}


def _classes(case_id):
    """{frozenset of (file, row) sharing a flow}, and the rows written as repeats."""
    rows = db.q_raw("""select s.filename || '/' || r.member_path source_name, r.source_row, fs.flow_id,
            json_exists(r.details_json,'$.same_ledger_repeat') repeated
        from import_records r join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        where r.case_id=?""", [case_id])
    flows = {}
    for row in rows:
        flows.setdefault(row["flow_id"], set()).add((row["source_name"], row["source_row"]))
    return {frozenset(found) for found in flows.values()}, {(row["source_name"], row["source_row"]) for row in rows if row["repeated"]}


@pytest.mark.parametrize("seed", range(12))
def test_the_reading_only_merges_postings_it_proved_repeats_of(client, make_case, monkeypatch, seed):
    """Random differential: exports of one ledger (whole, excerpts, a superset; some postings printed
    twice with or without log numbers, the balance moving once) in a random order and carrier, read with and
    without the reading. With it, the rows sharing a flow are those without it, but for classes merged
    at a row it wrote as a repeat."""
    import random
    from app.services import import_posting_overlap
    rng = random.Random(seed)
    balance, prints, log = Decimal("1000.00"), [], 0
    for minute in range(rng.randint(4, 9)):
        amount = rng.choice([Decimal("100.00"), Decimal("40.00"), Decimal("7.00")])
        side = rng.choice(["贷", "借"])
        balance += amount if side == "贷" else -amount
        for _ in range(2 if rng.random() < .4 else 1):
            log += 1
            prints.append(_logged(f"10:{minute:02d}:00", side, format(amount, ".2f"), format(balance, ".2f"),
                                  log=f"SYN-LOG-{log}" if seed % 2 else ""))
    exports = [("SYN-WHOLE.csv", prints)]
    for index in range(rng.randint(1, 3)):
        start = rng.randrange(len(prints))
        exports.append((f"SYN-PART{index}.csv", prints[start:start + rng.randint(1, 4)]))
    rng.shuffle(exports)
    # A directory entry refuses an overlapping later context (evidence_context_overlap).
    carrier = rng.choice(["table", "zip"])
    results, reading = [], import_posting_overlap._same_ledger_repeats
    for enabled in (False, True):
        monkeypatch.setattr(import_posting_overlap, "_same_ledger_repeats",
                            reading if enabled else lambda *args, **options: None)
        case_id = make_case(f"Synthetic I7 differential {seed} {enabled}")
        for name, rows in exports:
            _put(client, case_id, carrier, name, _file(*rows, head=LOG_HEAD))
        classes, repeated = _classes(case_id)
        results.append((classes, _paid(client, case_id)[:2], _source_facts(case_id), *((repeated,) if enabled else ())))
    (without, without_paid, without_facts), (with_, with_paid, with_facts, repeated) = results
    # Never more payments or money; each original row names a flow of the same facts; fewer only
    # where the reading wrote a row as a repeat. (An excerpt that itself holds two prints of one
    # posting, unproved there, keeps them apart in every order: its classes may differ, not its count.)
    assert with_paid[0] <= without_paid[0] and Decimal(with_paid[1]) <= Decimal(without_paid[1])
    assert with_facts == without_facts
    assert repeated or (with_paid, with_) == (without_paid, without)


_KEPT_TABLES = {
    "batches": "select id,filename,mode,rows_total,rows_imported,rows_skipped,rows_dup from batches where case_id=? order by id",
    "flows": "select id,batch_id,trade_time,amount,balance,payer_account,payee_account,self_account from flows where case_id=? order by id",
    "flow_sources": "select source_id,source_row,flow_id,disposition from flow_sources where case_id=? order by all",
    "import_sources": "select source_id,parser_version,readings_json from import_sources where case_id=? order by source_id",
    "import_records": "select source_id,record_no,disposition,reason_code,details_json from import_records where case_id=? order by all",
    "operations": "select source_id,batch_id,active from import_source_operations where case_id=? order by all",
}


def _kept(case_id):
    return {name: db.q_raw(sql, [case_id]) for name, sql in _KEPT_TABLES.items()}


def _raise_memory():
    raise MemoryError("synthetic")


def _raise_duckdb_memory():
    import duckdb
    raise duckdb.OutOfMemoryException("synthetic")


def _raise_plain():
    raise RuntimeError("synthetic")


def _abort_statement():
    # A statement the engine itself fails: the write transaction is aborted, as an
    # out-of-memory inside a query aborts it.
    db.x("select error('synthetic')")


@pytest.mark.parametrize("failure", [_raise_memory, _raise_duckdb_memory, _raise_plain, _abort_statement],
                         ids=["memory", "duckdb-memory", "plain", "aborted-transaction"])
def test_a_reread_that_fails_while_writing_keeps_the_case_and_cleans_up_once(client, make_case, monkeypatch, failure):
    from app import diagnostics
    from app.services import import_posting_overlap, upgrade_reread
    reading = import_posting_overlap._same_ledger_repeats
    monkeypatch.setattr(import_posting_overlap, "_same_ledger_repeats", lambda *args, **options: None)
    case_id = make_case(f"Synthetic I7 reread failure {failure.__name__}")
    _upload(client, case_id, "SYN-L.csv", TWICE)
    before = _kept(case_id)
    monkeypatch.setattr(import_posting_overlap, "_same_ledger_repeats", reading)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    log = diagnostics.path()
    seen = log.read_text(encoding="ascii").count("\n") if log.exists() else 0
    follow = upgrade_reread._follow

    def failing(*args, **options):
        failure()
        return follow(*args, **options)
    monkeypatch.setattr(upgrade_reread, "_follow", failing)
    upgrade_reread.run_pending()
    state = client.get(f"/api/v1/cases/{case_id}/reread").json()
    assert state["state"] == "failed", state
    assert _kept(case_id) == before
    events = [json.loads(line) for line in log.read_text(encoding="ascii").splitlines()[seen:]] if log.exists() else []
    assert [event.get("code") for event in events if event.get("event") == "import_failed"] == ["upgrade_reread_failed"]
    assert not db.q_raw("select table_name from duckdb_tables() where temporary and table_name like 'reread_%'")
    # A failure waits for the user, who applies the reading again: it then completes.
    monkeypatch.setattr(upgrade_reread, "_follow", follow)
    response = client.post(f"/api/v1/cases/{case_id}/reread/apply")
    assert response.status_code == 200, response.text
    import time
    deadline = time.monotonic() + 30
    while client.get(f"/api/v1/cases/{case_id}/reread").json()["state"] in ("pending", "running") and time.monotonic() < deadline:
        time.sleep(.05)
    assert client.get(f"/api/v1/cases/{case_id}/reread").json()["state"] == "current"
    assert _paid(client, case_id) == (3, "1150.00", [])


# Review of 01cc5d6f, H1: an account and a card of one member share one running
# balance (D3 alone: 9 payments, 1380.00). Between the account's two credits of 100 at 10:00 the card paid 100
# out: the account's group reads 1000 -> 1100 only through the card's row, so
# its two credits are two payments. The card's own pair at 13:00 is a repeat.
def _own(number, clock, side, amount, balance, counterparty="SYN-Y", unnamed=""):
    row = _row(clock, side, amount, balance, counterparty, unnamed)
    row[1] = number
    return row


SHARED = [_own("SYN-OWN-1", "09:00:00", "贷", "1000.00", "1000.00", "SYN-X", "U1"),
          _own("SYN-OWN-1", "10:00:00", "贷", "100.00", "1100.00", unnamed="U2"),
          _own("SYN-CARD-1", "10:00:00", "借", "100.00", "1000.00", "SYN-W", "U3"),
          _own("SYN-OWN-1", "10:00:00", "贷", "100.00", "1100.00", unnamed="U2"),
          _own("SYN-OWN-1", "11:00:00", "借", "50.00", "1050.00", "SYN-Z", "U5"),
          _own("SYN-CARD-1", "12:00:00", "贷", "5.00", "1055.00", "SYN-V", "U6"),
          _own("SYN-CARD-1", "13:00:00", "贷", "10.00", "1065.00", "SYN-Q", "U7"),
          _own("SYN-CARD-1", "13:00:00", "贷", "10.00", "1065.00", "SYN-Q", "U7"),
          _own("SYN-CARD-1", "14:00:00", "借", "5.00", "1060.00", "SYN-V", "U9")]


@pytest.mark.parametrize("carrier", ["table", "zip"])
def test_a_booked_row_of_another_candidate_ledger_breaks_the_proof(client, make_case, carrier):
    case_id = make_case(f"Synthetic I7 shared balance {carrier}")
    view, receipt = _put(client, case_id, carrier, "SYN-L.csv", _file(*SHARED))
    # Truth: the card's 13:00 pair is one posting, the account's 10:00 credits two (8, 1370.00).
    assert (receipt["ok"], receipt["rows_dup"]) == (8, 1)
    assert _paid(client, case_id)[:2] == (8, "1370.00")
    records = _records(case_id, view["import_id"])
    assert [number for number, row in sorted(records.items())
            if repeat.DETAIL_FIELD in json.loads(row["details_json"])] == [9]


# Issued numbers are original cells too, including log and voucher numbers.
@pytest.mark.parametrize("heading", ["交易号", "唯一标识", "唯一编号", "支付编号", "参考号", "指令号", "退款单号", "业务单号",
                                     "凭证号", "订单号"])
def test_any_other_issued_number_that_differs_is_another_posting(client, make_case, heading):
    head = [*HEAD[:-1], heading, ""]
    case_id = make_case(f"Synthetic I7 number {heading}")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(
        _row("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", serial="SYN-N0"),
        _row("10:00:00", "贷", "100.00", "1100.00", serial="SYN-N1"),
        _row("10:00:00", "贷", "100.00", "1100.00", serial="SYN-N2"),
        _row("11:00:00", "借", "50.00", "1050.00", "SYN-Z", serial="SYN-N3"), head=head))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)


@pytest.mark.parametrize("heading", ["日志号", "柜员日志号", "传票号"])
def test_a_log_or_voucher_number_that_differs_vetoes_a_repeat(client, make_case, heading):
    head = [*HEAD[:-1], heading, "交易号", ""]
    case_id = make_case(f"Synthetic I7 print number {heading}")
    rows = [_row("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", serial="SYN-N0"),
            _row("10:00:00", "贷", "100.00", "1100.00", serial="SYN-N1"),
            _row("10:00:00", "贷", "100.00", "1100.00", serial="SYN-N2"),
            _row("11:00:00", "借", "50.00", "1050.00", "SYN-Z", serial="SYN-N3")]
    # The same 交易号 on both prints cannot erase a differing log number.
    same = [[*row[:-1], f"SYN-T{index if index != 2 else 1}", row[-1]] for index, row in enumerate(rows)]
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(*same, head=head))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)
    assert _paid(client, case_id) == (4, "1250.00", [])
    # The 交易号 differs as well: two.
    other = make_case(f"Synthetic I7 print number differs {heading}")
    apart = [[*row[:-1], f"SYN-T{index}", row[-1]] for index, row in enumerate(rows)]
    _, receipt = _upload(client, other, "SYN-L.csv", _file(*apart, head=head))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)


def test_a_repeat_at_each_of_consecutive_moments_is_proved_at_each():
    """Review of 01cc5d6f, M3: ten moments in a row each printed twice; each next group is one
    posting printed twice and reads on as one, so all ten fold, and nothing else."""
    rows, balance, minute = [(0, "1000", "1000", "a")], 1000, 1
    for _ in range(10):
        balance += 100
        rows += [(minute, "100", str(balance), "r"), (minute, "100", str(balance), "r")]
        minute += 1
    rows.append((minute, "-5", str(balance - 5), "z"))
    assert set(repeat.repeats(_stream(*rows))) == {3 + 2 * index for index in range(10)}
    assert set(repeat.repeats(_stream(*rows[::-1]))) == {3 + 2 * index for index in range(10)}


@pytest.mark.parametrize("seed", range(80))
def test_repeats_at_neighbouring_moments_fold_exactly_the_prints(seed):
    """Fuzz (M3): a ledger of postings, some printed twice, with the running or the moment's closing
    balance. Never a fold that is not an extra print; with one posting a moment (even seeds), every
    extra print folds, however many neighbouring moments repeat."""
    import datetime as dt
    import random
    rng = random.Random(seed)
    single = seed % 2 == 0
    balance, position, truth = Decimal("1000"), 1, set()
    rows = [repeat.Row(1, 2, ("wall", dt.datetime(2026, 1, 1, 8)), False, Decimal("1000"), balance, ("open",),
                       ("posting", 1))]
    for minute in range(rng.randint(3, 14)):
        if single:
            postings = [rng.choice([Decimal("100"), Decimal("-40"), Decimal("7")])]
        else:
            kinds = rng.sample([Decimal("100"), Decimal("-40"), Decimal("7")], rng.randint(1, 2))
            postings = [kind for kind in kinds for _ in range(rng.choice([1, 1, 2]))]
        closing, running, style = balance + sum(postings), balance, rng.choice(["closing", "running"])
        for change in postings:
            running += change
            for copy in range(2 if rng.random() < .5 else 1):
                position += 1
                if copy:
                    truth.add(position)
                rows.append(repeat.Row(position, position + 1, ("wall", dt.datetime(2026, 1, 1, 9, minute)), False,
                                       change, closing if style == "closing" else running, ("kind", change),
                                       ("posting", position)))
        balance = closing
    position += 1
    rows.append(repeat.Row(position, position + 1, ("wall", dt.datetime(2026, 1, 1, 10)), False, Decimal("-1"),
                           balance - 1, ("close",), ("posting", position)))
    found = set(repeat.repeats(rows))
    assert found <= truth
    if single:
        assert found == truth
    assert set(repeat.repeats(rows[::-1])) == found


@pytest.mark.parametrize("seed", range(16))
def test_two_own_numbers_sharing_a_balance_never_fold_across_each_other(client, make_case, seed):
    """Fuzz (H1): an account and a card share one running balance; random postings of either, some
    printed twice. A print whose group another number's row splits or neighbours may stay a payment;
    never more payments than D3 alone, never fewer than the true postings."""
    import random
    rng = random.Random(seed)
    balance, rows, true_count, true_total, unnamed = Decimal("1000.00"), [], 1, Decimal("1000.00"), 0
    rows.append(_own("SYN-OWN-1", "09:00:00", "贷", "1000.00", "1000.00", "SYN-X", "U0"))
    for minute in range(rng.randint(3, 8)):
        number = rng.choice(["SYN-OWN-1", "SYN-CARD-1"])
        other = "SYN-CARD-1" if number == "SYN-OWN-1" else "SYN-OWN-1"
        amount = rng.choice([Decimal("100.00"), Decimal("40.00")])
        clock = f"10:{minute:02d}:00"
        if rng.random() < .35:
            # The trap: two genuine credits of one number, the other number paying the same out
            # between them; the shared balance reads as if one credit were printed twice.
            for own, side, after in ((number, "贷", balance + amount), (other, "借", balance),
                                     (number, "贷", balance + amount)):
                unnamed += 1
                rows.append(_own(own, clock, side, format(amount, ".2f"), format(after, ".2f"),
                                 "SYN-W" if own == other else "SYN-Y", f"U{unnamed}"))
            balance += amount
            true_count, true_total = true_count + 3, true_total + 3 * amount
            continue
        side = rng.choice(["贷", "借"])
        balance += amount if side == "贷" else -amount
        true_count, true_total = true_count + 1, true_total + amount
        unnamed += 1
        for _ in range(2 if rng.random() < .5 else 1):
            rows.append(_own(number, clock, side, format(amount, ".2f"), format(balance, ".2f"), unnamed=f"U{unnamed}"))
        if rng.random() < .4:
            # A posting of the other number at the same moment, between or after the prints.
            balance -= Decimal("1.00")
            true_count, true_total = true_count + 1, true_total + 1
            unnamed += 1
            rows.insert(len(rows) - rng.randint(0, 1), _own(other, clock, "借", "1.00",
                                                             format(balance, ".2f"), "SYN-W", f"U{unnamed}"))
    rows.append(_own("SYN-OWN-1", "11:00:00", "借", "1.00", format(balance - 1, ".2f"), "SYN-Z", "U99"))
    true_count, true_total = true_count + 1, true_total + 1
    case_id = make_case(f"Synthetic I7 shared fuzz {seed}")
    _upload(client, case_id, "SYN-L.csv", _file(*rows))
    count, total = _paid(client, case_id)[:2]
    assert true_count <= count <= len(rows)
    assert true_total <= Decimal(total)


def test_a_reversal_pair_written_as_no_transaction_breaks_the_proof(client, make_case):
    """Low (review of 01cc5d6f): the chain breaks at a reversal pair written as non-transaction."""
    case_id = make_case("Synthetic I7 reversal pair")
    view, receipt = _upload(client, case_id, "SYN-L.csv", _file(
        OPENING, _row("09:30:00", "借", "10.00", "990.00", "SYN-W", "U5"),
        _row("09:40:00", "", "-10.00", "1000.00", "SYN-W", "U6", summary="冲正"),
        _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2"),
        _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2"), CLOSING))
    records = _records(case_id, view["import_id"])
    assert {(number, row["disposition"]) for number, row in records.items() if number in (3, 4)} == {
        (3, "non_transaction"), (4, "non_transaction")}
    # I7 stops there, and the reversal states no side: balances that do not follow through every row in its place prove
    # no repeat, so both rows count and are asked (ruling of 2026-12-26).
    assert receipt["rows_dup"] == 0 and _paid(client, case_id) == (4, "1250.00", [1])
    assert not any(repeat.DETAIL_FIELD in json.loads(row["details_json"]) for row in records.values())


def test_breakpoints_reach_only_ledgers_holding_rows(client, make_case, monkeypatch):
    """Low (review of 01cc5d6f): a breakpoint reaches only the ledgers holding rows since their last
    one, so a member of many ledgers costs its rows, not rows x ledgers; each ledger's block of
    rows still proves its own repeat."""
    fed = []

    class Counted(repeat.Stream):
        def feed(self, row):
            fed.append(row is repeat.BREAK)
            super().feed(row)
    monkeypatch.setattr(repeat, "Stream", Counted)
    rows = []
    for index in range(30):
        number = f"SYN-OWN-{index}"
        rows += [_own(number, "09:00:00", "贷", "1000.00", "1000.00", "SYN-X", f"U{index}a"),
                 _own(number, "10:00:00", "贷", "100.00", "1100.00", unnamed=f"U{index}b"),
                 _own(number, "10:00:00", "贷", "100.00", "1100.00", unnamed=f"U{index}b"),
                 _own(number, "11:00:00", "借", "50.00", "1050.00", "SYN-Z", f"U{index}d")]
    case_id = make_case("Synthetic I7 many ledgers")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(*rows))
    assert (receipt["ok"], receipt["rows_dup"]) == (90, 30)
    # Preview and commit each read the member once: at most one breakpoint per ledger block each.
    assert 0 < sum(fed) <= 2 * 30


def test_the_kept_row_keeps_the_apart_note_a_differing_number_still_makes_true(client, make_case):
    """Low (review of 01cc5d6f): the kept row loses D3's "kept apart" note only when every fact-equal
    row of its table is now its repeat; one of the same facts under another serial, beyond a
    breakpoint, keeps it true."""
    head = [*LOG_HEAD[:-1], "资金流水单号", ""]

    def row(clock, side, amount, balance, counterparty="SYN-Y", log="", serial=""):
        return [*_logged(clock, side, amount, balance, counterparty, log)[:-1], serial, ""]
    rows = [row("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", "SYN-LOG-0", "SYN-F0"),
            row("10:00:00", "贷", "100.00", "1100.00", log="", serial=""),
            row("10:00:00", "贷", "100.00", "1100.00", log="", serial=""),
            row("11:00:00", "借", "50.00", "1050.00", "SYN-Z", "SYN-LOG-9", "SYN-F3")]
    case_id = make_case("Synthetic I7 note")
    view, receipt = _upload(client, case_id, "SYN-L.csv", _file(*rows, head=head))
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 1)
    assert "按各自原行分别登记" not in json.loads(_records(case_id, view["import_id"])[3]["details_json"]).get("reason", "")
    broken = row("12:00:00", "借", "not an amount", "1040.00", "SYN-Z", "SYN-LOG-10", "SYN-F4")
    third = row("10:00:00", "贷", "100.00", "1100.00", log="SYN-LOG-3", serial="SYN-F9")
    other = make_case("Synthetic I7 note kept")
    view, receipt = _upload(client, other, "SYN-L.csv", _file(*rows, broken, third, head=head))
    records = _records(other, view["import_id"])
    assert [number for number, found in sorted(records.items())
            if repeat.DETAIL_FIELD in json.loads(found["details_json"])] == [4]
    assert "按各自原行分别登记" in json.loads(records[3]["details_json"]).get("reason", "")


@pytest.mark.parametrize("partitioned", [False, True])
def test_an_upgrade_reread_reports_the_net_decrease_of_each_connected_set(client, make_case, monkeypatch, partitioned):
    """Review of 01cc5d6f, M4: W with T (T holding both prints) registered under D3; the re-read
    reports as removed only what the flows of rows linked to one another lost, net."""
    from app.services import import_posting_overlap, upgrade_reread
    if partitioned:
        monkeypatch.setattr(upgrade_reread, "_DIFF_ROWS", 1)
    reading = import_posting_overlap._same_ledger_repeats
    monkeypatch.setattr(import_posting_overlap, "_same_ledger_repeats", lambda *args, **options: None)
    case_id = make_case("Synthetic I7 reread net")
    _upload(client, case_id, "SYN-W.csv", TWICE)
    pair = _row("10:00:00", "贷", "100.00", "1100.00", unnamed="U2")
    _upload(client, case_id, "SYN-T.csv", _file(pair, pair))
    before = _paid(client, case_id)[:2]
    monkeypatch.setattr(import_posting_overlap, "_same_ledger_repeats", reading)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread.run_pending()
    state = client.get(f"/api/v1/cases/{case_id}/reread").json()
    after = _paid(client, case_id)[:2]
    assert before == (4, "1250.00")
    assert after == (4, "1250.00")
    removed = state["summary"]["removed"] if state.get("summary") else 0
    assert removed == before[0] - after[0], (before, after, state.get("summary"))
    assert removed == 0


@pytest.mark.parametrize("carrier", ["table", "zip", "directory"])
def test_a_complete_running_balance_counts_two_identical_debits(client, make_case, carrier):
    debit = _row("10:00:00", "借", "100.00", "900.00")
    credit = _row("10:00:00", "贷", "100.00", "1000.00", "SYN-W")
    end = _row("11:00:00", "借", "50.00", "850.00", "SYN-Z")
    case_id = make_case(f"Synthetic I7 full running balance {carrier}")
    blob = _file(OPENING, debit, credit, debit, end)
    view, receipt = _put(client, case_id, carrier, "SYN-L.csv", blob)
    assert (receipt["ok"], receipt["rows_dup"]) == (5, 0)
    assert _paid(client, case_id) == (5, "1350.00", [])
    assert _effective(case_id) == 5
    _, again = _put(client, case_id, carrier, "SYN-L.csv", blob)
    assert (again["ok"], again["rows_dup"]) == (0, 5)
    assert _paid(client, case_id) == (5, "1350.00", [])


def test_a_ready_whose_equal_balance_would_now_split_must_be_previewed_again(client, make_case):
    case_id = make_case("Synthetic I7 former equal balance")
    posted = _row("10:00:00", "贷", "100.00", "1200.00")
    end = _row("11:00:00", "借", "50.00", "1150.00", "SYN-Z")
    view = _send(client, case_id, "SYN-L.csv", _file(OPENING, posted, posted, end))
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    readings = json.loads(stored["request_json"])["_readings"]
    readings.pop(repeat.RECEIPT_KEY)
    _saved_readings(view, readings)
    job = _committed(client, case_id, view)
    assert (job["stage"], job["error_code"]) == ("error", repeat.REPREVIEW), job
    assert _flows(client, case_id) == []


@pytest.mark.parametrize("partitioned", [False, True])
def test_an_upgrade_restores_the_second_movement_and_keeps_the_former_receipt(client, make_case, monkeypatch, partitioned):
    from app.services import import_posting_overlap, upgrade_reread
    from test_cross_source_support import cold_reopen
    if partitioned:
        monkeypatch.setattr(upgrade_reread, "_DIFF_ROWS", 1)
    case_id = make_case("Synthetic I7 split former fold")
    posted = _row("10:00:00", "贷", "100.00", "1200.00")
    end = _row("11:00:00", "借", "50.00", "1150.00", "SYN-Z")
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "_balance_proves_one_posting", lambda *args: True)
        view, receipt = _upload(client, case_id, "SYN-L.csv", _file(OPENING, posted, posted, end))
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 1)
    from test_table_currency_region_lifecycle import receipt as saved_receipt
    prior = _records(case_id, view["import_id"])
    assert prior[4]["disposition"] == "duplicate"
    [first] = db.q_raw("select id, payer_account, payee_account from flows where case_id=? and amount=100", [case_id])
    old_id = str(first["id"])
    snapshot = {"nodes": [], "edges": [{"source": first["payer_account"], "target": first["payee_account"],
                                         "data": {"ids": [old_id]}}]}
    canvas = client.post("/api/canvases/from-flows", json={
        "case_id": case_id, "name": "SYN re-read split", "flow_ids": [first["id"]],
        "snapshot": snapshot}).raise_for_status().json()["canvas_id"]

    def referenced():
        restored = client.get(f"/api/canvases/{canvas}", params={"case_id": case_id}).raise_for_status().json()
        return restored["snapshot"]["edges"][0]["data"]["ids"]

    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread.run_pending()
    state = client.get(f"/api/v1/cases/{case_id}/reread").json()
    assert state["state"] == "current", state
    assert (state["summary"]["added"], state["summary"]["by_currency"][0]["added_amount"]) == (1, "100.00")
    assert saved_receipt(client, case_id, view["import_id"]) == receipt
    # The old registration is inactive while its replacement is current.
    assert {record["disposition"] for record in _records(case_id, view["import_id"]).values()} == {"removed"}
    cold_reopen(db)
    assert _effective(case_id) == 4
    successors = db.q_raw("select id from flows where case_id=? and amount=100 order by id", [case_id])
    assert len(successors) == 2
    assert referenced() == [str(row["id"]) for row in successors]
    assert sorted(item["amount"] for item in _flows(client, case_id)) == ["100.00", "100.00", "1000.00", "50.00"]
    reverted = revert_current(client, case_id)
    assert reverted.status_code == 200, reverted.text
    assert referenced() == [old_id]
    assert _paid(client, case_id) == (3, "1150.00", [])
    assert _records(case_id, view["import_id"]) == prior


@pytest.mark.parametrize("carrier", ["zip", "directory"])
@pytest.mark.parametrize("reverse", [False, True])
def test_a_repeat_in_one_member_never_erases_another_members_distinct_rows(client, make_case, carrier, reverse):
    case_id = make_case(f"Synthetic I7 crossed source {carrier}")
    first = _row("10:00:00", "贷", "100.00", "1100.00", unnamed="SYN-A")
    second = [*first[:-1], "SYN-B"]
    head = [*HEAD[:-1], "柜员代码"]
    members = [("SYN-W.csv", _file(OPENING, first, first, CLOSING, head=head)),
               ("SYN-T.csv", _file(first, second, head=head))]
    if reverse:
        members.reverse()
    if carrier == "zip":
        _upload(client, case_id, "SYN-ALL.zip", _zip(members))
    else:
        accepted(client, case_id, members, scope_bank=None)
    # The two of SYN-T.csv print one balance at one second: both count and are asked (ruling of 2026-12-24, 3b).
    assert _paid(client, case_id) == (4, "1250.00", [1])
    assert _effective(case_id) == 4


@pytest.mark.parametrize("carrier", ["table", "zip", "directory"])
@pytest.mark.parametrize("clock", ["10:00", "10:00:59"])
def test_a_minute_overlapping_the_next_row_cannot_prove_an_opening_reprint(client, make_case, carrier, clock):
    # Newest first: 900 + 200 = 1100, then two debits of 100 at 10:00:59.
    # Both print the closing balance of 900. Dropping the seconds must not turn
    # 10:00:30 into proof of a later credit and erase one of the two debits.
    cid = make_case(f"SYN D3 reversed {clock} {carrier}")
    debit = _row(clock, "借", "100.00", "900.00")
    credit = _row("10:00:30", "贷", "200.00", "1100.00", "SYN-Z")
    earlier = _row("09:00:00", "贷", "900.00", "900.00", "SYN-X")
    view, receipt = _put(client, cid, carrier, "SYN-D3.csv", _file(debit, debit, credit, earlier))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)
    assert _paid(client, cid) == (4, "1300.00", [1])    # both count, and one balance after both is asked about
    records = _records(cid, view["import_id"])
    assert [records[n]["disposition"] for n in (2, 3, 4, 5)] == ["imported"] * 4


@pytest.mark.parametrize("clock,following,folded", [
    ("10:00:00", "10:00:30", True), ("10:00", "10:01:00", True),
    ("10:00", "10:00:30", False), ("10:00:01", "10:00:01.500", False),
    ("10:00:01.100", "10:00:01.500", True),
])
def test_d3_opening_needs_a_strictly_later_original_clock(client, make_case, clock, following, folded):
    cid = make_case("SYN D3 time resolution")
    debit = _row(clock, "借", "100.00", "900.00")
    credit = _row(following, "贷", "50.00", "950.00", "SYN-Z")
    _, receipt = _put(client, cid, "table", "SYN-D3.csv", _file(debit, debit, credit))
    assert (receipt["ok"], receipt["rows_dup"]) == ((2, 1) if folded else (3, 0))
    assert _paid(client, cid) == ((2, "150.00", []) if folded else (3, "250.00", [1]))


@pytest.mark.parametrize("clock,expected", [("10:00", "imported"), ("10:00:00", "duplicate")])
def test_a_terminal_pair_needs_a_strictly_earlier_opening_balance(client, make_case, clock, expected):
    cid = make_case("SYN D3 terminal")
    opening = _row(clock, "贷", "1000.00", "1000.00", "SYN-X")
    debit = _row("10:00:30", "借", "100.00", "900.00")
    view, receipt = _put(client, cid, "table", "SYN-D3.csv", _file(opening, debit, debit))
    assert receipt["rows_dup"] == (expected == "duplicate")
    assert _records(cid, view["import_id"])[4]["disposition"] == expected
    assert _paid(client, cid) == ((3, "1200.00", [1]) if expected == "imported" else (2, "1100.00", []))


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("before,clock,after,folded", [
    ("09:00:00", "10:00", "10:00:30", False),
    ("10:00", "10:00:30", "11:00:00", False),
    ("09:00:00", "10:00", "10:01:00", True),
    ("09:00:00", "10:00:00", "10:00:30", True),
])
def test_i7_uses_the_written_precision_of_both_neighbours(client, make_case, before, clock, after, folded, reverse):
    cid = make_case("SYN I7 time interval")
    payment = _row(clock, "贷", "100.00", "1100.00")
    rows = [_row(before, "贷", "1000.00", "1000.00", "SYN-X"), payment, payment,
            _row(after, "借", "50.00", "1050.00", "SYN-Z")]
    _, receipt = _put(client, cid, "table", "SYN-I7.csv", _file(*(rows[::-1] if reverse else rows)))
    assert (receipt["ok"], receipt["rows_dup"]) == ((3, 1) if folded else (4, 0))
    assert _paid(client, cid) == ((3, "1150.00", []) if folded else (4, "1250.00", [1]))
    assert receipt["readings"].get(repeat.RECEIPT_KEY) == (repeat.POLICY if folded else None)


@pytest.mark.parametrize("other,folded", [("SYN-PAY-001", True), ("SYN-PAY-002", False)])
def test_overlapping_clocks_do_not_change_independent_number_evidence(client, make_case, other, folded):
    cid = make_case("SYN D3 issued number")
    head = [*HEAD[:-1], "交易流水号", ""]
    first = _row("10:00", "借", "100.00", "900.00", serial="SYN-PAY-001")
    second = _row("10:00", "借", "100.00", "900.00", serial=other)
    credit = _row("10:00:30", "贷", "50.00", "950.00", "SYN-Z", serial="SYN-PAY-003")
    _, receipt = _upload(client, cid, "SYN-D3.csv", _file(first, second, credit, head=head))
    assert (receipt["ok"], receipt["rows_dup"]) == ((2, 1) if folded else (3, 0))
    assert _paid(client, cid) == ((2, "150.00", []) if folded else (3, "250.00", []))
    assert repeat.RECEIPT_KEY not in receipt["readings"]


def test_a_row_listed_twice_beside_another_of_its_amount_counts_once(client, make_case):
    # Entry 1000, closing 1200, three rows of 100, two of them alike in every cell: the two different ones moved it.
    cid = make_case("SYN I7 competing movement")
    payment = _row("10:00", "贷", "100.00", "1200.00")
    other = _row("10:00", "贷", "100.00", "1200.00", "SYN-W")
    end = _row("10:01:00", "借", "50.00", "1150.00", "SYN-Z")
    _, receipt = _upload(client, cid, "SYN-I7.csv", _file(OPENING, payment, payment, other, end))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 1)
    assert _paid(client, cid) == (4, "1250.00", [])


def _use_former_clock_reading(old):
    """Before v2 a written minute was compared as :00."""
    from app.services import imports, upgrade_reread
    old.setattr(repeat, "latest", lambda stamp, details: stamp)
    old.setattr(repeat, "VERSION", 1)
    old.setattr(repeat, "POLICY", "same-ledger-repeat-v1")
    old.setitem(imports._READING_GATES, repeat.RECEIPT_KEY, (1, repeat.REPREVIEW))
    old.setattr(upgrade_reread, "REREAD_GENERATION", 10)


def test_v1_opening_preview_cannot_commit_a_different_number_of_payments(client, make_case, monkeypatch):
    cid = make_case("SYN D3 earlier preview")
    payment = _row("10:00", "借", "100.00", "900.00")
    credit = _row("10:00:30", "贷", "50.00", "950.00", "SYN-Z")
    with monkeypatch.context() as old:
        _use_former_clock_reading(old)
        view = _send(client, cid, "SYN-D3.csv", _file(payment, payment, credit))
    job = _committed(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", repeat.REPREVIEW), job
    assert _flows(client, cid) == []


def test_v1_minute_repeat_keeps_its_receipt_through_package_reread_and_revert(client, make_case, monkeypatch):
    from app.services import upgrade_reread
    from test_cross_source_support import cold_reopen
    from test_table_currency_region_lifecycle import receipt as saved_receipt
    cid = make_case("SYN I7 earlier source")
    payment = _row("10:00", "贷", "100.00", "1100.00")
    end = _row("10:00:30", "借", "50.00", "1050.00", "SYN-Z")
    with monkeypatch.context() as old:
        _use_former_clock_reading(old)
        view, receipt = _upload(client, cid, "SYN-I7.csv", _file(OPENING, payment, payment, end))
    assert receipt["readings"][repeat.RECEIPT_KEY] == "same-ledger-repeat-v1"
    assert _paid(client, cid) == (3, "1150.00", [])
    prior = _records(cid, view["import_id"])
    assert prior[4]["disposition"] == "duplicate"
    _, restored = export_import(client, cid)
    assert _paid(client, restored) == (3, "1150.00", [])
    upgrade_reread.run_pending()
    state = client.get(f"/api/v1/cases/{cid}/reread").json()
    assert state["state"] == "current", state
    assert (state["summary"]["added"], state["summary"]["by_currency"][0]["added_amount"]) == (1, "100.00")
    cold_reopen(db)
    assert _paid(client, cid) == (4, "1250.00", [1])
    assert _paid(client, restored) == (3, "1150.00", [])
    assert saved_receipt(client, cid, view["import_id"]) == receipt
    reverted = revert_current(client, cid)
    assert reverted.status_code == 200, reverted.text
    assert _paid(client, cid) == (3, "1150.00", [])
    assert _records(cid, view["import_id"]) == prior


@pytest.mark.parametrize("reverse", [False, True])
def test_a_minute_can_land_between_two_payments_beyond_its_immediate_neighbour(client, make_case, reverse):
    # In booking order the balance can run 1100 -> 1000 -> 900 -> 1000 -> 900 -> 950.
    # The 10:00 credit can lie between the two 10:00:20 debits even though
    # another row at 10:00:10 lies between their printed clock values.
    cid = make_case("SYN I7 nonadjacent minute")
    credit = _row("10:00", "贷", "100.00", "1000.00", "SYN-C")
    debit = _row("10:00:20", "借", "100.00", "900.00")
    rows = [credit, _row("10:00:10", "借", "100.00", "1000.00", "SYN-B"), debit, debit,
            _row("10:00:30", "贷", "50.00", "950.00", "SYN-Z")]
    _, receipt = _upload(client, cid, "SYN-I7.csv", _file(*(rows[::-1] if reverse else rows)))
    assert (receipt["ok"], receipt["rows_dup"]) == (5, 0)
    assert _paid(client, cid) == (5, "450.00", [1])    # both count, and one balance after both is asked about


@pytest.mark.parametrize("terminal", [False, True])
@pytest.mark.parametrize("clock", ["10:00", "10:00:20", "10:00:20+00:00", "10:00:20+08:00", None])
def test_a_third_payment_can_restore_the_balance_between_identical_edge_rows(client, make_case, clock, terminal):
    # Two debits are both compatible with a running balance of 900: the
    # credit may have been booked between them, restoring the balance to 1000.
    cid = make_case("SYN D3 competing credit")
    credit = _row(clock, "贷", "100.00", "1000.00", "SYN-C")
    if clock is None:
        credit[0] = "2026-03-04"
    debit = _row("10:00:20", "借", "100.00", "900.00")
    rows = ([credit, _row("10:00:10", "借", "50.00", "1000.00", "SYN-B"), debit, debit] if terminal else
            [debit, debit, _row("10:00:30", "贷", "50.00", "950.00", "SYN-B"), credit])
    view, receipt = _upload(client, cid, "SYN-D3.csv", _file(*rows))
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)
    # The credit may have come between two debits, and as well before or after one that is printed twice: the balances
    # close either way, because nothing states the balance before the first row (or after the last). At every clock both
    # count and are asked (ruling of 2026-12-25: rows alike in every cell that no balance proves).
    assert _paid(client, cid) == (4, "350.00", [1])
    assert {record["disposition"] for record in _records(cid, view["import_id"]).values()} == {"imported"}


@pytest.mark.parametrize("scope", ["account", "currency", "later", "other_clock_account", "other_clock_currency"])
def test_a_disjoint_payment_does_not_block_an_opening_reprint(client, make_case, scope):
    cid = make_case("SYN D3 separate ledger or time")
    debit = _row("10:00:20", "借", "100.00", "900.00")
    witness = _row("10:00:30", "贷", "50.00", "950.00", "SYN-B")
    other = _row("10:00:40" if scope == "later" else "10:00", "贷", "100.00", "1050.00", "SYN-C")
    if scope.startswith("other_clock_"):
        other[0] = "2026-03-04 10:00:20+08:00"
        scope = scope.removeprefix("other_clock_")
    if scope == "account":
        other[1] = "SYN-OTHER"
    if scope == "currency":
        other[9] = "USD"
    view, receipt = _upload(client, cid, "SYN-D3.csv", _file(debit, debit, witness, other))
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 1)
    assert _records(cid, view["import_id"])[3]["disposition"] == "duplicate"
    expected = [("CNY", "100.00"), ("CNY", "50.00"), ("USD" if scope == "currency" else "CNY", "100.00")]
    assert sorted((row["currency"], row["amount"]) for row in _flows(client, cid)) == sorted(expected)


@pytest.mark.parametrize("clock,fold", [
    ("10:00:20", False),         # Unqualified wall time cannot be ordered against an instant.
    ("02:00:20+00:00", False),   # Different text, same instant.
    ("10:00:20+00:00", True),    # Same wall time, explicit offsets place it eight hours later.
])
def test_edge_witnesses_never_guess_a_missing_offset(client, make_case, clock, fold):
    cid = make_case("SYN D3 source clocks")
    debit = _row("10:00:20+08:00", "借", "100.00", "900.00")
    after = _row("10:00:30+08:00", "贷", "50.00", "950.00", "SYN-B")
    other = _row(clock, "贷", "100.00", "1050.00" if fold else "1000.00", "SYN-C")
    _, receipt = _upload(client, cid, "SYN-zone.csv", _file(debit, debit, after, other))
    assert (receipt["ok"], receipt["rows_dup"]) == ((3, 1) if fold else (4, 0))
    # Paid back at the very instant, or at a time nothing places, the balances have room for both debits: they
    # count, and one balance after both is asked about (posting-identity-v14).
    assert _paid(client, cid) == ((3, "250.00", []) if fold else (4, "350.00", [1]))


def test_revert_does_not_add_another_canvases_copy_of_a_folded_flow(client, make_case, monkeypatch):
    from app.services import import_posting_overlap, import_reprints, upgrade_reread
    from test_cross_source_support import cold_reopen
    cid = make_case("SYN keep per-canvas references")
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "_same_ledger_repeats", lambda *args, **kwargs: None)
        former.setattr(import_reprints, "relisted", lambda *args: {})
        _upload(client, cid, "SYN-book.csv", TWICE)
    a, b = [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=100 order by id", [cid])]
    expected = {}
    for name, ids, tracked in (("first", [a], True), ("second", [b], True), ("both", [a, b], True),
                               ("snapshot", [b], False)):
        body = {"case_id": cid, "name": "SYN " + name,
                "snapshot": {"nodes": [], "edges": [{"data": {"ids": list(map(str, ids))}}]}}
        if tracked:
            body["flow_ids"] = ids
        canvas = client.post("/api/canvases/" + ("from-flows" if tracked else "save"),
                             json=body).raise_for_status().json()["canvas_id"]
        expected[canvas] = (list(map(str, ids)), ids if tracked else [])

    def contents(canvas):
        saved = client.get(f"/api/canvases/{canvas}", params={"case_id": cid}).raise_for_status().json()
        rows = db.q_raw("select flow_id from tracked_flows where case_id=? and canvas_id=? order by flow_id",
                        [cid, canvas])
        return saved["snapshot"]["edges"][0]["data"]["ids"], [row["flow_id"] for row in rows]

    assert {c: contents(c) for c in expected} == expected
    unsaved = client.post("/api/canvases/save", json={
        "case_id": cid, "name": "SYN not yet saved",
        "snapshot": {"nodes": [], "edges": []}}).raise_for_status().json()["canvas_id"]
    assert unsaved not in expected
    client.post("/api/track", json={"case_id": cid, "canvas_id": unsaved, "flow_ids": [b]}).raise_for_status()
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread.run_pending()
    assert client.get(f"/api/v1/cases/{cid}/reread").json()["state"] == "current"
    assert all(len(contents(c)[0]) == 1 for c in expected)
    [merged] = db.q_raw("select flow_id from tracked_flows where case_id=? and canvas_id=?", [cid, unsaved])
    # A layout-only save is allowed without changing the tracking digest.
    client.post("/api/canvases/save", json={
        "case_id": cid, "canvas_id": unsaved, "name": "SYN not yet saved",
        "snapshot": {"nodes": [], "edges": [{"data": {"ids": [str(merged["flow_id"])]}}]},
    }).raise_for_status()
    expected[unsaved] = ([str(b)], [b])
    cold_reopen(db)
    revert_current(client, cid).raise_for_status()
    cold_reopen(db)
    assert {c: contents(c) for c in expected} == expected


@pytest.mark.parametrize("stamp", ["20260304100000", "20260304 100000"])
def test_compact_zero_seconds_put_the_next_balance_strictly_later(client, make_case, stamp):
    cid = make_case("Synthetic I7 compact clock")
    payment = _row("10:00:00", "贷", "100.00", "1100.00")
    payment[0] = stamp
    end = _row("10:00:30", "借", "50.00", "1050.00", "SYN-Z")
    view, receipt = _upload(client, cid, "SYN-I7.csv", _file(OPENING, payment, payment, end))
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 1)
    assert _paid(client, cid) == (3, "1150.00", [])
    assert _records(cid, view["import_id"])[4]["disposition"] == "duplicate"
