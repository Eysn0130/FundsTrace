"""One reading of a whole ledger answers for each row what asking all of it again answers."""
from datetime import datetime, timedelta
from decimal import localcontext
import random
import time

import pytest

from app import source_ledger
from app.money import money_decimal


def asked_again(target, group, *, unlocated=False):
    """The plain definition: every row of the ledger is looked at for every question."""
    e = target["evidence"]
    row = e["row"]
    result = {"status": "unknown", "difference": None, "before": None, "after": row["balance"],
              "basis": None, "reason": None, "source_id": target["source_id"], "previous_source_row": None}
    if e["direction"] == "unknown":
        return {**result, "reason": "direction_unknown"}
    if not source_ledger._book_currency(e):
        return {**result, "reason": "currency_unknown"}
    if row["balance"] is None:
        return {**result, "reason": "balance_missing"}
    if e["balance_before"] is not None:
        with localcontext() as context:
            context.prec = 50
            delta = money_decimal(row["balance"]) - money_decimal(e["balance_before"])
        return {**result, "status": "observed", "difference": format(delta, ".2f"),
                "before": e["balance_before"], "basis": "same_entry_source_balances"}
    if unlocated or any(item["evidence"]["kind"] == "context" for item in group):
        return {**result, "reason": "unlocated_source_record"}
    if not row["trade_time"] or any(not item["evidence"]["row"]["trade_time"] for item in group):
        return {**result, "reason": "unlocated_source_record"}
    if len({bool(item["evidence"]["row"]["trade_time_utc"]) for item in group}) != 1:
        return {**result, "reason": "time_basis_incomparable"}

    def clock(item):
        source = item["evidence"]["row"]
        return datetime.fromisoformat(source["trade_time_utc"] or source["trade_time"])

    stamp = clock(target)
    if (sum(clock(item) == stamp for item in group) != 1
            or any(item.get("bound_clock") and clock(item).date() == stamp.date() for item in group)):
        return {**result, "reason": "posting_order_unknown"}
    earlier = [item for item in group if clock(item) < stamp]
    if not earlier:
        return {**result, "reason": "no_preceding_source_balance"}
    latest = max(map(clock, earlier))
    previous = [item for item in earlier if clock(item) == latest]
    if len(previous) != 1 or any(item.get("bound_clock") and clock(item) < latest and clock(item).date() == latest.date()
                                 for item in group):
        return {**result, "reason": "posting_order_unknown"}
    before = previous[0]["evidence"]["row"]["balance"]
    if before is None:
        return {**result, "reason": "preceding_balance_missing"}
    with localcontext() as context:
        context.prec = 50
        delta = money_decimal(row["balance"]) - money_decimal(before)
    return {**result, "status": "observed", "difference": format(delta, ".2f"), "before": before,
            "basis": "unique_preceding_source_time", "previous_source_row": previous[0]["source_row"]}


def record(number, stamp, balance, *, utc=False, kind="financial", bound=False, direction="in", currency="CNY", spelled=" ", before=None, settled=None):
    text = None if stamp is None else stamp.isoformat(spelled)
    return {"source_id": "s", "member_path": "m.csv", "source_row": number, "bound_clock": bound, "evidence": {
        **({} if settled is None else {"currency": settled}),
        "kind": kind, "direction": direction, "source_currency": currency, "balance_before": before, "header_scope": "1", "own_card": "",
        "row": {"balance": balance, "trade_time": text, "trade_time_utc": text if utc else None, "self_account": "6222"}}}


@pytest.mark.parametrize("seed", range(6))
def test_every_row_is_answered_as_by_asking_the_whole_ledger(seed):
    chance, start, reasons = random.Random(seed), datetime(2026, 1, 1, 23, 50), set()
    for _ in range(700):
        odd, rows = chance.random(), []
        for number in range(chance.randint(1, 9)):
            stamp = start + timedelta(minutes=5 * chance.randint(0, 9), days=chance.choice((0, 0, 1)))
            rows.append(record(
                number + 2 - (number > 2 and chance.random() < .1), None if odd < .03 and number == 1 else stamp, chance.choice((None, *(["100.00", "250.10", "-3.05"] * 3))),
                utc=odd > .97 and number == 1, kind="context" if .03 < odd < .06 and number == 1 else "financial",
                bound=.1 < odd < .4 and chance.random() < .25, direction=chance.choice(("in", "out", "in", "unknown")),
                currency=chance.choice(("CNY",) * 9 + ("",)), spelled=chance.choice((" ", "T")),
                before=chance.choice((None,) * 9 + ("90.00",)), settled=chance.choice((None, None, None, "CNY", ""))))
        book = source_ledger.Book(rows)
        for row in rows:
            copy, unlocated = {**row}, chance.random() < .03
            expected = asked_again(row, rows, unlocated=unlocated)
            reasons.add(expected["reason"])
            assert source_ledger._balance_change(copy, book, unlocated=unlocated) == expected
            assert source_ledger._balance_change(copy, rows, unlocated=unlocated) == expected
            if expected["previous_source_row"] is not None:
                assert book.at(expected["previous_source_row"]) is next(
                    item for item in rows if item["source_row"] == expected["previous_source_row"])
    assert reasons == {None, "direction_unknown", "currency_unknown", "balance_missing", "unlocated_source_record",
                       "time_basis_incomparable", "posting_order_unknown", "no_preceding_source_balance", "preceding_balance_missing"}


def test_the_time_for_a_ledger_grows_with_its_rows_not_their_square():
    start = datetime(2026, 1, 1)
    rows = [record(number + 2, start + timedelta(seconds=number), "1.00") for number in range(20_000)]
    book, begun = source_ledger.Book(rows), time.process_time()
    found = [source_ledger._balance_change(row, book)["previous_source_row"] for row in rows]
    assert found == [None, *range(2, 20_001)]
    # Asked again for each row, this takes minutes.
    assert time.process_time() - begun < 30
