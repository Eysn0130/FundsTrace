"""A table that writes one word in every cell of its serial column states no number, and pairs its reversals without one."""
import pytest

from test_amount_direction_rules import _import, _csv
from test_case_reversals import HEAD, _dots, _load
from test_reversal_cited_number import B, C, CITED, S, _gone, _row

WORD = "ABCD"
OPEN = _row("01-05 10:00:00", "进", "5.00", "105.00", C, WORD)
LATER = _row("01-15 10:00:00", "进", "1.00", "106.00", C, WORD)


def _out(time, balance, other=B, text="消费"):
    return _row(f"01-10 {time}", "出", "20.00", balance, other, WORD, text)


def _back(time, balance, way="进", amount="20.00", other=B, text="冲正"):
    return _row(f"01-10 {time}", way, amount, balance, other, WORD, text)


CASES = {
    "one payment": ([_out("10:00:00", "85.00"), _back("10:00:30", "105.00")], 0),
    "with the flag of the payment": ([_out("10:00:00", "85.00"), _back("10:00:30", "105.00", "出", "-20.00")], 0),
    "paid and reversed twice": ([_out("10:00:00", "85.00"), _back("10:00:10", "105.00"), _out("10:00:20", "85.00"), _back("10:00:40", "105.00")], 0),
    "twice, with the flag of the payment": ([_out("10:00:00", "85.00"), _back("10:00:10", "105.00", "出", "-20.00"),
                                              _out("10:00:20", "85.00"), _back("10:00:40", "105.00", "出", "-20.00")], 0),
    "paid twice, then one reversed": ([_out("10:00:00", "85.00"), _out("10:00:20", "65.00"), _back("10:00:40", "85.00")], 1),
    "paid twice, then both reversed": ([_out("10:00:00", "85.00"), _out("10:00:20", "65.00"), _back("10:00:40", "85.00"), _back("10:00:50", "105.00")], 0),
    "paid again to someone else before the reversal": ([_out("10:00:00", "85.00"), _out("10:00:20", "65.00", C), _back("10:00:40", "85.00")], 1),
    "reversed, then paid to someone else": ([_out("10:00:00", "85.00"), _back("10:00:20", "105.00"), _out("10:00:40", "85.00", C)], 1),
    "all in one minute without seconds": ([_out("10:00", "85.00"), _back("10:00", "105.00"), _out("10:00", "85.00", C)], 1),
}


SOMEONE_ELSE = [why for why in CASES if "someone else" in why]


@pytest.mark.parametrize("cited", ["", "原交易流水号" + CITED], ids=["names no number", "names a number no row has"])
@pytest.mark.parametrize("word", [WORD, "0", "0000", ""], ids=["a word", "a zero", "zeros", "blank"])
@pytest.mark.parametrize("why", CASES)
def test_a_reversal_pairs_by_party_amount_and_balance_where_no_row_has_a_number(client, make_case, why, word, cited):
    rows, left = CASES[why]
    case = make_case(why)
    # The next row starts from the balance the last of these left.
    later = [*LATER[:7], f"{float(rows[-1][7]) + 1:.2f}", *LATER[8:]]
    _load(client, case, a=[[*row[:-2], row[-2] + (cited if row[-2] == "冲正" else ""), word] for row in [OPEN, *rows, later]])
    gone = _gone(client, case)
    assert (len(gone), _dots(client, case)) == (left, 0)
    if why in SOMEONE_ELSE:
        assert C in gone[0] and B not in gone[0]


NAMED = "原交易流水号" + CITED
PAID, BACK = _out("10:00:00", "85.00"), _back("10:06:00", "105.00", text="冲正" + NAMED)


def _bare(*rows):
    return [[*row[:7], "", *row[8:]] for row in rows]


def _other(number, amount="3.00", balance="102.00"):
    return _row("01-12 10:00:00", "出", amount, balance, C, number, "消费")


UNPROVEN = {
    "no row writes a balance": {"a": _bare(OPEN, PAID, BACK, LATER)},
    "no balances, six days before": {"a": _bare(OPEN, ["2026-01-04 10:00:00", *PAID[1:]], BACK, LATER)},
    "no balances, two payments": {"a": _bare(OPEN, PAID, _out("10:03:00", ""), BACK, LATER)},
    "the balance returns elsewhere": {"a": [OPEN, PAID, _row("01-10 10:02:00", "出", "7.00", "78.00", C, WORD), _back("10:06:00", "99.00", text="冲正" + NAMED)]},
    "the balance contradicts": {"a": [OPEN, PAID, _back("10:06:00", "200.00", text="冲正" + NAMED)]},
    "another file bears the number": {"a": [OPEN, PAID, BACK], "b": [_other(CITED)]},
    "another file bears it on a payment of the amount": {"a": [OPEN, PAID, BACK], "b": [_other(CITED, "20.00", "85.00")]},
    "a row bears it masked": {"a": [OPEN, PAID, BACK, _other("2030****5555")]},
    "a row of the amount before it bears its end": {"a": [
        OPEN, _row("01-08 10:00:00", "出", "20.00", "85.00", C, "66665555", "消费"), PAID, BACK]},
    "the other rows state serials, and it names one of theirs": {"a": [
        [*OPEN[:-1], S(1)], PAID, [*_back("10:06:00", "105.00", text="冲正原交易流水号" + S(7777))[:-1], S(3)], [*LATER[:-1], S(4)]]},
    "every serial is masked, and it names one of that form": {"a": [
        [*row[:-1], f"A03006****888{n}"] for n, row in enumerate((OPEN, PAID, [*_back("10:06:00", "105.00", text="冲正原交易流水号" + S(7777))], LATER))]},
    "one serial is whole, the others are masked": {"a": [
        [*row[:-1], "12345678" if row is OPEN else f"A03006****888{n}"]
        for n, row in enumerate((OPEN, PAID, [*_back("10:06:00", "105.00", text="冲正原交易流水号" + S(7777))], LATER))]},
    "every serial is masked, and two payments fit": {"a": [[*row[:-1], f"A03006****888{n}"] for n, row in enumerate((
        OPEN, PAID, _row("01-10 10:02:00", "进", "20.00", "105.00", C, WORD), _row("01-10 10:04:00", "出", "20.00", "85.00", C, WORD),
        _row("01-10 10:06:00", "进", "20.00", "105.00", "", WORD, "冲正" + NAMED), LATER))]},
}
DATED = [_row("01-10", "进", "20.00", "105.00", C, WORD), _row("01-10", "出", "20.00", "85.00", C, WORD)]
CLOCKED = [_row("01-05 10:00:00", "进", "5.00", "105.00", C, WORD), PAID, _row("01-10 10:06:00", "进", "20.00", "105.00", "", WORD, "冲正" + NAMED), LATER]


@pytest.mark.parametrize("files", [{"a": DATED + CLOCKED}, {"a": CLOCKED + DATED}, {"a": DATED, "b": CLOCKED},
                                   {"a": [*CLOCKED[:2], CLOCKED[3]], "b": [*DATED, CLOCKED[2]]}],
                         ids=["dates first", "dates last", "two files", "the reversal among the dates"])
def test_a_date_alone_tells_no_order_beside_a_clock(client, make_case, files):
    case = make_case("dated")
    _load(client, case, **files)
    assert (len(_gone(client, case)), _dots(client, case)) == (4, 1)  # Both to C, the one to B and the reversal.


@pytest.mark.parametrize("word", [WORD, "", "0000"], ids=["a word", "blank", "zeros"])
@pytest.mark.parametrize("why", UNPROVEN)
def test_what_the_balances_do_not_prove_counts_and_is_asked(client, make_case, why, word):
    """A number named beside rows that state none is no proof, nor is it nothing: another row may bear it."""
    files = {name: [[*row[:-1], word if row[-1] == WORD else row[-1]] for row in rows] for name, rows in UNPROVEN[why].items()}
    whole = {"all": [row for rows in files.values() for row in rows]}
    payments = sum(row[6] in ("20.00", "-20.00") for row in whole["all"])
    for number, held in enumerate([whole, files, dict(reversed(files.items()))] if len(files) > 1 else [whole]):
        case = make_case(f"{why} {number}")
        for name, rows in held.items():
            _import(client, case, name + ".csv", _csv(HEAD, rows))
        assert (len(_gone(client, case)), _dots(client, case)) == (payments, 1), list(held)


def test_of_several_payments_the_balances_fit_the_nearest_is_taken_back(client, make_case):
    from app import db
    case = make_case("nearest")
    _load(client, case, a=[OPEN, PAID, _row("01-10 10:02:00", "进", "20.00", "105.00", C, WORD), _out("10:04:00", "85.00"), BACK, LATER])
    assert (len(_gone(client, case)), _dots(client, case)) == (2, 0)
    [taken] = db.q_raw("select f.trade_time from case_reversals c join flows f on f.id=c.flow_id where c.case_id=? and c.role='reversed'", [int(case)])
    assert taken["trade_time"].minute == 4


@pytest.mark.parametrize("facts", ["", "not json", "[]", '{"amount":"x"}', '{"amount":"NaN","account":""}', '{"amount":null,"account":5}'])
def test_a_damaged_stored_fact_says_nothing_and_stops_nothing(client, make_case, facts):
    from app import case_reversals, db
    case = make_case("damaged")
    _load(client, case, a=[OPEN, PAID, [*_out("10:03:00", ""), ][:5] + ["", "20.00", "", "CNY", "消费", WORD], BACK, LATER])
    row = db.q_raw("select source_id,record_no,details_json from import_records where case_id=? and disposition='unresolved'", [int(case)])[0]
    import json
    details = {**json.loads(row["details_json"]), "balance_chain_row": facts}
    db.x("update import_records set details_json=? where source_id=? and record_no=?", [json.dumps(details), row["source_id"], row["record_no"]])
    case_reversals.rebuild(int(case))
    assert _dots(client, case) >= 1


@pytest.mark.parametrize("split", [False, True], ids=["one file", "two files"])
@pytest.mark.parametrize("word", [WORD, "", "0000"], ids=["a word", "blank", "zeros"])
def test_a_booking_back_that_names_a_number_and_returns_the_balance_takes_the_payment_back(client, make_case, word, split):
    """冲账 needs the balance to return; where it does, a named number beside rows that state none changes nothing."""
    rows = [[*row[:-1], word] for row in (OPEN, PAID, _back("10:06:00", "105.00", text="冲账" + NAMED), LATER)]
    case = make_case("booked back")
    _load(client, case, **({"a": rows[:2], "b": rows[2:]} if split else {"a": rows}))
    assert (len(_gone(client, case)), _dots(client, case)) == (0, 0)


@pytest.mark.parametrize("word", [WORD, "", "0000"], ids=["a word", "blank", "zeros"])
def test_a_later_row_of_another_amount_that_bears_its_end_is_not_the_payment(client, make_case, word):
    """It cannot be what came back, and the balances prove the payment before the reversal."""
    case = make_case("later row")
    _load(client, case, a=[[*row[:-1], word if row[-1] == WORD else row[-1]] for row in (OPEN, PAID, BACK, _other("66665555"))])
    assert (_gone(client, case), _dots(client, case)) == ([], 0)
