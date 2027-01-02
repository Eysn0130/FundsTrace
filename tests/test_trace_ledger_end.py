"""A step with no record past the anchor says how far the account's own ledger goes. Synthetic rows."""
import io
import zipfile

import pytest

from app import db
from app.services import export_limits
from test_automatic_table_import import preview
from test_export_limits import _feedback
from test_folder_evidence import complete
from test_proven_destinations import A, B, C, D, E, HEADER, imported, mixed_statement, rows_by, statement, trace
from test_trace_group_folds import _fold


def _load(client, cid, content, name="a.csv"):
    job = complete(client, cid, preview(client, cid, content, filename=name), ready=True)
    assert job["stage"] == "done", job
    return job["result"]


def _step(client, cid, key, direction="target", account=A):
    """That record's step as the review reads it, traced on a case whose main account is ``account``."""
    client.post("/api/main-accounts", json={"case_id": cid, "account": account})
    anchor = rows_by(client, cid)[key]
    trace(client, cid, anchor, direction)
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
    assert review.status_code == 200, review.text
    [step] = [step for step in review.json()["review"]["trace_steps"] if step["direction"] == direction]
    return step


def _end(client, cid, key, direction="target", account=A):
    """What the review says of a step with nothing past its record."""
    step = _step(client, cid, key, direction, account)
    assert (step["status"], step["basis"]) == ("none", "no_record_after" if direction == "target" else "no_record_before")
    return step["ledger_end"]


IN, OUT = (B, A, "100.00"), (A, B, "100.00")
PAID, SPENT = ("2026-05-04 09:00:00", B, "进", "100.00"), ("2026-05-04 09:00:00", B, "出", "100.00")


@pytest.mark.parametrize("rows,key,direction,expected", [
    # A later inflow is of the ledger too: it goes on past the anchor.
    ((PAID, ("2026-05-04 10:00:00", E, "进", "50.00")), IN, "target", {"state": "seen", "at": "2026-05-04 10:00:00"}),
    ((("2026-05-03 08:00:00", E, "出", "50.00"), SPENT), OUT, "source", {"state": "seen", "at": "2026-05-03 08:00:00"}),
    ((("2026-05-04", B, "进", "100.00"),), IN, "target", {"state": "seen", "at": "2026-05-04"}),
])
def test_the_last_record_of_the_ledger_is_named(client, make_case, rows, key, direction, expected):
    cid = make_case("SYN ledger end")
    imported(client, cid, statement(A, *rows), "a.csv")
    assert _end(client, cid, key, direction) == expected


@pytest.mark.parametrize("days", [("04-01",), ("07-01",), ("04-01", "07-01")])
@pytest.mark.parametrize("direction", ["target", "source"])
def test_a_ledger_that_does_not_list_the_anchor_covers_nothing(client, make_case, days, direction):
    """The payment is of the other party's ledger alone; the account's own ends before it, begins after it, or skips it.
    Nobody knows its place in the account's ledger (trace-window-v22), so the step waits and no last record is named."""
    target = direction == "target"
    cid = make_case("SYN not listed")
    imported(client, cid, statement(A, *((f"2026-{day} 09:00:00", D, "进" if target else "出", "7.00") for day in days)), "a.csv")
    imported(client, cid, statement(B, ("2026-05-04 09:00:00", A, "出" if target else "进", "100.00")), "b.csv")
    step = _step(client, cid, IN if target else OUT, direction)
    assert (step["status"], step["rule"]) == ("pending", "order_unknown") and not {"basis", "ledger_end"} & step.keys()


@pytest.mark.parametrize("first", ["a", "b"])
@pytest.mark.parametrize("at,state", [("09:58:05", "seen"), ("09:59:00", "elsewhere")])
def test_the_end_is_told_from_the_accounts_own_record_whichever_the_canvas_keeps(client, make_case, first, at, state):
    """A books the payment ten seconds after B does. A third ledger's clock may be 120 seconds off: its 09:58:05 comes
    before A's 10:00:10, though perhaps not before B's 10:00:00."""
    cid = make_case("SYN two clocks")
    books = {"a": statement(A, ("2026-05-04 10:00:10", B, "进", "100.00")), "b": statement(B, ("2026-05-04 10:00:00", A, "出", "100.00"))}
    for name in sorted(books, reverse=first == "b"):
        imported(client, cid, books[name], f"{name}.csv")
    imported(client, cid, statement(C, (f"2026-05-04 {at}", A, "进", "90.00")), "c.csv")
    records = {row["self_account"]: row for row in db.q("select * from effective_flows where case_id=?", [cid])}
    _fold(cid, [records[B]], [records[A]], "three_day")
    assert _end(client, cid, IN)["state"] == state


def test_both_ledgers_of_one_payment_list_it(client, make_case):
    cid = make_case("SYN both list it")
    imported(client, cid, statement(A, ("2026-04-01 09:00:00", D, "进", "7.00"), PAID), "a.csv")
    imported(client, cid, statement(B, ("2026-05-04 09:00:00", A, "出", "100.00")), "b.csv")
    assert _end(client, cid, IN) == {"state": "seen", "at": "2026-05-04 09:00:00"}


@pytest.mark.parametrize("sign,day,state", [("进", "06", "elsewhere"), ("出", "06", "seen"), ("进", "02", "seen")])
def test_another_ledger_that_records_a_later_payment_shows_this_one_is_not_whole(client, make_case, sign, day, state):
    cid = make_case("SYN elsewhere")
    imported(client, cid, statement(A, PAID, ("2026-05-09 09:00:00", D, "进", "5.00")), "a.csv")
    imported(client, cid, statement(C, (f"2026-05-{day} 09:00:00", A, sign, "90.00")), "c.csv")
    assert _end(client, cid, IN)["state"] == state


@pytest.mark.parametrize("own,cells,state", [
    (A, ("2026-05-05 09:00:00", C, "出", "9x.00"), "held"), (A, ("", C, "出", "90.00"), "held"),
    (A, ("2026-05-05 09:00:00", C, "", "90.00"), "held"),
    (A, ("2026-05-02 09:00:00", C, "出", "9x.00"), "seen"), (E, ("2026-05-05 09:00:00", C, "出", "9x.00"), "seen")])
def test_a_row_of_the_ledger_still_waiting_leaves_it_undecided(client, make_case, own, cells, state):
    cid = make_case("SYN held")
    lines = [HEADER, *statement(A, PAID).decode().splitlines()[1:], *statement(own, cells).decode().splitlines()[1:]]
    result = _load(client, cid, ("\n".join(lines) + "\n").encode())
    assert result["table_summary"]["unresolved"] == 1
    assert _end(client, cid, IN)["state"] == state


def test_records_of_another_currency_are_said_to_be_there(client, make_case):
    cid = make_case("SYN currencies")
    imported(client, cid, mixed_statement(A, PAID, ("2026-05-05 09:00:00", C, "出", "90.00", "USD")), "a.csv")
    assert _end(client, cid, IN) == {"state": "seen", "at": "2026-05-04 09:00:00", "mixed": True}


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(export_limits, "STEP", 10)
    monkeypatch.setattr(export_limits, "LEAST", 20)


@pytest.mark.parametrize("rows,state", [(20, "cut"), (21, "seen")])
def test_a_ledger_that_may_be_cut_after_its_last_row_concludes_nothing(client, make_case, small, rows, state):
    cid = make_case("SYN cut")
    imported(client, cid, statement(A, *((f"2026-05-04 08:{at:02d}:00", D, "进", f"{at + 1}.00") for at in range(rows - 1)), PAID), "a.csv")
    assert _end(client, cid, IN)["state"] == state


@pytest.mark.parametrize("grouped", [False, True])
def test_a_member_cut_as_a_whole_leaves_every_ledger_it_lists_open(client, make_case, small, grouped):
    cid = make_case("SYN member cut")
    rows = [(A if (at < 8 if grouped else at % 2 == 0) else C, at) for at in range(20)]
    lines = [line for own, at in rows for line in statement(own, (f"2026-05-04 09:{at:02d}:00", B if at in (6, 18) else D, "进",
                                                                "100.00" if at in (6, 18) else f"{at + 1}.00")).decode().splitlines()[1:]]
    _load(client, cid, ("\n".join([HEADER, *lines]) + "\n").encode())
    # Another source, itself whole, is not drawn into it.
    imported(client, cid, statement(E, ("2026-05-04 09:00:00", B, "进", "100.00")), "e.csv")
    entries = [entry for entry in export_limits.open_ends(cid, A) if entry["scope"] == "member"]
    assert len(entries) == 1
    assert all(export_limits.ledger_open(cid, own, "after", "2026-05-04 09:06:00") for own in (A, C))
    assert not export_limits.ledger_open(cid, E, "after", "2026-05-04 09:06:00")


@pytest.mark.parametrize("card,account,state", [("", "SYN-A1", "cut"), ("SYN-CARD", "", "cut"), ("", "", "cut"), ("", "SYN-Z9", "seen"), ("SYN-CARD9", "", "cut")])
def test_a_query_the_bank_says_went_past_its_limit_leaves_it_undecided(client, make_case, card, account, state):
    cid = make_case("SYN stated")
    paid = ("SYN-CARD", "SYN-A1", "2026-01-01 10:00:00", "10.00", "90.00", "进", "SYN-B2", "合成", "CNY", "SYN1", "成功")
    result = _load(client, cid, _feedback(paid, (card, account, *[""] * 8, "查询时间范围超限")).encode(), "反馈.csv")
    assert result["table_summary"]["query_limits"]
    [key] = rows_by(client, cid)
    assert _end(client, cid, key, account=key[1])["state"] == state


def _balanced(*rows):
    """Rows of A's ledger, each with the balance after it."""
    lines = statement(A, *[row[:4] for row in rows]).decode().splitlines()
    return "".join(f"{line},{balance}\n" for line, balance in zip(lines, ["余额", *[row[4] for row in rows]])).encode()


def _with(*parts):
    """One table of several ledgers' rows."""
    return ("\n".join([HEADER, *(line for part in parts for line in part.decode().splitlines()[1:])]) + "\n").encode()


@pytest.mark.parametrize("own,theirs,direction", [
    ("2026-05-04 09:00:00", "2026-05-04 10:00:00+08:00", "target"),  # 02:00 by one clock, and any hour of that day by a bare one
    ("2026-05-04", "2026-05-04 10:00:00", "source"), ("2026-05-04", "2026-05-04 10:00:00", "target"),
    ("2026-05-04 09:01:00", "2026-05-04 09:00:00", "target")])
@pytest.mark.parametrize("posted", [True, False])
def test_a_time_is_read_no_closer_than_it_is_written(client, make_case, own, theirs, direction, posted):
    """A payment another ledger lists, and a row of this one still waiting, that may stand past the anchor."""
    cid, paid = make_case("SYN precision"), "进" if direction == "target" else "出"
    anchor = statement(A, (own, B, paid, "100.00"))
    if posted:
        imported(client, cid, anchor, "a.csv")
        imported(client, cid, statement(C, (theirs, A, paid, "90.00")), "c.csv")
    else:
        _load(client, cid, _with(anchor, statement(A, (theirs, C, "出" if paid == "进" else "进", "9x.00"))))
    assert _end(client, cid, IN if direction == "target" else OUT, direction)["state"] == ("elsewhere" if posted else "held")


@pytest.mark.parametrize("where", ["another ledger", "waiting", "same day"])
def test_another_currency_known_anywhere_limits_what_is_said(client, make_case, where):
    cid = make_case("SYN another currency")
    if where == "waiting":
        lines = _balanced((*PAID, "100.00"), ("2026-05-05 10:00:00", C, "?", "90.00", "")).decode().splitlines()
        _load(client, cid, "\n".join([*lines[:2], lines[2].replace(",CNY,", ",USD,"), ""]).encode())
    else:
        dollars = ("2026-05-04", C, "出", "90.00", "USD") if where == "same day" else ("2026-05-05 10:00:00", A, "进", "90.00", "USD")
        imported(client, cid, mixed_statement(A, PAID, *([dollars] if where == "same day" else [])), "a.csv")
        if where == "another ledger":
            imported(client, cid, mixed_statement(C, dollars), "c.csv")
    assert _end(client, cid, IN) == {"state": "seen", "at": "2026-05-04 09:00:00", "mixed": True}


@pytest.mark.parametrize("balances,state", [
    (("150.00",), "seen"), (("60.00",), "cut"), (("50.00",), "cut"), (("",), "seen"), (("150.00", "200.00"), "seen"), (("150.00", "110.00"), "cut")])
@pytest.mark.parametrize("apart", [False, True])
def test_balances_that_part_show_a_payment_the_ledger_lacks(client, make_case, balances, state, apart):
    """50.00 comes in each time; what the balance lacks went out unlisted, in one original or between two."""
    cid = make_case("SYN balances")
    rows = [(f"2026-05-{day:02d} 09:00:00", E, "进", "50.00", balance) for day, balance in enumerate(balances, 6)]
    for name, part in {"a.csv": [(*PAID, "100.00")], "a2.csv": rows}.items() if apart else [("a.csv", [(*PAID, "100.00"), *rows])]:
        imported(client, cid, _balanced(*part), name)
    assert _end(client, cid, IN)["state"] == state


def test_the_balance_of_what_is_owed_runs_the_other_way(client, make_case):
    cid = make_case("SYN owed")
    imported(client, cid, _balanced(("2026-05-01 09:00:00", E, "出", "300.00", "300.00"), (*PAID, "200.00"),
                                    ("2026-05-06 09:00:00", E, "进", "50.00", "150.00")), "a.csv")
    assert _end(client, cid, IN)["state"] == "seen"


@pytest.mark.parametrize("cells", [("2026-05-05 10:00:00", A, "进", "9x.00"), ("", A, "进", "90.00"), ("2026-05-05 10:00:00", A, "?", "90.00")])
def test_a_waiting_row_of_another_ledger_that_names_the_account_counts(client, make_case, cells):
    cid = make_case("SYN waiting elsewhere")
    imported(client, cid, statement(A, PAID), "a.csv")
    _load(client, cid, statement(C, cells, ("2026-05-01 10:00:00", D, "进", "1.00")), "c.csv")
    assert _end(client, cid, IN)["state"] == "held"


@pytest.mark.parametrize("together,owner,state", [(True, A, "held"), (False, A, "held"), (False, D, "seen")])
def test_a_table_nobody_could_read_counts_where_its_original_lists_the_account(client, make_case, together, owner, state):
    # Its rows wait for their time, and each still says whose ledger it is: A's in another original counts, D's does not.
    cid, archive = make_case("SYN unread table"), io.BytesIO()
    unread = statement(owner, ("2026-06-05 10:00:00", C, "出", "90.00")).decode().replace("交易时间", "办理时点").replace("交易金额", "本次数额")
    with zipfile.ZipFile(archive, "w") as target:
        target.writestr("一.csv", statement(A if together else E, PAID))
        target.writestr("二.csv", unread)
    if not together:
        imported(client, cid, statement(A, PAID), "a.csv")
    _load(client, cid, archive.getvalue(), "a.zip")
    assert _end(client, cid, IN)["state"] == state


@pytest.mark.parametrize("direction,backwards,state", [("target", True, "cut"), ("source", False, "cut"), ("target", False, "cut")])
def test_a_gap_between_two_originals_of_the_ledger_leaves_it_undecided(client, make_case, small, direction, backwards, state):
    """January and May of one ledger, the longer list stopped at a limit: what it lacks lies between the two."""
    cid, target = make_case("SYN gap"), direction == "target"
    month = "05" if target and backwards else "01"
    days = range(20, 0, -1) if backwards else range(1, 21)
    imported(client, cid, statement(A, *((f"2026-{month}-{day:02d} 09:00:00", D, "进" if target else "出", f"{day}.00") for day in days)), "long.csv")
    at = "2026-01-04" if target and backwards else "2026-05-04"
    imported(client, cid, statement(A, (f"{at} 09:00:00", B, "进" if target else "出", "100.00")), "short.csv")
    assert _end(client, cid, IN if target else OUT, direction)["state"] == state


def test_a_gap_on_the_far_side_of_the_anchor_does_not_matter(client, make_case, small):
    cid = make_case("SYN gap before")
    imported(client, cid, statement(A, *((f"2026-01-{day:02d} 09:00:00", D, "进", f"{day}.00") for day in range(20, 0, -1))), "jan.csv")
    imported(client, cid, statement(A, PAID), "may.csv")
    assert _end(client, cid, IN) == {"state": "seen", "at": "2026-05-04 09:00:00"}


@pytest.mark.parametrize("stamps", [("2026-05-06", "2026-05-06"), ("2026-05-06 09:00:00", "2026-05-06 09:00:00"),
                                    ("2026-05-06", "2026-05-06", "2026-05-07", "2026-05-07")])
@pytest.mark.parametrize("lacks", [0, 90])
@pytest.mark.parametrize("backwards", [False, True])
def test_balances_of_records_at_one_time_are_compared_without_their_order(client, make_case, stamps, lacks, backwards):
    cid = make_case("SYN one time")
    balances = [100 - lacks + 50 * at for at in range(1, len(stamps) + 1)]
    rows = [("2026-05-04", B, "进", "100.00", "100.00"),
            *((stamp, own, "进", "50.00", f"{balance}.00") for stamp, own, balance in zip(stamps, (D, E, C, D), balances))]
    imported(client, cid, _balanced(*(rows[::-1] if backwards else rows)), "a.csv")
    assert _end(client, cid, IN)["state"] == ("cut" if lacks else "seen")


def test_a_balance_column_of_zeros_states_none(client, make_case):
    cid = make_case("SYN zeros")
    imported(client, cid, _balanced((*PAID, "0"), ("2026-05-06 09:00:00", E, "进", "50.00", "0"), ("2026-05-07 09:00:00", E, "进", "60.00", "0")), "a.csv")
    assert _end(client, cid, IN)["state"] == "seen"


@pytest.mark.parametrize("sheet,state", [
    ([["说明"], ["本次查询结果仅供参考"]], "seen"),
    ([["户名", "证件号码", "账号", "开户行", "开户日期", "账户状态"], ["甲", "SYN-ID", A, "合成行", "2020-01-01", "正常"]], "seen"),
    ([["登录时间", "登录账号", "IP地址", "端口"], ["2026-05-05 10:00:00", A, "192.0.2.1", "8080"]], "seen"),
    ([["办理时点", "备用一", "本次数额"], ["2026-06-05 10:00:00", C, "90.00"]], "held"),
    ([["户名", "账号", "开户行", "开户日期", "可用余额", "最后交易时间"], ["甲", A, "合成行", "2020-01-01", "120.00", "2026-05-04 09:00:00"]], "seen"),
    ([["2026-06-05 10:00:00 转出 " + C + " 90.00元"]], "held"),
    ([["2026-06-05 10:00:00", C, "90"]], "held")])
def test_only_a_table_that_may_list_postings_waits_beside_the_ledger(client, make_case, sheet, state):
    """What a bank encloses with the ledger, a note or a list of accounts or log-ins, holds no payment."""
    from openpyxl import Workbook
    book, stream, cid = Workbook(), io.BytesIO(), make_case("SYN enclosed")
    book.active.title = "交易明细"
    for line in statement(A, PAID).decode().splitlines():
        book.active.append(line.split(","))
    other = book.create_sheet("附表")
    for line in sheet:
        other.append(line)
    book.save(stream)
    _load(client, cid, stream.getvalue(), "a.xlsx")
    assert _end(client, cid, IN)["state"] == state


@pytest.mark.parametrize("at", ["2026-05-04 08:59:30", "2026-05-04"])
@pytest.mark.parametrize("judged", [True, False])
def test_a_payment_this_ledger_lists_too_is_not_another_one(client, make_case, at, judged):
    """Paid out just before the anchor; by the receiver's own clock, or date, it might stand after it."""
    from test_mirror_pending_groups import name_pairs
    cid = make_case("SYN listed by both")
    imported(client, cid, statement(A, ("2026-05-04 08:59:00", C, "出", "90.00"), PAID), "a.csv")
    imported(client, cid, statement(C, (at, A, "进", "90.00")), "c.csv")
    if judged:
        ids = [row["id"] for row in db.q("select id from flows where case_id=? and payer_account=? order by id", [cid, A])]
        name_pairs(client, cid, [{"kept": ids[0], "folded": ids[1]}])
    assert _end(client, cid, IN)["state"] == ("seen" if judged else "elsewhere")


HEAD, WHEN = ["办理时点", "对端", "本次数额"], "2026-06-05 10:00:00"


@pytest.mark.parametrize("rows,answer", [
    *(([HEAD, [WHEN, "丙", amount]], True) for amount in (
        "90", "-90.00", "-¥90.00", "¥ 90.00", "90.00 元", "人民币90.00元", "90.00 CNY", "RMB90.00", "(90.00)", "90.00-", "\u221290.00",
        "支出90.00", "1.5万元", "玖拾元整", "12,3456.00", "20000000.00", "20000000")),
    *(([["办理", "对端", "本次数额"], [day, "丙", "90.00"]], True) for day in ("6月5日", "06/05/2026", "5-Jun-2026", "20260605")),
    *(([["办理时点", name], [WHEN, "90.00"]], True) for name in (
        "手机充值金额", "电话费", "收支类型及数额", "状态/数额", "交易数量(USDT)", "转入账号金额")),
    ([["2026-06-05"], ["丙", "90.00"]], True),
    ([[WHEN, C, "手机银行", "90.00"]], True), ([[WHEN, "合成设备有限公司", "90.00"]], True),
    ([["付款账号", A], ["收款户名", "合成设备有限公司"], ["办理时间", WHEN], ["金额", "90.00"]], True),
    ([["户名", "账号", "开户日期", "销户日期"], ["甲", A, "2020-01-01", ""], ["交易时间", "对方户名", "支取", "存入"], [WHEN, "丙", "90.00", ""]], True),
    ([["Date", "Details", "Receipts"], ["Jun 5, 2026", "transfer", "90.00"]], True),
    ([["办理时点", "交易金额"], [WHEN, "000000009000"]], True), ([["办理时点", "手机充值"], [WHEN, "90.00"]], True),
    ([["户名", "账号", "开户日期", "账户余额", "联系电话", "邮政编码", "开户联系方式"], ["甲", A, "2020-01-01", "120.00", "88886666", "100000", "010-88886666"]], False),
    ([["说明"], ["1、本次查询区间为2026-01-01至2026-12-31"], ["2、查询结果仅供参考"]], False),
    ([["户名", "甲", "账号", A], ["开户日期", "2020-01-01", "联系电话", "13000000000"]], False),
    ([["查询编号", "SYN0001"], ["查询日期", WHEN], ["反馈日期", WHEN]], False),
    ([["户名", "甲"], ["账号", A], ["开户日期", "2020-01-01"], ["联系电话", "88886666"], ["邮编", "100000"]], False),
    ([["说明\n1、本次查询区间为2026-01-01至2026-12-31\n2、仅供参考"]], False),
    ([[WHEN + " 通过电话银行转出90000元"]], True), ([[WHEN + " 电话95588转账90000"]], True),
    ([["温馨提示"], ["打印日期2026-12-01，客服热线95588，欢迎垂询"]], False),
    ([[WHEN + " 电话95588，转账90,000.00"]], True),
    ([["户名", "甲", "账号", A], ["开户日期", "2020-01-01", "账户余额", "120.00"]], False),
    ([["账号", A], ["开户日期", "2020-01-01"], ["账户余额", "120.00"]], False),
    ([["交易日期", "2026-06-05", "余额", "120.00"]], True),
    ([["摘要", "本次数额", "渠道", "办理时点"], ["季度结息日", "90.00", "网银", WHEN]], True),
    ([["打印日期2026-12-01，如有疑问请致电95588"]], False), ([["查询时间", WHEN, "查询笔数", "1"]], False),
    ([["办理时点", "数额"], ["网点", "柜员号"], [WHEN, "90.00"]], True),
    ([["交易日期", "余额"], ["2026-06-05", "90.00"]], True),
    ([["户名", "账号", "开户日期", "账户余额"], ["甲", A, "2020-01-01", "120.00"]], False),
    ([["登录时间", "登录账号", "IP地址", "登录结果"], [WHEN, A, "192.0.2.1", "0"]], False),
    ([["姓名", "出生日期", "证件号码", "联系电话"], ["甲", "1990-01-01", "SYN1", "13000000000"]], False),
    ([["打印时间:" + WHEN + " 共3笔 第1页"]], False)])
def test_what_may_be_a_posting(monkeypatch, rows, answer):
    """Only what is known to be no money is left out: anything else with a figure, beside a day, may be a payment."""
    from contextlib import nullcontext
    from app.services.decisions import unread_postings
    monkeypatch.setattr(unread_postings.trace_review, "_original_layout", lambda *_: ({}, []))
    monkeypatch.setattr(unread_postings.imports, "get_source_file", lambda *_: (nullcontext(), "a.csv"))
    monkeypatch.setattr(unread_postings.import_originals, "iter_region_rows", lambda *_: (
        (number, {column: ("text", text) for column, text in enumerate(row, 1)}) for number, row in enumerate(rows, 1)))
    assert unread_postings._lists_postings("c", "s", {"suffix": ".csv", "parser_version": "p", "last_row": len(rows)})[0] is answer


@pytest.mark.parametrize("last,state", [("369.00", "seen"), ("399.00", "cut"), ("409.00", "cut")])
@pytest.mark.parametrize("backwards", [False, True])
def test_a_balance_another_record_of_its_time_started_from_is_not_the_last(client, make_case, last, state, backwards):
    """399 lacks 30 received, as much as the later payment of 9 o'clock: 499 was left before that, not after."""
    cid = make_case("SYN started from")
    rows = [("2026-05-01 09:00:00", E, "出", "1.00", "499.00"), ("2026-05-01 09:00:00", D, "出", "30.00", "469.00"),
            ("2026-05-04 10:00:00", B, "出", "100.00", last)]
    imported(client, cid, _balanced(*(rows[::-1] if backwards else rows)), "a.csv")
    assert _end(client, cid, OUT, "source")["state"] == state


@pytest.mark.parametrize("told,state", [("150.00", "seen"), ("160.00", "seen"), ("60.00", "cut")])
def test_one_record_without_its_balance_leaves_the_others_of_its_time_compared(client, make_case, told, state):
    cid = make_case("SYN one untold")
    imported(client, cid, _balanced((*PAID, "100.00"), ("2026-05-06 10:00:00", E, "进", "50.00", told), ("2026-05-06 10:00:00", D, "进", "10.00", "")), "a.csv")
    assert _end(client, cid, IN)["state"] == state
