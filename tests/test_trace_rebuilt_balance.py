"""Shares proved by the balances of the account's whole ledger where no file prints its postings one after another.
Every expected share is worked by hand from the synthetic rows."""
from decimal import Decimal
import io
import json
import zipfile

import pytest

from app import db
from test_proven_destinations import A, B, C, D, E, closed, graph, imported, rows_by, statement, trace
from test_trace_retained_balance import _waiting
from test_trace_review import review
from test_trace_route import _reopen, model_path  # noqa: F401

DAY = "2026-05-19 "
BEFORE, CREDIT, FIRST, SECOND, AFTER = _ROWS = [
    (DAY + "08:00:00", E, "进", "1.00"), (DAY + "09:00:00", B, "进", "100.03"), (DAY + "10:00:00", C, "出", "20.01"),
    (DAY + "11:00:00", D, "出", "30.02"), (DAY + "12:00:00", E, "进", "5.00")]
EMPTIED = (DAY + "08:00:00", E, "出", "1.00")


@pytest.fixture(autouse=True)
def as_shipped(monkeypatch, model_path):  # noqa: F811
    from app.services.decisions import trace_route
    monkeypatch.setattr(trace_route, "MODEL_PATH", False)


def _files(opening, *printed, rows=_ROWS):
    """The statements of A that print ``printed``, each a list of ``rows``, whose balances follow the order of ``rows``."""
    balances, balance = {}, Decimal(opening)
    for row in rows:
        balance += Decimal(row[3]) * (1 if row[2] == "进" else -1)
        balances[row] = format(balance, ".2f")
    for part in printed:
        lines = statement(A, *part).decode().splitlines()
        yield "".join(f"{line},{value}\n" for line, value in zip(lines, ["余额", *map(balances.get, part)], strict=True)).encode()


def _case(client, make_case, files):
    cid = make_case("SYN rebuilt balance")
    jobs = [imported(client, cid, raw, f"part{number}.csv")["result"] for number, raw in enumerate(files)]
    # Where the file names its banks too, the account is known by its identity in the case.
    [own] = db.q_raw("select distinct self_account from effective_flows where case_id=? and raw_self_account=?", [cid, A])
    client.post("/api/main-accounts", json={"case_id": cid, "account": own["self_account"]}).raise_for_status()
    return cid, rows_by(client, cid), jobs


def _step(client, cid, anchor):
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    return step


def _range(client, cid, anchor):
    """What the canvas and the card say: the bounds of the whole credit, or None while the question is open."""
    step, dots = _step(client, cid, anchor), graph(client, cid)["trace_pending"]
    assert graph(client, cid)["tracked_ids"] == [int(anchor)] and step["status"] == "pending"
    assert bool(dots) == ("proof" not in step)
    return (step["proof"]["lower"], step["proof"]["upper"]) if "proof" in step else None


_PRINTED = {
    "the record before it in another file": [[BEFORE], [CREDIT, FIRST, SECOND, AFTER]],
    "receipts before payments": [[BEFORE, CREDIT, AFTER, FIRST, SECOND]],
    "no order at all": [[SECOND, BEFORE, AFTER, FIRST, CREDIT]],
}


@pytest.mark.usefixtures("read_from")
@pytest.mark.parametrize("printed", _PRINTED.values(), ids=_PRINTED)
def test_mixed_money_is_bounded_whatever_the_print(client, make_case, printed):
    """10.00 before the credit: of the 50.03 paid out at least 40.03 is its own."""
    cid, ids, _ = _case(client, make_case, _files("9.00", *printed))
    anchor = ids[B, A, "100.03"]
    assert trace(client, cid, anchor)["reason"] == "range"
    for cold in (False, True):
        if cold:
            _reopen()
        assert _range(client, cid, anchor) == ("40.03", "50.03")
    shares = {item["flow_id"]: (item["lower"], item["upper"]) for item in _step(client, cid, anchor)["proof"]["allocations"]}
    assert shares == {ids[A, C, "20.01"]: ("10.01", "20.01"), ids[A, D, "30.02"]: ("20.02", "30.02")}


@pytest.mark.parametrize("printed", _PRINTED.values(), ids=_PRINTED)
def test_an_account_empty_before_the_credit_names_its_destinations(client, make_case, printed):
    printed = [[EMPTIED if row is BEFORE else row for row in part] for part in printed]
    cid, ids, _ = _case(client, make_case, _files("1.00", *printed, rows=[EMPTIED, *_ROWS[1:]]))
    anchor, paid = ids[B, A, "100.03"], [ids[A, C, "20.01"], ids[A, D, "30.02"]]
    assert sorted(trace(client, cid, anchor)["picked_ids"]) == sorted(paid)
    step = _step(client, cid, anchor)
    assert (step["status"], step["rule"], step["proof"]["certain"]) == ("proven", "verified_balance_route", "50.03")
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), *map(int, paid)} and not graph(client, cid)["trace_pending"]


@pytest.mark.usefixtures("read_from")
@pytest.mark.parametrize("told", [None, 1, 3, 4], ids=["none", "before", "first", "second"])
def test_a_payment_the_balances_gave_its_way_bounds_nothing(client, make_case, told):
    """Marked as money in and written with a minus: only the balances tell that it left, and a row the ledger lacks
    may have turned it. It may be the record before the shares or one of them."""
    from app import balance_chain
    rows = [(DAY + "07:00:00", E, "进", "1.00"), EMPTIED, CREDIT, FIRST, SECOND, AFTER]
    if told is not None:
        rows[told] = (*rows[told][:2], "进", "-" + rows[told][3])
    cid, ids, _ = _case(client, make_case, _files("10.00", [rows[place] for place in (4, 0, 5, 3, 1, 2)], rows=rows))
    assert len(balance_chain.read_from_balances(cid)) == (told is not None)
    trace(client, cid, ids[B, A, "100.03"])
    assert _range(client, cid, ids[B, A, "100.03"]) == (("40.03", "50.03") if told is None else None)


@pytest.mark.parametrize("told", _ROWS, ids=["before", "credit", "first", "second", "after"])
def test_so_does_any_record_of_the_shares_the_balances_told(client, make_case, monkeypatch, told):
    from app import balance_chain
    cid, ids, _ = _case(client, make_case, _files("9.00", [SECOND, BEFORE, AFTER, FIRST, CREDIT]))
    [flow] = [int(value) for key, value in ids.items() if key[2] == told[3]]
    monkeypatch.setattr(balance_chain, "read_from_balances", lambda *_: {flow})
    trace(client, cid, ids[B, A, "100.03"])
    assert _range(client, cid, ids[B, A, "100.03"]) is None


def test_two_payments_of_one_moment_stand_as_their_balances_say(client, make_case):
    """Printed the other way round: the earlier balance belongs to the payment printed last."""
    first, second = (DAY + "10:00:00", C, "出", "20.01"), (DAY + "10:00:00", D, "出", "30.02")
    rows = [BEFORE, CREDIT, first, second, AFTER]
    cid, ids, _ = _case(client, make_case, _files("9.00", [BEFORE], [CREDIT, second, first, AFTER], rows=rows))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert _range(client, cid, anchor) == ("40.03", "50.03")
    assert [item["flow_id"] for item in _step(client, cid, anchor)["proof"]["allocations"]] == _step(client, cid, anchor)["row_ids"]


def _earlier(clock, opening, amount):
    [raw] = _files(opening, [row := (clock, E, "进", amount)], rows=[row])
    return raw


@pytest.mark.parametrize("opening,open_", [("9.00", False), ("8.50", True)], ids=["joins it", "does not"])
def test_a_ledger_that_begins_with_the_credit_is_bounded_by_the_credits_own_balance(client, make_case, opening, open_):
    """110.03 after a credit of 100.03: 10.00 was there before it, whatever had brought it in."""
    [raw] = _files("10.00", [SECOND, AFTER, FIRST, CREDIT], rows=_ROWS[1:])
    cid, ids, _ = _case(client, make_case, [raw])
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert _range(client, cid, anchor) == ("40.03", "50.03")
    _reopen()
    assert _range(client, cid, anchor) == ("40.03", "50.03")
    # A record turning up before it must lead to that balance, or one of the two is wrong or a row is missing.
    job = imported(client, cid, _earlier("2026-03-02 08:00:00", opening, "1.00"), "earlier.csv")["result"]
    assert _range(client, cid, anchor) == (None if open_ else ("40.03", "50.03"))
    client.delete(f"/api/batches/{job['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _range(client, cid, anchor) == ("40.03", "50.03")


def test_a_first_credit_at_the_time_of_the_next_record_begins_nothing(client, make_case):
    rows = [CREDIT, (CREDIT[0], C, "出", "20.01"), SECOND, AFTER]
    cid, ids, _ = _case(client, make_case, _files("10.00", [SECOND, AFTER, *rows[1::-1]], rows=rows))
    trace(client, cid, ids[B, A, "100.03"])
    assert _range(client, cid, ids[B, A, "100.03"]) is None


def test_a_first_credit_whose_way_the_balances_told_begins_nothing(client, make_case, monkeypatch):
    from app import balance_chain
    ways = balance_chain._written_ways
    cid, ids, _ = _case(client, make_case, _files("10.00", [SECOND, AFTER, FIRST, CREDIT], rows=_ROWS[1:]))
    anchor = ids[B, A, "100.03"]
    monkeypatch.setattr(balance_chain, "_written_ways", lambda case_id, flows: tuple(found - {int(anchor)} for found in ways(case_id, flows)))
    trace(client, cid, anchor)
    assert _range(client, cid, anchor) is None


@pytest.mark.parametrize("missing", _ROWS[-1:] + [(DAY + "10:30:00", E, "出", "7.00")], ids=["after", "between"])
def test_a_ledger_that_does_not_close_around_the_step_bounds_nothing(client, make_case, missing):
    rows = sorted({*_ROWS, missing})
    printed = [row for row in (SECOND, BEFORE, AFTER, FIRST, CREDIT) if row != missing]
    cid, ids, _ = _case(client, make_case, _files("9.00", printed, rows=rows))
    anchor = ids[B, A, "100.03"]
    assert trace(client, cid, anchor)["reason"] == "pending"
    assert _range(client, cid, anchor) is None


@pytest.mark.parametrize("rows,open_", [
    ([("10:30:00", "7.00", "CNY")], False),                                # alone it would have shown in the balances
    ([("10:30:00", "7.00", "CNY"), ("10:40:00", "7.00", "CNY")], True),    # out and back again
    ([("10:30:00", "7.00", "CNY"), ("10:40:00", "7.00", "USD")], False)])
def test_waiting_rows_open_it_only_where_they_could_cancel_out(client, make_case, rows, open_):
    cid, ids, _ = _case(client, make_case, _files("9.00", *_PRINTED["no order at all"]))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert _range(client, cid, anchor)
    waiting = imported(client, cid, _waiting(*((DAY + clock, *rest) for clock, *rest in rows)), "waiting.csv")["result"]
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [cid])[0]["n"] == len(rows)
    assert (_range(client, cid, anchor) is None) == open_
    client.delete(f"/api/batches/{waiting['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _range(client, cid, anchor)


@pytest.mark.parametrize("days,open_", [(("2026-06-01 ",), False), (("2026-06-01 ", "2026-06-10 "), True)], ids=["one", "out and back"])
def test_waiting_rows_count_until_the_next_record_however_late(client, make_case, days, open_):
    """The money left over may have gone out and come back long after the last payment, and before the next record."""
    late = ("2026-06-20 12:00:00", E, "进", "5.00")
    cid, ids, _ = _case(client, make_case, _files("9.00", [late, SECOND, BEFORE, FIRST, CREDIT], rows=[*_ROWS[:-1], late]))
    anchor = ids[B, A, "100.03"]
    imported(client, cid, _waiting(*((day + "10:00:00", "7.00", "CNY") for day in days)), "waiting.csv")
    trace(client, cid, anchor)
    assert _range(client, cid, anchor) == (None if open_ else ("40.03", "50.03"))


@pytest.mark.parametrize("change", ["changed", "missing"])
def test_a_waiting_row_counts_as_written_only_while_its_original_stands(client, make_case, change):
    cid, ids, _ = _case(client, make_case, _files("9.00", *_PRINTED["no order at all"]))
    anchor = ids[B, A, "100.03"]
    raw = _waiting((DAY + "10:30:00", "7.00", "CNY"))
    job = imported(client, cid, raw, "waiting.csv")["result"]
    path = db.DATA_DIR / "uploads" / (job["source_id"] + ".csv")
    if change == "changed":
        path.write_bytes(raw.replace(b"7.00", b"8.00"))
    else:
        path.rename(path.with_suffix(".missing"))
    trace(client, cid, anchor)
    assert _range(client, cid, anchor) is None


def test_another_ledger_that_knows_of_more_opens_it_and_the_loss_of_the_file_before_it_does_not(client, make_case):
    cid, ids, jobs = _case(client, make_case, _files("9.00", *_PRINTED["the record before it in another file"]))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert _range(client, cid, anchor)
    other = imported(client, cid, statement(E, (DAY + "10:30:00", A, "进", "2.00")), "other.csv")["result"]
    assert _range(client, cid, anchor) is None
    client.delete(f"/api/batches/{other['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _range(client, cid, anchor)
    # Without the record before it the ledger begins with the credit, whose own balance says what it found.
    client.delete(f"/api/batches/{jobs[0]['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _range(client, cid, anchor) == ("40.03", "50.03")


def _zoned(raw, *zones, heading="时区"):
    """The file with a column that states a time zone for each row."""
    return "".join(f"{line},{zone}\n" for line, zone in zip(raw.decode().splitlines(), [heading, *zones], strict=True)).encode()


@pytest.mark.parametrize("heading", [None, "时区", "时区代码", "交易地时区", "UTC Offset Hours", "TZ", "夏令时", "Offset Hours", "time_offset", "东8区", "交易时间+0800"])
def test_a_written_time_zone_nobody_reads_leaves_the_order_open(client, make_case, heading):
    """The two records of +10:00 came before 10:00 +08:00. By the written clocks the balances close all the same."""
    abroad = [(DAY + "11:30:00", E, "出", "20.00"), (DAY + "11:45:00", D, "进", "20.00")]
    rows = [(DAY + "08:00:00", E, "出", "1.00"), CREDIT, *abroad, (DAY + "10:00:00", C, "出", "60.00"),
            (DAY + "11:00:00", D, "进", "60.00"), (DAY + "13:00:00", E, "出", "3.00")]
    [raw] = _files("11.00", sorted(rows), rows=rows)
    if heading:
        raw = _zoned(raw, *("+10:00" if row in abroad else "+08:00" for row in sorted(rows)), heading=heading)
    head, *body = raw.decode().splitlines(keepends=True)
    cid, ids, _ = _case(client, make_case, [(head + body[0]).encode(), (head + "".join(body[1:])).encode()])
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert _range(client, cid, anchor) == (None if heading else ("50.00", "60.00"))


@pytest.mark.parametrize("heading,zone", [
    ("交易时间(UTC)", True), ("交易时间（GMT+8）", True), ("北京时间", True), ("Local Time", True), ("Time (HKT)", True), ("Timezone", True),
    ("時區", True), ("当地交易时间", True), ("交易时间(+08:00)", True), ("Offset", True), ("Offset(h)", True), ("time_offset", True), ("Transaction Offset", True),
    ("交易时间(+8:00)", True), ("交易时间(+8)", True), ("时间偏移", True), ("local_time", True), ("2026-05-19", False), ("交易时间+0800", True), ("Transaction Time -0500", True),
    ("时 区", True), ("时\u3000区", True), ("时\n区", True), ("时_区", True), ("交易时-区", True), ("U T C", True),
    ("交易时间[+0800]", True), ("Time Offset Amount", True), ("Offset ACST", True), ("交易时间+8", True), ("交易时间(北京)", True),
    ("收入(+)", False), ("余额(元)", False), ("收款人账号", False), ("Counterparty Name", False), ("Value Date", False),
    ("Offsetting Account", False), ("Payout Currency", False), ("out_count", False), ("Payout Channel", False), ("Timestamp U T C", True), ("Input Channel", False),
    ("UTCOffset", True), ("UTCOccurredAt", True), ("UTCOrderTime", True), ("UTCUpdateTime", True),
    ("交易时间", False), ("交易日期", False), ("Transaction Time", False), ("Posting Date", False), ("Latest Balance", False),
    ("Offset Account", False), ("对方账号", False)])
def test_a_heading_names_a_time_zone(heading, zone):
    from app.services.trace_group_evidence import names_a_zone
    assert names_a_zone(heading) is zone


@pytest.mark.parametrize("heading", [None, "时区", "时 区", "Offset Hours", "交易时间+0800", "夏令时"])
def test_one_file_that_states_a_time_zone_does_not_order_its_records(client, make_case, heading):
    """All of the account in one file, printed in the order of its written clocks: the zones say another order."""
    [raw] = _files("9.00", _ROWS)
    if heading:
        raw = _zoned(raw, "+08:00", "+08:00", "+10:00", "+08:00", "+08:00", heading=heading)
    cid, ids, _ = _case(client, make_case, [raw])
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert _range(client, cid, anchor) == (None if heading else ("40.03", "50.03"))


_PAID = [(DAY + "10:00:00", C, "出", "100.03")], [(DAY + "10:00:00", C, "出", "60.01"), (DAY + "10:30:00", D, "出", "40.02")]


@pytest.mark.parametrize("paid", _PAID, ids=["one", "run"])
@pytest.mark.parametrize("heading", [None, "时区", "时 区", "Offset Hours", "夏令时"])
def test_an_equal_amount_is_no_destination_by_clocks_of_unread_zones(client, make_case, paid, heading):
    """10:00 +10:00 came before 09:00 +08:00. No balance is printed."""
    raw = statement(A, CREDIT, *paid)
    if heading:
        raw = _zoned(raw, "+08:00", *["+10:00"] * len(paid), heading=heading)
    cid, ids, _ = _case(client, make_case, [raw])
    anchor, last = ids[B, A, "100.03"], ids[A, paid[-1][1], paid[-1][3]]
    trace(client, cid, anchor)
    # Read, it is the one equal sum; with no balance it stays open.
    assert (_step(client, cid, anchor)["rule"] == "equal_sum_alone") is (not heading)
    if len(paid) == 1:
        trace(client, cid, last, "source")
        [step] = [step for step in review(client, cid, last)["review"]["trace_steps"] if step["direction"] == "source"]
        assert (step["rule"] == "equal_sum_alone") is (not heading)


@pytest.mark.parametrize("again", [False, True], ids=["new record", "record already there"])
def test_a_file_that_states_zones_decides_the_step_again_wherever_its_records_lie(client, make_case, again):
    late = ("2026-08-19 08:00:00", E, "进", "1.00")
    cid, ids, _ = _case(client, make_case, [closed(A, CREDIT, *_PAID[0], AFTER, *[late] * again)])
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    before = _drawn(client, cid, anchor)
    assert before[0] == "proven"
    far = _zoned(statement(A, late), "+10:00")
    job = imported(client, cid, far, "far.csv")["result"]
    assert _drawn(client, cid, anchor)[0] == "pending" and graph(client, cid)["trace_pending"]
    client.delete(f"/api/batches/{job['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _drawn(client, cid, anchor) == before


def _two_ended(payer, payee, clock, zone=None):
    head, row = "交易时间,付款账号,收款账号,交易金额,币种", f"{DAY}{clock},{payer},{payee},100.03,CNY"
    return f"{head},时区\n{row},{zone}\n".encode() if zone else f"{head}\n{row}\n".encode()


@pytest.mark.parametrize("zone", [None, "+10:00"])
@pytest.mark.parametrize("files", [
    lambda zone: [_two_ended(B, A, "09:00:00"), _two_ended(A, C, "10:00:00", zone)],
    # The other ledger's payment came at 11:30 +08:00, inside the window.
    lambda zone: [statement(A, CREDIT, *_PAID[0], AFTER), _zoned(statement(E, (DAY + "13:30:00", A, "进", "100.03")), zone)
                  if zone else statement(E, (DAY + "13:30:00", A, "进", "100.03"))],
], ids=["no own side", "another ledger"])
def test_every_file_with_a_record_of_the_account_counts(client, make_case, files, zone):
    cid = make_case("SYN unread zones elsewhere")
    for number, raw in enumerate(files(zone)):
        imported(client, cid, raw, f"part{number}.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert (_step(client, cid, anchor)["rule"] == "equal_sum_alone") is (not zone)


def test_a_package_with_an_attachment_traces_and_comes_and_goes(client, make_case):
    """An attachment has no columns to read a zone from."""
    def packed(*rows):
        with zipfile.ZipFile(raw := io.BytesIO(), "w") as archive:
            archive.writestr("流水.csv", closed(A, *rows))
            archive.writestr("说明.jpg", b"\xff\xd8synthetic")
        return raw.getvalue()
    cid = make_case("SYN attachment")
    imported(client, cid, packed(CREDIT, *_PAID[0], AFTER), "near.zip")
    assert any("columns" not in doc for row in db.q_raw("""select json_extract(result_json,'$.table_summary.documents') documents
        from import_sessions where case_id=?""", [cid]) for doc in json.loads(row["documents"]))
    [own] = db.q_raw("select distinct self_account from effective_flows where case_id=?", [cid])
    client.post("/api/main-accounts", json={"case_id": cid, "account": own["self_account"]}).raise_for_status()
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    before = _drawn(client, cid, anchor)
    assert before[0] == "proven"
    job = imported(client, cid, packed(("2026-08-19 08:00:00", E, "进", "1.00")), "far.zip")["result"]
    assert _drawn(client, cid, anchor) == before
    client.delete(f"/api/batches/{job['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _drawn(client, cid, anchor) == before


def _drawn(client, cid, anchor):
    step, canvas = _step(client, cid, anchor), graph(client, cid)
    return (step["status"], step.get("proof"), step.get("row_ids"), sorted(canvas["tracked_ids"]),
            sorted((dot["anchor_id"], dot["direction"], dot["reason"]) for dot in canvas["trace_pending"]))


_EVENING = [(DAY + "20:00:00", B, "进", "100.03"), (DAY + "22:00:00", C, "出", "60.00"), (DAY + "23:00:00", D, "进", "60.00")]
_NIGHT = [("2026-05-20 01:00:00", C, "出", "60.00"), ("2026-05-20 02:00:00", D, "进", "60.00")]
_TWINS = [(DAY + "08:00:00", E, "进", "60.00"), (DAY + "08:00:00", D, "出", "60.00")]


@pytest.mark.parametrize("opening,files,later", [
    ("10.00", [[(DAY + "08:00:00", E, "出", "10.00")], _EVENING], _NIGHT),
    ("10.00", [[(DAY + "08:00:00", E, "出", "1.00")], _EVENING], _NIGHT),
    ("9.00", [_TWINS[1:], [AFTER, (DAY + "10:00:00", C, "出", "60.00"), CREDIT, _TWINS[0]]], [("2026-05-01 08:00:00", E, "进", "1.00")]),
], ids=["drawn", "bounded", "a record weeks before"])
def test_a_record_far_from_the_step_decides_it_again(client, make_case, opening, files, later):
    """The balances of the whole ledger answer: what the canvas shows after every import and withdrawal is what
    deciding the whole case again shows."""
    from app.services import tracing
    # Of the two of one moment the receipt came first.
    rows = sorted([row for part in (*files, later) for row in part], key=lambda row: (row[0], row in _TWINS[1:]))
    cid, ids, _ = _case(client, make_case, _files(opening, *files, rows=rows))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    before = _drawn(client, cid, anchor)
    [raw] = _files(opening, later, rows=rows)
    job = imported(client, cid, raw, "later.csv")["result"]
    after = _drawn(client, cid, anchor)
    tracing.rederive(cid, {A})
    assert _drawn(client, cid, anchor) == after != before
    client.delete(f"/api/batches/{job['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _drawn(client, cid, anchor) == before


_UNDONE = (DAY + "10:30:00", C, "出", "-20.01")


def _reversed(raw):
    """The row of a negative payment states that it undoes the one before it."""
    return "".join(line.replace("转账", "冲正") if ",-20.01," in line else line for line in raw.decode().splitlines(keepends=True)).encode()


@pytest.mark.parametrize("opening,before", [("9.00", BEFORE), ("1.00", EMPTIED)], ids=["money before it", "empty before it"])
def test_a_reversal_that_posts_nothing_leaves_the_step_open(client, make_case, opening, before):
    rows = [before, CREDIT, FIRST, _UNDONE, SECOND, AFTER]
    head, *body = _reversed(next(_files(opening, rows, rows=rows))).decode().splitlines(keepends=True)
    cid, ids, _ = _case(client, make_case, [(head + body[0]).encode(), (head + "".join(body[1:])).encode()])
    assert db.q_raw("select count(*) n from import_records where case_id=? and reason_code='reversal_pair'", [cid])[0]["n"] == 2
    anchor = ids[B, A, "100.03"]
    assert trace(client, cid, anchor)["reason"] == "pending"
    assert _range(client, cid, anchor) is None


# A written clock may be of any zone, so two days on either side count as during it.
@pytest.mark.parametrize("day,open_", [("2026-05-19 ", True), ("2026-05-16 ", False)], ids=["during the step", "three days before"])
def test_a_reversal_printed_in_a_later_file_opens_the_step_it_falls_in(client, make_case, day, open_):
    cid, ids, _ = _case(client, make_case, _files("9.00", *_PRINTED["no order at all"]))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    bounds = _range(client, cid, anchor)
    pair = [("2026-04-01 09:00:00", E, "进", "9.00"), (day + "10:00:00", E, "出", "20.01"), (day + "10:30:00", E, "出", "-20.01")]
    job = imported(client, cid, _reversed(next(_files("0.00", pair, rows=pair))), "pair.csv")["result"]
    assert db.q_raw("select count(*) n from import_records where case_id=? and reason_code='reversal_pair'", [cid])[0]["n"] == 2
    assert _range(client, cid, anchor) == (None if open_ else bounds) and bounds
    client.delete(f"/api/batches/{job['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _range(client, cid, anchor) == bounds


def _pair(*clocks, of=A):
    """A file of nothing but one receipt long before, a payment and the row that states its reversal."""
    rows = [("2026-04-01 09:00:00", E, "进", "9.00"), *((DAY + clock, E, "出", amount) for clock, amount in zip(clocks, ("20.01", "-20.01")))]
    return _reversed(next(_files("0.00", rows, rows=rows))).replace(A.encode(), of.encode())


def _at_plus_eight(raw):
    return raw.replace(b"2026-05-19 ", b"2026-05-19T").replace(b":00,", b":00+08:00,")


def _without_currency(raw):
    return raw.replace(",交易币种".encode(), b"").replace(b",CNY,", b",")


@pytest.mark.parametrize("ledger,pair,open_", [
    (None, lambda: _zoned(_pair("12:30:00", "12:45:00"), "+10:00", "+10:00", "+10:00"), True),
    (_at_plus_eight, lambda: _pair("02:30:00", "02:45:00"), True),
    (None, lambda: _pair("10:30:00", "10:45:00", of="6222 0000 1000 0001"), True),
    (None, lambda: _pair("10:30:00", "10:45:00", of="6222 0000 1000 0001").replace("甲".encode(), "另一写法".encode()), True),
    (None, lambda: _pair("10:30:00", "10:45:00", of="6.22200001E+15").replace("甲".encode(), "另一写法".encode()), True),
    # Two days on either side: 22:00 of the next day.
    (None, lambda: _pair("22:00:00", "22:15:00").replace(DAY.encode(), b"2026-05-20 "), True),
    (lambda raw: raw.replace(b",CNY,", b",USD,"), lambda: _without_currency(_pair("10:30:00", "10:45:00")), True),
    (None, lambda: _pair("10:30:00", "10:45:00", of=D), False),
    (None, lambda: _pair("10:30:00", "10:45:00").replace(b",CNY,", b",USD,"), False),
], ids=["in another zone", "a ledger of written offsets", "the account spelled apart", "spelled apart under another name", "written in part", "on the next day", "no currency written", "of another account",
        "of another currency"])
@pytest.mark.parametrize("opening,before", [("9.00", BEFORE), ("1.00", EMPTIED)], ids=["bounded", "drawn"])
def test_a_reversal_counts_wherever_it_may_be_the_accounts(client, make_case, ledger, pair, open_, opening, before):
    files = _files(opening, [before], [CREDIT, FIRST, SECOND, AFTER], rows=[before, *_ROWS[1:]])
    cid, ids, _ = _case(client, make_case, map(ledger, files) if ledger else files)
    anchor = ids[B, A, "100.03"]
    paid = sorted(trace(client, cid, anchor)["picked_ids"])
    assert paid == ([] if before is BEFORE else sorted([ids[A, C, "20.01"], ids[A, D, "30.02"]]))
    job = imported(client, cid, pair(), "pair.csv")["result"]
    assert db.q_raw("select count(*) n from import_records where case_id=? and reason_code='reversal_pair'", [cid])[0]["n"] == 2
    step = _step(client, cid, anchor)
    assert ("proof" in step) is not open_ and bool(graph(client, cid)["trace_pending"]) is open_
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), *(map(int, paid) if not open_ else ())}
    client.delete(f"/api/batches/{job['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _step(client, cid, anchor)["proof"]


def _ordered(*numbers):
    """Each row states its number in the source's own posting order."""
    def write(raw):
        head, *body = raw.decode().splitlines()
        lines = [head + ",本方开户银行,对方开户银行,记账顺序号,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号"]
        lines += [f"{line},Synthetic bank,Synthetic bank,{number},SYN-I,SYN-C,SYN-S,SYN-{number}-{place}"
                  for place, (line, number) in enumerate(zip(body, numbers, strict=True))]
        return ("\n".join(lines) + "\n").encode()
    return write


@pytest.mark.parametrize("write,open_", [
    (lambda raw: raw, False),
    # The rows are printed as: the first payment, the record before, the one after, the second payment, the credit.
    (_ordered(3, 1, 5, 4, 2), False), (_ordered(2, 1, 5, 4, 3), True), (_ordered(2, 1, 5, 4, 2), True),
    (lambda raw: raw.replace(b"5.00,CNY,", b"5.00,,"), False),  # A blank currency is RMB (the user's rule).
    (lambda raw: raw.replace("余额".encode(), "可用余额".encode()), True),
], ids=["as printed", "numbered as they stand", "numbered another way", "numbered alike", "a currency not written", "an available balance"])
def test_what_the_file_says_against_its_balances_leaves_the_step_open(client, make_case, write, open_):
    [raw] = _files("9.00", [FIRST, BEFORE, AFTER, SECOND, CREDIT])
    cid, ids, _ = _case(client, make_case, [write(raw)])
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert _range(client, cid, anchor) == (None if open_ else ("40.03", "50.03"))


def test_money_received_below_nothing_leaves_the_step_open(client, make_case):
    """The record before the credit ends an overdraft: such a balance is not taken for what the account holds."""
    cid, ids, _ = _case(client, make_case, _files("-1.00", *_PRINTED["no order at all"]))
    anchor = ids[B, A, "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == [] and _range(client, cid, anchor) is None
