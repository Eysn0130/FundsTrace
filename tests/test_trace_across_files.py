"""Two known faults of tracing across files, each written as it should be. Strict: whoever corrects one removes its mark.

Synthetic: account A holds nothing, receives 100.00 and pays 100.00. Every balance runs on, across the files too."""
import pytest

from test_proven_destinations import A, B, D, E, closed, facts, imported, rows_by, trace

CAME, PAID = ("2026-05-25 09:00:00", B, "进", "100.00"), ("2026-05-25 10:00:00", D, "出", "100.00")
LATER = (("2026-05-25 12:00:00", E, "进", "5.00"), ("2026-05-25 13:00:00", E, "进", "6.00"))


def cut(book, numbers):
    """(file with the rows of these numbers, file with the others) of one book."""
    head, *rows = book.splitlines(keepends=True)
    return tuple(head + b"".join(row for number, row in enumerate(rows) if (number in numbers) == wanted)
                 for wanted in (True, False))


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="balances that run on from one file of a book to the next prove nothing yet")
@pytest.mark.parametrize("rows, second", [
    ((CAME, PAID, LATER[0]), {2, 3}),            # the later file goes on after the payment
    ((CAME, PAID, *LATER), {2, 3, 4}),           # and further
    ((CAME, PAID, *LATER), {2, 3}),              # the earlier file has a row after the later one's
])
def test_a_payment_in_the_next_file_of_the_book_is_proved_by_the_balances(client, make_case, rows, second):
    cid = make_case("SYN next file")
    following, first = cut(closed(A, *rows), second)
    imported(client, cid, first, "first.csv")
    imported(client, cid, following, "next.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    detail = trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert detail["decision"] == {"status": "proven", "rule": "exact_amount"}


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="a second pass of the same withdrawal decides the step again and takes the dot off")
def test_the_dot_stays_when_the_file_with_the_payment_also_held_the_receipt(client, make_case):
    cid = make_case("SYN overlapping exports")
    imported(client, cid, closed(A, CAME), "first.csv")
    batch = imported(client, cid, closed(A, CAME, PAID), "longer.csv")["result"]["batch_id"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert facts(client, cid) == ([(B, A, "100.00")], [((B, A, "100.00"), "destination_withdrawn")])
