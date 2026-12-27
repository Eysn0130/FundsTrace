"""冲账 names a reversal only beside an original the balance or the number proves, and a payment of the day may
name its counterparty another way than its reversal does (2026-12-24)."""
import pytest

from app import table_amount_sign
from test_reversal_needs_evidence import A, AFTER, B, BEFORE, C, PAID, _book, _read

BACK_AT = ("09:00:40", B, "20.00", "进", "105.00", "")


@pytest.mark.parametrize("why,rows", [
    ("the balance comes back", [PAID, (*BACK_AT, "冲账")]),
    ("written with another character", [PAID, (*BACK_AT, "当日冲帐")]),
    ("one number, no balance", [(*PAID[:4], "", *PAID[5:]), (*BACK_AT[:4], "", "SYN-LONG-7", "冲账")]),
    ("one number, the balance between", [PAID, ("09:00:20", C, "3.00", "出", "82.00", "SYN-8", "转账"),
                                         ("15:00:00", B, "20.00", "进", "102.00", "SYN-LONG-7", "冲账")]),
    ("a reversal that names the account itself", [PAID, (*BACK_AT[:1], A, *BACK_AT[2:], "冲正")]),
    # The balance is exactly what it was before the payment: whatever party is written (ruling of 2026-12-27).
    ("a reversal of another party", [PAID, (*BACK_AT[:1], C, *BACK_AT[2:], "冲正")]),
    ("a reversal just after that names the account itself, no balance", [
        (*PAID[:4], "", *PAID[5:]), (*BACK_AT[:1], A, *BACK_AT[2:4], "", "", "冲正")]),
    ("a 冲账 with the payment's flag and number and a minus, no balance", [
        (*PAID[:4], "", *PAID[5:]), ("09:00:40", B, "-20.00", "出", "", "SYN-LONG-7", "冲账")]),
])
def test_a_proven_original_is_taken_back(client, make_case, why, rows):
    paired, _, records = _book(client, make_case, rows, "")
    assert paired == {3, len(rows) + 2}, why
    assert {row: records[row]["details"]["reversal_role"] for row in paired} == {3: "reversed", len(rows) + 2: "reversal"}, why


@pytest.mark.parametrize("why,rows,marked", [
    ("冲账, no balance and no number", [(*PAID[:4], "", "", "转账"), (*BACK_AT[:4], "", "", "冲账")], False),
    ("冲账, the balance does not come back", [
        PAID, ("09:00:20", C, "3.00", "出", "82.00", "SYN-8", "转账"), ("15:00:00", B, "20.00", "进", "102.00", "", "冲账")], False),
    ("冲账 with nothing before it", [("09:00:00", B, "20.00", "进", "125.00", "", "冲账")], False),
    ("a 冲账 that failed", [PAID, (*BACK_AT, "冲账失败")], False),
    ("a reversal of another party, no balance", [(*PAID[:4], "", *PAID[5:]), (*BACK_AT[:1], C, *BACK_AT[2:4], "", "", "冲正")], True),
    ("a reversal that leaves the payment's balance, and the next row goes on from it", [
        PAID, (*BACK_AT[:4], "85.00", "", "冲正"), ("09:05:00", C, "1.00", "出", "84.00", "SYN-8", "转账"),
        ("09:06:00", C, "20.00", "进", "104.00", "SYN-10", "转账"), ("09:07:00", C, "1.00", "进", "105.00", "SYN-11", "转账")], None),
    ("冲账 of another party", [PAID, (*BACK_AT[:1], C, *BACK_AT[2:], "还款冲账")], True),
    ("冲账 weeks later with nothing between", [
        ("2030-05-10 09:00:00", B, "20.00", "出", "85.00", "", "转账"), ("2030-06-01 09:00:00", B, "20.00", "进", "105.00", "", "货款冲账")], False),
    ("冲账 the day after with nothing between", [
        ("2030-05-31 09:00:00", B, "20.00", "出", "85.00", "", "转账"), ("2030-06-01 09:00:00", B, "20.00", "进", "105.00", "", "货款冲账")], False),
    ("冲账 of the same flag and number, no balance", [(*PAID[:4], "", *PAID[5:]), (*PAID[:4], "", "SYN-LONG-7", "冲账")], False),
    ("a word that is not 冲账", [PAID, (*BACK_AT, "话费冲账户")], False),
    ("two payments of the day, neither to the party it names", [
        PAID, ("09:00:20", "", "20.00", "出", "65.00", "", "转账"), ("09:00:30", C, "7.00", "出", "58.00", "", "转账"),
        ("09:00:40", "000999", "20.00", "进", "78.00", "", "冲正")], None),
    ("the day before, the party written another way", [
        ("2030-05-31 09:00:00", B, "20.00", "出", "", "", "转账"), ("2030-06-01 07:00:00", C, "20.00", "进", "", "", "冲正")], True),
    ("rows between and no balance, the party written another way", [
        (*PAID[:4], "", "", "转账"), ("09:00:20", "000999", "3.00", "出", "", "SYN-8", "转账"),
        ("09:00:40", C, "20.00", "进", "", "", "冲正")], True),
])
def test_an_unproven_one_counts(client, make_case, why, rows, marked):
    paired, _, records = _book(client, make_case, rows, "")
    if marked is None:
        assert paired == ({4, 6} if "names" in why else set()), why  # The one that names no party.
        return
    assert not paired, why
    record = records[len(rows) + 2]
    assert record["disposition"] == "imported" and ("reversal_role" in record["details"]) is marked, why


NAMED = ["交易时间", "本方账号", "对方账号", "对方户名", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]


def _named(paid, back, number=("", ""), balance=("85.00", "105.00")):
    """A payment and its 冲账 half a minute later, each with the (account, name) it writes of its counterparty."""
    return [["2030-06-01 08:00:00", A, C, "合成丙", "5.00", "进", "105.00", "CNY", "SYN-0", "转账"],
            ["2030-06-01 09:00:00", A, *paid, "20.00", "出", balance[0], "CNY", number[0], "转账"],
            ["2030-06-01 09:00:30", A, *back, "20.00", "进", balance[1], "CNY", number[1], "冲账"],
            ["2030-06-01 23:00:00", A, C, "合成丙", "1.00", "出", "104.00", "CNY", "SYN-9", "转账"]]


@pytest.mark.parametrize("why,paid,back", [
    ("one side blank", (B, "合成乙"), ("", "")),
    ("a name beside an account", ("", "合成乙"), (B, "")),
    ("a masked name", ("", "合成乙某人"), ("", "合**人")),
    ("a masked account", ("6200000000000011234", "合成乙"), ("620000******1234", "")),
    ("the last digits of the account", ("6200000000000011234", "合成乙"), ("1234", "合成乙")),
    ("full width and a note in brackets", ("", "合成ＡＢ商贸（测试）"), ("", "合成ab商贸")),
    ("a name cut short", ("", "合成甲乙商贸有限公司"), ("", "合成甲乙商贸")),
    ("the bank's own subject", (B, "SYNTHETIC"), ("A000000000000000001", "合成待处理汇出汇款")),
    ("the bank itself", (B, "合成乙"), ("A000000000000000002", "合成银行")),
    ("the bank's own business hall", (B, "合成乙"), ("A000000000000000002", "合成银行某地分行营业部")),
    ("the bank's short name", (B, "合成乙"), ("A000000000000000002", "中国建行")),
    ("the bank's full name and its branch", (B, "合成乙"), ("A000000000000000002", "合成银行股份有限公司(某地分行)")),
    ("a subject at the end of the name", (B, "合成乙"), ("A000000000000000003", "合成暂收款项")),
    ("a middle part of the name", ("", "某地合成甲乙商贸有限公司"), ("", "合成甲乙商贸")),
])
def test_a_party_written_another_way_is_no_other_party(client, make_case, why, paid, back):
    paired, _, records = _read(client, make_case, _named(paid, back), NAMED)
    assert paired == {3, 4}, why
    assert [records[row]["details"]["reversal_role"] for row in (3, 4)] == ["reversed", "reversal"], why


def test_a_minus_beside_the_payments_flag_takes_a_masked_party_back(client, make_case):
    rows = _named(("", "合成乙"), ("", "合*"), ("SYN-LONG-7", "SYN-LONG-7"), ("", ""))
    rows[2][4:6] = ["-20.00", "出"]
    paired, _, _ = _read(client, make_case, rows, NAMED)
    assert paired == {3, 4}


@pytest.mark.parametrize("why,paid,back,number,balance", [
    ("two names, the balance back", ("", "合成乙"), ("", "合成丁"), ("", ""), ("85.00", "105.00")),
    ("two accounts, the balance back", (B, "合成乙"), ("6200000000000099999", "合成乙"), ("", ""), ("85.00", "105.00")),
    ("two masked names of other letters", ("", "合成乙"), ("", "测*丁"), ("", ""), ("85.00", "105.00")),
    ("a longer name of another person", ("", "合成甲乙"), ("", "合成甲"), ("", ""), ("85.00", "105.00")),
    ("two companies told apart in brackets", ("", "合成科技(甲地)有限公司"), ("", "合成科技（乙地）有限公司"), ("", ""), ("85.00", "105.00")),
    ("the last digits of the account under another name", ("6200000000000011234", "合成乙"), ("1234", "测试丁"), ("", ""), ("85.00", "105.00")),
    ("a merchant whose name ends like a branch", ("", "合成乙"), ("", "合成证券营业部"), ("", ""), ("85.00", "105.00")),
    ("a place whose name holds a subject", ("", "合成乙"), ("", "合成过渡安置中心"), ("", ""), ("85.00", "105.00")),
    ("a person whose name ends like a bank's", ("", "合成乙"), ("", "合建行"), ("", ""), ("85.00", "105.00")),
    ("a company and one of another place", ("", "合成科技有限公司"), ("", "某地合成科技有限公司"), ("", ""), ("85.00", "105.00")),
    ("two banks", ("", "合成甲银行"), ("", "测试乙银行"), ("", ""), ("85.00", "105.00")),
    ("two names, one number, no balance", ("", "合成乙"), ("", "合成丁"), ("SYN-LONG-7", "SYN-LONG-7"), ("", "")),
])
def test_an_offset_of_plainly_another_party_counts_and_names_the_row_it_may_take_back(
        client, make_case, why, paid, back, number, balance):
    paired, flows, records = _read(client, make_case, _named(paid, back, number, balance), NAMED)
    assert not paired and len(flows) == 4, why
    details = records[4]["details"]
    assert (details["reversal_role"], details["possible_reversal_pair"]) == ("reversal", "3"), why
    assert "对方不同" in details["possible_reversal_reason"], why
    # The payment it may take back is a plain posting and bears no mark.
    assert "reversal_role" not in records[3]["details"] and "possible_reversal_pair" not in records[3]["details"], why


def test_of_two_payments_the_offset_takes_the_one_whose_party_may_be_its_own(client, make_case):
    rows = _named(("", "合成乙"), ("", "合成乙某"), ("SYN-LONG-7", "SYN-LONG-7"), ("", ""))
    rows.insert(2, ["2030-06-01 09:00:10", A, "", "合成丁", "20.00", "出", "", "CNY", "SYN-LONG-7", "转账"])
    paired, _, _ = _read(client, make_case, rows, NAMED)
    assert paired == {3, 5}


@pytest.mark.parametrize("clock", ["", " 09:00:00"])
@pytest.mark.parametrize("word,marked", [("冲正", True), ("冲账", False)])
def test_a_payment_of_the_moment_that_stays_out_is_no_original(client, make_case, clock, word, marked):
    # 105.00, a receipt of 20.00 the balance does not show, a payment of 20.00 to 85.00, then 84.00: nothing came back.
    rows = [["2030-05-31 08:00:00", A, C, "5.00", "进", "105.00", "CNY", "SYN-0", "转账"],
            [f"2030-06-01{clock}", A, B, "20.00", "进", "105.00", "CNY", "", word],
            [f"2030-06-01{clock}", A, B, "20.00", "出", "85.00", "CNY", "", "转账"],
            ["2030-06-02 08:00:00", A, C, "1.00", "出", "84.00", "CNY", "SYN-9", "转账"]]
    paired, _, records = _read(client, make_case, rows)
    assert not paired and records[4]["disposition"] == "imported"
    assert ("reversal_role" in records[3]["details"]) is marked


def test_each_printing_of_a_table_keeps_its_own_pair(client, make_case):
    rows = [[f"2030-06-01 {clock}", A, other, amount, flag, balance, "CNY", number, text]
            for clock, other, amount, flag, balance, number, text in (
                BEFORE, ("09:00:00", B, "20.00", "出", "85.00", "", "转账"), ("09:00:00", B, "20.00", "进", "105.00", "", "冲账"),
                (*AFTER[:4], "104.00", *AFTER[5:]))]
    paired, _, records = _read(client, make_case, rows * 2)
    assert paired == {3, 4, 7, 8}
    assert {row: int(records[row]["details"]["reversal_pair_row"]) for row in paired} == {3: 4, 4: 3, 7: 8, 8: 7}


@pytest.mark.parametrize("text,said", [("冲账", True), ("当日冲账", True), ("存取冲帐", True), ("沖帳", True), ("未冲账", False),
                                       ("冲账失败", False), ("转账", False), ("", False)])
def test_what_says_an_offset(text, said):
    assert table_amount_sign.offset(text) is said and not table_amount_sign.reversal(text)


def test_a_row_printed_twice_is_one_original_to_a_reversal_that_writes_the_party_another_way(client, make_case):
    rows = [[f"2030-06-01 {clock}", A, other, amount, flag, balance, "CNY", "", text]
            for clock, other, amount, flag, balance, text in (
                ("08:00:00", C, "5.00", "进", "105.00", "转账"), ("09:00:00", B, "20.00", "出", "85.00", "转账"),
                ("09:10:00", A, "20.00", "进", "105.00", "红字冲正"), ("23:00:00", C, "1.00", "出", "104.00", "转账"))]
    paired, _, records = _read(client, make_case, rows * 2)
    assert {row: int(records[row]["details"]["reversal_pair_row"]) for row in paired} == {3: 4, 4: 3, 7: 8, 8: 7}


@pytest.mark.parametrize("others", [(B, B, B), (B, B, "000999")])
@pytest.mark.parametrize("numbers", [("SYN-LONG-1", "SYN-LONG-2", "SYN-LONG-3"), ("", "", "")])
def test_a_page_of_one_day_without_clocks_printed_upwards(client, make_case, others, numbers):
    # Upwards: 500.00 + 30.00 = 530.00, 冲正 back to 500.00, then 30.00 paid out: 470.00 stands.
    rows = [["2030-06-01", A, other, "30.00", flag, balance, "CNY", number, text]
            for other, number, flag, balance, text in zip(others, numbers, "出出进", ("470.00", "500.00", "530.00"), ("转账", "冲正", "转账"))]
    paired, _, records = _read(client, make_case, rows)
    assert 2 not in paired and records[2]["disposition"] == "imported"
    assert paired == ({3, 4} if others[1] == others[2] else set())


def test_a_day_without_clocks_is_not_turned_by_one_row_of_the_next(client, make_case):
    # A payment of 20.00 to 85.00 stays out; the next day's first row, 84.00, says so, its last one is 106.00 by chance.
    rows = [["2030-05-31", A, C, "5.00", "进", "105.00", "CNY", "SYN-0", "转账"],
            ["2030-06-01", A, B, "20.00", "进", "105.00", "CNY", "", "冲正"],
            ["2030-06-01", A, B, "20.00", "出", "85.00", "CNY", "", "转账"],
            ["2030-06-02", A, C, "1.00", "出", "84.00", "CNY", "SYN-8", "转账"],
            ["2030-06-02", A, C, "1.00", "进", "106.00", "CNY", "SYN-9", "转账"]]
    paired, _, _ = _read(client, make_case, rows)
    assert not paired


def test_a_reversal_that_copies_the_flag_printed_above_its_payment(client, make_case):
    # 100.00 -> 80.00 -> 100.00 three times, each 冲正 above its payment, then a payment that stays: 80.00.
    rows = [[f"2030-06-01 {clock}", A, B, amount, flag, balance, "CNY", number, text]
            for clock, amount, flag, balance, number, text in (
                ("09:00:00", "5.00", "进", "100.00", "SYN-LONG-1", "转账"),
                ("09:10:00", "20.00", "出", "100.00", "SYN-LONG-2", "冲正"), ("09:10:00", "20.00", "出", "80.00", "SYN-LONG-2", "转账"),
                ("09:20:00", "20.00", "出", "100.00", "SYN-LONG-3", "冲正"), ("09:20:00", "20.00", "出", "80.00", "SYN-LONG-3", "转账"),
                ("09:30:00", "20.00", "出", "80.00", "SYN-LONG-4", "转账"))]
    paired, _, records = _read(client, make_case, rows)
    assert {row: int(records[row]["details"]["reversal_pair_row"]) for row in paired} == {3: 4, 4: 3, 5: 6, 6: 5}


def test_a_payment_and_its_offset_of_one_moment_printed_the_other_way_round(client, make_case):
    # Newest first but for each pair: 105.00 -> 85.00 -> 105.00 twice, the payment printed below its 冲账.
    rows = [[f"2030-06-01 {clock}", A, B, amount, flag, balance, "CNY", number, text]
            for clock, amount, flag, balance, number, text in (
                ("09:00:00", "5.00", "进", "105.00", "SYN-1", "转账"),
                ("09:10:00", "20.00", "进", "105.00", "SYN-2", "冲账"), ("09:10:00", "20.00", "出", "85.00", "SYN-3", "转账"),
                ("09:20:00", "20.00", "进", "105.00", "SYN-4", "冲账"), ("09:20:00", "20.00", "出", "85.00", "SYN-5", "转账"),
                ("09:30:00", "1.00", "出", "104.00", "SYN-6", "转账"))]
    paired, _, records = _read(client, make_case, rows)
    assert {row: int(records[row]["details"]["reversal_pair_row"]) for row in paired} == {3: 4, 4: 3, 5: 6, 6: 5}


@pytest.mark.parametrize("cell,kept", [("冲正、", "冲正、"), ("、冲正", "、冲正"), ("冲正/", "冲正/"), ("冲正或", "冲正或"),
                                       ("冲正、转账", "转账"), ("转账", "转账")])
def test_a_kind_beside_an_empty_one_stands_alone(cell, kept):
    assert table_amount_sign.kind_text(cell) == kept


@pytest.mark.parametrize("text", ["冲正", "冲正原交易，原流水号2030060199998888777766665555"])
@pytest.mark.parametrize("why,paid,back,taken", [
    ("one side names a subject of the bank's books", ("6200000000000011234", "合成乙"), ("A00000000000000001", "待处理汇出汇款"), True),
    ("one side names the account itself", ("6200000000000011234", "合成乙"), (A, ""), True),
    ("two whole numbers of others, no name", ("6200000000000011234", ""), ("620000000000009876", ""), False),
    ("two whole numbers and names of others", ("6200000000000011234", "合成乙"), ("620000000000009876", "合成丁"), False),
])
def test_a_written_reversal_of_two_named_others_is_asked_about(client, make_case, text, why, paid, back, taken):
    """What separates them: a side that names no other person speaks against nothing, two whole account numbers of
    others do, though the balance comes back exactly either way (coordinator's question of 2026-12-26)."""
    rows = _named(paid, back, ("A0300608000012345678", "A0300608000012349999"))
    rows[2][9] = text
    if taken and text != "冲正":
        # The file alone cannot tell that no row bears the number; the case can (test_reversal_cited_number).
        from test_amount_direction_rules import _csv, _import, _money_flows
        from test_case_reversals import _dots
        case = make_case(why)
        _import(client, case, "book.csv", _csv(NAMED, rows))
        assert (len(_money_flows(client, case)), _dots(client, case)) == (len(rows) - 2, 0), why
        return
    paired, _, records = _read(client, make_case, rows, NAMED)
    assert paired == ({3, 4} if taken else set()), why
    assert taken or records[4]["disposition"] == "imported" and "possible_reversal_pair" in records[4]["details"], why
