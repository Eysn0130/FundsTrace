"""Shares proved by the balances of the account's whole ledger where no file prints its postings one after another.
Every expected share is worked by hand from the synthetic rows."""
from decimal import Decimal

import pytest

from app import db
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace
from test_trace_retained_balance import _waiting
from test_trace_review import review
from test_trace_route import _reopen, model_path  # noqa: F401

DAY = "2026-05-19 "
BEFORE, CREDIT, FIRST, SECOND, AFTER = _ROWS = [
    (DAY + "08:00:00", E, "进", "1.00"), (DAY + "09:00:00", B, "进", "100.03"), (DAY + "10:00:00", C, "出", "20.01"),
    (DAY + "11:00:00", D, "出", "30.02"), (DAY + "12:00:00", E, "进", "5.00")]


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
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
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
    cid, ids, _ = _case(client, make_case, _files("-1.00", *printed))
    anchor, paid = ids[B, A, "100.03"], [ids[A, C, "20.01"], ids[A, D, "30.02"]]
    assert sorted(trace(client, cid, anchor)["picked_ids"]) == sorted(paid)
    step = _step(client, cid, anchor)
    assert (step["status"], step["rule"], step["proof"]["certain"]) == ("proven", "verified_balance_route", "50.03")
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), *map(int, paid)} and not graph(client, cid)["trace_pending"]


def test_two_payments_of_one_moment_stand_as_their_balances_say(client, make_case):
    """Printed the other way round: the earlier balance belongs to the payment printed last."""
    first, second = (DAY + "10:00:00", C, "出", "20.01"), (DAY + "10:00:00", D, "出", "30.02")
    rows = [BEFORE, CREDIT, first, second, AFTER]
    cid, ids, _ = _case(client, make_case, _files("9.00", [BEFORE], [CREDIT, second, first, AFTER], rows=rows))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert _range(client, cid, anchor) == ("40.03", "50.03")
    assert [item["flow_id"] for item in _step(client, cid, anchor)["proof"]["allocations"]] == _step(client, cid, anchor)["row_ids"]


@pytest.mark.parametrize("missing", _ROWS[:1] + _ROWS[-1:] + [(DAY + "10:30:00", E, "出", "7.00")], ids=["before", "after", "between"])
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


def test_another_ledger_that_knows_of_more_opens_it_and_so_does_the_loss_of_a_file(client, make_case):
    cid, ids, jobs = _case(client, make_case, _files("9.00", *_PRINTED["the record before it in another file"]))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert _range(client, cid, anchor)
    other = imported(client, cid, statement(E, (DAY + "10:30:00", A, "进", "2.00")), "other.csv")["result"]
    assert _range(client, cid, anchor) is None
    client.delete(f"/api/batches/{other['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _range(client, cid, anchor)
    client.delete(f"/api/batches/{jobs[0]['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _range(client, cid, anchor) is None
