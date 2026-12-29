"""One payment printed with the day or the minute alone, and once with its full time (ruling of 2026-12-26).

Whether the two rows are one payment is not proved; that nobody asked was the fault: each counts, and is asked.
"""
import pytest

from app import db
from test_posting_prints import HEAD, asked, carried, counted, ledger, load, without

NUMBER, BALANCE = "交易流水号", "交易后余额"


def cut(rows, length):
    return [[cell[:length] if name == "交易时间" else cell for name, cell in zip(HEAD, row)] for row in rows]


def book(client, case, files, carrier="csv"):
    for upload in carried(carrier, [(HEAD, rows) for rows in files]):
        assert load(client, case, upload)["table_summary"]["unresolved"] == 0
    return counted(client, case)[0], asked(client, case)


@pytest.mark.parametrize("blank", [(), (NUMBER,), (BALANCE,), (NUMBER, BALANCE)], ids=["both", "no number", "no balance", "neither"])
@pytest.mark.parametrize("length", [10, 16], ids=["day", "minute"])
def test_a_payment_listed_with_and_without_its_time_is_asked(client, make_case, length, blank):
    rows = without(ledger(3), *blank)
    found = [book(client, make_case(f"SYN {turn}"), [listed]) for turn, listed in enumerate((
        rows + cut(rows, length), cut(rows, length) + rows))]
    assert found == [(6, 3)] * 2


@pytest.mark.parametrize("blank", [(), (NUMBER, BALANCE)], ids=["both", "neither"])
@pytest.mark.parametrize("carrier", ["csv", "zip"])
def test_a_minute_beside_the_second_of_another_file_is_asked(client, make_case, carrier, blank):
    rows = without(ledger(3), *blank)
    found = [book(client, make_case(f"SYN {turn}"), files, carrier) for turn, files in enumerate((
        [rows, cut(rows, 16)], [cut(rows, 16), rows]))]
    assert found == [(6, 3)] * 2


@pytest.mark.parametrize("change", [{NUMBER: "815000733100000968"}, {BALANCE: "7777.00"}, {"对方账号": "6222000088880", NUMBER: "", BALANCE: ""}],
                         ids=["number", "balance", "counterparty"])
def test_what_tells_two_payments_apart_asks_nothing(client, make_case, change):
    row = ledger(1, **{NUMBER: "815000412700000353"})[0]
    if BALANCE in change and NUMBER in change:
        row = without([row], NUMBER, BALANCE)[0]
    other = [change.get(name, cell) for name, cell in zip(HEAD, row)]
    assert book(client, make_case(), [[row, *cut([other], 10)]]) == (2, 0)


def test_a_short_number_beside_another_does_not_tell_two_payments_apart(client, make_case):
    """A counter says nothing, neither for one payment nor for two (ruling of 2026-12-29); beside one balance it is asked."""
    row = ledger(1, **{NUMBER: "815000412700000353"})[0]
    other = ["17" if name == NUMBER else cell for name, cell in zip(HEAD, row)]
    assert book(client, make_case(), [[row, *cut([other], 10)]]) == (2, 1)


def test_each_row_is_asked_beside_one_other(client, make_case):
    """Two payments of one amount to one party on a day, both listed again by the day: two questions, not four."""
    rows = without(ledger(1), NUMBER, BALANCE)
    later = [[cell.replace("10:00:07", "15:30:09") for cell in rows[0]]]
    assert book(client, make_case(), [[*rows, *later, *cut(rows, 10)]]) == (3, 1)


@pytest.mark.parametrize("blank", [(BALANCE,), (NUMBER, BALANCE), (NUMBER, BALANCE, "对方账号")], ids=["one number", "neither", "a name alone"])
def test_a_day_beside_the_time_of_another_file_is_asked(client, make_case, blank):
    """Without a balance nothing between two files says that the day and the time are one payment, nor that they are two."""
    rows = without(ledger(3), *blank)
    found = [book(client, make_case(f"SYN {turn}"), files) for turn, files in enumerate((
        [rows, cut(rows, 10)], [cut(rows, 10), rows]))]
    assert found == [(6, 3)] * 2


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 0, 1), (1, 2, 0)], ids=str)
@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
def test_a_third_print_is_asked_where_the_payment_was_returned_and_made_again(client, make_case, order, numbered):
    """Three files write one payment by the day, the minute and the second. The one made again leaves its amount and balance twice."""
    paid = dict(zip(HEAD, ledger(1)[0]))
    rows = [[{**paid, "交易时间": f"2025-01-03 {hour}:07", "收付标志": way, "交易金额": "10.00", BALANCE: left, NUMBER: f"SYN9000{turn}" if numbered else ""}[name]
             for name in HEAD] for turn, (hour, way, left) in enumerate((("10:00", "支", "990.00"), ("10:30", "收", "1000.00"), ("11:00", "支", "990.00")))]
    files = [[*cut(rows[:1], length), *rows[1:]] for length in (10, 16, 19)]
    case = make_case()
    count, questions = book(client, case, [files[at] for at in order])
    assert count == 5 and questions
    # Every print of the payment is asked about, and if each question is answered as one, the three payments are left.
    held = {row["id"]: {row["id"]} for row in db.q_raw("select id from flows where case_id=? and amount=10", [case])}
    first = {row["id"] for row in db.q_raw("""select id from flows where case_id=? and amount=10 and payer_account=self_account
        and trade_time<timestamp '2025-01-03 10:30:00'""", [case])}
    pairs = db.q_raw("select left_id,right_id from same_side_group_pairs where case_id=? and judged is null", [case])
    for pair in pairs:
        joined = held[pair["left_id"]] | held[pair["right_id"]]
        held.update(dict.fromkeys(joined, joined))
    assert len(first) == 3 and first <= {flow_id for pair in pairs for flow_id in pair.values()}
    assert len({frozenset(joined) for joined in held.values()}) == 3
