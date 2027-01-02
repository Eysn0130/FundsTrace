"""A suspected export limit is a clue beside the import: no row, total or question changes. Synthetic rows."""
import datetime as dt
import io
import zipfile

import openpyxl
import pytest

from app import feedback_limits
from app.services import export_limits
from test_automatic_table_import import preview
from test_core_trace_review_12 import payload
from test_folder_evidence import complete
from test_source_ledger import add_source

HEAD = "交易时间,本方账号,对方账号,收支标志,交易金额,余额,摘要"


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(export_limits, "STEP", 10)
    monkeypatch.setattr(export_limits, "LEAST", 20)


def _ledger(n, account="SYN-A1", start=0):
    """Rows start..start+n of one running ledger."""
    rows, balance = [], 100000
    for i in range(start + n):
        amount, income = (i % 7 + 1) * 11 + i, i % 3 == 0
        balance += amount if income else -amount
        at = dt.datetime(2026, 1, 1, 9) + dt.timedelta(hours=5 * i)
        rows.append(f"{at:%Y-%m-%d %H:%M:%S},{account},SYN-B2,{'收入' if income else '支出'},{amount}.00,{balance}.00,合成")
    return rows[start:]


def _book(client, case, *rows, name="合成.csv"):
    view = preview(client, case, "\n".join([HEAD, *rows]).encode() + b"\n", filename=name)
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done"
    return job["result"]


def test_a_full_account_is_named_and_nothing_else_changes(client, make_case):
    case = make_case("合成触顶")
    result = _book(client, case, *_ledger(20))
    [found] = result["table_summary"]["export_limit_suspects"]
    assert found == {"scope": "account", "member_path": "table.csv", "header_row": 1, "self_account": "SYN-A1", "rows": 20,
                     "first_row": 2, "last_row": 21, "first_time": "2026-01-01 09:00:00",
                     "last_time": "2026-01-05 08:00:00", "listed": "forward"}
    assert result["ok"] == 20 and result["table_summary"]["unresolved"] == 0
    [open_end] = export_limits.open_ends(case)
    assert open_end == {**found, "source_id": result["source_id"], "missing": "after", "meets": False,
                        "last_account": "SYN-A1"}


@pytest.mark.parametrize("n", [10, 19, 21])
def test_other_counts_say_nothing(client, make_case, n):
    case = make_case()
    assert "export_limit_suspects" not in _book(client, case, *_ledger(n))["table_summary"]
    assert export_limits.open_ends(case) == []


def test_a_list_from_late_to_early_misses_what_came_before(client, make_case):
    case = make_case("合成倒序")
    _book(client, case, *reversed(_ledger(20, start=15)))
    [found] = export_limits.open_ends(case)
    assert (found["listed"], found["missing"], found["last_time"]) == ("reverse", "before", "2026-01-04 12:00:00")
    _book(client, case, *reversed(_ledger(15)), name="更早.csv")
    [found] = export_limits.open_ends(case)
    assert found["meets"]
    _book(client, case, *reversed(_ledger(16)), name="更早重叠一行.csv")
    assert export_limits.open_ends(case) == []


def test_only_the_rest_of_the_same_ledger_closes_it(client, make_case):
    case = make_case("合成接续")
    _book(client, case, *_ledger(20))
    _book(client, case, *_ledger(5, account="SYN-C3", start=20), name="别的账号.csv")
    _book(client, case, *_ledger(5, start=22), name="中间缺两笔.csv")
    assert len(export_limits.open_ends(case)) == 1
    rest = _book(client, case, *_ledger(7, start=18), name="续表.csv")  # it overlaps the last two rows
    assert export_limits.open_ends(case) == []
    assert client.delete(f"/api/batches/{rest['batch_id']}", params={"case_id": case}).status_code == 200
    assert len(export_limits.open_ends(case)) == 1


def test_a_full_member_of_several_accounts_is_named_as_a_member(client, make_case):
    case = make_case("合成多账号")
    result = _book(client, case, *_ledger(13), *_ledger(17, account="SYN-C3"))
    [found] = result["table_summary"]["export_limit_suspects"]
    assert (found["scope"], found["self_account"], found["rows"], found["listed"]) == ("member", None, 30, None)
    # Going on with one of its accounts does not show the others are whole.
    _book(client, case, *_ledger(5, account="SYN-C3", start=17), name="续表.csv")
    [open_end] = export_limits.open_ends(case)
    assert open_end["missing"] == "either"


def test_a_held_row_counts_and_a_total_does_not(client, make_case):
    rows = _ledger(20)
    rows[4] = rows[4].replace("支出", "").replace("收入", "").rsplit(",", 2)[0] + ",,合成"
    case = make_case("合成待核")
    result = _book(client, case, *rows, "合计,,,,1234.00,,")
    assert result["ok"] < 20
    [found] = result["table_summary"]["export_limit_suspects"]
    assert (found["scope"], found["rows"], found["last_row"]) == ("account", 20, 21)


def _flat(n, moves, start=0, account="SYN-A1", balance=100000, day=1, clock=False):
    """Rows moving by ``moves`` in turn, written with a day only (all rows of ten share one)."""
    rows = []
    for i in range(n):
        amount = moves[i % len(moves)]
        balance += amount
        rows.append(f"2026-01-{day + (start + i) // 10:02d},{account},SYN-B{start + i},{'收入' if amount > 0 else '支出'},"
                    f"{abs(amount)}.00,{balance}.00,合成")
    return rows


@pytest.mark.parametrize("copy", [lambda rows: rows, lambda rows: rows[5:], lambda rows: rows[:15], lambda rows: rows[10:19]])
@pytest.mark.parametrize("order", [lambda rows: rows, lambda rows: rows[::-1]])
def test_the_same_rows_again_close_nothing(client, make_case, copy, order):
    case = make_case("合成重复")
    rows = _flat(20, (5000, -5000))
    first = _book(client, case, *order(rows))["source_id"]
    _book(client, case, *order(copy(rows)), name="再导一次.csv")
    # A whole second copy is cut where the first is.
    assert first in {found["source_id"] for found in export_limits.open_ends(case)}


def test_missing_rows_that_net_to_zero_stay_missing(client, make_case):
    case = make_case("合成净零")
    rows = _flat(20, (700, -200))
    last = 100000 + 10 * 500
    _book(client, case, *rows)
    # Three rows (+5000, -3000, -2000) are left out before these.
    _book(client, case, *_flat(6, (40, 30), start=40, balance=last), name="后一段.csv")
    [found] = export_limits.open_ends(case)
    assert (found["missing"], found["meets"]) == ("after", True)


def test_an_account_split_elsewhere_is_another_one(client, make_case):
    case = make_case("合成分隔")
    whole = _flat(27, (700, -200), account="62220001-12")
    _book(client, case, *whole[:20])
    _book(client, case, *[row.replace("62220001-12", "6222000-112") for row in whole[19:]], name="另一账号.csv")
    [found] = export_limits.open_ends(case)
    assert not found["meets"]


def _archive(**members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, rows in members.items():
            bundle.writestr(f"{name}.csv", "\n".join([HEAD, *rows]) + "\n")
    return buffer.getvalue()


def test_the_receipt_leaves_out_what_the_same_package_goes_on_with(client, make_case):
    case = make_case("合成同包续表")
    view = preview(client, case, _archive(first=_ledger(20), second=_ledger(5, start=20)), filename="合成.zip")
    receipt = complete(client, case, view, ready=True)["result"]
    assert "export_limit_suspects" not in receipt["table_summary"]
    # Two balances that meet are no proof that nothing nets to zero between them: the reader of the case is told.
    [found] = export_limits.open_ends(case)
    assert found["meets"] and export_limits.incomplete_ledgers(case) == ({}, [])


FEEDBACK = "交易卡号 交易账号 交易时间 交易金额 交易余额 收付标志 交易对手账卡号 对手户名 交易币种 交易流水号 查询反馈结果原因".split()


def _feedback(*rows):
    values = [dict(zip(FEEDBACK, row)) for row in rows]
    return "\n".join(",".join(row.get(name, "") for name in FEEDBACK) for row in [dict(zip(FEEDBACK, FEEDBACK)), *values])


_PAID = ("SYN-CARD", "SYN-A1", "2026-01-01 10:00:00", "10.00", "90.00", "出", "SYN-B2", "合成", "CNY", "SYN1", "成功")


def _answered(reason, last=True):
    rows = [_PAID, ("", "SYN-A1", *[""] * 8, reason)]
    return _feedback(*(rows if last else rows[::-1]))


def _pending(client, case):
    flows = client.get(f"/api/v1/cases/{case}/flows").json()["items"]
    assert client.post("/api/track", json={"case_id": case, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    response = client.get("/api/export/tracked.xlsx", params={"case_id": case})
    assert response.status_code == 200, response.text
    head, *rows = openpyxl.load_workbook(io.BytesIO(response.content))["待调取账号"].values
    return {row["账号"]: row["备注"] for row in (dict(zip(head, values)) for values in rows)}


@pytest.mark.parametrize("last", [True, False])
def test_a_limit_the_bank_states_is_kept_apart_and_asks_for_the_account_again(client, make_case, last):
    case = make_case("合成查询超限")
    view = preview(client, case, _answered("查询时间范围超限", last).encode(), filename="反馈.csv")
    result = complete(client, case, view, ready=True)["result"]
    assert result["ok"] == 1 and "export_limit_suspects" not in result["table_summary"]
    assert result["table_summary"]["query_limits"] == [{"member_path": "table.csv", "source_row": 3 if last else 2,
                                                        "self_account": "SYN-A1", "self_card": None, "reason": "查询时间范围超限",
                                                        "answered_from": None, "answered_to": None}]
    pending = _pending(client, case)
    assert set(pending) == {"SYN-A1", "SYN-B2"}
    assert pending["SYN-A1"].startswith("银行反馈：查询时间范围超限，本人流水不全")
    # The statement survives a case package.
    package = client.get(f"/api/cases/{case}/export").content
    restored = client.post("/api/cases/import", files={"file": ("合成.fundcase", package)})
    assert restored.status_code == 200, restored.text
    [stated] = export_limits.stated(restored.json()["case_id"])
    assert (stated["self_account"], stated["reason"]) == ("SYN-A1", "查询时间范围超限")


@pytest.mark.parametrize("reason", [
    "成功", "无交易记录", "查询未超限", "未发现超限", "查询超限：否", "是否超限：否", "查询范围内没有超过一笔", "账号位数超出范围",
    "单日累计超限", "查询成功，单笔金额超过5万元", "查询成功 交易超限", "查询结果：非柜面交易超限", "账户查询冻结次数超限",
    "日交易笔数超限", "查询成功，记录：转账笔数超过限制", "取现笔数超限", "明细查询成功：日累计限额超过上限"])
def test_any_other_feedback_states_no_limit(client, make_case, reason):
    case = make_case()
    view = preview(client, case, _answered(reason).encode(), filename="反馈.csv")
    assert "query_limits" not in complete(client, case, view, ready=True)["result"]["table_summary"]
    assert export_limits.stated(case) == [] and set(_pending(client, case)) == {"SYN-B2"}


def test_a_suspected_cut_puts_the_account_on_the_pending_list(client, make_case):
    case = make_case("合成待调取")
    _book(client, case, *_ledger(20))
    assert _pending(client, case)["SYN-A1"].startswith("本人流水疑似截断：一份原件恰为 20 行，2026-01-05 08:00:00 之后可能有缺")
    _book(client, case, *_ledger(7, start=18), name="续表.csv")
    assert set(_pending(client, case)) == {"SYN-B2"}


SPAN = "成功,查询超限，只查询20230101至20231231的数据"


@pytest.mark.parametrize("reason, words, days", [
    ("部分账户查询交易明细的时间范围超限", "部分账户查询交易明细的时间范围超限", ("", "")),
    ("查询无明细记录,查询超限，只查询2023年1月1日至2023年12月31日的数据", None, ("2023-01-01", "2023-12-31")),
    (SPAN, SPAN, ("2023-01-01", "2023-12-31")),
    (SPAN.replace("20230101", "20231301"), None, ("", "")),
    ("返回结果超过2000条", None, ("", "")),
    ("查询交易笔数超限", None, ("", "")),
    ("返回笔数超限", None, ("", "")),
    ("返回结果超过上限" + "9" * 100 + "条", "返回结果超过上限" + "9" * 72, ("", "")),
    ("说明" * 60 + "，" + SPAN, "查询超限，只查询20230101至20231231的数据", ("2023-01-01", "2023-12-31")),
])
def test_what_is_kept_of_a_stated_limit_reads_back(reason, words, days):
    found = feedback_limits.read(feedback_limits.detail(["", reason], "SYN-A1", ""))
    assert (found["reason"], (found["from"], found["to"])) == (words or reason, days)


def test_a_limit_stated_of_a_file_names_the_file(client, make_case):
    case = make_case("合成未写账号")
    row = ",".join(["", "", *[""] * 8, f'"{SPAN}"'])
    view = preview(client, case, (_feedback(_PAID) + "\n" + row).encode(), filename="反馈.csv")
    [limit] = complete(client, case, view, ready=True)["result"]["table_summary"]["query_limits"]
    assert (limit["self_account"], limit["self_card"], limit["answered_from"], limit["answered_to"]) == (
        None, None, "2023-01-01", "2023-12-31")
    pending = _pending(client, case)
    assert set(pending) == {"SYN-B2", "（原件未写明账号）"}
    assert pending["（原件未写明账号）"] == f"银行反馈：{SPAN}，本人流水不全（原件 反馈.csv）"


def test_a_limit_stated_of_a_card_or_of_an_account_without_a_ledger_reaches_the_list(client, make_case):
    case = make_case("合成只写卡号")
    rows = [_PAID, ("SYN-CARD", "", *[""] * 8, "查询时间范围超限"), ("", "SYN-B2", *[""] * 8, "查询条数超过上限")]
    complete(client, case, preview(client, case, _feedback(*rows).encode(), filename="反馈.csv"), ready=True)
    pending = _pending(client, case)
    assert set(pending) == {"SYN-A1", "SYN-B2"}
    assert pending["SYN-A1"].startswith("银行反馈：查询时间范围超限") and pending["SYN-B2"].startswith("银行反馈：查询条数超过上限")


@pytest.mark.parametrize("ledger, stated", [("6222000000000009", "6222 0000 0000 0009"), ("6222 0000 0000 0009", "6222000000000009"),
                                            ("6222000000000009", "6222\u30000000\u00a00000 0009")])
def test_a_limit_reaches_the_ledger_kept_by_card_alone(client, make_case, ledger, stated):
    case = make_case("合成账本只用卡号")
    rows = [(ledger, "", *_PAID[2:]), (stated, "SYN-A9", *[""] * 8, "查询时间范围超限")]
    complete(client, case, preview(client, case, _feedback(*rows).encode(), filename="反馈.csv"), ready=True)
    pending = _pending(client, case)
    [own] = set(pending) - {"SYN-B2"}
    assert own.replace(" ", "") == "6222000000000009" and pending[own].startswith("银行反馈：查询时间范围超限")


def test_a_limit_of_another_member_names_the_original_the_canvas_uses(client, make_case):
    case = make_case("合成另一成员")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("甲.csv", _feedback(_PAID))
        bundle.writestr("乙.csv", _feedback(("", "", *[""] * 8, "查询时间范围超限")))
    complete(client, case, preview(client, case, buffer.getvalue(), filename="合成.zip"), ready=True)
    assert "（原件未写明账号）" in _pending(client, case)


def test_days_with_many_postings_go_on_the_next_day(client, make_case):
    """The step is one between different times: rows written with a day alone mostly share it."""
    case = make_case("合成只写日期")
    rows = _no_balance(_flat(60, (700, -200)))
    _book(client, case, *rows[:40])
    _book(client, case, *rows[40:59], name="后一段.csv")
    [found] = export_limits.open_ends(case)
    assert found["meets"]


def test_one_long_pause_does_not_widen_the_usual_step(client, make_case):
    case = make_case("合成长间隔")
    rows = [row.replace("2026-01-01", "2025-06-01") for row in _no_balance(_ledger(30))]
    # Twenty-five postings a few hours apart after one pause of months, cut to the multiple.
    rows = rows[:1] + rows[5:] + _no_balance(_ledger(34, start=0))[30:]
    first = _book(client, case, *rows)["source_id"]
    _book(client, case, *[row.replace("2026-01", "2026-04") for row in _no_balance(_ledger(5, start=35))], name="后一段.csv")
    [found] = [found for found in export_limits.open_ends(case) if found["source_id"] == first]
    assert not found["meets"]


def test_a_file_named_beside_an_account_known_from_a_ledger_alone(client, make_case):
    case = make_case("合成两种清单行")
    add_source(client, case, payload())
    text = _feedback(_PAID, ("", "", *[""] * 8, "查询时间范围超限"))
    complete(client, case, preview(client, case, text.encode(), filename="反馈.csv"), ready=True)
    assert _pending(client, case)["（原件未写明账号）"].endswith("（原件 反馈.csv）")


def test_a_long_number_in_the_reason_is_no_failure():
    assert feedback_limits.detail(["返回超过" + "9" * 100 + "条"], "SYN-A1", "") is None


def _no_balance(rows):
    return [",".join([*row.split(",")[:5], "", "合成"]) for row in rows]


def test_without_balances_the_same_package_goes_on_by_time(client, make_case):
    case = make_case("合成无余额")
    view = preview(client, case, _archive(first=_no_balance(_ledger(20)), second=_no_balance(_ledger(5, start=20))), filename="合成.zip")
    assert "export_limit_suspects" not in complete(client, case, view, ready=True)["result"]["table_summary"]
    # Another original that begins later only meets it; one that lists the last row and goes on closes it.
    case = make_case("合成无余额两份")
    _book(client, case, *_no_balance(_ledger(20)))
    _book(client, case, *_no_balance(_ledger(5, start=20)), name="后一段.csv")
    assert [found["meets"] for found in export_limits.open_ends(case)] == [True]
    assert set(_pending(client, case)) == {"SYN-B2"}
    _book(client, case, *_no_balance(_ledger(7, start=18)), name="续表.csv")
    assert export_limits.open_ends(case) == []


@pytest.mark.parametrize("n, start, meets", [(5, 20, True), (5, 22, False), (10, 10, False)])
def test_another_original_without_balances_goes_on_within_the_usual_step(client, make_case, n, start, meets):
    """Rows of the last time again, or ones that begin after a gap the list does not usually have, do not."""
    case = make_case("合成一份无余额")
    first = _book(client, case, *_ledger(20))["source_id"]
    _book(client, case, *_no_balance(_ledger(n, start=start)), name="后一段.csv")
    [found] = [found for found in export_limits.open_ends(case) if found["source_id"] == first]
    assert found["meets"] is meets


def test_another_original_without_balances_that_lists_the_last_rows_and_goes_on_closes_the_end(client, make_case):
    """A balance only one of the two writes contradicts nothing: the last two rows are listed again, counted once."""
    case = make_case("合成一份无余额续表")
    _book(client, case, *_ledger(20))
    again = _book(client, case, *_no_balance(_ledger(7, start=18)), name="后一段.csv")
    assert (again["ok"], again["rows_dup"]) == (5, 2)
    assert export_limits.open_ends(case) == []


def test_sources_are_numbered_in_batches_alike(client, make_case, monkeypatch):
    case = make_case("合成分批")
    _book(client, case, *_ledger(20))
    _book(client, case, *_ledger(7, start=30), name="后一段.csv")
    whole = export_limits.open_ends(case)
    assert len(whole) == 1
    monkeypatch.setattr(export_limits, "_BATCH", 1)
    assert export_limits.open_ends(case) == whole
    _book(client, case, *_ledger(7, start=18), name="续表.csv")
    assert export_limits.open_ends(case) == []


def test_a_full_member_leaves_the_list_once_its_last_account_goes_on(client, make_case):
    case = make_case("合成整份")
    _book(client, case, *_ledger(13), *_ledger(17, account="SYN-C3"))
    assert "疑似截断" in _pending(client, case)["SYN-C3"]
    _book(client, case, *_ledger(5, account="SYN-C3", start=16), name="续表.csv")
    assert set(_pending(client, case)) == {"SYN-B2"}


def test_a_held_last_row_still_names_the_account(client, make_case):
    case = make_case("合成末行待核")
    rows = _ledger(20)
    rows[-1] = rows[-1].replace("支出", "").replace("收入", "").rsplit(",", 2)[0] + ",,合成"
    assert _book(client, case, *rows)["ok"] == 19
    assert "疑似截断" in _pending(client, case)["SYN-A1"]


def test_a_list_that_is_no_ledger_says_nothing(client, make_case):
    case = make_case("合成名单")
    view = preview(client, case, ("编号,说明\n" + "\n".join(f"{n},合成{n}" for n in range(20))).encode(), filename="名单.csv")
    assert "export_limit_suspects" not in (complete(client, case, view, ready=True)["result"].get("table_summary") or {})
