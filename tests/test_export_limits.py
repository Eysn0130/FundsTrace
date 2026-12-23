"""A suspected export limit is a clue beside the import: no row, total or question changes. Synthetic rows."""
import datetime as dt

import pytest

from app import db
from app.services import export_limits
from test_automatic_table_import import preview
from test_folder_evidence import complete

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
    assert open_end == {**found, "source_id": result["source_id"], "missing": "after"}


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
    assert export_limits.open_ends(case) == []


def test_only_the_rest_of_the_same_ledger_closes_it(client, make_case):
    case = make_case("合成接续")
    _book(client, case, *_ledger(20))
    _book(client, case, *_ledger(5, account="SYN-C3", start=20), name="别的账号.csv")
    _book(client, case, *_ledger(5, start=22), name="中间缺两笔.csv")
    assert len(export_limits.open_ends(case)) == 1
    rest = _book(client, case, *_ledger(7, start=18), name="续表.csv")  # it overlaps the last two rows
    assert export_limits.open_ends(case) == []
    withdrawn = client.delete(f"/api/v1/cases/{case}/sources/{rest['source_id']}")
    if withdrawn.status_code >= 400:
        db.x("update import_source_operations set active=false where source_id=?", [rest["source_id"]])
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
