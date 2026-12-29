"""Tracing across files.

Synthetic: account A holds nothing, receives 100.00 and pays 100.00. Every balance runs on, across the files too."""
import pytest

from test_proven_destinations import A, B, D, E, closed, facts, imported, rows_by, trace
from test_trace_retained_balance import _dated_book

CAME, PAID = ("2026-05-25 09:00:00", B, "进", "100.00"), ("2026-05-25 10:00:00", D, "出", "100.00")
# The same book with an opening record and its printed balances.
BEFORE = ("2026-05-25 07:00:00", E, "进", "3.00", "3.00"), ("2026-05-25 08:00:00", E, "出", "3.00", "0.00")
IN, OUT = (*CAME, "100.00"), (*PAID, "0.00")
LATER = ("2026-05-25 12:00:00", E, "进", "5.00", "5.00"), ("2026-05-25 13:00:00", E, "进", "6.00", "11.00")


def cut(book, numbers):
    """(file with the rows of these numbers, file with the others) of one book."""
    head, *rows = book.splitlines(keepends=True)
    return tuple(head + b"".join(row for number, row in enumerate(rows) if (number in numbers) == wanted)
                 for wanted in (True, False))


@pytest.mark.parametrize("rows, second, rule", [
    ((*BEFORE, IN, OUT, LATER[0]), {3, 4}, "verified_balance_route"),            # the later file goes on after the payment
    ((*BEFORE, IN, OUT, *LATER), {3, 4, 5}, "verified_balance_route"),           # and further
    ((*BEFORE, IN, OUT, *LATER), {3, 4}, "verified_balance_route"),              # the earlier file has a row after the later one's
    # A row is missing where the files meet: 40.00 left, and what became of the receipt is not known.
    ((*BEFORE, IN, (*PAID[:3], "60.00", "0.00"), LATER[0]), {3, 4}, None),
    # The later file goes on from another balance.
    ((*BEFORE, IN, (*PAID, "50.00"), ("2026-05-25 12:00:00", E, "进", "5.00", "55.00")), {3, 4}, None),
])
def test_a_payment_in_the_next_file_of_the_book_is_proved_by_the_balances(client, make_case, rows, second, rule):
    cid = make_case("SYN next file")
    following, first = cut(_dated_book(*rows), second)
    imported(client, cid, first, "first.csv")
    imported(client, cid, following, "next.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    detail = trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    if rule:
        assert detail["decision"] == {"status": "proven", "rule": rule}
    else:
        assert detail["decision"]["status"] == "pending" and detail["picked_ids"] == []


def test_the_dot_stays_when_the_file_with_the_payment_also_held_the_receipt(client, make_case):
    cid = make_case("SYN overlapping exports")
    imported(client, cid, closed(A, CAME), "first.csv")
    batch = imported(client, cid, closed(A, CAME, PAID), "longer.csv")["result"]["batch_id"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert facts(client, cid) == ([(B, A, "100.00")], [((B, A, "100.00"), "destination_withdrawn")])
