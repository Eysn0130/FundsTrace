"""A column nobody reads must not hide that a payment was taken back (2026-12-29): every plainly named remark is read,
and a flag, a status word or an original's number is read or asked about. Remarks otherwise change nothing."""
import csv
import io

import pytest

from app import table_import

REMARKS = ["客户附言", "资金来源和用途", "业务摘要", "摘要信息", "备注摘要", "零售存取款摘要", "交易备注", "备注1", "扩充备注", "摘要长内容",
           "银行摘要", "交易描述", "Transaction Remarks", "memo"]
HEADS = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "交易流水号"]
BASE = [("2026-05-02 08:01:02", "付", "100.00", "900.00", "A1"), ("2026-05-02 08:05:00", "收", "100.00", "1000.00", "A2"),
        ("2026-05-03 09:00:00", "付", "50.00", "950.00", "A3")]


RETURNED_LAST = [("2026-05-02 08:01:02", "收", "300.00", "1300.00", "A1"), ("2026-05-02 08:05:00", "付", "100.00", "1200.00", "A2"),
                 ("2026-05-03 09:00:00", "收", "100.00", "1300.00", "A3")]


# The second row gives back another amount: nothing in the rows proves that the two belong together.
UNEQUAL = [BASE[0], ("2026-05-02 08:05:00", "收", "90.00", "990.00", "A2"), ("2026-05-03 09:00:00", "付", "50.00", "940.00", "A3")]


def _read(columns, *, currency="CNY", base=BASE):
    """The plan of three payments, the second the return of the first, with ``columns``: {heading: its three cells}."""
    heads = [*HEADS, *columns]
    lines = [heads] + [[time, "6200000000000001", "甲", "6200000000000002", "乙", way, amount, balance, currency, number, *cells]
                       for (time, way, amount, balance, number), *cells in zip(base, *columns.values())]
    out = io.StringIO()
    csv.writer(out).writerows(lines)
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True,
                              _source_name="a.csv")


def _counted(plan):
    return [row["_source_row"] for row in plan["rows"]]


def _dots(plan):
    return {record["source_row"] - 1: record["details"]["possible_reversal_reason"] for record in plan["records"]
            if "possible_reversal_reason" in record["details"]}


@pytest.mark.parametrize("heading", ["摘要", "备注", *REMARKS])
def test_a_reversal_is_seen_in_every_remark_column(heading):
    assert _counted(_read({heading: ["转账", "冲正", "购物"]})) == [3]
    assert _counted(_read({"摘要": ["转账", "转账", "购物"], heading + ("" if heading != "摘要" else "2"): ["x", "冲正", "y"]})) == [3]


@pytest.mark.parametrize("heading", REMARKS)
def test_every_remark_is_shown_in_the_order_of_the_original(heading):
    plan = _read({heading: ["房租", "", "购物"], "摘要": ["转账", "转账", "消费"]})
    assert [row["summary"] for row in plan["rows"]] == ["房租；转账", "转账", "购物；消费"]


@pytest.mark.parametrize("words", ["未冲正", "非冲正", "冲正手续费说明", "冲正失败", "房租"])
def test_the_word_inside_another_meaning_is_no_reversal(words):
    assert _counted(_read({"客户附言": ["转账", words, "购物"]})) == [1, 2, 3]


@pytest.mark.parametrize("columns", [("摘要", "客户附言"), ("客户附言", "业务摘要"), ("摘要", "备注")])
@pytest.mark.parametrize("words", [("冲正", "非冲正"), ("未冲正", "冲正")])
def test_two_remarks_that_disagree_take_nothing_out_and_are_asked_about(columns, words):
    plan = _read({head: ["", word, ""] for head, word in zip(columns, words)})
    assert _counted(plan) == [1, 2, 3] and list(_dots(plan)) == [2]


@pytest.mark.parametrize("words", ["退款", "资金冻结", "预授权", "转出 100.00 万元", "支出", "美元货款", "USD 100.00", "付给丙公司 6200000000000999"])
def test_a_newly_read_remark_decides_nothing_else(words):
    """Neither way, currency, unit, amount, account nor party, and it raises no question."""
    kept = ("trade_time", "amount", "currency", "payer_account", "payee_account", "payer_name", "payee_name")
    plain, told = _read({}, currency=""), _read({"客户附言": [words, words, words]}, currency="")
    assert [[row[key] for key in kept] for row in told["rows"]] == [[row[key] for key in kept] for row in plain["rows"]]
    assert told["stats"]["reason_counts"] == plain["stats"]["reason_counts"]
    assert [sorted(set(a["details"]) ^ set(b["details"])) for a, b in zip(plain["records"], told["records"])] == [[]] * len(plain["records"])


@pytest.mark.parametrize("heading", ["对方备注", "交易账户备注", "摘要代码", "交易类型代码", "业务摘要码名称", "对方附言账号", "贷款用途"])
def test_a_heading_that_says_more_is_not_taken_for_a_remark(heading):
    assert all(entry["column"] != heading for entry in _read({heading: ["a", "b", "c"]})["mapping_evidence"])


@pytest.mark.parametrize("heading", ["success_flag", "txn_status", "result", "记录状态"])
def test_a_failure_in_words_is_a_failure(heading):
    assert _counted(_read({heading: ["成功", "失败", "成功"]})) == [1, 3]
    assert _counted(_read({heading: ["正常", "已撤销", "正常"]})) == [1, 3]


def test_the_state_of_an_account_is_not_the_payment_s():
    plan = _read({"账户状态": ["正常", "已撤销", "正常"]})
    assert _counted(plan) == [1, 2, 3] and not _dots(plan)


@pytest.mark.parametrize("heading", ["红冲标志", "反交易标志", "reversal_flag", "冲正标志"])
@pytest.mark.parametrize("yes", ["是", "Y", "true"])
def test_a_flag_that_plainly_names_the_cancellation_is_read(heading, yes):
    assert _counted(_read({heading: ["否", yes, "否"]})) == [3]
    assert _counted(_read({heading: ["", "", ""]})) == _counted(_read({heading: ["否", "否", "否"]})) == [1, 2, 3]
    assert not _dots(_read({heading: ["", "否", ""]}))


@pytest.mark.parametrize("heading", ["撤销标志", "是否撤销", "冲销标志", "抹账标志"])
def test_a_flag_that_may_mean_the_payment_or_its_return_counts_with_a_dot(heading):
    plan = _read({heading: ["否", "是", "否"]})
    assert _counted(plan) == [1, 2, 3] and list(_dots(plan)) == [2]


def test_a_refund_is_a_payment_and_a_correction_either_way_is_asked_about():
    refund, either = _read({"退款标志": ["否", "是", "否"]}), _read({"冲补标志": ["否", "是", "否"]})
    assert _counted(refund) == _counted(either) == [1, 2, 3] and not _dots(refund) and list(_dots(either)) == [2]


@pytest.mark.parametrize("heading", ["冲正标志", "是否冲正", "撤销标志", "冲补标志", "success_flag"])
@pytest.mark.parametrize("codes,asked", [(["0", "1", "0"], [2]), (["1", "0", "1"], [2]), (["1", "1", "1"], [1]), (["", "1", ""], [2]),
                                         (["0", "1", ""], [1, 2]), (["", "", ""], []), (["01", "X7", "01"], [2]), (["X7", "X7", ""], [1])])
def test_a_code_nobody_explains_takes_nothing_out(heading, codes, asked):
    """Where they differ the rarer is asked about, and beside it every 1 under a heading that asks for a cancellation;
    one value alone is told once for the table."""
    plan = _read({heading: codes}, base=UNEQUAL)
    if heading in ONE_IS_YES and len(set(codes)) > 1:
        asked = sorted({row for row, code in enumerate(codes, 1) if code in {"1", "01"}} | {row for row, code in enumerate(codes, 1) if code == "X7"}
                       ) if "1" in codes or "01" in codes else asked
    assert _counted(plan) == [1, 2, 3] and sorted(_dots(plan)) == asked


ONE_IS_YES = {"冲正标志", "是否冲正", "撤销标志"}


@pytest.mark.parametrize("heading", sorted(ONE_IS_YES))
@pytest.mark.parametrize("codes", [["0", "1", "0"], ["1", "0", "0"], ["1", "1", "0"], ["", "1", ""]])
def test_a_one_takes_a_payment_and_its_return_out_where_the_rows_prove_them(heading, codes):
    """The amount given back, to the same party, within a day, one such row only, and one number on both (PR 938)."""
    plan = _read({heading: codes}, base=[(*line[:4], "SYN20260502777") if at < 2 else line for at, line in enumerate(BASE)])
    assert _counted(plan) == [3] and not _dots(plan)


@pytest.mark.parametrize("heading", ["冲正标志", "是否冲正", "撤销标志", "冲补标志"])
@pytest.mark.parametrize("codes,asked", [(["0", "0", "0"], []), (["000", "000", "000"], []), (["N", "", "N"], []), (["否", "否", "否"], []),
                                         (["否", "1", "1"], [2, 3]), (["N", "0", "否"], [])])
def test_a_flag_that_marks_nothing_says_nothing(heading, codes, asked):
    plan = _read({heading: codes}, base=UNEQUAL)
    assert _counted(plan) == [1, 2, 3] and sorted(_dots(plan)) == asked


def test_the_number_zero_on_every_row_of_a_success_flag_is_told():
    assert sorted(_dots(_read({"success_flag": ["0", "0", "0"]}))) == [1]


@pytest.mark.parametrize("heading", ["原交易流水号", "原流水号", "被冲正流水号", "冲正原流水号", "冲销流水号"])
def test_the_number_of_an_original_asks_about_both_payments(heading):
    plan = _read({heading: ["", "A1", ""]})
    assert _counted(plan) == [1, 2, 3] and sorted(_dots(plan)) == [1, 2]
    for cells in (["A1", "A2", "A3"], ["", "ZZ9", ""], ["", "0", ""], ["", "", ""]):
        assert not _dots(_read({heading: cells}))
    # Beside a written reversal the present rule applies.
    plan = _read({heading: ["", "A1", ""], "客户附言": ["", "冲正", ""]})
    assert _counted(plan) == [3] and not _dots(plan)


def test_a_heading_printed_again_changes_nothing():
    heads = [*HEADS, "冲正标志"]
    row = lambda n, code: [f"2026-05-{n:02d} 08:00:00", "6200000000000001", "甲", "6200000000000002", "乙", "付", f"{n}.00", "", "CNY", f"B{n}", code]
    out = io.StringIO()
    csv.writer(out).writerows([heads, row(1, "0"), row(2, "0"), heads, row(3, "1"), row(4, "0")])
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    assert len(plan["rows"]) == 4 and list(_dots(plan)) == [4]


@pytest.mark.parametrize("columns", [
    {"交易网点": ["", "虚构支行（网点已撤销）", ""]}, {"开户网点名称": ["虚构支行(已撤销)", "", ""]}, {"对方开户行": ["", "虚构支行已撤销", "虚构支行已撤销"]},
    {"摘要": ["", "网点已撤销", ""]}, {"客户附言": ["虚构支行（网点已撤销）转入", "", ""]}, {"摘要": ["", "账户已撤销", ""], "备注": ["", "原网点已撤销", ""]}],
    ids=["branch", "opening branch", "the other party's bank", "remark", "newly read remark", "two remarks"])
def test_a_closed_branch_takes_no_payment_out(columns):
    plan = _read(columns)
    assert _counted(plan) == [1, 2, 3]
    assert {record["disposition"] for record in plan["records"]} == {"accepted"}


def _by_kind(kinds, amounts=("10.00", "20.00", "30.00"), heading="业务类别", balances=None):
    lines = [["交易时间", "本方账号", "本方户名", "对方账号", "交易金额", "币种", heading, *(["余额"] if balances else [])]]
    lines += [[f"2026-05-0{n + 1} 08:01:02", "6200000000000001", "虚构甲公司", "6200000000000002", amount, "CNY", kind, *([balances[n]] if balances else [])]
              for n, (kind, amount) in enumerate(zip(kinds, amounts))]
    out = io.StringIO()
    csv.writer(out).writerows(lines)
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    ways = {row["_source_row"]: "in" if row["payee_account"] == "6200000000000001" else "out" for row in plan["rows"]}
    return [ways.get(row) for row in range(1, 4)]


@pytest.mark.parametrize("heading", ["业务类别", "交易类型", "业务种类"])
@pytest.mark.parametrize("word", ["工资", "代发工资", "退款", "退货", "退税", "返现", "消费", "手续费", "年费", "购物", "消费退款", "跨行转账手续费"])
def test_a_kind_that_does_not_state_a_direction_waits_without_proof(heading, word):
    """A company's 代发工资 is paid, a shop's 消费 is received: only the holder decides it."""
    assert _by_kind([word] * 3, heading=heading) == [None] * 3


@pytest.mark.parametrize("words, way", [(["支出", "转出", "汇出"], "out"), (["取款", "取现", "ATM取款"], "out"), (["收入", "转入", "汇入"], "in"),
                                        (["存款", "存入", "转账收入"], "in"), (["付款", "支取", "消费支出"], "out")])
def test_a_kind_that_states_the_direction_gives_it(words, way):
    assert _by_kind(words) == [way] * 3


def test_a_balance_still_proves_the_direction_of_such_kinds():
    assert _by_kind(["代发工资"] * 3, balances=["990.00", "970.00", "940.00"])[1:] == ["out", "out"]
    assert _by_kind(["代发工资"] * 3, balances=["1010.00", "1030.00", "1060.00"])[1:] == ["in", "in"]


def test_a_kind_without_a_direction_lends_none_to_the_rows_beside_it():
    assert _by_kind(["消费", "支出", "工资"]) == [None, "out", None]


@pytest.mark.parametrize("heading", ["摘要", "备注1", "附加信息", "资金用途", "转账附言"])
@pytest.mark.parametrize("words", ["红冲", "冲 正", "冲　正", "红 冲", "撤 销", "已冲正", "冲正交易", "冲正-货款", "手续费冲正", "当日冲正"])
def test_a_reversal_written_out_takes_its_payment_back(heading, words):
    assert _pair(heading, words)[0] == [1]


@pytest.mark.parametrize("heading,left", [("摘要", [1]), ("备注1", [1, 2, 3]), ("资金用途", [1, 2, 3])])
def test_a_reversal_beside_a_refund_takes_nothing_out_in_a_remark_newly_read(heading, left):
    """It may be the payer's word (review of 2026-12-29): both count."""
    assert _pair(heading, "冲正退款")[0] == left


@pytest.mark.parametrize("heading", ["摘要", "备注1", "附加信息"])
@pytest.mark.parametrize("words", ["反冲正", "可撤销存款", "不可撤销担保", "红冲发票", "发票红冲", "未红冲"])
def test_a_word_that_holds_the_letters_of_a_reversal_is_none(heading, words):
    counted, dots = _pair(heading, words)
    assert counted == [1, 2, 3] and not dots


@pytest.mark.parametrize("heading", ["摘要", "备注1", "附加信息"])
@pytest.mark.parametrize("words", ["冲正手续费", "冲正查询费", "撤销手续费", "冲正账户管理费", "冲正短信费", "冲正业务收费", "退冲正手续费", "冲正交易手续费", "红冲手续费"])
def test_the_charge_for_a_reversal_counts_and_is_asked_about(heading, words):
    """The same sum went out before it: whether this is that sum back or a charge, nothing says."""
    counted, dots = _pair(heading, words)
    assert counted == [1, 2, 3] and list(dots) == [3]


@pytest.mark.parametrize("paid,words", [("手续费", "冲正手续费"), ("转账手续费", "撤销手续费"), ("手续费", "撤销汇款手续费"), ("查询费", "冲正查询费"),
                                        ("手续费", "冲正业务收费"), ("手续费", "POS撤销手续费")])
def test_a_charge_that_came_back_under_these_words_goes_out(paid, words):
    """The payment is such a charge itself, and the balance is again what it was before it (user, 2026-12-24)."""
    plan = _read({"摘要": ["工资", paid, words]}, base=RETURNED_LAST)
    assert _counted(plan) == [1] and not _dots(plan)


@pytest.mark.parametrize("paid,words,asks", [("货款", "冲正手续费", True), ("手续费及货款", "冲正手续费", True), ("查询费", "冲正手续费", True),
                                             ("手续费", "退冲正手续费", True), ("手续费", "收取冲正手续费", True), ("手续费", "手续费", False), ("冲正手续费", "手续费", True)])
def test_beside_another_payment_the_charge_for_a_reversal_still_counts(paid, words, asks):
    plan = _read({"摘要": ["工资", paid, words]}, base=RETURNED_LAST)
    assert _counted(plan) == [1, 2, 3] and bool(_dots(plan)) == asks


@pytest.mark.parametrize("last", [("2026-05-03 09:00:00", "付", "100.00", "1100.00", "A3"), ("2026-05-20 09:00:00", "收", "100.00", "1300.00", "A3"),
                                  ("2026-05-03 09:00:00", "收", "90.00", "1290.00", "A3"), ("2026-05-03 09:00:00", "收", "100.00", "", "A3")])
def test_a_charge_that_did_not_come_back_by_the_balance_counts(last):
    """Another charge the same way, one after more than a week, another sum, or no balance that says so."""
    plan = _read({"摘要": ["工资", "手续费", "冲正手续费"]}, base=[*RETURNED_LAST[:2], last])
    assert _counted(plan) == [1, 2, 3] and list(_dots(plan)) == [3]


def _pair(heading, words):
    plan = _read({heading: ["工资", "货款", words]}, base=RETURNED_LAST)
    return _counted(plan), _dots(plan)
