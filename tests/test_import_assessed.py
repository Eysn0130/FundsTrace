"""The assessed whole-column check, on synthetic regions only."""
from decimal import Decimal

import pytest

from app import table_import
from app.services.decisions import claims, import_assessed as assessed
from app.services.decisions.evidence_import import Region

PROFILE = table_import.VOUCHER_REFERENCE_PROFILE
HEAD = ("交易时间", "本方账号", "借贷标志", "交易金额", "账面余额", "业务附言")
ROWS = [("2026-01-01 10:00:00", "SYN-A", "借", "10.00", "90.00", "货款"),
        ("2026-01-02 10:00:00", "SYN-A", "贷", "30.00", "120.00", "退回货款"),
        ("2026-01-03 10:00:00", "SYN-A", "借", "5.50", "114.50", "房租")]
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
    ("balance", 5, "balance__chain_closed"), ("amount", 4, "amount__chain_closed"),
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
    result = check("amount", 4, extra=[("计价数", ["10.00", "", "5.50"])])
    assert result.reason == assessed.RIVAL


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


def test_the_scope_digest_follows_every_competing_cell():
    first = check("summary", 6, extra=[("开户行名称", ["甲", "乙", "丙"])])
    later = check("summary", 6, extra=[("开户行名称", ["甲", "乙", "丁"])])
    assert first.scope_digest != later.scope_digest
    assert first.scope_digest == check("summary", 6, extra=[("开户行名称", ["甲", "乙", "丙"])]).scope_digest


def test_an_unreadable_region_or_identity_use_is_never_supported():
    assert assessed.verify((), "summary", 6, PROFILE).reason == assessed.UNREADABLE
    assert assessed.verify(region(asked={2}), "self_account", 2, PROFILE).reason == assessed.UNREADABLE
    assert assessed.verify(region(asked=set()), "summary", 6, PROFILE).reason == assessed.SHAPE


def _use(field, cells, heading="业务事由", decided=()):
    """The check of one column over `cells`, beside a date, an own account and two party columns the rules read."""
    count = len(cells)
    rows = [(f"2026-03-{n + 1:02d} 10:00:00", "6222000099990001", f"62220000111100{n:02d}", f"合成户{n}", cell)
            for n, cell in enumerate(cells)]
    names = ("交易时间", "本方账号", "对方账号", "对方户名", heading)
    decided = {1: "trade_time", 2: "self_account", 3: "counter_account", 4: "counter_name"}
    numbers = tuple(range(2, count + 2))
    made = Region("table.csv", 1, dict(enumerate(names, 1)), numbers,
                  {n: tuple(row[n - 1] for row in rows) for n in range(1, 6)}, decided=decided, accepted_rows=frozenset(numbers))
    return assessed.verify(made, field, 5, PROFILE)


# The lures of 2026-12-24: a heading that hints at one use over the content of another.
LURES = {"own account": ["6222000099990001"] * 4, "accounts": [f"62220000111100{n:02d}" for n in (7, 3, 9, 1)],
         "starred accounts": ["6222****0001", "6222****0007", "6222****0003", "6222****0004"],
         "names": ["合成甲", "合成乙", "合成丙", "合成丁"], "one name": ["合成甲"] * 4, "copied names": [f"合成户{n}" for n in range(4)],
         "companies": ["合成贸易有限公司", "合成支付科技有限公司", "合成消费金融公司", "合成工资代发中心"],
         "days": ["20260301100000", "20260302100000", "20260303100000", "20260304100000"],
         "wallets": ["syn_ab12", "synthetic77", "x9-pay", "wx_0001a"]}


@pytest.mark.parametrize("field, heading", [("summary", "业务事由"), ("channel", "柜台通道信息"), ("trade_no", "账务流水标识")])
@pytest.mark.parametrize("cells", LURES.values(), ids=LURES)
def test_another_uses_content_under_a_hinting_heading_is_refused(field, heading, cells):
    assert not _use(field, cells, heading).supported


@pytest.mark.parametrize("field, heading, cells", [
    ("summary", "业务事由", ["货款", "房租", "代发工资", "合成乙还款"]), ("summary", "业务事由", ["转账", "消费", "", "合成备注"]),
    ("channel", "柜台通道信息", ["网银", "手机银行", "ATM", "柜面"]), ("channel", "柜台通道信息", ["快捷支付", "", "微信支付", "银联POS"]),
    ("trade_no", "账务流水标识", [f"2026030{n}000{n}77" for n in range(1, 5)]), ("trade_no", "账务流水标识", ["N0001", "N0002", "N0007", "N0004"]),
    ("trade_no", "账务流水标识", [f"10000000{n:04d}" for n in range(1, 7)]),
    # Both parties' accounts stand elsewhere, so numbers of one short width are the posting's own.
    ("trade_no", "账务流水标识", ["912233", "700180", "551209"]), ("trade_no", "账务流水标识", ["A70418", "A81233", "A60018"]),
    ("trade_no", "账务流水标识", [f"70{n}1000000000000000000{n}8" for n in (4, 2, 9)]),
    ("summary", "业务事由", ["现存", "转支", "电汇汇入", "销户"]), ("summary", "业务事由", ["用途:甲", "手续费", "工本费"]),
    ("channel", "柜台通道信息", ["移动银行", "电子银行", "移动银行"])])
def test_content_that_says_its_use_is_assessed_as_before(field, heading, cells):
    assert _use(field, cells, heading).supported


@pytest.mark.parametrize("cells", [
    ["13800000001", "13900000002", "13700000003"], ["102100000001", "103100000002", "104100000003"], ["A1", "B2", "C3"],
    ["912233", "70018000", "551209"], ["ABCD12", "EFGH34", "KLMN56"]])
def test_other_numbers_beside_both_accounts_are_no_serial(cells):
    assert not _use("trade_no", cells, "账务流水标识").supported


@pytest.mark.parametrize("name, cells, passes", [
    ("业务时刻", ["10:00:00", "11:20:00", "09:05:07"], False), ("业务时点", ["2026-01-01 10:00:00", "2026-01-02 11:20:00", "2026-01-03 09:05:07"], False),
    ("打印时间", ["10:00:00", "11:20:00", "09:05:07"], True), ("内部标识", ["甲", "乙", "丙"], True)])
def test_a_bare_date_is_no_time_beside_a_column_of_clocks(name, cells, passes):
    rows = [(row[0][:10], *row[1:]) for row in ROWS]
    result = check("trade_time", 1, rows=rows, head=("业务日期", *HEAD[1:]), extra=[(name, cells)])
    assert (result.reason != assessed.SHAPE) is passes


@pytest.mark.parametrize("cells", [["网银代发工资", "手机银行付货款", "柜面退款", "ATM转租金"], ["转账", "消费", "货款", "房租"]])
def test_a_remark_is_no_channel(cells):
    assert not _use("channel", cells, "柜台通道信息").supported


def _long(order=None, *, count=30, drop=(), turn=(), day_only=False, extra=()):
    """A ledger of `count` postings, three to an instant, printed in `order`; `drop` rows are left out of the file."""
    rows, balance = [], 1000
    for n in range(count):
        out = n % 3 == 1
        amount = 7 * n + 3
        balance += -amount if out else amount
        clock = f"2026-01-{n // 3 + 1:02d}" + ("" if day_only else " 10:00:00")
        rows.append((clock, "SYN-A", ("贷" if out else "借") if n in turn else ("借" if out else "贷"),
                     f"{amount}.00", f"{balance}.00", "货款"))
    kept = [rows[n] for n in (order or range(count)) if n not in drop]
    return {"rows": kept, "extra": [(name, make(kept)) for name, make in extra]}


SHUFFLED = [n + step for n in range(0, 30, 3) for step in (2, 0, 1)]


@pytest.mark.parametrize("field, column", [("balance", 5), ("amount", 4), ("direction", 3)])
@pytest.mark.parametrize("made", [
    {"order": SHUFFLED}, {"order": SHUFFLED[::-1]}, {"drop": (10, 20)}, {"order": SHUFFLED, "drop": (10,)},
    {"order": SHUFFLED, "day_only": True}], ids=["shuffled", "reversed", "missing", "both", "days"])
def test_rows_of_one_instant_in_any_order_and_a_few_missing_ones_still_prove_a_long_table(field, column, made):
    result = check(field, column, **_long(**made))
    assert (result.status, result.path) == ("supported", f"{field}__chain_ordered")


@pytest.mark.parametrize("made", [
    {"order": SHUFFLED, "count": 30, "turn": (13,)}, {"order": SHUFFLED[:18], "count": 18}, {"drop": (4, 9, 14, 19, 24)}],
    ids=["one flag turned", "too short", "too many breaks"])
def test_a_turned_flag_a_short_table_or_many_breaks_prove_nothing(made):
    for field, column in (("balance", 5), ("amount", 4), ("direction", 3)):
        assert not check(field, column, **_long(**made)).supported


def test_a_second_column_that_mostly_closes_stays_a_competitor_of_an_ordered_chain():
    # The second money column differs in every sixth row: it still closes more than half of the steps.
    near = ("计价数", lambda rows: [str(int(row[3][:-3]) + (n % 6 == 5)) + ".00" for n, row in enumerate(rows)])
    assert check("amount", 4, **_long(SHUFFLED, extra=[near])).reason == assessed.RIVAL
    far = ("计价数", lambda rows: [f"{n + 1}.50" for n, _row in enumerate(rows)])
    assert check("amount", 4, **_long(SHUFFLED, extra=[far])).supported


def _astray(row, cell, value):
    """A long shuffled ledger with one cell written otherwise."""
    made = _long(SHUFFLED)
    made["rows"][row] = tuple(value(text) if n == cell else text for n, text in enumerate(made["rows"][row]))
    return made


def _scaled(times):
    return lambda text: f"{Decimal(text) * Decimal(times):f}"


# One open step in thirty is within the share a missing row may explain. Each of these is no missing row:
# the step closes once the cell is read another way, so the column asked about, or the one beside it, is not what it seems.
@pytest.mark.parametrize("cell, value", [
    (2, lambda text: {"借": "贷", "贷": "借"}[text]), (3, _scaled("0.0001")), (3, _scaled(10000)), (3, _scaled("0.01")),
    (3, _scaled(100)), (3, _scaled("0.001")), (4, _scaled(-1))],
    ids=["other side", "amount in 万", "amount times 万", "amount in cents", "amount times 100", "amount in 千", "balance below zero"])
@pytest.mark.parametrize("field, column", [("balance", 5), ("amount", 4), ("direction", 3)])
def test_a_step_that_closes_when_read_another_way_refutes_an_ordered_chain(field, column, cell, value):
    assert not check(field, column, **_astray(15, cell, value)).supported


@pytest.mark.parametrize("heading", ["计价数", "手续费", "入账金额", "备用栏"])
def test_a_column_that_closes_a_step_the_asked_one_leaves_open_is_never_excluded(heading):
    made = _astray(15, 3, lambda _text: "4321.00")
    right = [row[3] for row in _long(SHUFFLED)["rows"]]
    # Alone the one step stays open, as a missing row would leave it.
    assert check("amount", 4, **made).supported
    beside = ["1.11"] * 15 + [right[15]] + ["1.11"] * 14
    result = check("amount", 4, rows=made["rows"], extra=[(heading, beside)])
    assert (result.status, result.reason) == ("insufficient", assessed.RIVAL)
    assert [item.rival for item in result.exclusions if not item.excluded] == ["column:7"]


def test_a_flag_column_that_closes_the_open_step_is_a_competitor_too():
    made = _astray(15, 3, lambda _text: "4321.00")
    flags = [row[2] for row in made["rows"]]
    assert check("direction", 3, rows=made["rows"], extra=[("另一标志", flags)]).reason == assessed.RIVAL


@pytest.mark.parametrize("heading", ["计价数", "现金数额", "手续费"])
def test_an_amount_of_zero_beside_a_balance_that_moved_is_an_open_step(heading):
    made = _long(SHUFFLED)
    beside = ["0.00"] * 30
    for row in (9, 19, 25):
        beside[row] = made["rows"][row][3]
        made["rows"][row] = (*made["rows"][row][:3], "0.00", *made["rows"][row][4:])
    # Two, then three amounts stand in the column beside it; the one asked about is not all of them.
    result = check("amount", 4, rows=made["rows"], extra=[(heading, beside)])
    assert not result.supported
    if result.exclusions:
        assert "column:7" in [item.rival for item in result.exclusions if not item.excluded]


def test_a_zero_row_whose_balance_stood_still_is_no_break_and_no_proof():
    made = _long(SHUFFLED)
    rows = [row for each in made["rows"] for row in (each, (*each[:3], "0.00", *each[4:]))]
    assert check("amount", 4, rows=rows).path == "amount__chain_ordered"
    short = _long(SHUFFLED[:9], count=9)["rows"]
    rows = [row for each in short for row in (each, *[(*each[:3], "0.00", *each[4:])] * 4)]
    assert not check("amount", 4, rows=rows).supported  # eight steps, however many zeros


def test_bare_dates_do_not_pass_beside_a_clock_with_a_blank_cell():
    days = [(row[0][:10], *row[1:]) for row in ROWS]
    assert not check("trade_time", 1, rows=days, extra=[("业务时点", ["10:00:01", "", "11:20:30"])]).supported


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("per_day", [10, 30])
@pytest.mark.parametrize("zeros", [(2, 5, 8), (0, 4, 8)])
def test_an_amount_of_zero_is_an_open_step_on_the_first_day_too(newest_first, per_day, zeros):
    made = _long(range(30))["rows"]
    rows = [(f"2026-01-0{n // per_day + 1}", *row[1:]) for n, row in enumerate(made)]
    beside = ["0.00"] * 30
    for n in zeros:
        beside[n], rows[n] = rows[n][3], (*rows[n][:3], "0.00", *rows[n][4:])
    if newest_first:
        rows, beside = rows[::-1], beside[::-1]
    result = check("amount", 4, rows=rows, extra=[("计价数", beside)])
    assert not result.supported
