"""A written reversal nobody could pair counts beside the payment, and both are open (faults 7, 10 and 12 of 2027-01-02).

Everywhere the same: the totals, the account, the list of questions, the canvas and the exported note. Synthetic rows; what
is certain is written out here.
"""
from collections import Counter
from decimal import Decimal

import pytest

from app import db, source_ledger
from test_mirror_pending_groups import export_import
from test_ordinary_role_headers import _commit, preview

OWN, PEER, OTHER = "1100000000000000011", "6222000000000000099", "6222000000000000077"
HEAD = "本方账号,对方账号,对方户名,交易时间,交易金额,收付标志,余额,交易币种,交易类型,摘要,交易流水号"


def table(rows, *, balances=True, numbers=True, minute=False):
    """(day, clock, amount, 进 or 出, summary, party) as one statement; the balance runs from 5000.00."""
    lines, held = [HEAD], Decimal(5000)
    for place, (day, clock, amount, way, note, peer) in enumerate(rows):
        held += Decimal(amount) * (1 if way == "进" else -1)
        lines.append(",".join([OWN, peer, "虚构乙" if peer == PEER else "虚构丙", f"2024-03-{day:02d} {clock[:5] if minute else clock}", amount, way,
                               f"{held}" if balances else "", "CNY", "转账", note, f"S{day:02d}{clock.replace(':', '')}" if numbers else ""]))
    return ("\n".join(lines) + "\n").encode()


def between(word, *, near=False, paid="", back=PEER):
    return [(1, "09:00:00", "1000.00", "进", "", PEER), (2, "10:00:00", "300.00", "出", paid, PEER),
            *([] if near else [(2, "10:03:00", "40.00", "出", "", OTHER)]),
            (2, "10:05:00", "300.00", "进", word, back), (4, "12:00:00", "100.00", "出", "", PEER)]


def state(client, case):
    """(certain, open) payments as the case page states them."""
    certainty = client.get(f"/api/v1/cases/{case}/stats").json()["certainty"]
    return certainty["confirmed"]["cnt"], certainty["open"]["cnt"]


def questions(case):
    return sorted((db.q_raw("select source_row from import_records where case_id=? and source_id=? and record_no=?",
                            [case, item["source_id"], item["record_no"]])[0]["source_row"], item["field"], item["state"])
                  for item in source_ledger.open_questions(case))


@pytest.mark.parametrize("word", ["冲账", "冲帐", "冲回", "记账差错，冲回", "冲抵", "冲借", "冲贷", "账务调整", "调账", "冲正-酒店房费"])
@pytest.mark.parametrize("balances", [True, False])
def test_a_written_reversal_without_proof_counts_open_with_its_payment(client, make_case, word, balances):
    case = make_case("open")
    _commit(client, case, preview(client, case, table(between(word, paid="货款"), balances=balances)))
    assert questions(case) == [(5, "status", "counted")]
    assert state(client, case) == (3, 2)


@pytest.mark.parametrize("word,near", [("冲正", False), ("冲正", True), ("冲账", True), ("冲正-货款", False), ("撤消", False)])
def test_a_proved_pair_leaves_and_asks_nothing(client, make_case, word, near):
    case = make_case("pair")
    _commit(client, case, preview(client, case, table(between(word, near=near, paid="货款"))))
    assert questions(case) == [] and state(client, case) == (2 if near else 3, 0)


@pytest.mark.parametrize("repeated", ["payment", "reversal"])
@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("balances,numbers,minute", [(False, False, False), (False, False, True), (False, True, True)])
def test_a_second_export_of_one_half_of_a_pair_is_open(client, make_case, repeated, first, balances, numbers, minute):
    """The first file holds the payment and its 冲正; the second repeats one of the two beside a payment of its own."""
    rows = between("冲正")
    half = rows[1] if repeated == "payment" else rows[3]
    files = [table(rows), table([half, (5, "08:00:00", "7.00", "出", "", PEER)], balances=balances, numbers=numbers, minute=minute)]
    case = make_case("half")
    for raw in files[::1 if first == 0 else -1]:
        _commit(client, case, preview(client, case, raw))
    confirmed, open_ = state(client, case)
    counted = db.q_raw("select count(*) n from case_source_effective_flows(?)", [case])[0]["n"]
    assert confirmed + open_ == counted and confirmed == 4, (confirmed, open_)
    assert counted == 4 or questions(case), "a row that counts beyond the certain ones asks"


def test_an_open_reversal_stays_open_after_a_restart_from_its_package(client, make_case):
    case = make_case("package")
    _commit(client, case, preview(client, case, table(between("冲账"))))
    before = state(client, case), questions(case)
    _, again = export_import(client, case)
    assert (state(client, again), questions(again)) == before == ((3, 2), [(5, "status", "counted")])


@pytest.mark.parametrize("heading", ["记账摘要", "入账附言", "Narration", "摘要"])
def test_a_reversal_in_the_remark_of_the_ledger_pairs(client, make_case, heading):
    """Fault 16: under 记账摘要 or Narration a written 冲正 was no summary, and no pair was found."""
    case = make_case("heading")
    _commit(client, case, preview(client, case, table(between("冲正")).decode().replace(",摘要,", f",{heading},", 1).encode()))
    assert questions(case) == [] and state(client, case) == (3, 0)


@pytest.mark.parametrize("heading", ["交易状态", "处理结果"])
@pytest.mark.parametrize("word,expected", [("失败", (4, 0)), ("已撤销", (4, 0)), ("", (5, 0)), ("余额不足", (4, 1)), ("已退汇", (4, 1)), ("REVERSED", (3, 2)), ("预授权", (4, 1))])
def test_only_a_written_failure_leaves_and_another_status_asks(client, make_case, heading, word, expected):
    """Fault 17, in a file without balances."""
    lines = table(between(""), balances=False).decode().splitlines()
    lines = [line + "," + (heading if at == 0 else word if at == 2 else "成功") for at, line in enumerate(lines)]
    case = make_case("status")
    _commit(client, case, preview(client, case, ("\n".join(lines) + "\n").encode()))
    assert state(client, case) == expected


@pytest.mark.parametrize("word", ["退汇", "他行退汇", "还款失败退回", "拒付退款", "预授权完成", "撤单退款", "交易关闭退款"])
def test_words_of_the_remark_take_no_row_out(client, make_case, word):
    """In the real files 848 payments say 退汇, and none of them is undone by that word."""
    case = make_case("words")
    _commit(client, case, preview(client, case, table(between(word, paid="货款"))))
    assert sum(state(client, case)) == 5


# What leaves, for a proof by balances and a number, balances alone, the number alone, and neither.
PROOF, NEEDED = ("pair",) * 4, ("pair", "ask", "pair", "ask")
JUDGED = [("冲正", "货款", PROOF), ("撤消", "", PROOF), ("冲正-货款", "货款", PROOF),
          # Another purpose stops a pair that nothing proves, and so does an obligation in the words.
          ("冲正-酒店房费", "货款", NEEDED), ("冲销 贷款", "贷款", NEEDED), ("冲账", "货款", NEEDED), ("冲回", "", NEEDED)]


@pytest.mark.parametrize("shape", ["plain", "minus", "no party"])
def test_a_reversal_is_judged_alike_in_one_file_and_over_two(client, make_case, shape):
    """Evidence before words (rulings of 2027-01-02): one table of cases, all in one file, and with each payment and its
    reversal in two files in both orders. Each case is an account of its own; another payment stands between the two rows."""
    before, after, wanted = [], [], {}
    for place, (word, paid, expected) in enumerate(JUDGED):
        for proof, (balances, number) in enumerate(((True, True), (True, False), (False, True), (False, False))):
            own, mark = f"11000000000000{place}{proof}011", f"{place}{proof}"
            head, *cells = [line.split(",") for line in table(between(word, paid=paid), balances=balances).decode().splitlines()]
            for line in cells:
                line[0], line[10] = own, f"{line[10]}{mark}"
            back = cells[3]
            if number:
                back[10] = cells[1][10]
            for line in (cells[1], back) if shape == "no party" else ():
                line[1] = line[2] = ""
            if shape == "minus":  # -300.00 出 takes 300.00 出 back.
                back[4], back[5] = "-300.00", "出"
            before += cells[:3]
            after += cells[3:]
            wanted[own] = word, balances, number, expected[proof]
    write = lambda rows: ("\n".join(",".join(line) for line in [head, *rows]) + "\n").encode()
    wrong = []
    for name, files in (("one", [write([*before, *after])]), ("two", [write(before), write(after)]), ("turned", [write(after), write(before)])):
        case = make_case(name)
        for raw in files:
            _commit(client, case, preview(client, case, raw))
        counted = Counter(own for row in db.q_raw("select payer_account,payee_account from case_source_effective_flows(?)", [case])
                          for own in row.values() if own in wanted)
        asked = Counter(row["own"] for item in source_ledger.open_questions(case) for row in db.q_raw(
            """select case when payer_account like '11000000000000%' then payer_account else payee_account end own
               from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
               join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.source_row=s.source_row
               where r.case_id=? and r.source_id=? and r.record_no=?""", [case, item["source_id"], item["record_no"]]))
        for own, (*what, expected) in wanted.items():
            if (got := (counted[own], asked[own])) != ((3, 0) if expected == "pair" else (5, 1)):
                wrong.append((name, *what, expected, got))
    assert not wrong, wrong


def statement(*rows):
    """(clock, amount, way, balance, summary, number, party, status) as one statement of 2024-03-02."""
    head = "本方账号,对方账号,对方户名,交易时间,交易金额,收付标志,余额,交易币种,交易类型,摘要,交易流水号,交易是否成功"
    return ("\n".join([head, *(f"{OWN},{peer},{'虚构乙' if peer == PEER else '虚构丙' if peer else ''},2024-03-02 {clock},{amount},{way},{balance},CNY,转账,{note},{number},{success}"
                                for clock, amount, way, balance, note, number, peer, success in (
                                    ("09:00:00", "1000.00", "进", "5000.00", "", "Z00000001", PEER, "成功"), *rows))]) + "\n").encode()


PAID = ("10:00:00", "300.00", "出", "4700.00", "", "B77777777", PEER, "成功")


@pytest.mark.parametrize("word", ["冲正", "冲销货款"])
@pytest.mark.parametrize("why,rows,wanted,asked", [
    ("a batch number: another party's payment came back, which this statement does not show",
     [PAID, ("10:05:00", "300.00", "进", "4700.00", "{}", "B77777777", OTHER, "成功")], None, {4}),
    ("the first try failed: the second one stays",
     [("10:00:00", "300.00", "出", "5000.00", "", "B77777777", PEER, "失败"), ("10:01:00", "300.00", "进", "5000.00", "{}", "B77777777", PEER, "成功"),
      ("10:02:00", "300.00", "出", "4700.00", "", "B77777777", PEER, "成功")], None, None),
    ("words for paying again are the new payment",
     [PAID, ("10:01:00", "300.00", "出", "4400.00", "{}后重新付款", "B77777777", PEER, "成功")], (3, 0), set())])
def test_a_shared_number_proves_no_pair_by_itself(client, make_case, word, why, rows, wanted, asked):
    case = make_case("shared")
    _commit(client, case, preview(client, case, statement(*([cell.replace("{}", word) for cell in row] for row in rows))))
    counted = db.q_raw("select trade_time from case_source_effective_flows(?) order by trade_time", [case])
    if asked:
        # 冲正 names no payment it may belong to; the other words stand beside one, which is open with them.
        assert state(client, case) == ((2, 1) if word == "冲正" else (1, 2)) and {row for row, *_ in questions(case)} == asked
    elif wanted is None:
        assert "10:02:00" in str(counted[-1]["trade_time"])  # 冲正 leaves with the failed try; what is open asks.
        assert len(counted) == (2 if word == "冲正" else 3) and bool(questions(case)) == (word != "冲正")
    else:
        assert state(client, case) == wanted and {row for row, *_ in questions(case)} == asked


def test_a_short_or_common_number_proves_nothing(client, make_case):
    """A number of four characters, one that three postings bear, and one that comes again on another day (rulings of 2027-01-02)."""
    def book(number, later, third=""):
        rows = [("2024-03-02 10:00:00", "300.00", "出", "4700.00", "货款", number), ("2024-03-02 10:03:00", "40.00", "出", "4660.00", "", third or "S0000000002"),
                (f"{later} 10:05:00", "300.00", "进", "4960.00", "冲销货款", number)]
        head = "本方账号,对方账号,对方户名,交易时间,交易金额,收付标志,余额,交易币种,交易类型,摘要,交易流水号"
        return ("\n".join([head, *(f"{OWN},{PEER},虚构乙,{time},{amount},{way},{balance},CNY,转账,{note},{number}" for time, amount, way, balance, note, number in rows)]) + "\n").encode()
    for name, raw in (("short", book("7777", "2024-03-02")), ("common", book("777777", "2024-03-02", "777777")), ("days", book("B77777777", "2024-03-06"))):
        case = make_case(name)
        _commit(client, case, preview(client, case, raw))
        assert state(client, case) == (1, 2) and [row for row, *_ in questions(case)] == [4], name


@pytest.mark.parametrize("files", ["one", "again", "before"])
def test_one_number_on_two_postings_proves_them_however_often_they_are_printed(client, make_case, files):
    """The bank prints one balance on both rows, and the words name what was paid (fault 24)."""
    rows = [("10:00:05", "300.00", "出", "5000.00", "货款", "K17000001", PEER, "成功"), ("10:00:30", "300.00", "出", "5000.00", "冲销 货款", "K17000001", PEER, "成功"),
            ("11:00:00", "50.00", "出", "4950.00", "日常", "K17000002", OTHER, "成功")]
    raw = statement(*rows)
    lines = raw.decode().splitlines()
    turned = ("\n".join([lines[0], *lines[:0:-1]]) + "\n").encode()
    case = make_case("prints")
    for content in {"one": [raw], "again": [raw, turned], "before": [turned, raw]}[files]:
        _commit(client, case, preview(client, case, content))
    assert state(client, case) == (2, 0) and questions(case) == []


def test_two_fees_of_one_amount_each_go_back_with_their_own_reversal(client, make_case):
    """Each reversal names its original and repeats its text, in which a common word stands (fault 25)."""
    fee = "对公跨行普通转账汇款手续费"
    rows = [("10:00:00", "10.00", "出", "4990.00", fee, "000164201", "", "成功"), ("10:03:00", "10.00", "出", "4980.00", fee, "000164505", "", "成功"),
            ("10:30:00", "10.00", "进", "4990.00", f"冲正700000164201/{fee}", "000171301", "", "成功"),
            ("10:30:07", "10.00", "进", "5000.00", f"冲正700000164505/{fee}", "000171302", "", "成功")]
    case = make_case("fees")
    _commit(client, case, preview(client, case, statement(*rows)))
    assert state(client, case) == (1, 0) and questions(case) == []


def test_an_amount_nobody_can_read_does_not_stop_the_file(client, make_case):
    """Fault 23: two rows marked as reversals, the second amount no number."""
    raw = (f"本方账号,对方账号,交易时间,支出,收入,余额,冲正标志\n{OWN},{PEER},2024-03-02 10:00:00,137.25,,48327.50,是\n"
           f"{OWN},{PEER},2024-03-02 10:01:00,abc,,48190.25,是\n").encode()
    case = make_case("unread")
    view = preview(client, case, raw)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1, "invalid_amount": 1}
    _commit(client, case, view)
    assert state(client, case) == (0, 1)
