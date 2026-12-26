"""The assessed whole-column check, on synthetic regions only."""
import pytest

from app import table_import
from app.services.decisions import claims, import_assessed as assessed, import_queue
from app.services.decisions.evidence_import import Region

PROFILE = table_import.VOUCHER_REFERENCE_PROFILE
HEAD = ("交易时间", "本方账号", "借贷标志", "交易金额", "账面余额", "业务附言")
ROWS = [("2026-01-01 10:00:00", "SYN-A", "借", "10.00", "90.00", "货款"),
        ("2026-01-02 10:00:00", "SYN-A", "贷", "30.00", "120.00", "退回货款"),
        ("2026-01-03 10:00:00", "SYN-A", "借", "5.50", "114.50", "房租")]


@pytest.fixture(autouse=True)
def short_tables(monkeypatch):
    # The tables here are shorter than any whose amount or direction is taken; one test each holds the length itself.
    monkeypatch.setattr(assessed, "_MOVE_STEPS", 5)
    monkeypatch.setattr(assessed, "_DIRECTION_STEPS", 1)


RULED = {1: "trade_time", 2: "self_account", 3: "direction", 4: "amount", 5: "balance", 6: "summary"}


def region(rows=ROWS, head=HEAD, *, asked, extra=()):
    """The region with `asked` columns left undecided; `extra` is (heading, values) columns appended."""
    head = [*head, *(name for name, _ in extra)]
    rows = [[*row, *(values[i] for _, values in extra)] for i, row in enumerate(rows)]
    numbers = tuple(range(2, len(rows) + 2))
    return Region("table.csv", 1, dict(enumerate(head, 1)), numbers,
                  {n: tuple(row[n - 1] for row in rows) for n in range(1, len(head) + 1)},
                  decided={n: role for n, role in RULED.items() if n not in asked}, accepted_rows=frozenset(numbers))


def check(field, column, **options):
    result = assessed.verify(region(asked={column}, **options), field, column, PROFILE)
    assert result == claims.checked(result) and result.claim == assessed.CLAIM
    return result


@pytest.mark.parametrize("field, column, path", [
    ("balance", 5, "balance__chain_closed"),
    ("direction", 3, "direction__chain_closed"), ("summary", 6, "summary__whole_column")])
def test_a_short_table_is_assessed_with_every_other_column_excluded(field, column, path):
    result = check(field, column)
    assert (result.status, result.path) == ("supported", path)
    # The competition is every other column of the region, each with its own fact.
    assert {item.rival for item in result.exclusions} == {f"column:{n}" for n in range(1, 7) if n != column}
    assert "SYN-A" not in repr(result) and "货款" not in repr(result)


@pytest.mark.parametrize("field, column, row, value", [
    ("balance", 5, 1, "120.01"), ("amount", 4, 1, "30.01"), ("direction", 3, 1, "借")])
def test_one_contradicting_step_refuses_the_column(field, column, row, value):
    rows = [list(item) for item in ROWS]
    rows[row][column - 1] = value
    result = check(field, column, rows=rows)
    assert result.status == "refuted" and result.path is None
    assert result.reason in (assessed.CHAIN_BROKEN, assessed.SHAPE)


def test_a_second_column_that_closes_the_chain_too_stays_a_competitor():
    copy = ("结余数", [row[4] for row in ROWS])
    result = check("balance", 5, extra=[copy])
    assert (result.status, result.reason) == ("insufficient", assessed.RIVAL)
    assert [item.rival for item in result.exclusions if not item.excluded] == ["column:7"]
    # A money column that breaks a step is excluded by that step.
    broken = check("balance", 5, extra=[("结余数", ["1.00", "2.00", "3.00"])])
    assert broken.supported
    [seventh] = [item for item in broken.exclusions if item.rival == "column:7"]
    assert seventh.fact.kind == "rival_chain_broken"


def test_a_rival_whose_chain_cannot_be_read_is_not_excluded():
    assert moving(extra=[("计价数", [SIZES[0], "", *SIZES[2:]])]).reason == assessed.RIVAL


def test_another_note_or_unfamiliar_text_competes_with_a_summary():
    assert check("summary", 6, extra=[("客户附言", ["甲", "乙", "丙"])]).reason == assessed.RIVAL
    assert check("summary", 6, extra=[("另列", ["甲", "乙", "丙"])]).reason == assessed.RIVAL
    for heading in ("开户行名称", "交易网点名称", "上一笔交易摘要"):
        assert check("summary", 6, extra=[(heading, ["甲", "乙", "丙"])]).supported, heading


def test_money_without_a_computable_step_stays_open():
    rows = [ROWS[0]]
    assert check("amount", 4, rows=rows).reason == assessed.CHAIN_MISSING
    unsigned = region(asked={3, 4})
    assert assessed.verify(unsigned, "amount", 4, PROFILE).reason == assessed.CHAIN_MISSING


@pytest.mark.parametrize("heading", ["可用余额", "上笔余额", "交易前余额"])
def test_another_balance_is_never_the_book_balance(heading):
    head = (*HEAD[:4], heading, HEAD[5])
    assert check("balance", 5, head=head).reason == assessed.SHAPE


@pytest.mark.parametrize("field, heading, value", [
    ("time_part", "业务时刻", "101530"), ("trade_time", "业务日期", "2026-01-01"), ("currency", "资金币别代号", "156")])
def test_one_code_throughout_the_column_names_no_time_and_no_currency(field, heading, value):
    # A branch number reads as a clock, a status as a currency number and a filing date as the postings' date.
    asked = {7, 1} if field == "trade_time" else {7}
    result = assessed.verify(region(asked=asked, extra=[(heading, [value] * 3)]), field, 7, PROFILE)
    assert (result.status, result.reason) == ("refuted", assessed.SHAPE)
    assert assessed.verify(region(asked={7}, extra=[("资金币别代号", ["人民币"] * 3)]), "currency", 7, PROFILE).supported


SIZES = ["10.00", "30.00", "5.50", "7.25", "7.25", "12.00", "3.00"]


def moving(*, flags="甲乙甲甲乙甲乙", marks=None, head=HEAD, sizes=SIZES, extra=(), upwards=False, asked=(4,)):
    """A ledger of seven postings; `flags` 甲 takes from the balance, 乙 adds to it, and `marks` are what it writes."""
    balance, rows, marks = 100, [], marks or flags.replace("甲", "借").replace("乙", "贷")
    for i, (flag, size) in enumerate(zip(flags, SIZES)):
        balance += float(size) * (-1 if flag == "甲" else 1)
        rows.append((f"2026-01-0{i // 4 + 1} 1{i}:00:00", "SYN-A", marks[i], sizes[i], f"{balance:.2f}", f"事由{i}"))
    if upwards:
        rows.reverse()
    held = region(rows, head, asked={*asked, *range(7, 7 + len(extra))}, extra=extra)
    result = assessed.verify(held, "amount", 4, PROFILE)
    assert result == claims.checked(result)
    return result


@pytest.mark.parametrize("upwards", [False, True])
def test_an_amount_is_told_by_the_size_of_every_balance_step(upwards):
    result = moving(upwards=upwards)
    assert (result.status, result.path) == ("supported", "amount__chain_closed")
    assert {fact.kind: fact.numbers for fact in result.facts}["balance_moves"] == {"steps": 6}


@pytest.mark.parametrize("sizes", [
    [*SIZES[:3], "7.26", *SIZES[4:]],  # one cent off in one row
    [f"{float(size) * 100:.2f}" for size in SIZES],  # another scale
    ["10.00"] * 7])
def test_a_column_that_misses_a_step_is_no_amount(sizes):
    assert not moving(sizes=sizes).supported


def test_a_table_of_few_postings_proves_no_amount(monkeypatch):
    monkeypatch.undo()
    assert assessed._MOVE_STEPS == 12 and moving().reason == assessed.CHAIN_MISSING


def test_a_few_steps_or_one_size_prove_nothing():
    few = region([*[(f"2026-01-0{i + 1}", "SYN-A", "甲", SIZES[i], balance, "") for i, balance in enumerate(
        ["90.00", "60.00", "54.50", "47.25", "40.00"])]], asked={4})
    assert assessed.verify(few, "amount", 4, PROFILE).reason == assessed.CHAIN_MISSING
    same = region([(f"2026-01-0{i + 1}", "SYN-A", "甲", "10.00", f"{90 - 10 * i}.00", "") for i in range(8)], asked={4})
    assert assessed.verify(same, "amount", 4, PROFILE).reason == assessed.CHAIN_MISSING


def test_another_sum_stays_open_only_where_it_states_the_steps_too():
    assert moving(extra=[("另计数", SIZES)]).reason == assessed.RIVAL
    # Alike in more than half of the rows: which one was posted is not told.
    assert moving(extra=[("另计数", [*SIZES[:5], "1.00", "1.00"])]).reason == assessed.RIVAL
    assert moving(extra=[("另计数", ["1.00", "2.00", "3.00", "4.00", "5.00", "6.00", "8.00"])]).reason == assessed.NOT_ITS_OWN


@pytest.mark.parametrize("heading, values, supported", [
    ("本次数", ["0.00"] * 7, True), ("行次", list("1234567"), True), ("SEQ_NO", list("1234567"), True),
    ("操作柜员", ["80012"] * 7, True), ("另计数", list("1234567"), False), ("行次", ["1.50"] * 7, False),
    ("利息", ["0.30"] * 7, False), ("可用金额", ["500.00"] * 7, False),
    ("利息", ["--", "无", "--", "12.50", "-", "3.20", "--"], False), ("另计数", ["0.333333333333"] * 7, False),
    *(("另计数", [text] * 7, False) for text in ("人民币1,250.00元", "人民币1250", "USD 1,250.00", "1,250.00美元", "$1,250",
                                                "1.25万元", "3万", "(1,250.00)", "1 250.00", "1,250.00-", "-¥1,250.00", "−1,250.00", "０．５０")),
    ("ORG_AMT", ["5000"] * 7, False), ("机构实扣金额", ["5000"] * 7, False), ("还款金额(分)", ["12500000"] * 7, False),
    ("产品种类", ["P4"] * 7, True), ("终端", ["T009"] * 7, True), ("另计数", ["20260101"] * 7, True), ("地址", ["10.1.2.3"] * 7, True)])
def test_an_amount_is_taken_only_where_no_other_open_column_may_hold_sums(heading, values, supported):
    # The principal's share moves an owed balance; the payment, or the interest, stands in the column beside it.
    result = moving(extra=[(heading, values)])
    assert result.supported if supported else result.reason == assessed.NOT_ITS_OWN


def test_the_net_change_of_a_day_and_an_unread_direction_are_no_amount():
    daily = [(f"2026-01-0{i + 1} 23:59:59", "SYN-A", flag, size, f"{left:.2f}", "")
             for i, (flag, size, left) in enumerate(zip("借贷借借贷借贷", SIZES, BALANCES))]
    assert assessed.verify(region(daily, asked={4}), "amount", 4, PROFILE).reason == assessed.NOT_ITS_OWN
    # Nor are the two totals of a day, one line for what came in and one for what went out.
    sides, left = [], 1000
    for i in range(12):
        left += (i + 1) * (1 if i % 2 else -1)
        sides.append((f"2026-01-{i // 2 + 1:02d} 23:59:{i:02d}", "SYN-A", "贷" if i % 2 else "借", f"{i + 1}.00", f"{left:.2f}", ""))
    assert assessed.verify(region(sides, asked={4}), "amount", 4, PROFILE).reason == assessed.NOT_ITS_OWN
    # Two accounts closed on the same days have two rows a day, but none has two postings.
    pair = [(day, account, "借", size, f"{left:.2f}", "") for day, account, size, left in (
        ("2026-01-01", "SYN-A", "1.00", 99), ("2026-01-01", "SYN-B", "2.00", 498), ("2026-01-02", "SYN-A", "3.00", 96),
        ("2026-01-02", "SYN-B", "4.00", 494), ("2026-01-03", "SYN-A", "5.00", 91), ("2026-01-03", "SYN-B", "6.00", 488),
        ("2026-01-04", "SYN-A", "7.00", 84), ("2026-01-04", "SYN-B", "8.00", 480))]
    assert assessed.verify(region(pair, asked={4}), "amount", 4, PROFILE).reason == assessed.NOT_ITS_OWN
    # Without a direction nothing tells the rows of two unstated sub-accounts from one ledger.
    assert moving(marks="甲乙甲甲乙甲乙").reason == assessed.NOT_ITS_OWN


@pytest.mark.parametrize("heading, supported", [("冻结数额", True), ("授信金额", True), ("可用金额", True),
                                                ("原币金额", False), ("折人民币", False), ("清算金额", False),
                                                ("CREDIT_AMT", False), ("CreditAmount", False), ("透支金额", False)])
def test_a_standing_sum_does_not_make_the_currency_doubtful(heading, supported):
    rows = [(f"2026-01-0{i + 1}", "SYN-A", "甲", size, f"{1000 - sum(map(float, SIZES[:i + 1])):.2f}", "") for i, size in enumerate(SIZES)]
    held = region(rows, asked={4}, extra=[("币种", ["CNY"] * 7), (heading, ["500.00"] * 7)])
    held.decided[7] = "currency"
    result = assessed.verify(held, "amount", 4, PROFILE)
    assert result.reason == (assessed.NOT_ITS_OWN if supported else assessed.SHAPE)
    # The balance rule adopts by itself and keeps every such sum as a doubt.
    assert not assessed.one_sum(held, {4}, standing=True)
    assert import_queue._may_be_of_another_sum(held, {4}, 7, {8})


BALANCES = [90.00, 120.00, 114.50, 107.25, 114.50, 102.50, 105.50]  # of moving(), in the order of the postings
READ = "借贷借借贷借贷"  # and which way each went
STEPS_MISSED = {assessed.CHAIN_BROKEN, assessed.CHAIN_MISSING}


def ledger(columns, *, upwards=False, accounts=("SYN-A",) * 7, balances=BALANCES, own=True, clock=True, beside=(), flags="甲" * 7):
    """The postings of moving() with `columns` {heading: values in the printed order}; the first is asked about."""
    printed = [(f"2026-01-0{i // 4 + 1} 1{i}:00:00", accounts[i], flags[i], balances[i]) for i in range(7)]
    if upwards:
        printed.reverse()
    head = ("交易时间", "本方账号", "标识", "账面余额", *columns)
    rows = [[time, account, flag, f"{left:.2f}", *(values[i] for values in columns.values())]
            for i, (time, account, flag, left) in enumerate(printed)]
    decided = {1: "trade_time", 2: "self_account", 3: "direction", 4: "balance"}
    decided = {n: role for n, role in decided.items() if (own or n != 2) and (clock or n != 1)}
    if beside:  # (heading, values) of one more column nobody has read
        head, rows = (*head, beside[0]), [[*row, value] for row, value in zip(rows, beside[1])]
    numbers = tuple(range(2, 9))
    held = Region("table.csv", 1, dict(enumerate(head, 1)), numbers, {n: tuple(row[n - 1] for row in rows) for n in range(1, len(head) + 1)},
                  decided=decided, accepted_rows=frozenset(numbers))
    return assessed.verify(held, "amount", 5, PROFILE)


def test_a_difference_from_the_line_above_is_no_amount_in_a_statement_printed_newest_first():
    above = ["0.00", "3.00", "12.00", "7.25", "7.25", "5.50", "30.00"]
    assert ledger({"差额": above}, upwards=True, flags=READ).reason in STEPS_MISSED
    assert ledger({"差额": above, "计价数": SIZES[::-1]}, upwards=True, flags=READ).reason in STEPS_MISSED
    # The very order of printing is not enough: without the times nobody knows which way the statement runs.
    assert ledger({"本次数额": SIZES[::-1]}, upwards=True, flags=READ).supported
    assert ledger({"本次数额": SIZES[::-1]}, upwards=True, clock=False).reason == assessed.CHAIN_MISSING
    assert ledger({"差额": SIZES[::-1]}, upwards=True, flags=READ).supported  # it is the values that refuse, not the heading
    # Beside the true amount it states the steps of the wrong reading, so the choice stays open.
    assert ledger({"计价数": SIZES[::-1], "差额": above}, upwards=True).reason == assessed.RIVAL


def test_a_difference_across_two_accounts_is_no_amount_where_the_account_is_not_settled():
    balances = [90.00, 500.00, 85.00, 470.00, 78.00, 458.00, 66.00]
    across = ["7.00", *(f"{abs(b - a):.2f}" for a, b in zip(balances, balances[1:]))]
    accounts = ("SYN-A", "SYN-B") * 3 + ("SYN-A",)
    alternating = "借贷借贷借贷借"  # as the differences run, not as the money went
    assert ledger({"差额": across}, accounts=accounts, balances=balances, own=False, flags=alternating).reason == assessed.CHAIN_MISSING
    assert ledger({"差额": across}, accounts=accounts, balances=balances, flags="借" * 7).reason in STEPS_MISSED
    # One account number throughout, and what parts its ledger in two stands under a heading nobody has read.
    for heading in ("子账号", "子帐号", "子账序号", "储种", "钞汇标志", "分户"):
        for second in ("2", ""):  # the main account may stand there as a blank
            parted = ledger({"差额": across}, balances=balances, beside=(heading, ("1", second) * 3 + ("1",)))
            assert parted.reason == assessed.CHAIN_MISSING, (heading, second)
    assert ledger({"计价数": SIZES}, beside=("子账号", ("1",) * 7), flags=READ).supported
    for home in ("CNY", ""):
        assert ledger({"计价数": SIZES}, beside=("记账币别", (home, "USD") * 3 + (home,))).reason == assessed.CHAIN_MISSING
    true = ["10.00", "30.00", "5.00", "30.00", "7.00", "12.00", "12.00"]
    assert ledger({"计价数": true}, accounts=accounts, balances=balances, flags="借" * 7).supported
    assert ledger({"计价数": true, "差额": across}, accounts=accounts, balances=balances, flags="借" * 7).reason == assessed.NOT_ITS_OWN


@pytest.mark.parametrize("first", ["0.00", "90.00"])
def test_a_row_no_step_reaches_must_not_look_like_a_computed_difference(first):
    assert ledger({"计价数": SIZES}, flags=READ).supported
    assert ledger({"计价数": [first, *SIZES[1:]]}, flags=READ).reason == assessed.CHAIN_MISSING


def test_an_order_only_the_times_tell_is_enough_beside_a_readable_direction():
    # The second account goes down by ten and up again: its two balances read the same either way.
    result = ledger({"计价数": ["10.00", "30.00", "5.50", "7.25", "7.25", "10.00", "10.00"]}, flags=READ,
                    accounts=("SYN-A",) * 5 + ("SYN-B",) * 2, balances=[90.00, 120.00, 114.50, 107.25, 114.50, 90.00, 100.00])
    assert result.path == f"amount__unfamiliar_{assessed.MOVES}"


@pytest.mark.parametrize("blank", ["", "0.00"])
def test_an_income_column_empty_where_money_went_out_stays_a_competitor(blank):
    income = [SIZES[0], *(size if later > before else blank for size, before, later in zip(SIZES[1:], BALANCES, BALANCES[1:]))]
    for heading in ("收入金额", "计价数"):
        assert ledger({"差额": SIZES, heading: income}).reason == assessed.RIVAL, heading


def test_a_fee_a_running_total_or_a_second_balance_beside_the_amount_is_never_taken():
    total = [f"{sum(map(float, SIZES[:i + 1])):.2f}" for i in range(7)]
    fees = ["0.50", "1.00", "0.20", "0.30", "0.30", "0.60", "0.10"]
    left = [f"{balance - 5:.2f}" for balance in BALANCES]
    for values in (total, fees, left):
        assert ledger({"计价数": values}, flags=READ).reason in STEPS_MISSED
        assert ledger({"计价数": SIZES, "另计数": values}, flags=READ).reason == assessed.NOT_ITS_OWN
    assert ledger({"计价数": SIZES, "另计数": SIZES}).reason == assessed.RIVAL
    for heading in ("手续费", "可用余额", "累计金额"):
        assert ledger({heading: SIZES}, flags=READ).reason == assessed.SHAPE, heading


def test_a_readable_direction_that_contradicts_its_step_refuses_the_amount():
    # 冲 is not read; the others are, and the last of them runs against the balance.
    assert moving(flags="甲乙甲甲乙甲乙", marks="借贷借借贷冲借").reason == assessed.CHAIN_MISSING
    assert moving(flags="甲乙甲甲乙甲乙", marks="借贷借借贷冲贷").reason == assessed.NOT_ITS_OWN
    assert moving(marks="借贷借借贷借贷").supported


def test_an_owed_balance_and_another_unit_prove_no_amount():
    for heading in ("贷款余额", "欠款余额", "应还余额", "贷 款 余 额"):
        assert moving(head=(*HEAD[:4], heading, HEAD[5])).reason == assessed.CHAIN_MISSING, heading
    assert not moving(head=(*HEAD[:3], "还本数额", *HEAD[4:])).supported
    assert not moving(head=(*HEAD[:3], "计价数（万元）", *HEAD[4:])).supported


def test_two_orders_of_time_and_half_of_the_steps():
    assert moving(extra=[("另计数", [*SIZES[:4], "1.00", "1.00", "1.00"])]).reason == assessed.RIVAL
    # Every size fits its step; only the days run forwards and back.
    mixed = region([(f"2026-01-0{day} 10:00:00", "SYN-A", "甲", size, f"{left:.2f}", "")
                    for day, size, left in zip((1, 2, 3, 7, 6, 5, 4), SIZES, BALANCES)], asked={4})
    assert assessed.verify(mixed, "amount", 4, PROFILE).reason == assessed.CHAIN_MISSING


def test_a_currency_named_for_another_sum_is_refused():
    wrong = region(asked={7}, extra=[("原币币别代号", ["USD"] * 3)])
    assert assessed.verify(wrong, "currency", 7, PROFILE).reason == assessed.SHAPE
    beside = region(asked={7, 8}, extra=[("资金币别代号", ["USD"] * 3), ("折人民币", ["70.00", "210.00", "38.50"])])
    assert assessed.verify(beside, "currency", 7, PROFILE).reason == assessed.SHAPE


def test_a_serial_number_is_never_told_by_its_column():
    asked = region(asked={7}, extra=[("账务流水标识", ["N001", "N002", "N003"])])
    assert not assessed.verify(asked, "trade_no", 7, PROFILE).supported


def test_the_scope_digest_follows_every_competing_cell():
    first = check("summary", 6, extra=[("开户行名称", ["甲", "乙", "丙"])])
    later = check("summary", 6, extra=[("开户行名称", ["甲", "乙", "丁"])])
    assert first.scope_digest != later.scope_digest
    assert first.scope_digest == check("summary", 6, extra=[("开户行名称", ["甲", "乙", "丙"])]).scope_digest


def test_an_unreadable_region_or_identity_use_is_never_supported():
    assert assessed.verify((), "summary", 6, PROFILE).reason == assessed.UNREADABLE
    assert assessed.verify(region(asked={2}), "self_account", 2, PROFILE).reason == assessed.UNREADABLE
    assert assessed.verify(region(asked=set()), "summary", 6, PROFILE).reason == assessed.SHAPE


def dated(heading, times, *, extra=(), rows=len(ROWS)):
    """A closing ledger of `rows` postings whose only undecided columns are its times under `heading` and `extra`."""
    lines, balance = [], 100
    for i in range(rows):
        balance += 10
        lines.append([times(i), "SYN-A", "贷", "10.00", f"{balance}.00", "货款"])
    return region(lines, [heading, *HEAD[1:]], asked={1, *range(7, 7 + len(extra))},
                  extra=[(name, [value(i) for i in range(rows)]) for name, value in extra])


def day(i, shift=0):
    return f"2026-01-{i + 1 + shift:02d}"


def clocked(i):
    return f"{day(i)} 10:{i:02d}:00"


@pytest.mark.parametrize("heading", ["起息日", "清算日期", "交收日", "受理日期", "复核时间", "提交日期", "申请时间", "导入时间",
                                     "交易提交时间", "VALUE_DT", "对账日期", "结算日期", "处理时间", "归档时间", "登记日期",
                                     "MATURITY_DT", "VALDATE", "STL_DATE", "SYS_TIME", "ＶＡＬＵＥ＿ＤＡＴＥ"])
def test_a_heading_that_names_another_day_is_never_the_time_of_the_posting(heading):
    # The only times in the table, and the chain closes in their order: it may state no time of its postings at all.
    result = assessed.verify(dated(heading, clocked, rows=12), "trade_time", 1, PROFILE)
    assert (result.status, result.reason) == ("refuted", assessed.SHAPE)


@pytest.mark.parametrize("heading, supported", [("款项发生日", True), ("走账日期", True), ("TXN_WHEN", True),
                                                ("业务日期", True), ("实际发生日", True), ("流水发生日期", True), ("日期栏", False), ("日期一", False), ("时间戳", False)])
def test_days_alone_are_taken_only_under_a_heading_that_names_the_posting(heading, supported):
    result = assessed.verify(dated(heading, day), "trade_time", 1, PROFILE)
    assert result.supported is supported
    assert result.path.endswith(assessed.ONLY_DATE) if supported else result.reason == assessed.DAY_UNWITNESSED


def test_the_days_written_in_the_serial_numbers_bear_a_time_out_or_refute_it():
    def number(i, shift=0):
        return f"SN{day(i, shift).replace('-', '')}{i:06d}"

    agreed = assessed.verify(dated("款项发生日", day, extra=[("流水号", number)], rows=6), "trade_time", 1, PROFILE)
    assert agreed.path == "trade_time__unfamiliar_whole_column" and "days_in_numbers" in {fact.kind for fact in agreed.facts}
    # The number may be given by the run that wrote the column: it vouches for no heading that does not name the posting.
    for heading in ("日期一", "DT"):
        assert assessed.verify(dated(heading, day, extra=[("流水号", number)], rows=6), "trade_time", 1, PROFILE).reason == assessed.DAY_UNWITNESSED
    assert assessed.verify(dated("经办日", day, extra=[("流水号", number)], rows=6), "trade_time", 1, PROFILE).path == IN_NUMBERS
    for heading in ("经办日", "业务日期"):
        other = assessed.verify(dated(heading, day, extra=[("流水号", lambda i: number(i, 1))], rows=6), "trade_time", 1, PROFILE)
        assert (other.status, other.reason) == ("refuted", assessed.OTHER_DAY)


# What a heading says that the program cannot read, only an answer may tell: no rule ever takes this path.
ANSWER_ONLY = "trade_time__unfamiliar_heading_answered"
# Where the numbers carry the day of the column it is another path: the run of a day may have written both.
IN_NUMBERS = "trade_time__unfamiliar_heading_answered_day_in_numbers"


def serial(shift=lambda i: 0, form="SN{day}{i:06d}"):
    return lambda i: form.format(day=day(i, shift(i)).replace("-", ""), i=i)


def time_of(heading, times, *extra, rows=12):
    return assessed.verify(dated(heading, times, extra=extra, rows=rows), "trade_time", 1, PROFILE)


@pytest.mark.parametrize("times", [clocked, lambda i: f"{day(i, 1)} 02:{i:02d}:00", lambda i: f"{day(i, 1)} 00:00:00"])
def test_the_order_of_the_balance_never_shows_which_day_a_time_is(times):
    # A clearing or an archiving a day later follows the postings in the same order.
    assert time_of("时间栏", times).reason == assessed.DAY_UNWITNESSED
    assert time_of("经办时间", times).path == ANSWER_ONLY


@pytest.mark.parametrize("heading", ["时间栏", "日期一", "DATE_COL", "DT", "时点", "时刻", "年月日时"])
@pytest.mark.parametrize("times", [
    clocked, lambda i: f"{day(i, 1)} 02:{i:02d}:00",  # its own clock, or a run in the same order the night after
    lambda i: f"{day(i // 4 * 4 + 3)} 23:30:00", lambda i: "2026-03-01 08:00:00"])  # one stamp for several rows, a print
def test_a_heading_that_names_no_event_leaves_the_time_to_the_user(heading, times):
    constant, shifted = times(0) == times(11), times(0)[:10] != day(0)
    assert time_of(heading, times).reason == (assessed.SHAPE if constant else assessed.DAY_UNWITNESSED)
    assert time_of(heading, times, ("流水号", serial())).reason == (
        assessed.SHAPE if constant else assessed.OTHER_DAY if shifted else assessed.DAY_UNWITNESSED)
    # Nor does it take the place of a time whose heading names the posting.
    beside = assessed.verify(dated("款项发生时间", clocked, extra=[(heading, times)], rows=12), "trade_time", 7, PROFILE)
    assert not beside.supported


@pytest.mark.parametrize("heading, supported", [("时刻", False), ("时点", False), ("时分秒", False), ("时分", False),
                                                ("业务时刻", True), ("本笔时点", True), ("交易时分秒", True)])
def test_a_clock_of_its_own_column_needs_a_heading_that_says_whose_it_is(heading, supported):
    # The run of the evening, beside the day of the posting.
    table = region([[day(i), "SYN-A", "贷", "10.00", f"{100 + i * 10}.00", "货款"] for i in range(12)],
                   asked={7}, extra=[(heading, [f"23:{30 + i}:05" for i in range(12)])])
    result = assessed.verify(table, "time_part", 7, PROFILE)
    assert result.supported if supported else result.reason == assessed.DAY_UNWITNESSED


def test_a_time_beside_a_witnessed_day_is_told_only_by_a_heading_that_names_the_posting():
    number = ("流水号", serial())
    assert time_of("经办时间", clocked, number).path == IN_NUMBERS
    assert time_of("款项发生时间", clocked, number).path.endswith("whole_column")
    assert time_of("经办时间", lambda i: f"{day(i)} 00:00:00", number).path == IN_NUMBERS


@pytest.mark.parametrize("name", ["批次号", "合同编号", "清算流水号", "商户订单号", "原交易流水号", "备注"])
def test_only_the_postings_own_number_speaks_for_its_day(name):
    later = lambda i: day(i, 1)
    assert time_of("日期栏", later, (name, serial(lambda i: 1))).reason == assessed.DAY_UNWITNESSED
    # Nor does another number speak against a heading that names the posting.
    assert time_of("业务日期", day, (name, serial(lambda i: 1))).supported
    for extra in ([(name, serial(lambda i: 1)), ("交易流水号", serial())], [("交易流水号", serial()), (name, serial(lambda i: 1))]):
        assert time_of("记录日", later, *extra).reason == assessed.OTHER_DAY


@pytest.mark.parametrize("number", [
    serial(form="{day}10{i:04d}"), lambda i: "MANUAL01" if i == 3 else serial()(i),
    lambda i: serial(form="S{day}{i:06d}" if i % 2 else "SN{day}{i:06d}")(i)])
def test_a_serial_number_of_any_form_that_states_another_day_refutes_the_time(number):
    assert time_of("业务日期", lambda i: day(i, 1), ("交易流水号", number)).reason == assessed.OTHER_DAY


@pytest.mark.parametrize("name", ["文件流水号", "日志流水号", "数据流水号", "扫描流水号", "贷款流水号", "FILE_SEQ_NO", "LOG_SEQ_NO", "REFUND_TXN_ID"])
def test_the_serial_number_of_another_process_vouches_for_no_day(name):
    later = lambda i: day(i, 1)
    assert time_of("日期栏", later, (name, serial(lambda i: 1))).reason == assessed.DAY_UNWITNESSED
    assert not time_of("日期栏", later, (name, serial(lambda i: 1)), ("交易流水号", lambda i: f"A{i:05d}")).supported


@pytest.mark.parametrize("years", [1, 2, 5])
def test_a_day_in_its_place_refutes_however_far_it_is(years):
    number = lambda i: "SN" + day(i).replace("2026", str(2026 - years)).replace("-", "") + f"{i:06d}"
    assert time_of("业务日期", day, ("交易流水号", number)).reason == assessed.OTHER_DAY


@pytest.mark.parametrize("size", [12, 20])
def test_chance_digits_of_a_long_serial_number_neither_refute_nor_hide_the_day(size):
    from random import Random
    rows, chance = 4000, Random(7)
    days = [f"2026-01-{i * 28 // rows + 1:02d}" for i in range(rows)]
    tail = ["".join(chance.choice("0123456789") for _ in range(size)) for _ in range(rows)]
    table = lambda number: region([[days[i], "SYN-A", "贷", "10.00", f"{(i + 1) * 10}.00", "货款"] for i in range(rows)],
                                  ["业务日期", *HEAD[1:]], asked={1, 7}, extra=[("交易流水号", [number(i) for i in range(rows)])])
    assert assessed._days_in_numbers(table(lambda i: tail[i]), 1, PROFILE) == (0, None)
    assert assessed._days_in_numbers(table(lambda i: days[i].replace("-", "") + tail[i]), 1, PROFILE) == (0, 7)


@pytest.mark.parametrize("name", ["合同金额", "应付金额", "单日限额", "手续费"])
def test_a_heading_that_names_another_sum_is_no_amount_though_its_chain_closes(name):
    lines = [[f"2026-01-{i + 1:02d}", "SYN-A", "贷", "10.00", f"{i * 10 + 10}.00", "货款"] for i in range(12)]
    asked = region(lines, [*HEAD[:3], name, *HEAD[4:]], asked={4})
    assert assessed.verify(asked, "amount", 4, PROFILE).status == "refuted"


def test_a_few_numbered_rows_do_not_speak_for_the_rest():
    partly = ("交易流水号", lambda i: serial()(i) if i < 6 else "")
    assert time_of("日期栏", day, partly).reason == assessed.DAY_UNWITNESSED


@pytest.mark.parametrize("heading", ["TRNSFR_TS", "JIAOYI_RQ", "钱款进出那天", "这笔钱动的钟点", "TX_DAY", "经办日"])
def test_a_heading_the_program_cannot_read_is_open_to_an_answer_alone(heading):
    assert time_of(heading, clocked).path == ANSWER_ONLY
    # Against the order of the postings, against the day in their numbers, or beside another open time: no.
    turned = [*range(0, 5), 7, 6, 5, *range(8, 12)]
    assert time_of(heading, lambda i: clocked(turned[i])).reason == assessed.TIME_AGAINST_ORDER
    assert time_of(heading, lambda i: day(i, 1), ("交易流水号", serial())).reason == assessed.OTHER_DAY
    assert time_of(heading, clocked, ("FUND_AT", clocked)).reason == assessed.RIVAL


@pytest.mark.parametrize("heading", [
    "", "-", "***", "D1", "T_COL", "某日", "RQ", "SJ", "钟点", "日期", "TIME_1", "时间列", "DATETIME", "日期栏2", "时间(HH:MM:SS)",
    "日期栏(yyyy-mm-dd)", "日期信息", "时间数据", "具体时间", "当日", "日子", "时间戳记", "DATE_X", "A_DATE", "DATE_STR", "DATES", "COL_F",
    "字段F", "列G", "F5", "UNNAMED_5", "時間", "日期欄", "DATESTR", "日期格式", "北京时间",
    "时间(HH:MM:SS.SSS)"])
def test_a_heading_of_day_words_alone_stays_with_the_user(heading):
    result = time_of(heading, clocked)
    assert not result.supported and result.reason in (assessed.DAY_UNWITNESSED, assessed.SHAPE)


@pytest.mark.parametrize("heading", [
    "上次交易时间", "上笔交易日期", "前次交易日", "原交易日期", "对方交易时间", "PREV_TXN_DATE", "ORIG_TRAN_DATE", "退款时间", "撤销时间",
    "冲正日期", "扫描时间", "核销日期", "挂失日期", "結算日期", "對賬日期", "創建時間", "處理時間",
    "導入時間", "簽收日期", "預約日期", "凍結日期", "上个交易日", "前一交易日", "次日", "PRE_TRAN_DT", "NEXTDATE", "原业务日期"])
def test_a_heading_of_another_event_is_open_to_no_answer(heading):
    assert (time_of(heading, clocked).status, time_of(heading, clocked).reason) == ("refuted", assessed.SHAPE)


@pytest.mark.parametrize("heading, supported", [
    ("FUHE_SHIJIAN", False), ("QINGSUANRQ", False), ("STLMNT_DT", False), ("CNFRMTNTIME", False), ("CrtdDt", False), ("PRNTD_AT", False),
    ("PRCSSD_DT", False), ("STTLMNT_DT", False), ("IntrBkSttlmDt", False), ("APPRVD_DT", False), ("STLMNTDTTM", False), ("YUANJIAOYI_RQ", False),
    ("RUKU_SJ", False), ("DAOQI_RQ", False), ("RUKUAN_RIQI", True), ("DAOQIAN_SJ", True), ("RCPT_DT", True),
    ("TRNSFR_TS", True), ("JIAOYI_RIQI", True), ("HUAKUANSJ", True), ("PMT_TM", True), ("XFER_DAY", True), ("DONGZHANGSJ", True), ("SPEND_ON", True)])
def test_another_event_spelled_out_or_without_its_vowels_is_told(heading, supported):
    assert time_of(heading, clocked).supported is supported


@pytest.mark.parametrize("turned, supported", [(list(range(12)), True), ([0, 3, 1, 2, 5, 4, 7, 6, 9, 8, 11, 10], False)])
def test_a_balance_under_a_strange_heading_still_orders_the_rows(turned, supported, monkeypatch):
    monkeypatch.setattr(assessed, "_DIRECTION_STEPS", 10)

    def table(rows, broken=()):
        balance, lines = 100, []
        for i in rows:
            balance += 10 + i
            lines.append([day(turned[i]), "SYN-A", "贷", f"{10 + i}.00", f"{balance + (7 if i in broken else 0)}.00", "货款"])
        return assessed.verify(region(lines, ["TRNSFR_TS", *HEAD[1:4], "YE", HEAD[5]], asked={1, 5}), "trade_time", 1, PROFILE)
    # The days in the order of the balance, or with the days going to and fro.
    result = table(range(12))
    assert result.path == ANSWER_ONLY if supported else (result.status, result.reason) == ("refuted", assessed.TIME_AGAINST_ORDER)
    # Too few steps, or one that does not close, and the column orders nothing.
    assert table(range(8)).path == table(range(12), broken=(5,)).path == ANSWER_ONLY


@pytest.mark.parametrize("rival", ["RUKUAN_RIQI", "DAOQIAN_SJ", "RCPT_DT", "入款日期", "FUHE_SHIJIAN", "STLMNT_DT"])
def test_a_guess_at_a_spelling_rules_out_no_competitor(rival):
    # The day after the posting is asked about; the column beside it may hold the posting's own.
    assert time_of("经办日", lambda i: day(i, 1), (rival, clocked)).reason == assessed.RIVAL


@pytest.mark.parametrize("name", ["TXN_ID", "STLMNT_TXN_ID", "PRNT_TXN_ID", "DUIFANG_TXN_NO"])
def test_a_guess_at_a_spelling_silences_no_number_that_states_another_day(name):
    assert time_of("经办日", lambda i: day(i, 1), (name, serial())).reason == assessed.OTHER_DAY
    # Nor does such a number vouch for the day it repeats.
    assert time_of("经办日", day, (name, serial())).path == (IN_NUMBERS if name == "TXN_ID" else ANSWER_ONLY)


def test_sums_that_close_both_ways_order_nothing(monkeypatch):
    monkeypatch.setattr(assessed, "_DIRECTION_STEPS", 10)

    def table(running, breaks=None, count=20):
        times = [f"2026-01-{1 + i // 24:02d} {i % 24:02d}:00:00" for i in range(count)][::-1]  # newest first
        size = [10 + i % 7 for i in range(count)]
        left, total, lines = 100 + sum(size), 100, []
        for i in range(count):
            total += size[i]
            lines.append([times[i], "SYN-A", "贷", f"{size[i]}.00", f"{left + (5 if i == breaks else 0)}.00", f"{total}.00"])
            left -= size[i]
        lines = [line[:6 if running else 5] for line in lines]
        head = ["TRNSFR_TS", *HEAD[1:4], "YE", "XJ"][:len(lines[0])]
        return Region("table.csv", 1, dict(enumerate(head, 1)), tuple(range(2, count + 2)),
                      {n: tuple(line[n - 1] for line in lines) for n in range(1, len(head) + 1)},
                      decided={2: "self_account", 3: "direction", 4: "amount"}, accepted_rows=frozenset(range(2, count + 2)))
    for running in (False, True):
        assert assessed.verify(table(running), "trade_time", 1, PROFILE).path == ANSWER_ONLY
    assert len(assessed._readings(table(True), 1)) == 2
    # A step that does not close beyond the first rows is found all the same.
    assert assessed._readings(table(False, count=260), 1) and not assessed._readings(table(False, breaks=250, count=260), 1)


@pytest.mark.parametrize("extra, refused", [(0, True), (5, True), (12, False)])
def test_an_expense_under_a_strange_heading_orders_the_rows_among_other_figures(extra, refused, monkeypatch):
    monkeypatch.setattr(assessed, "_DIRECTION_STEPS", 10)
    head = ["TRNSFR_TS", "本方账号", "收入", "ZC", "YE", *(f"F{n}" for n in range(extra))]
    times, balance, lines = [0, 3, 1, 2, 5, 4, 7, 6, 9, 8, 11, 10, 12, 13], 1000, []
    for i, at in enumerate(times):
        came, went = (10 + i, 0) if i % 3 else (0, 7 + i)
        balance += came - went
        lines.append([day(at), "SYN-A", f"{came}.00", f"{went}.00", f"{balance}.00", *(f"{(i * 7 + n) % 11 + 1}.00" for n in range(extra))])

    def table(decided):
        found = Region("table.csv", 1, dict(enumerate(head, 1)), tuple(range(2, len(lines) + 2)),
                       {n: tuple(line[n - 1] for line in lines) for n in range(1, len(head) + 1)}, decided=decided,
                       accepted_rows=frozenset(range(2, len(lines) + 2)))
        return assessed.verify(found, "trade_time", 1, PROFILE).reason == assessed.TIME_AGAINST_ORDER
    assert table({2: "self_account", 3: "income_amt"}) is refused


def test_an_income_and_an_expense_both_open_order_nothing(monkeypatch):
    # The two swapped close as well, upwards.
    monkeypatch.setattr(assessed, "_DIRECTION_STEPS", 10)
    balance, lines = 1000, []
    for i in range(14):
        came, went = (10 + i, 0) if i % 3 else (0, 7 + i)
        balance += came - went
        lines.append([day(i), "SYN-A", f"{came}.00", f"{went}.00", f"{balance}.00"])
    table = Region("table.csv", 1, dict(enumerate(["业务日期", "本方账号", "SR", "ZC", "YE"], 1)), tuple(range(2, 16)),
                   {n: tuple(line[n - 1] for line in lines) for n in range(1, 6)}, decided={2: "self_account"},
                   accepted_rows=frozenset(range(2, 16)))
    assert assessed._readings(table, 1) == []


def test_a_long_heading_is_told_at_once():
    assert not assessed._abbreviates_event("dt" * 16000)
    # Nothing in the pattern may be read in two ways: this one would take hours.
    assert not assessed._names_no_event("时分秒" * 4000 + "单")


def test_a_stretch_the_balance_orders_is_enough_to_refuse_a_time_that_runs_back():
    def table(turned, heading="TRNSFR_TS", unread=None):
        times = [clocked(i) for i in turned]
        lines = [[times[i], "SYN-A", "贷", "10.00", f"{100 + i * 10 + (500 if i > 7 else 0)}.00", "货款"] for i in range(12)]
        if unread is not None:
            lines[unread][2] = "待定"
        return assessed.verify(region(lines, [heading, *HEAD[1:]], asked={1}), "trade_time", 1, PROFILE)

    # A posting is missing after the eighth: the balances on either side of the gap still tell their order.
    assert table(range(12)).path == ANSWER_ONLY
    assert table([0, 1, 2, 3, 6, 5, 4, 7, 8, 9, 10, 11]).reason == assessed.TIME_AGAINST_ORDER
    # So does a row whose mark nobody reads.
    assert table([0, 1, 2, 3, 6, 5, 4, 7, 8, 9, 10, 11], unread=10).reason == assessed.TIME_AGAINST_ORDER
    # Under a heading that names the posting one entry booked late settles nothing.
    late = table([0, 1, 2, 3, 6, 5, 4, 7, 8, 9, 10, 11], "款项发生时间")
    assert (late.status, late.reason) == ("insufficient", assessed.TIME_AGAINST_ORDER)
    # A day without a clock is no midnight.
    mixed = time_of("TRNSFR_TS", lambda i: day(i // 2) if i % 2 else f"{day(i // 2)} 10:00:00")
    assert mixed.path == ANSWER_ONLY


def flagged(flags, sizes=None):
    """A closing ledger whose flag column alone is open; 甲 takes from the balance, 乙 adds to it."""
    balance, lines = 1000, []
    for i, flag in enumerate(flags):
        size = sizes[i] if sizes else 10 + i
        balance += -size if flag == "甲" else size
        lines.append([f"2026-01-{i + 1:02d}", "SYN-A", {"甲": "借", "乙": "贷"}[flag], f"{size}.00", f"{balance}.00", "货款"])
    return region(lines, asked={3})


@pytest.mark.parametrize("flags, sizes, supported", [
    ("甲乙" * 5 + "甲", None, True), ("甲乙" * 5, None, False), ("乙" * 14, None, False),
    # No step reaches the one row that goes the other way; rows of nothing tell nothing of their mark.
    ("甲" + "乙" * 11, None, False), ("乙" * 11 + "甲", None, False), ("甲乙" * 6, [10, 20] + [0] * 10, False)])
def test_a_direction_needs_ten_steps_that_move_the_balance_both_ways(monkeypatch, flags, sizes, supported):
    monkeypatch.setattr(assessed, "_DIRECTION_STEPS", 10)
    result = assessed.verify(flagged(flags, sizes), "direction", 3, PROFILE)
    assert result.supported if supported else result.reason in (assessed.CHAIN_MISSING, assessed.CHAIN_BROKEN)


def test_a_direction_whose_reverse_closes_as_well_is_not_told():
    # One account only pays and one only receives, always the same sum: printed the other way round the opposite marks close.
    lines = [["2026-01-01", account, mark, "10.00", f"{500 + step * i * 10}.00", "货款"]
             for account, mark, step in (("SYN-A", "借", -1), ("SYN-B", "贷", 1)) for i in range(8)]
    result = assessed.verify(region(lines, asked={3}), "direction", 3, PROFILE)
    assert (result.status, result.reason) == ("insufficient", assessed.CHAIN_MISSING)


def test_a_second_date_gives_way_only_where_its_heading_names_another_day_or_its_rows_state_one():
    def verify(name, value):
        return assessed.verify(dated("款项发生日", day, extra=[(name, value)], rows=6), "trade_time", 1, PROFILE)

    assert verify("起息日", day).supported
    assert verify("处理日", lambda i: day(i, 1)).supported
    assert verify("到账日", day).reason == assessed.RIVAL
    assert verify("到账日", lambda i: "--" if i in (1, 3) else day(i)).reason == assessed.RIVAL
    assert verify("划款日期", lambda i: day(i, 1)).reason == assessed.RIVAL


def test_a_success_flag_is_no_currency():
    flagged = region(asked={7}, extra=[("交易是否成功", ["CNY"] * 3)])
    assert assessed.verify(flagged, "currency", 7, PROFILE).reason == assessed.SHAPE
