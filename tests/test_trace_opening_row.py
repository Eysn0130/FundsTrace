"""A receipt that is the first row of its book: its printed balance less its amount is what the account held before it."""
import pytest

from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace


def _printed(balances, *rows):
    """A's book with these printed balances, written as they are."""
    return "".join(f"{line},{value}\n" for line, value in
                   zip(statement(A, *rows).decode().splitlines(), ["余额", *balances], strict=True)).encode()


RECEIPT = ("2026-05-01 09:00:00", B, "进", "100.00")
EQUAL = ("2026-05-01 10:00:00", D, "出", "100.00")


def _traced(client, make_case, content, *, more=()):
    cid = make_case("SYN opening row")
    imported(client, cid, content, "a.csv")
    for number, other in enumerate(more):
        imported(client, cid, other, f"more{number}.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    found = trace(client, cid, ids[B, A, "100.00"])["decision"]
    dots = [dot["reason"] for dot in graph(client, cid)["trace_pending"]]
    drawn = set(map(int, graph(client, cid)["tracked_ids"])) - {int(ids[B, A, "100.00"])}
    return found, dots, drawn, ids


@pytest.mark.parametrize("balances,rows,drawn,dots", [
    # Nothing was there before: the payment is all of the receipt.
    (["100.00", "0.00"], [RECEIPT, EQUAL], [(A, D, "100.00")], []),
    # 150.00 was there and could have paid it: a range, no line and no dot.
    (["250.00", "150.00"], [RECEIPT, EQUAL], [], []),
    # 20.00 was there: at least 80.00 of the payment is the receipt's.
    (["120.00", "20.00"], [RECEIPT, EQUAL], [], []),
    # Two payments: 90.00 with 20.00 of older money, then 10.00.
    (["120.00", "30.00", "20.00"], [RECEIPT, ("2026-05-01 10:00:00", D, "出", "90.00"), ("2026-05-01 11:00:00", C, "出", "10.00")],
     [], []),
    # The book was 50.00 below zero before the receipt: left open.
    (["50.00", "-50.00"], [RECEIPT, EQUAL], [], ["equal_sum_alone"]),
    # The printed balance after the payment does not follow from the rows.
    (["250.00", "151.00"], [RECEIPT, EQUAL], [], ["equal_sum_alone"]),
], ids=["whole", "covered", "part", "two_payments", "below_zero", "broken"])
def test_the_first_row_states_what_was_there_before_it(client, make_case, balances, rows, drawn, dots):
    _, shown, lines, ids = _traced(client, make_case, _printed(balances, *rows))
    assert (lines, shown) == ({int(ids[key]) for key in drawn}, dots)


def test_a_first_row_whose_order_in_its_day_is_open_states_nothing(client, make_case):
    """Days only: which of the two rows stands first is not written."""
    rows = [("2026-05-01", B, "进", "100.00"), ("2026-05-01", D, "出", "100.00")]
    _, dots, lines, _ = _traced(client, make_case, _printed(["250.00", "150.00"], *rows))
    assert not lines and dots


def test_an_earlier_row_of_another_file_takes_the_opening_away(client, make_case):
    """The receipt opens its file and not its book. What joins the two files is not shown here."""
    earlier = _printed(["70.00"], ("2026-04-01 09:00:00", E, "进", "70.00"))
    _, dots, lines, _ = _traced(client, make_case, _printed(["100.00", "0.00"], RECEIPT, EQUAL), more=[earlier])
    assert not lines and dots == ["equal_sum_alone"]


def test_an_earlier_file_that_comes_later_decides_the_step_again(client, make_case):
    """Proven as the first row of the book; then a file with a row two months earlier arrives."""
    from test_trace_refresh import settled
    cid = make_case("SYN opening row, later")
    imported(client, cid, _printed(["100.00", "0.00"], RECEIPT, EQUAL), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, paid = int(ids[B, A, "100.00"]), int(ids[A, D, "100.00"])

    def shown():
        settled(client, cid)
        state = graph(client, cid)
        return set(map(int, state["tracked_ids"])), [dot["reason"] for dot in state["trace_pending"]]
    trace(client, cid, anchor)
    assert shown() == ({anchor, paid}, [])
    imported(client, cid, _printed(["70.00"], ("2026-03-01 09:00:00", E, "进", "70.00")), "earlier.csv")
    assert shown() == ({anchor}, ["equal_sum_alone"])


@pytest.mark.parametrize("balances,dots", [
    # The receipt opens the book and the debit ends it: all of the receipt was still there when 0.21 came and until the debit.
    (["100.00", "100.21", "0.00"], []),
    # The debit's balance does not follow: a row may be missing before it.
    (["100.00", "100.21", "1.00"], ["window_empty"]),
], ids=["closed", "broken"])
def test_a_small_credit_before_the_payment_that_ends_the_book(client, make_case, balances, dots):
    rows = [RECEIPT, ("2026-05-01 10:00:00", E, "进", "0.21"), ("2026-05-01 11:00:00", D, "出", "100.21")]
    found, shown, lines, _ = _traced(client, make_case, _printed(balances, *rows))
    assert (lines, shown) == (set(), dots)
    if not dots:
        assert found["rule"] == "retained_until"
