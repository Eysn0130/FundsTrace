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
    assert open_end == {**found, "source_id": result["source_id"], "missing": "after", "balance_meets": False}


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
    assert found["balance_meets"]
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
    assert (found["missing"], found["balance_meets"]) == ("after", True)


def test_an_account_split_elsewhere_is_another_one(client, make_case):
    case = make_case("合成分隔")
    whole = _flat(27, (700, -200), account="62220001-12")
    _book(client, case, *whole[:20])
    _book(client, case, *[row.replace("62220001-12", "6222000-112") for row in whole[19:]], name="另一账号.csv")
    [found] = export_limits.open_ends(case)
    assert not found["balance_meets"]
