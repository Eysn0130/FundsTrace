"""A 冲正 whose text names a number of another form than the serials of its ledger (2026-12-26).

A bank may write its own trace number there. Where no row of the case can bear it, it speaks neither for a payment nor
against one: the balances must prove the one payment that came back, or both rows count and the reversal is asked about.
Only the case shows whether a row bears it, so the answer is the same whichever way the rows are split over files.
"""
import itertools

import pytest

from app import db
from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows
from test_case_reversals import HEAD, _dots, _load, _pack

CITED = "2030060199998888777766665555"
S = "A0300608000012{:06d}".format
NEW = "0000SYNZ"


def _row(time, way, amount, balance, other, number, text="转账", own=A, currency="CNY"):
    return [f"2026-{time}", own, "甲", other, "乙", way, amount, balance, currency, text, number]


def _back(time="01-10 10:06:00", balance="105.00", cited=CITED, number=S(3), amount="20.00", other=B):
    return _row(time, "进", amount, balance, other, number, "冲正原交易，原流水号" + cited)


OPEN = _row("01-05 10:00:00", "进", "5.00", "105.00", C, S(1))
PAID = _row("01-10 10:00:00", "出", "20.00", "85.00", B, S(2))
LATER = _row("01-15 10:00:00", "进", "1.00", "106.00", C, S(4))


def _gone(client, cid, amount="20.00"):
    """How many rows of the amount left the money flows, of a case that holds a payment and its reversal."""
    return [flow for flow in _money_flows(client, cid) if flow[2] == amount]


def _reads(client, make_case, files, taken, left=0, dots=1):
    """The same answer for the rows in one table, a file each in every order, and in one archive."""
    whole = {"all": [row for rows in files.values() for row in rows]}
    carried = [whole, *({name: files[name] for name in order} for order in itertools.permutations(files))] if len(files) > 1 else [whole]
    for number, held in enumerate(carried):
        cid = make_case(f"写明别的编号 {number}")
        _load(client, cid, **held)
        assert (len(_gone(client, cid)), _dots(client, cid)) == ((left, 0) if taken else (left + 2, dots)), list(held)
    if len(files) > 1:
        cid = make_case("压缩包")
        _import(client, cid, *_pack("zip", files))
        assert (len(_gone(client, cid)), _dots(client, cid)) == ((left, 0) if taken else (left + 2, dots)), "zip"


def _unread(**changed):
    """A second payment of the amount, a cell of which nobody can read."""
    row = _row("01-10 10:03:00", "出", "20.00", "85.00", B, S(21))
    for name, value in changed.items():
        row[HEAD.index(name)] = value
    return row


@pytest.mark.parametrize("files", [
    {"a": [OPEN, PAID, _back(), LATER]}, {"a": [OPEN, PAID], "b": [_back(), LATER]}, {"a": [OPEN], "b": [PAID, _back()], "c": [LATER]}],
    ids=["one file", "two files", "three files"])
def test_the_balances_prove_the_payment_a_number_no_row_can_bear_does_not_name(client, make_case, files):
    _reads(client, make_case, files, True)


@pytest.mark.parametrize("why,rows,left", [
    ("rows between", [PAID, _row("01-10 10:01:00", "出", "7.00", "78.00", C, S(11)), _row("01-10 10:02:00", "进", "7.00", "85.00", C, S(12)), _back()], 0),
    ("two like payments, back past the later", [PAID, _row("01-10 10:01:00", "出", "20.00", "65.00", B, S(11)), _back(balance="85.00")], 1),
    ("two like payments, both back", [PAID, _row("01-10 10:01:00", "出", "20.00", "65.00", B, S(11)), _back(balance="85.00"),
                                    _back("01-10 10:08:00", number=S(13))], 0),
    ("back past both of two payments, the nearest is taken", [PAID, _row("01-10 10:01:00", "进", "20.00", "105.00", C, S(11)), _row("01-10 10:02:00", "出", "20.00", "85.00", B, S(12)), _back()], 2),
    ("a label before the number", [PAID, _back(cited="NO." + CITED)], 0),
    ("a row nobody could read, of another amount", [PAID, _unread(交易金额="21.00", 收付标志="", 余额=""), _back()], 0),
    ("a row nobody could read, eight days before", [_unread(交易时间="2026-01-01 10:00:00", 收付标志="", 余额=""), PAID, _back()], 0),
    ("a row nobody could read, of another account", [PAID, _unread(本方账号=NEW, 收付标志="", 余额=""), _back()], 0),
])
def test_what_the_balances_prove_is_taken_back(client, make_case, why, rows, left):
    _reads(client, make_case, {"a": [OPEN, *rows]}, True, left)


@pytest.mark.parametrize("why,rows,left", [
    ("no balance", [[*PAID[:7], "", *PAID[8:]], _back(balance="")], 0),
    ("the payment writes no balance", [[*PAID[:7], "", *PAID[8:]], _back()], 0),
    ("a second payment writes no balance", [PAID, _row("01-10 10:01:00", "进", "20.00", "105.00", C, S(11)), _row("01-10 10:02:00", "出", "20.00", "", B, S(12)),
                                            _row("01-10 10:03:00", "进", "1.00", "86.00", C, S(13)), _row("01-10 10:04:00", "出", "1.00", "85.00", C, S(14)), _back()], 2),
    ("the balance does not return", [PAID, _row("01-10 10:01:00", "出", "7.00", "78.00", C, S(11)), _back(balance="99.00")], 0),
    ("another party", [_row("01-10 10:00:00", "出", "20.00", "85.00", C, S(2)), _back()], 0),
    ("eight days before", [PAID, _back("01-18 10:06:00")], 0),
    ("as long as the serials", [PAID, _back(cited=S(7777))], 0),
    ("a serial cut short", [PAID, _back(cited=S(7777)[2:])], 0),
    ("a label and a serial cut short", [PAID, _back(cited="NO." + S(7777)[-8:])], 0),
    ("a label and a serial of the ledger's own form", [PAID, _back(cited="LSH" + S(7777))], 0),
    ("a text no number is as long as", [PAID, _back(cited=CITED * 3)], 0),
    ("a second payment states no direction", [PAID, _unread(收付标志="", 余额=""), _back()], 0),
    ("a second payment states no amount", [PAID, _unread(交易金额="", 余额=""), _back()], 0),
    ("a second payment states a currency nobody can read", [PAID, _unread(币种="???", 余额=""), _back()], 1),
    ("a second payment without a time, the reversal copies its flag", [PAID, _unread(交易时间="", 余额=""),
                                                                      [*_back()[:5], "出", "-20.00", *_back()[7:]]], 0),
    ("a second payment states no time", [PAID, _unread(交易时间="", 余额=""), _back()], 0),
    ("a second payment states no own account", [PAID, _unread(本方账号="", 余额=""), _back()], 0),
    ("a second payment states an amount nobody can read", [PAID, _unread(交易金额="20.00?", 余额=""), _back()], 0),
])
def test_what_the_balances_do_not_prove_counts_and_is_asked(client, make_case, why, rows, left):
    _reads(client, make_case, {"a": [OPEN, *rows]}, False, left)


def _bears(number, amount="3.00", other=C, **changed):
    row = _row("01-04 10:00:00", "出", amount, "100.00", other, number)
    for name, value in changed.items():
        row[HEAD.index(name)] = value
    return row


@pytest.mark.parametrize("why,bearer,cited", [
    ("a payment of another amount", _bears(CITED), CITED),
    ("another own account", _bears(CITED, 本方账号=NEW), CITED),
    ("another currency", _bears(CITED, 币种="USD"), CITED),
    ("no time", _bears(CITED, 交易时间=""), CITED),
    ("an amount nobody can read", _bears(CITED, 交易金额="abc"), CITED),
    ("no own account", _bears(CITED, 本方账号=""), CITED),
    ("no direction", _bears(CITED, 收付标志="", 余额=""), CITED),
    ("the last digits of it", _bears(CITED[-12:]), CITED),
    ("the middle of it", _bears("999988887777"), CITED),
    ("its whole serial stands in the middle", _bears(S(7777)), "20300601-" + S(7777) + "-01"),
    ("masked", _bears("203006****5555"), CITED),
    ("cut with dots", _bears("203006...5555"), CITED),
    ("shortened by a spreadsheet", _bears("2.0300601999988E+27"), CITED),
    ("shortened without a plus", _bears("2.0300601999988E27"), CITED),
    ("masked with letters", _bears("203006xxxxxx5555"), CITED),
    ("masked with capitals", _bears("203006XXXXXX5555"), CITED),
    ("masked with signs", _bears("203006######5555"), CITED),
    ("cut, of a number that begins with letters", _bears("TRN20300601"), "TRN" + CITED),
    ("masked, of a number that begins with letters", _bears("TRN2030****5555"), "TRN" + CITED),
    ("digits of full width", _bears("".join(chr(ord(digit) + 0xFEE0) for digit in CITED)), CITED),
    ("a short serial in the middle", _bears("12345678", "20.00", 交易时间="2026-01-09 10:00:00"), "20300601123456780001999"),
    ("its last digits in another account", _bears(CITED[-12:], "20.00", 本方账号=NEW, 交易时间="2026-01-09 10:00:00"), CITED),
    ("masked in another account", _bears("203006****5555", "20.00", 本方账号=NEW, 交易时间="2026-01-09 10:00:00"), CITED),
    ("seven days before, in another account", _bears("12345678", "20.00", 本方账号=NEW, 交易时间="2026-01-03 10:00:00"), "20300601123456780001999"),
    ("an old payment of the account", _bears(CITED[-8:], "20.00", 交易时间="2025-12-01 10:00:00"), CITED),
    ("an old payment of the account, masked", _bears("****66665555", "20.00", 本方账号="", 交易时间="2025-12-01 10:00:00"), CITED),
    ("its last digits in a row nobody could read", _bears(CITED[-12:], 收付标志="", 余额=""), CITED),
], ids=lambda value: value if isinstance(value, str) and " " in value else "")
def test_a_number_some_row_of_the_case_may_bear_speaks_against_the_payment(client, make_case, why, bearer, cited):
    """Wherever that row stands, and though nobody could read it."""
    _reads(client, make_case, {"a": [bearer], "b": [OPEN, PAID, _back(cited=cited), LATER]}, False,
           left=_counted(bearer))


def _counted(row):
    return int(row[HEAD.index("交易金额")] == "20.00" and bool(row[HEAD.index("本方账号")]))


@pytest.mark.parametrize("bearer", [_bears(CITED), _bears(CITED, 交易时间=""), _bears(CITED, 交易金额="abc"), _bears(CITED, 本方账号="")],
                         ids=["read", "no time", "no amount", "no own account"])
def test_a_file_that_bears_the_number_reopens_the_pair_and_its_withdrawal_ends_that(client, make_case, bearer):
    from app import db
    from app.services import imports
    cid = make_case("后到的文件")
    _load(client, cid, b=[OPEN, PAID, _back(), LATER])
    assert (_gone(client, cid), _dots(client, cid)) == ([], 0)
    _load(client, cid, a=[bearer])
    assert (len(_gone(client, cid)), _dots(client, cid)) == (2, 1)
    batch = db.q_raw("""select o.batch_id from import_source_operations o join import_sources p on p.case_id=o.case_id
        and p.source_id=o.source_id where o.case_id=? and p.filename='a.csv'""", [int(cid)])[0]["batch_id"]
    imports.withdraw_batch(int(cid), batch)
    assert (_gone(client, cid), _dots(client, cid)) == ([], 0)
    from app import source_ledger
    notes = [source_ledger.direction_question_note(int(cid), row["flow_id"]) for row in db.q_raw(
        "select flow_id from case_reversals where case_id=? and paired", [int(cid)])]
    assert len(notes) == 2 and all("同一份文件第" in note and "按余额" in note for note in notes)


DAY = "9001202601100000777766665555"  # a day stands inside the number the text names


@pytest.mark.parametrize("why,row,cited", [
    ("a day inside it", _bears("20260110", 本方账号=NEW), DAY),
    ("a day inside it, of the same account, amount and time", _bears("20260110", "20.00", 交易时间="2026-01-09 10:00:00"), DAY),
    ("the day it begins with", _bears("20300601", 本方账号=NEW), "20300601" + CITED[8:]),
    ("a short serial, another amount", _bears("12345678", 本方账号=NEW, 交易时间="2026-01-09 10:00:00"), "20300601123456780001999"),
    ("a short serial, weeks before", _bears("12345678", "20.00", 本方账号=NEW, 交易时间="2025-12-01 10:00:00"), "20300601123456780001999"),
    ("a short serial, after the reversal", _bears("12345678", "20.00", 本方账号=NEW, 交易时间="2026-01-12 10:00:00"), "20300601123456780001999"),
    ("its last digits, another account and amount", _bears(CITED[-12:], 本方账号=NEW), CITED),
    ("masked, another account and amount", _bears("203006****5555", 本方账号=NEW), CITED),
    ("a day, the rest masked", _bears("20300601****", "20.00", 本方账号=NEW, 交易时间="2026-01-09 10:00:00"), CITED),
    ("its last eight digits, another amount", _bears(CITED[-8:]), CITED),
    ("a short serial, eight days before", _bears("12345678", "20.00", 本方账号=NEW, 交易时间="2026-01-02 10:00:00"), "20300601123456780001999"),
    ("a short serial, a row nobody could read", _bears("12345678", 本方账号=NEW, 收付标志="", 余额=""), "20300601123456780001999"),
], ids=lambda value: value if isinstance(value, str) and " " in value else "")
@pytest.mark.parametrize("files", ["one file", "two files"])
def test_an_unrelated_file_takes_no_proven_pair_apart(client, make_case, why, row, cited, files):
    """A row that is not the payment and shares a part of the named number says nothing, whenever its file comes."""
    pair = {"b": [OPEN, PAID, _back(cited=cited), LATER]} if files == "one file" else {"b": [OPEN, PAID], "c": [_back(cited=cited), LATER]}
    for first in (False, True):
        cid = make_case(f"无关的文件 {first}")
        if first:
            _load(client, cid, a=[row])
        _load(client, cid, **pair)
        assert (len(_gone(client, cid)), _dots(client, cid)) == (_counted(row) if first else 0, 0)
        if not first:
            _load(client, cid, a=[row])
        assert (len(_gone(client, cid)), _dots(client, cid)) == (_counted(row), 0)


@pytest.mark.parametrize("row,taken", [
    (_bears("12345678", 本方账号=NEW), True), (_bears("12345678", "20.00", 交易时间="2025-12-01 10:00:00"), False)],
    ids=["unrelated", "of the account and amount"])
def test_a_failed_payment_is_read_by_what_it_states(client, make_case, row, taken):
    """It moved nothing and has no posting, but its account, amount and time are known all the same."""
    for first in (False, True):
        cid = make_case(f"失败的行 {first}")
        files = [dict(b=[OPEN, PAID, _back(cited="20300601123456780001999"), LATER]), dict(a=[[*row, "失败"]])]
        for held in reversed(files) if first else files:
            for name, rows in held.items():
                _import(client, cid, f"{name}.csv", _csv([*HEAD, "交易状态"] if name == "a" else HEAD, rows))
        assert (len(_gone(client, cid)), _dots(client, cid)) == ((0, 0) if taken else (2, 1))


def test_a_number_that_names_an_old_payment_takes_that_one_back(client, make_case):
    """The balances return past the nearest payment whichever of two alike came back: the text alone names the old one."""
    old = _row("01-02 10:00:00", "出", "20.00", "100.00", B, CITED[-8:])
    for number, files in enumerate(({"a": [old, OPEN, PAID, _back(), LATER]}, {"a": [old, OPEN], "b": [PAID, _back(), LATER]},
                                    {"b": [PAID, _back(), LATER], "a": [old, OPEN]})):
        cid = make_case(f"写明从前的一笔 {number}")
        _load(client, cid, **files)
        assert db.q_raw("select trade_no from source_effective_flows where case_id=? and amount=20", [int(cid)]) == [{"trade_no": S(2)}]
        assert _dots(client, cid) == 0


def test_a_repeat_of_an_unrelated_row_takes_no_proven_pair_apart(client, make_case):
    """The second print of a row has no posting of its own: what it was is read from the posting it repeats."""
    cid = make_case("无关的文件，重复导出")
    listed = [_row(f"01-0{day} 10:00:00", "出", "3.00", f"{100 - 3 * day}.00", C, f"{12345678 + 7919 * day}", own=NEW) for day in range(6)][1:]
    listed[1][HEAD.index("交易流水号")] = "12345678"
    _load(client, cid, b=[OPEN, PAID, _back(cited="20300601123456780001999"), LATER])
    _load(client, cid, a=listed)
    _load(client, cid, c=[*listed, _row("01-08 10:00:00", "出", "4.00", "81.00", C, "12999999", own=NEW)])
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='duplicate'", [int(cid)])[0]["n"] >= 5
    assert (_gone(client, cid), _dots(client, cid)) == ([], 0)


def _dated(form, rows, *, two=False):
    """The rows with their times written in another form, or the date and the time of day in two columns."""
    import datetime
    def write(text):
        try:
            return f"{datetime.datetime.fromisoformat(text):{form}}"
        except ValueError:
            return text
    if not two:
        return HEAD, [[write(row[0]), *row[1:]] for row in rows]
    return ["交易日期", "交易时间", *HEAD[1:]], [[*(row[0].split(" ") if " " in row[0] else (row[0], "10:00:00")), *row[1:]] for row in rows]


@pytest.mark.parametrize("form", ["%Y/%m/%d %H:%M:%S", "%Y%m%d%H%M%S", "two columns"])
@pytest.mark.parametrize("why,row,taken", [
    ("no direction, another amount", _bears(S(20), 收付标志="", 余额=""), True), ("no time, another amount", _bears(S(20), 交易时间="不详"), True),
    ("no direction, the same amount", _unread(收付标志="", 余额=""), False)], ids=lambda value: value if isinstance(value, str) else "")
def test_a_row_nobody_could_read_is_weighed_in_whatever_form_it_writes_its_time(client, make_case, form, why, row, taken):
    """And stops no import, before or after, nor a withdrawal."""
    from app import db
    from app.services import imports
    cid = make_case(why)
    two = form == "two columns"
    head, rows = _dated(form, [OPEN, PAID, row, _back(), LATER], two=two)
    _import(client, cid, "b.csv", _csv(head, rows))
    expected = ([], 0) if taken else (2, 1)

    def reads():
        gone = _gone(client, cid)
        return gone if taken else len(gone), _dots(client, cid)

    assert reads() == expected
    _import(client, cid, "c.csv", _csv(*_dated(form, [_row("02-01 10:00:00", "进", "9.00", "115.00", C, S(30))], two=two)))
    assert reads() == expected
    batch = db.q_raw("""select o.batch_id from import_source_operations o join import_sources p on p.case_id=o.case_id
        and p.source_id=o.source_id where o.case_id=? and p.filename='c.csv'""", [int(cid)])[0]["batch_id"]
    imports.withdraw_batch(int(cid), batch)
    assert reads() == expected


def test_a_date_alone_may_stand_for_any_moment_of_its_day(client, make_case):
    back = _back(time="01-10")
    _reads(client, make_case, {"a": [OPEN, PAID, _unread(收付标志="", 余额=""), back]}, False)


def _paid(time, number, balance="85.00", other=B):
    return _row(f"01-10 {time}", "出", "20.00", balance, other, S(number))


def _came(time, number, **changed):
    return _back(f"01-10 {time}", number=S(number), **changed)


# Its day holds a row without a clock, so the page orders the day, and the page does not run by the clock.
UNDATED = _row("01-10", "进", "3.00", "108.00", C, S(30))
DIRECT = {
    "a like payment earlier": ([_paid("10:00:00", 11), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), _paid("10:00:44", 13),
                                _came("10:00:45", 14)], ["10:00:00", "10:00:20"]),
    "a like payment later": ([_paid("10:03:00", 13), _came("10:00:01", 12), _paid("10:00:00", 11)], ["10:03:00"]),
    "two and two in one minute": ([_came("10:00:03", 12), _paid("10:00:50", 13), _came("10:00:52", 14), _paid("10:00:00", 11)], []),
    "the first alone came back": ([_paid("10:00:50", 13), _came("10:00:03", 12), _paid("10:00:00", 11)], ["10:00:50"]),
}


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
@pytest.mark.parametrize("rows,left", list(DIRECT.values()), ids=list(DIRECT))
def test_the_payment_directly_before_by_the_clock_came_back(client, make_case, rows, left, numbered):
    """However many like it stand further away, and wherever the page prints them."""
    for at, order in enumerate((rows, rows[::-1])):
        cid = make_case(f"紧挨着的一笔 {at}")
        held = [OPEN, *order, UNDATED]
        _load(client, cid, a=held if numbered else [[*row[:-1], ""] for row in held])
        taken = db.q_raw("select trade_time from flows where case_id=? and amount=20 and id in (select flow_id from case_reversals "
                         "where case_id=? and paired)", [cid, cid])
        standing = db.q_raw("select trade_time from flows where case_id=? and amount=20", [cid])
        assert sorted(row["trade_time"].strftime("%H:%M:%S") for row in standing if row not in taken) == left
        assert _dots(client, cid) == 0


@pytest.mark.parametrize("rows", [
    [_paid("10:00:00", 11), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), _paid("10:00:40", 13),
     _row("01-10 10:00:42", "进", "7.00", "92.00", C, S(16)), _row("01-10 10:00:43", "出", "7.00", "", C, S(17)), _came("10:00:45", 14)],
    [_paid("10:00:00", 11), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), _paid("10:00:44", 13), [*_came("10:00:45", 14, other="")[:4], "", *_came("10:00:45", 14)[5:]]],
    [_row("01-10", "出", "20.00", "85.00", B, S(18)), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), _paid("10:00:44", 13),
     _came("10:00:45", 14)]],
    ids=["a row without a balance between", "the reversal names nobody", "a like payment without a clock"])
def test_what_is_not_certain_to_be_directly_before_is_asked(client, make_case, rows):
    cid = make_case("不紧挨着")
    _load(client, cid, a=[OPEN, *rows])
    assert len(_gone(client, cid)) == sum(row[HEAD.index("交易金额")] == "20.00" for row in rows)
    # A row that names nobody has no line on the canvas to carry the dot.
    assert _dots(client, cid) == bool(rows[-1][4])


def test_a_payment_to_another_party_directly_before_did_not_come_back(client, make_case):
    cid = make_case("别人的一笔")
    _load(client, cid, a=[OPEN, _paid("10:00:00", 11), [*_paid("10:00:44", 13, other=C)[:4], "丙", *_paid("10:00:44", 13)[5:]], _came("10:00:45", 14)])
    assert [flow[1] for flow in _gone(client, cid)] == [C]


def _unnamed(row):
    return [*row[:3], "", "", *row[5:]]


@pytest.mark.parametrize("rows", [
    [_came("10:00:01", 14, balance="125.00"), _paid("10:00:01", 13, "105.00")],
    [_unnamed(_paid("10:00:00", 11)), _came("10:00:01", 14), _paid("10:00:01", 13)],
    [_unnamed(_row("01-10", "出", "20.00", "85.00", B, S(18))), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), _paid("10:00:44", 13),
     _came("10:00:45", 14)],
    [_unnamed(_row("01-10", "出", "20.00", "", B, S(18))), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), _paid("10:00:44", 13),
     _came("10:00:45", 14)],
    [_paid("10:00:00", 11), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), _paid("10:00:44", 13), _came("10:00:45", 11)]],
    ids=["paid in the same second, the original missing", "paid in the same second after an unnamed one", "undated and unnamed",
         "undated without a balance", "the number of an earlier one"])
def test_a_payment_that_may_have_stood_is_not_taken_away_unasked(client, make_case, rows):
    cid = make_case("可能没有退回")
    _load(client, cid, a=[OPEN, *rows])
    paid = [row for row in rows if row[5] == "出"]
    assert _dots(client, cid) and sum(flow[2] == "20.00" and flow[0] == A for flow in _gone(client, cid)) == len(paid)


BETWEEN = _row("01-10 10:00:44", "出", "7.00", "78.00", C, S(16))
RUNS = {
    "another payment in the same second": ([_paid("10:00:44", 13), BETWEEN, _came("10:00:44", 14, balance="98.00")], 0),
    "two rows between that cancel out": ([_paid("10:00:40", 13), _row("01-10 10:00:42", "进", "7.00", "92.00", C, S(16)),
                                         _row("01-10 10:00:43", "出", "7.00", "85.00", C, S(17)), _came("10:00:45", 14)], 0),
    "nothing but the two in one second": ([_paid("10:00:44", 13), _came("10:00:44", 14)], 0),
    "another payment between": ([_paid("10:00:40", 13), BETWEEN, _came("10:00:46", 14, balance="98.00")], 0),
    "a balance the rows between do not lead to": ([_paid("10:00:40", 13), BETWEEN, _came("10:00:46", 14, balance="99.00")], 4),
}


@pytest.mark.parametrize("rows,standing", list(RUNS.values()), ids=list(RUNS))
def test_rows_between_are_followed_by_their_balances(client, make_case, rows, standing):
    """The balances run on without a gap from the row before the payment through every row to the reversal, whatever
    the page order and however many like payments stand further away."""
    for at, order in enumerate((rows, rows[::-1])):
        cid = make_case(f"中间隔着 {at}")
        _load(client, cid, a=[OPEN, _paid("10:00:00", 11), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), *order, UNDATED])
        twenty = [flow for flow in _gone(client, cid) if flow[2] == "20.00"]
        assert (len(twenty), bool(_dots(client, cid))) == ((2, False) if not standing else (4, True))


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
def test_a_table_with_a_mark_column_is_read(client, make_case, numbered):
    """The marked payment is no longer free when the payment directly before the reversal is looked for."""
    cid = make_case("已冲正一列")
    rows = [OPEN, _paid("10:00:00", 11), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), _paid("10:00:44", 13), _came("10:00:45", 14)]
    marks = ["", "已冲正", "", "", ""]
    _import(client, cid, "a.csv", _csv([*HEAD, "冲正状态"], [[*(row if numbered else [*row[:-1], ""]), mark] for row, mark in zip(rows, marks)]))
    # The reversal takes the marked payment; the one directly before it stays.
    assert [flow[2] for flow in _money_flows(client, cid)].count("20.00") == 2 and _dots(client, cid) == 0
    assert [row["trade_time"].strftime("%H:%M:%S") for row in db.q_raw(
        "select trade_time from source_effective_flows where case_id=? and amount=20 order by trade_time", [cid])] == ["10:00:20", "10:00:44"]


def test_a_reversal_first_in_its_second_is_no_reversal_of_the_payment_after_it(client, make_case):
    cid = make_case("先冲正后付款")
    _load(client, cid, a=[OPEN, _came("10:00:44", 14, balance="125.00"), _paid("10:00:44", 13, "105.00"), _row("01-10 10:00:44", "出", "7.00", "98.00", C, S(16))])
    assert len([flow for flow in _gone(client, cid) if flow[2] == "20.00"]) == 2 and _dots(client, cid)


def test_of_two_payments_alike_directly_before_either_came_back(client, make_case):
    cid = make_case("两笔一样")
    _load(client, cid, a=[OPEN, _paid("10:00:44", 13), _paid("10:00:44", 15, "65.00"), _came("10:00:45", 14, balance="85.00")])
    assert len([flow for flow in _gone(client, cid) if flow[2] == "20.00"]) == 1 and _dots(client, cid) == 0


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
@pytest.mark.parametrize("backwards", [False, True], ids=["", "second print first"])
@pytest.mark.parametrize("second", ["whole", "without the payment", "without the reversal"])
def test_a_second_print_of_a_reversal_follows_the_first(client, make_case, second, backwards, numbered):
    """However much of the pair the second file prints, and whichever file comes first, the pair counts nowhere."""
    rows = [OPEN, _paid("10:00:00", 11), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), _paid("10:00:44", 13), _came("10:00:45", 14), UNDATED]
    first = rows if numbered else [[*row[:-1], ""] for row in rows]
    copy = [row for n, row in enumerate(first) if n != {"whole": None, "without the payment": 3, "without the reversal": 4}[second]][::-1]
    files = {"a": first, "b": copy}
    cid = make_case("第二份")
    _load(client, cid, **dict(sorted(files.items(), reverse=backwards)))
    taken = db.q_raw("select flow_id from case_reversals where case_id=? and paired and flow_id is not null union "
                     "select flow_id from same_side_folds where case_id=? and flow_id<>kept_id", [cid, cid])
    standing = db.q_raw("select id,trade_time from flows where case_id=? and amount=20", [cid])
    left = [row["trade_time"].strftime("%H:%M:%S") for row in standing if row["id"] not in {flow["flow_id"] for flow in taken}]
    assert (sorted(left), _dots(client, cid)) == (["10:00:00", "10:00:20"], 0)


def _marked(rows, marked, numbered):
    rows = rows if numbered else [[*row[:-1], ""] for row in rows]
    return _csv([*HEAD, "冲正状态"], [[*row, "已冲正" if at == marked else ""] for at, row in enumerate(rows)])


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
@pytest.mark.parametrize("backwards", [False, True], ids=["", "page turned"])
def test_two_payments_of_one_second_one_marked_are_read(client, make_case, backwards, numbered):
    """The payment taken is one of those being paired, whichever of the two the balances put first."""
    rows = [OPEN, _row("01-10", "出", "3.00", "102.00", C, S(30)), _paid("10:00:44", 13, "65.00"), _paid("10:00:44", 15), _came("10:00:45", 14)]
    marked = 3
    if backwards:
        rows, marked = rows[::-1], 1
    cid = make_case("同一秒两笔，一笔已冲正")
    _import(client, cid, "a.csv", _marked(rows, marked, numbered))
    assert db.q_raw("select count(*) n from import_sources where case_id=?", [cid])[0]["n"] == 1


@pytest.mark.parametrize("rows", [
    [_paid("10:00:40", 13), _unnamed(_paid("10:00:43", 15, "65.00")), _came("10:00:45", 14, balance="85.00")],
    [_row("01-10 10:00:43", "进", "5.00", "110.00", C, S(16)), _unnamed(_paid("10:00:43", 15, "")), _came("10:00:44", 14, balance="110.00"),
     _paid("10:00:44", 13, "90.00")]], ids=["an unnamed one nearer", "one without a balance before"])
def test_the_named_payment_is_not_taken_where_an_unnamed_one_may_have_come_back(client, make_case, rows):
    cid = make_case("没写对方的一笔更近")
    _load(client, cid, a=[OPEN, *rows])
    # The balances give the reversal to the unnamed one, or to none: either way the party is asked about once.
    assert (A, B, "20.00") in _gone(client, cid) and _dots(client, cid) == 1


@pytest.mark.parametrize("rows", [
    [_paid("10:00:44", 13, "105.00"), _came("10:00:44", 14, balance="125.00"), _row("01-10 10:00:44", "出", "7.00", "98.00", C, S(16))],
    [_paid("10:00:44", 13, "105.00"), _came("10:00:44", 14, balance="125.00")]], ids=["a third row", "only the two"])
def test_a_payment_the_balances_put_after_the_reversal_stays_on_a_day_with_an_undated_row(client, make_case, rows):
    cid = make_case("当日有一行没有时刻")
    _load(client, cid, a=[OPEN, *rows, _row("01-10", "进", "3.00", "", C, S(30))])
    assert len([flow for flow in _gone(client, cid) if flow[2] == "20.00"]) == 2 and _dots(client, cid)


PLAIN = "冲正"
WHOLE = {
    "no amount in the second of the reversal": [_paid("10:00:40", 13), _row("01-10 10:00:44", "出", "", "85.00", C, S(16)), _came("10:00:44", 14)],
    "no amount in the second of the payment": [_paid("10:00:40", 13), _row("01-10 10:00:40", "出", "", "85.00", C, S(16)), _came("10:00:44", 14)],
    "all three in one second": [_paid("10:00:44", 13), _row("01-10 10:00:44", "出", "", "85.00", C, S(16)), _came("10:00:44", 14)],
    "a reversal that cites nothing": [_paid("10:00:44", 13), _row("01-10 10:00:44", "出", "", "85.00", C, S(16)),
                                      _row("01-10 10:00:44", "进", "20.00", "105.00", B, S(14), PLAIN)],
}


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
@pytest.mark.parametrize("rows", list(WHOLE.values()), ids=list(WHOLE))
def test_a_row_without_an_amount_beside_a_reversal_stops_no_import(client, make_case, rows, numbered):
    cid = make_case("同一秒有一行没写金额")
    _load(client, cid, a=[OPEN, *rows] if numbered else [[*row[:-1], ""] for row in [OPEN, *rows]])
    assert db.q_raw("select count(*) n from import_sources where case_id=?", [cid])[0]["n"] == 1


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
def test_a_pair_marked_on_both_rows_is_read(client, make_case, numbered):
    cid = make_case("两行都标已冲正")
    rows = [OPEN, _paid("10:00:40", 13), BETWEEN, _row("01-10 10:00:46", "进", "20.00", "98.00", B, S(14), f"转账，原流水号{CITED}")]
    rows = rows if numbered else [[*row[:-1], ""] for row in rows]
    _import(client, cid, "a.csv", _csv([*HEAD, "冲正状态"], [[*row, mark] for row, mark in zip(rows, ["", "已冲正", "", "已冲正"])]))
    # The cited number is on no row and a marked row is no reversal of its own: with numbers both count and are asked.
    left = [flow for flow in _gone(client, cid) if flow[2] == "20.00"]
    assert (len(left), bool(_dots(client, cid))) == ((2, True) if numbered else (0, False))


NEARER = [OPEN, _paid("10:00:40", 13), _unnamed(_paid("10:00:43", 15, "65.00")), _came("10:00:45", 14, balance="85.00")]


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
@pytest.mark.parametrize("files", [[NEARER], [NEARER[:3], NEARER[3:]], [NEARER[:2], NEARER[2:]]], ids=["one table", "reversal apart", "named one apart"])
def test_the_payment_to_the_named_party_is_asked_about(client, make_case, files, numbered):
    """The balances give the reversal to the payment that names nobody: the money is right, the party may not be."""
    for at, order in enumerate((files, files[::-1])):
        cid = make_case(f"配走没写对方的一笔 {at}")
        _load(client, cid, **{f"f{n}": rows if numbered else [[*row[:-1], ""] for row in rows] for n, rows in enumerate(order)})
        assert _gone(client, cid) == [(A, B, "20.00")] and _dots(client, cid) == 1


@pytest.mark.parametrize("proof", ["its number", "the number it names"])
def test_a_payment_without_a_party_that_a_number_ties_to_the_reversal_asks_nothing(client, make_case, proof):
    cid = make_case("编号证明")
    came = _came("10:00:45", 15, balance="85.00") if proof == "its number" else _came("10:00:45", 14, balance="85.00", cited=S(15))
    _load(client, cid, a=[*NEARER[:3], came])
    assert _gone(client, cid) == [(A, B, "20.00")] and _dots(client, cid) == 0


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
@pytest.mark.parametrize("balance,left", [("99.00", 2), ("98.00", 0)], ids=["does not close", "closes"])
def test_a_reversal_whose_balance_does_not_close_counts_with_and_without_numbers(client, make_case, balance, left, numbered):
    cid = make_case("余额接不上")
    rows = [OPEN, _paid("10:00:40", 13), BETWEEN, _came("10:00:46", 14, balance=balance)]
    _load(client, cid, a=rows if numbered else [[*row[:-1], ""] for row in rows])
    assert (len(_gone(client, cid)), _dots(client, cid)) == (left, int(bool(left)))


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
@pytest.mark.parametrize("cut", [4, 3], ids=["one table", "reversal apart"])
def test_a_failed_payment_to_the_named_party_is_not_asked_about(client, make_case, cut, numbered):
    """It moved nothing: the pair the balances give goes without a question, and the import does not stop."""
    cid = make_case("付给该对方的一笔失败")
    rows = [OPEN, _paid("10:00:40", 13, "105.00"), _unnamed(_paid("10:00:43", 15)), _came("10:00:45", 14)]
    rows = [[*(row if numbered else [*row[:-1], ""]), "失败" if at == 1 else "成功"] for at, row in enumerate(rows)]
    for at, part in enumerate((rows[:cut], rows[cut:])):
        if part:
            _import(client, cid, f"{at}.csv", _csv([*HEAD, "交易状态"], part))
    assert not [flow for flow in _gone(client, cid) if flow[2] == "20.00"] and _dots(client, cid) == 0


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
def test_an_earlier_payment_without_a_balance_does_not_take_the_place(client, make_case, numbered):
    cid = make_case("更早的一笔没写余额")
    rows = [OPEN, _paid("10:00:00", 11, ""), _row("01-10 10:00:20", "进", "20.00", "105.00", C, S(15)), _paid("10:00:40", 13), BETWEEN,
            _came("10:00:46", 14, balance="99.00")]
    _load(client, cid, a=rows if numbered else [[*row[:-1], ""] for row in rows])
    assert (len(_gone(client, cid)), _dots(client, cid)) == (4, 1)


@pytest.mark.parametrize("cut", [4, 3], ids=["one table", "reversal apart"])
def test_a_reversal_of_a_failed_payment_without_a_party_asks_nothing_of_another(client, make_case, cut):
    cid = make_case("失败的一笔没写对方")
    rows = [OPEN, _paid("10:00:40", 13), _unnamed(_paid("10:00:43", 15)), _came("10:00:45", 14, balance="85.00", cited=S(15))]
    rows = [[*row, "失败" if at == 2 else "成功"] for at, row in enumerate(rows)]
    for at, part in enumerate((rows[:cut], rows[cut:])):
        if part:
            _import(client, cid, f"{at}.csv", _csv([*HEAD, "交易状态"], part))
    assert _gone(client, cid) == [(A, B, "20.00")] and _dots(client, cid) == 0


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 0, 1), (0, 2, 1)], ids=["as they ran", "reversal first", "reversal second"])
def test_a_balance_that_closes_by_the_clock_closes_wherever_the_page_puts_the_row(client, make_case, order):
    """Two payments of the amount to the party a day apart, a fee in the second of the pair, and no numbers."""
    cid = make_case("同一秒还有一笔手续费")
    rows = [_paid("10:00:44", 13), BETWEEN, _came("10:00:44", 14, balance="98.00")]
    _load(client, cid, a=[[*row[:-1], ""] for row in [OPEN, *(rows[at] for at in order), _row("01-15 10:00:00", "进", "1.00", "99.00", C, S(4))]])
    assert not _gone(client, cid) and _dots(client, cid) == 0


def _adrift(*rows):
    """No numbers, and balances that do not run: before, between and after."""
    return [[*row[:-1], ""] for row in [OPEN, _row("01-10 09:00:00", "出", "3.00", "500.00", C, S(20)), *rows, _row("01-15 10:00:00", "进", "1.00", "900.00", C, S(4))]]


@pytest.mark.parametrize("rows,left", [
    ([_paid("10:00:40", 13, "300.00"), _came("10:00:41", 14, balance="700.00")], 0),
    ([_paid("10:00:40", 13, "480.00"), _came("10:00:41", 14, balance="700.00")], 2),
    ([_paid("10:00:40", 13, "300.00"), _row("01-10 10:00:43", "出", "7.00", "293.00", C, S(16)), _came("10:00:46", 14, balance="700.00")], 2),
    ([_paid("10:00:00", 11, "200.00"), _paid("10:00:40", 13, "300.00"), _came("10:00:41", 14, balance="700.00")], 3),
    ([_unnamed(_paid("10:00:00", 11, "200.00")), _paid("10:00:40", 13, "300.00"), _came("10:00:41", 14, balance="700.00")], 3),
    ([_paid("10:00:40", 13, "300.00", C), _came("10:00:41", 14, balance="700.00")], 2),
], ids=["the balances say nothing", "the payment follows from the row above", "the next row follows from the payment", "two payments fit",
        "one that names nobody may fit", "another party"])
def test_balances_that_do_not_run_stop_no_pair_where_one_payment_alone_fits(client, make_case, rows, left):
    cid = make_case("余额不连续")
    _load(client, cid, a=_adrift(*rows))
    assert (len(_gone(client, cid)), _dots(client, cid)) == (left, int(bool(left)))


@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
@pytest.mark.parametrize("after", [[], [_paid("10:00:46", 15, "79.00")], [_paid("15:00:00", 15, "79.00"), UNDATED], [_paid("15:00:00", 15, "79.00", C), UNDATED]],
                         ids=["nothing", "paid again in its second", "paid again hours later", "paid to another hours later"])
def test_a_row_after_the_reversal_proves_no_balance(client, make_case, after, numbered):
    cid = make_case("冲正之后又付一笔")
    rows = [OPEN, _paid("10:00:40", 13), BETWEEN, _came("10:00:46", 14, balance="99.00"), *after]
    _load(client, cid, a=rows if numbered else [[*row[:-1], ""] for row in rows])
    assert (len(_gone(client, cid)), _dots(client, cid)) == (3 if after else 2, 1)


def EARLY(amount, balance, other=B):
    return _unread(交易时间="2026-01-10 10:00:20", 交易金额=amount, 余额=balance, 对方账号=other)


NEAR, PAST = _paid("10:00:40", 13, "300.00"), _came("10:00:46", 14, balance="700.00")


@pytest.mark.parametrize("rows,left,dots", [
    ([_unread(交易时间="见附件", 余额="480.00"), NEAR, PAST], 2, 1),
    ([EARLY("2O.0O", "480.00"), NEAR, PAST], 2, 1),
    ([EARLY("", "480.00"), NEAR, PAST], 2, 1),
    ([_unread(交易时间="2026-01-10 10:00:20", 本方账号="", 余额="480.00"), NEAR, PAST], 2, 1),
    ([NEAR, EARLY("2O.0O", "480.00"), ["2026-01-10", *PAST[1:]]], 2, 1),
    ([NEAR, ["2026-01-10", *PAST[1:]]], 0, 0),
    ([_unread(交易时间="2026-01-10 10:03:00", 本方账号="", 余额="480.00"), NEAR, PAST], 0, 0),
    ([_unread(交易时间="见附件", 交易金额="21.00", 余额="480.00"), NEAR, PAST], 0, 0),
    ([EARLY("2O.0O", "480.00", C), NEAR, PAST], 0, 0),
    ([_row("01-10", "进", "3.00", "650.00", C, S(30)), _row("01-10 10:00:43", "出", "7.00", "293.00", C, S(16)), NEAR, PAST], 2, 1),
], ids=["no time", "no amount", "a blank amount", "no account", "no amount, the reversal a date alone", "the reversal a date alone",
        "no account, after the reversal", "no time, another amount", "no amount, another party", "a fee after it, printed above it"])
def test_balances_that_do_not_run_take_no_payment_where_another_may_fit_or_they_do_run(client, make_case, rows, left, dots):
    cid = make_case("余额不连续而另有可能")
    _load(client, cid, a=_adrift(*rows))
    assert (len(_gone(client, cid)), _dots(client, cid)) == (left, dots)


CLOSE = [_paid("10:00:40", 13), _came("10:00:46", 14, balance="99.00")]


@pytest.mark.parametrize("rows,left", [
    ([["2025-12-11 10:00:00", *NEAR[1:7], "200.00", *NEAR[8:]], ["2025-12-21 10:00:00", *NEAR[1:]], PAST], 3),
    (CLOSE, 2), ([[*OPEN[:7], "", *OPEN[8:]], *CLOSE], 2),
], ids=["two payments weeks before", "nothing before the payment", "no balance before the payment"])
def test_payments_of_weeks_ago_or_no_balance_to_compare_prove_nothing(client, make_case, rows, left):
    cid = make_case("没有可比的余额")
    _load(client, cid, a=[[*row[:-1], ""] for row in rows])
    assert (len(_gone(client, cid)), _dots(client, cid)) == (left, 1)


@pytest.mark.parametrize("unread", [None, _unread(交易时间="见附件", 余额="480.00"), EARLY("2O.0O", "480.00"),
                                    _unread(交易时间="2026-01-10 10:00:20", 本方账号="", 余额="480.00")], ids=["none", "time", "amount", "account"])
@pytest.mark.parametrize("split", [lambda above, near, past, below: {"a": [*above, near], "b": [past, below]},
                                   lambda above, near, past, below: {"a": above, "b": [near], "c": [past, below]}], ids=["two files", "three files"])
def test_a_row_nobody_can_read_is_weighed_over_files_where_the_balances_do_not_run(client, make_case, unread, split):
    cid = make_case("余额不连续分在几份文件")
    *above, near, past, below = _adrift(*([unread] if unread else []), NEAR, PAST)
    _load(client, cid, **split(above, near, past, below))
    assert (len(_gone(client, cid)), _dots(client, cid)) == ((2, 1) if unread else (0, 0))


@pytest.mark.parametrize("times", [("2026-01-10 10:00:20", "2026-01-10 10:03:00"), ("2026-01-10 10:03:00", "2026-01-10 10:00:20")], ids=["earlier first", "later first"])
def test_a_payment_of_two_contradicting_times_may_be_the_one(client, make_case, times):
    cid = make_case("两列时间相反")
    rows = [[row[0], *row] for row in _adrift(_unread(余额="480.00"), NEAR, PAST)]
    rows[2][:2] = times
    _import(client, cid, "a.csv", _csv(["交易时间", "交易日期", *HEAD[1:]], rows))
    assert (len(_gone(client, cid)), _dots(client, cid)) == (2, 1)
