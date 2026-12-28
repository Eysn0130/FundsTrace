"""Holds, unreadable statuses and denials against the balances (user rulings of 2026-12-24).

A row that a word or a status leaves in doubt counts, unless the balances show
that it moved nothing: its own repeats the one before it, and without it the
rows on either side still join by their own amounts. A gap beside it, or a
balance that moved, never makes it a limit change. All values are synthetic
and worked by hand.
"""
import csv
import io
import random

import pytest

from app import table_import

OWN, PEER = "6200990000000001", "6200990000000002"
HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "账户余额", "交易类型", "交易状态", "备注"]


def row(time, flag, amount, balance, kind="转账", status="成功", note=""):
    return [time, OWN, PEER, flag, amount, balance, kind, status, note]


def read(rows, head=HEAD):
    """For each row whether it counts ("A"), is a limit change ("x"), failed ("f"), waits for its status ("?") or else ("-")."""
    raw = io.StringIO()
    csv.writer(raw).writerows([head, *rows])
    plan = table_import.parse(raw.getvalue().encode(), suffix=".csv", _ordinary_source_posting=True,
                              _amount_sign=True, _structure_reading=True)
    marks = {"limit_change": "x", "failed_transaction": "f", "unknown_status": "?"}
    return "".join("A" if record["disposition"] == "accepted" else marks.get(record["reason_code"], "-")
                   for record in plan["records"])


def hours(rows):
    return [[f"2026-07-01 {10 + place}:00:00", *cells[1:]] for place, cells in enumerate(rows)]


HELD = [row("", "进", "500", "500"), row("", "出", "100", "500", "冻结"), row("", "进", "100", "500", "解冻"), row("", "出", "30", "470")]


@pytest.mark.parametrize("day", ["", "2026-07-01", "2026-07-01 10:00:00"])
def test_a_hold_and_its_release_move_nothing_in_either_order_of_the_page(day):
    rows = [[day, *cells[1:]] for cells in HELD] if day else hours(HELD)
    assert read(rows) == read(rows[::-1]) == "AxxA"


def test_several_holds_in_a_row_and_at_the_end_of_the_table():
    rows = [row("", "进", "500", "500"), row("", "出", "100", "500", "冻结"), row("", "出", "200", "500", "司法冻结"),
            row("", "出", "50", "500", "圈存"), row("", "出", "30", "470")]
    assert read(hours(rows)) == "AxxxA"
    assert read(hours([*rows, row("", "出", "70", "470", "止付"), row("", "进", "70", "470", "预授权")])) == "AxxxAxx"
    assert read(hours(HELD[:3])) == "Axx" and read(hours(HELD[:2])) == "Ax"


@pytest.mark.parametrize("rows,reading", [
    # 300 out and 300 back leave the balance where it was, whether or not either moved: both count.
    ([("出", "300", "", "转账", "处理中"), ("进", "300", "500", "圈存")], "AAA"),
    ([("出", "300", "", "转账", "处理中"), ("进", "300", "500", "圈存"), ("出", "100", "400")], "AAAA"),
    ([("出", "300", "", "冻结"), ("进", "300", "500", "解冻"), ("出", "100", "400")], "AAAA"),
    ([("出", "300", "", "冻结"), ("进", "300", "", "解冻"), ("出", "100", "400")], "AAAA"),
    # Every balance is written and stands still, or no sum of the rows but none of them reaches it.
    ([("出", "300", "500", "冻结"), ("进", "300", "500", "解冻"), ("出", "100", "400")], "AxxA"),
    ([("出", "300", "500", "冻结"), ("进", "300", "", "解冻"), ("出", "100", "400")], "AxxA"),
    ([("出", "300", "", "冻结"), ("出", "200", "", "冻结"), ("出", "100", "400")], "AxxA"),
    ([("出", "300", "", "转账", "处理中"), ("进", "200", "500", "圈存")], "A?x"),
])
def test_a_hold_beside_a_row_without_a_balance_is_out_only_where_nothing_else_explains_the_next(rows, reading):
    assert read(hours([row("", "进", "500", "500"), *(row("", *cells) for cells in rows)])) == reading


NOW = "2026-07-01 11:00:00"


@pytest.mark.parametrize("batch,reading", [
    # Rows of one moment print the last balance, 600 after 500: together they moved it, so all count.
    ([("进", "70", "600", "转账"), ("进", "30", "600", "解冻")], "AAAA"),
    ([("进", "30", "600", "圈存"), ("进", "50", "600", "解冻"), ("进", "20", "600", "解冻")], "AAAAA"),
    ([("进", "130", "600", "转账"), ("出", "30", "600", "冻结")], "AAAA"),
    # The others alone make up the 100, wherever the hold stands among them: it moved nothing.
    ([("进", "100", "600", "转账"), ("出", "30", "600", "冻结")], "AAxA"),
    ([("出", "30", "600", "冻结"), ("进", "100", "600", "转账")], "AxAA"),
    ([("进", "70", "600", "转账"), ("出", "40", "600", "冻结"), ("进", "30", "600", "转账")], "AAxAA"),
])
def test_rows_of_one_moment_that_print_one_balance_are_added_up(batch, reading):
    rows = [["2026-07-01 10:00:00", *row("", "进", "500", "500")[1:]], *([NOW, *row("", *cells)[1:]] for cells in batch),
            ["2026-07-01 12:00:00", *row("", "出", "10", "590")[1:]]]
    assert read(rows) == reading and read(rows[::-1]) == reading[::-1]


def test_a_moment_the_page_opens_with_proves_no_hold():
    """What stood before 70 and 30 is not written: the 30 may have moved too, and counts with a question."""
    rows = [[NOW, *row("", *cells)[1:]] for cells in (("进", "70", "600", "转账"), ("进", "30", "600", "解冻"))]
    after = ["2026-07-01 12:00:00", *row("", "出", "10", "590")[1:]]
    assert read([*rows, after]) == "AAA" and read([after, *rows[::-1]]) == "AAA"
    # Another second is another balance.
    assert read([["2026-07-01 10:59:59", *rows[0][1:]], rows[1], after]) == "AxA"


def test_a_hold_whose_balance_moved_by_its_amount_is_a_payment():
    """Four rows of a real ledger read as 余额未变 though each balance was the one before less the amount."""
    rows = [row("", "进", "500", "500"), row("", "出", "100", "400", "冻结"), row("", "出", "50", "350", "止付"),
            row("", "出", "70", "280", "圈存"), row("", "出", "30", "250", "预授权"), row("", "出", "10", "240")]
    for time in ("", "2026-07-01", "2026-07-01 10:00:00"):
        assert read([[time, *cells[1:]] for cells in rows] if time else hours(rows)) == "AAAAAA"
    assert read(hours([row("", "进", "500", "500"), row("", "出", "100", "", "冻结"), row("", "出", "30", "370")])) == "AAA"


@pytest.mark.parametrize("above", ["900", "1050", ""])
def test_a_hold_below_a_gap_counts(above):
    """Two rows of a real ledger: what stands above does not lead to the balance, and the next row goes on from it."""
    rows = [row("", "进", "20", "880"), row("", "进", "20", above), row("", "出", "100", "300", "冻结"), row("", "出", "30", "270"),
            row("", "出", "20", "250")]
    assert read(hours(rows)) == "AAAAA"


def test_a_balance_that_repeats_beside_a_gap_proves_nothing():
    """The balance stands still, but the rows on either side do not join without the hold."""
    assert read(hours([row("", "进", "20", "500"), row("", "出", "100", "500", "冻结"), row("", "出", "30", "120"),
                       row("", "出", "20", "100")])) == "AAAA"


@pytest.mark.parametrize("status,counts", [
    ("未拒付", True), ("未失败", True), ("没有失败", True), ("无拒付", True), ("撤销失败", True), ("冲正失败", True), ("失败后重发成功", True),
    ("付款失败，款项已到账户", True), ("付款失败冲正", True),
    ("", True), ("处理中", True), ("77", True), ("交易已撤销", False), ("交易作废", False), ("订单已取消", False), ("已关闭", False),
    ("交易失败", False), ("未成功", False), ("已拒付", False), ("重发成功后失败", False), ("Declined", False), ("voided", False)])
def test_only_a_recorded_failure_or_withdrawal_leaves_a_row_out(status, counts):
    rows = hours([row("", "进", "500", "500"), row("", "出", "100", "400", status=status), row("", "出", "30", "370" if counts else "470")])
    assert read(rows) == ("AAA" if counts else "AfA")


def test_words_of_the_parties_cancel_nothing():
    for words in ("交易已撤销", "交易作废", "交易失败", "已拒付", "未失败"):
        assert read(hours([row("", "进", "500", "500"), row("", "出", "100", "400", note=words), row("", "出", "30", "370")])) == "AAA"


@pytest.mark.parametrize("heading", ["是否失败", "是否拒付", "交易是否失败"])
def test_a_column_that_asks_for_a_failure_is_read_the_other_way(heading):
    head = [heading if name == "交易状态" else name for name in HEAD]
    rows = hours([row("", "进", "500", "500", status="否"), row("", "出", "100", "500", status="是"), row("", "出", "30", "470", status="")])
    assert read(rows, head) == "AfA"


def test_a_status_that_cannot_be_read_waits_only_where_nothing_moved():
    still = [row("", "进", "500", "500"), row("", "出", "100", "500", status="处理中"), row("", "出", "100", "500", status="处理中"), row("", "出", "30", "470")]
    moved = [row("", "进", "500", "500"), row("", "出", "100", "400", status="处理中"), row("", "出", "100", "300", status="处理中"), row("", "出", "30", "270")]
    assert (read(hours(still)), read(hours(moved))) == ("A??A", "AAAA")


def asked(rows, head=HEAD):
    """The places of the rows that leave 2+1 a question."""
    raw = io.StringIO()
    csv.writer(raw).writerows([head, *rows])
    plan = table_import.parse(raw.getvalue().encode(), suffix=".csv", _ordinary_source_posting=True,
                              _amount_sign=True, _structure_reading=True)
    return [place for place, record in enumerate(plan["records"]) if "amount_sign_question" in record["details"]]


@pytest.mark.parametrize("kind,asks", [("冻结", True), ("司法冻结", True), ("预授权撤销", True), ("圈存", True), ("额度调整", True), ("临时额度调高", True),
                                       ("冻结资金转入", False), ("圈存转账", False), ("校园卡圈存", False), ("解冻扣费", False),
                                       ("未冻结", False), ("转账", False)])
def test_without_a_balance_column_a_flag_and_a_sum_count_whatever_the_words(kind, asks):
    """Coordinator's ruling of 2026-12-24: money loaded on a campus card was left out for the word 圈存.
    Only the bank's whole type is worth a question."""
    head = [name for name in HEAD if name != "账户余额"]
    rows = [cells[:5] + cells[6:] for cells in hours([row("", "进", "500", ""), row("", "出", "100", "", kind), row("", "出", "30", "", note=kind)])]
    assert (read(rows, head), asked(rows, head)) == ("AAA", [1] if asks else [])


@pytest.mark.parametrize("words", ["校园卡圈存", "电子钱包圈存", "解冻扣费", "圈存", "冻结", "额度调整"])
@pytest.mark.parametrize("column", ["交易类型", "备注"])
def test_a_load_or_a_release_fee_is_a_payment_by_its_balance_and_only_a_still_balance_is_not(words, column):
    moved = [row("", "进", "500", "500"), row("", "出", "100", "400"), row("", "出", "30", "370")]
    still = [row("", "进", "500", "500"), row("", "出", "100", "500"), row("", "出", "30", "470")]
    for rows in (moved, still):
        rows[1][HEAD.index(column)] = words
    limit = words != "额度调整" or column == "交易类型"
    assert (read(hours(moved)), asked(hours(moved))) == ("AAA", [])
    assert read(hours(still)) == ("AxA" if limit else "AAA")


def test_a_type_that_is_a_hold_beside_no_direction_is_left_out_with_a_question():
    head = [name for name in HEAD if name != "账户余额"]
    rows = [cells[:5] + cells[6:] for cells in hours([row("", "进", "500", ""), row("", "", "100", "", "冻结"), row("", "", "30", "", "额度调整")])]
    assert (read(rows, head), asked(rows, head)) == ("Axx", [1, 2])


def test_no_payment_of_a_whole_ledger_is_ever_read_as_a_limit_change():
    """Three hundred random ledgers with every row and balance present, in both orders of the page."""
    for seed in range(300):
        choose = random.Random(seed)
        balance, rows, moves = choose.choice((0, 500, 1000)), [], []
        amounts = choose.choice(([100, 50], [100, 200, 300], range(1, 400)))
        clock = choose.choice(("2026-07-01 1{0}:00:00", "2026-07-0{0}", "2026-07-0{1}", "2026-07-01"))
        for place in range(choose.randint(3, 8)):
            doubt, amount, flag = choose.random() < .5, choose.choice(amounts), choose.choice("进出")
            moving = not doubt or choose.random() < .4
            if moving:
                flag = "进" if balance < amount else flag
                balance += amount if flag == "进" else -amount
            word, where = choose.choice(("冻结", "解冻", "圈存", "止付")), choose.random()
            rows.append(row(clock.format(place + 1, place // 3 + 1), flag, str(amount), str(balance), word if doubt and where < .5 else "转账",
                            "处理中" if doubt and where > .8 else "成功", word if doubt and .5 <= where <= .8 else ""))
            moves.append(moving)
        if seed % 2:
            rows.reverse()
            moves.reverse()
        assert not any(mark in "x?" for mark, moving in zip(read(rows), moves) if moving), (seed, rows, read(rows))


BOTH = [*HEAD[:8], "处理结果", "备注"]


def both(one, two, balances=("400", "370"), head=BOTH):
    """A payment of 100 whose two status columns say ``one`` and ``two``, between two that both succeeded."""
    rows = [row("", "进", "500", "500"), row("", "出", "100", balances[0], status=one), row("", "出", "30", balances[1])]
    return read([[*cells[:8], two if at == 1 else "成功", cells[8]] for at, cells in enumerate(hours(rows))], head)


@pytest.mark.parametrize("one,two", [("成功", "失败"), ("失败", "成功"), ("交易失败", "已到账"), ("success", "failed"), ("交易成功", "已撤销"),
                                     ("付款失败:余额不足", "交易成功"), ("支付完成", "未支付"),
                                     ("失败", "正常"), ("失败", "已完成"), ("失败", "处理成功")])
def test_a_success_beside_a_failure_is_settled_by_the_balances(one, two):
    """One status column records a success, the other a failure (ruling of 2026-12-24): what the balances show moved
    counts, what they show stood still does not, and where they show neither the row counts."""
    assert both(one, two) == "AAA"
    assert both(one, two, ("500", "470")) == "AfA"
    assert both(one, two, ("", "")) == both(one, two, ("777", "55")) == "AAA"


@pytest.mark.parametrize("one,two", [("失败", ""), ("失败", "失败"), ("失败", "-"), ("失败", "已处理"),
                                     ("失败", "受理成功"), ("失败", "处理中"), ("失败", "请求成功"), ("失败", "77"), ("失败", "未拒付")])
def test_a_failure_that_no_success_contradicts_stands(one, two):
    assert both(one, two, ("500", "470")) == both(two, one, ("500", "470")) == both(one, two, ("", "")) == "AfA"


@pytest.mark.parametrize("heading,yes,no", [("是否成功", "是", "否"), ("交易是否成功", "1", "否"), ("是否失败", "否", "是"), ("是否到账", "是", "否")])
def test_an_answer_can_be_the_success_beside_a_failure(heading, yes, no):
    head = [*HEAD[:8], heading, "备注"]
    def reading(answer, balances):
        rows = [row("", "进", "500", "500"), row("", "出", "100", balances[0], status="失败"), row("", "出", "30", balances[1])]
        return read([[*cells[:8], answer if at == 1 else yes, cells[8]] for at, cells in enumerate(hours(rows))], head)
    assert [reading(yes, balances) for balances in (("400", "370"), ("500", "470"), ("", ""))] == ["AAA", "AfA", "AAA"]
    assert reading(no, ("", "")) == "AfA"


def test_a_payment_not_refused_is_no_success_beside_a_failure():
    head = [*HEAD[:8], "是否拒付", "备注"]
    rows = [row("", "进", "500", "500"), row("", "出", "100", "", status="失败"), row("", "出", "30", "")]
    assert read([[*cells[:8], "否", cells[8]] for cells in hours(rows)], head) == "AfA"


def test_only_the_balances_answer_a_contradicted_status_without_a_question():
    """Whether each payment is asked about, and what an uncounted one says."""
    def records(balances):
        rows = [row("", "进", "500", "500"), row("", "出", "100", balances[0], status="成功"), row("", "出", "30", balances[1])]
        raw = io.StringIO()
        csv.writer(raw).writerows([BOTH, *([*cells[:8], "失败" if at == 1 else "成功", cells[8]] for at, cells in enumerate(hours(rows)))])
        return table_import.parse(raw.getvalue().encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True,
                                  _structure_reading=True)["records"]
    asked = lambda found: [table_import.table_amount_sign.QUESTION in record["details"] for record in found]
    assert asked(records(("400", "370"))) == [False] * 3
    assert asked(records(("", ""))) == [False, True, False]
    stood = records(("500", "470"))
    assert asked(stood) == [False] * 3 and stood[1]["details"]["reported_status"] == "explicit_failure"
    assert "没有动账" in stood[1]["details"]["reason"]


@pytest.mark.parametrize("offset", ["+08:00", "+09:00", "+00:00", "-03:00"])
def test_a_hold_cannot_borrow_its_predecessor_from_another_clock(offset):
    rows = [row("2026-07-01 10:00:00", "进", "500", "500"), row("2026-07-01 12:00:00", "出", "30", "470"),
            row(f"2026-07-01T19:00:00{offset}", "出", "100", "500", "冻结")]
    assert (read(rows), asked(rows)) == ("AAA", [2])


@pytest.mark.parametrize("clocks", [
    ("2026-07-01 10:00:00", "2026-07-01 12:00:00", "2026-07-01 11:00:00"),
    ("2026-07-01T10:00:00Z", "2026-07-01T12:00:00Z", "2026-07-01T19:00:00+08:00"),
])
def test_a_hold_with_a_comparable_standing_balance_does_not_count(clocks):
    rows = [row(clocks[0], "进", "500", "500"), row(clocks[1], "出", "30", "470"),
            row(clocks[2], "出", "100", "500", "冻结")]
    assert (read(rows), asked(rows)) == ("AAx", [])


@pytest.mark.parametrize("before,expected", [("500", "AAx"), ("600", "AAA")])
def test_a_hold_can_still_use_its_own_before_and_after_balances_with_mixed_clocks(before, expected):
    rows = [row("2026-07-01 10:00:00", "进", "500", "500"), row("2026-07-01 12:00:00", "出", "30", "470"),
            row("2026-07-01T19:00:00+08:00", "出", "100", "500", "冻结")]
    head = [*HEAD[:5], "交易前账面余额", "交易后账面余额", *HEAD[6:]]
    rows = [[*cells[:5], start, *cells[5:]] for cells, start in zip(rows, ("0", "500", before))]
    assert (read(rows, head), asked(rows, head)) == (expected, [])


@pytest.mark.parametrize("stamp,adjacent", [
    ("2026-07-01T19:00:00+08:00", False),
    ("2026-07-01T19:00:00+00:00", False),
    ("2026-07-01 11:00:00", True),
])
def test_only_a_comparable_reversal_can_interrupt_the_local_balance_chain(stamp, adjacent):
    rows = [row("2026-07-01 09:00:00", "进", "500", "500"), row("2026-07-01 10:00:00", "", "100", "400"),
            row("2026-07-01 12:00:00", "出", "30", "370"), row(stamp, "进", "100", "", "冲正")]
    raw = io.StringIO()
    csv.writer(raw).writerows([HEAD, *rows])
    plan = table_import.parse(raw.getvalue().encode(), suffix=".csv", _ordinary_source_posting=True,
                              _amount_sign=True, _structure_reading=True)
    _, payment, _, reversal = plan["records"]
    assert reversal["details"]["possible_reversal_pair"] == ("3" if adjacent else "")
    if adjacent:
        assert payment["reason_code"] == "missing_direction"
        assert payment["details"]["possible_reversal_pair"] == "5"
    else:
        assert payment["disposition"] == "accepted" and "possible_reversal_pair" not in payment["details"]
        assert payment["details"]["direction_basis"] == "source_running_balance"
        assert plan["rows"][1]["payer_account"] == OWN and str(plan["rows"][1]["amount"]) == "100.00"


@pytest.mark.parametrize("local", [True, False])
def test_an_incomparable_credit_can_be_the_predecessor_of_a_hold(local):
    rows = [row("2026-07-01T10:00:00Z", "进", "500", "500"),
            row("2026-07-01 11:00:00" if local else "2026-07-01T14:00:00Z", "进", "100", "600"),
            row("2026-07-01T12:00:00Z", "出", "100", "500", "冻结"),
            row("2026-07-01T13:00:00Z", "出", "30", "470")]
    assert read(rows) == ("AAAA" if local else "AAxA")
