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


# Coordinator measurement of 2026-12-10: the rows D3 left apart were equal in
# every mapped fact, the balance included; a bank log printing one posting
# twice gives each print its own log number (日志号, 传票号), which D3 reads as
# two issued numbers. Only a 流水 number that differs keeps them apart here.
@pytest.mark.parametrize("carrier", ["table", "zip", "directory"])
@pytest.mark.parametrize("cells", [("SYN-LOG-1", "SYN-LOG-2", "", ""), ("", "", "SYN-V-1", "SYN-V-2")],
                         ids=["log-number", "voucher-number"])
def test_prints_differing_only_in_log_numbers_are_one_posting_when_the_balance_proves_it(client, make_case, carrier, cells):
    first_log, second_log, first_voucher, second_voucher = cells
    blob = _file(_logged("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", "SYN-LOG-0"),
                 _logged("10:00:00", "贷", "100.00", "1100.00", log=first_log, voucher=first_voucher),
                 _logged("10:00:00", "贷", "100.00", "1100.00", log=second_log, voucher=second_voucher),
                 _logged("11:00:00", "借", "50.00", "1050.00", "SYN-Z", "SYN-LOG-9"), head=LOG_HEAD)
    case_id = make_case(f"Synthetic I7 log numbers {carrier}")
    _, receipt = _put(client, case_id, carrier, "SYN-L.csv", blob)
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 1)
    assert _paid(client, case_id) == (3, "1150.00", [])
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


def test_a_reading_failure_folds_nothing_and_never_fails_the_import(client, make_case, monkeypatch):
    def broken(previous, group):
        raise TypeError("synthetic")
    monkeypatch.setattr(repeat, "_prove", broken)
    case_id = make_case("Synthetic I7 failure")
    _, receipt = _upload(client, case_id, "SYN-L.csv", TWICE)
    assert (receipt["ok"], receipt["rows_dup"]) == (4, 0)
    assert repeat.RECEIPT_KEY not in receipt.get("readings", {})


# A directory entry is not a managed upload the re-read reads (its state stays none).
@pytest.mark.parametrize("carrier", ["table", "zip"])
def test_an_upgrade_reread_writes_the_repeats_of_a_source_imported_before_the_reading(client, make_case, monkeypatch, carrier):
    from app.services import import_posting_overlap, upgrade_reread
    reading = import_posting_overlap._same_ledger_repeats
    monkeypatch.setattr(import_posting_overlap, "_same_ledger_repeats", lambda *args, **options: None)
    case_id = make_case(f"Synthetic I7 reread {carrier}")
    _, receipt = _put(client, case_id, carrier, "SYN-L.csv", TWICE)
    assert (receipt["ok"], _paid(client, case_id)) == (4, (4, "1250.00", []))
    before = _row_facts(case_id)
    monkeypatch.setattr(import_posting_overlap, "_same_ledger_repeats", reading)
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


# Coordinator review of 3b76c034 (blocker): a whole export W proving one
# posting printed twice, an excerpt E holding one print, a superset S adding a
# later row. Any order, any carrier, one upload or several: one result, and an
# excerpt after the whole adds nothing.
W_ROWS = [_logged("09:00:00", "贷", "1000.00", "1000.00", "SYN-X", "SYN-LOG-0"),
          _logged("10:00:00", "贷", "100.00", "1100.00", log="SYN-LOG-1"),
          _logged("10:00:00", "贷", "100.00", "1100.00", log="SYN-LOG-2"),
          _logged("11:00:00", "借", "50.00", "1050.00", "SYN-Z", "SYN-LOG-9")]
EXPORTS = {"W": _file(*W_ROWS, head=LOG_HEAD),
           "E1": _file(W_ROWS[1], head=LOG_HEAD),
           "E2": _file(W_ROWS[2], head=LOG_HEAD),
           "S": _file(*W_ROWS, _logged("12:00:00", "借", "5.00", "1045.00", "SYN-Q", "SYN-LOG-10"), head=LOG_HEAD)}
EXPECTED = {frozenset({"W", "E1"}): (3, "1150.00"), frozenset({"W", "E2"}): (3, "1150.00"),
            frozenset({"W", "E1", "S"}): (4, "1155.00"), frozenset({"S", "E2"}): (4, "1155.00")}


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
def test_one_upload_of_several_exports_reads_as_separate_uploads(client, make_case, carrier):
    members = [(f"SYN-{name}.csv", EXPORTS[name]) for name in ("E2", "W", "E1", "S")]
    case_id = make_case(f"Synthetic I7 one upload {carrier}")
    if carrier == "zip":
        _upload(client, case_id, "SYN-ALL.zip", _zip(members))
    else:
        accepted(client, case_id, members, scope_bank=None)
    assert _paid(client, case_id)[:2] == (4, "1155.00")


def test_a_row_of_another_own_account_between_the_groups_breaks_the_proof(client, make_case):
    other = [*_logged("09:30:00", "贷", "7.00", "7.00", "SYN-X", "SYN-LOG-5")]
    other[1] = "SYN-OWN-2"
    case_id = make_case("Synthetic I7 other ledger")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(W_ROWS[0], other, *W_ROWS[1:], head=LOG_HEAD))
    assert (receipt["ok"], receipt["rows_dup"]) == (5, 0)


def test_a_breakpoint_after_the_group_leaves_it_unproved(client, make_case):
    broken = [*W_ROWS[3]]
    broken[4] = "not an amount"
    case_id = make_case("Synthetic I7 break after")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(*W_ROWS[:3], broken, head=LOG_HEAD))
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 0)


def test_an_available_balance_or_a_date_only_moment_proves_nothing(client, make_case):
    head = [*LOG_HEAD]
    head[5] = "可用余额"
    case_id = make_case("Synthetic I7 available balance")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(*W_ROWS, head=head))
    assert receipt["rows_dup"] == 0
    midnight = [[f"2026-03-0{day} 00:00:00", *row[1:]] for day, row in zip((3, 4, 4, 5), W_ROWS)]
    case_id = make_case("Synthetic I7 dates")
    _, receipt = _upload(client, case_id, "SYN-L.csv", _file(*midnight, head=LOG_HEAD))
    assert receipt["rows_dup"] == 0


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
    twice under two log numbers, the balance moving once) in a random order and carrier, read with and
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
                                  log=f"SYN-LOG-{log}"))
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
