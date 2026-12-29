"""The filled-in layout of a table whose money no rule finds: shown in the mapping form, booked only once confirmed. Synthetic rows."""
import pytest

from app import table_import
from app.services.decisions import table_layout
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_import_column_decision import repreview
from test_table_shape import AFTER, IN, OUT, SUM, SUMS, rows

PROFILE = table_import.VOUCHER_REFERENCE_PROFILE
WAYS = {"说明": lambda _, way, *__: "工资转入" if way > 0 else "转出消费"}


def sheet(columns, title="合成银行 账户明细 户名：合成乙 账号：6200000000000000001"):
    found = {1: {1: title}, **rows({"对方户名": lambda *_: "合成甲", **columns}, head=2)}
    found[2][1] = "交易日期"
    return found


def chosen(columns, **more):
    found = sheet(columns, **more)
    return table_layout.columns(found, PROFILE, 2)


def test_the_one_movement_that_closes_fills_the_money_columns():
    assert chosen({"划付": OUT, "划收": IN, "余额": AFTER, **WAYS}) == {"income_amt": 4, "expense_amt": 3}
    assert chosen({"划转": SUM, "余额": AFTER, **WAYS}) == {"amount": 3}


@pytest.mark.parametrize("columns", [
    {"划转": SUM, "本期余额": AFTER}, {"划转": SUM}, {"交易金额": SUM, "余额": AFTER},
    {"转入款": OUT, "划收": IN, "余额": AFTER}, {"划转": SUM, "手续": lambda *row: f"{row[4]}.35", "余额": AFTER},
], ids=["balance-of-what", "no-balance", "known-to-the-rules", "words-against", "a-further-figure"])
def test_nothing_is_filled_in_where_the_cells_leave_a_doubt(columns):
    assert chosen(columns) == {}


def test_a_book_that_is_nobodys_account_is_not_filled_in():
    assert chosen({"划转": SUM, "余额": AFTER}, title="客户往来明细") == {}


def csv(found):
    return "\n".join(",".join(str(cells.get(at, "")) for at in range(1, 7)) for _, cells in sorted(found.items())).encode() + b"\n"


def offered(client, case, view):
    found = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions",
                       params={"revision": view["ready_evidence"]["revision"]}).raise_for_status().json()["decisions"]
    return [item for item in found if item["basis"] == table_layout.BASIS]


def test_a_suggested_layout_books_nothing_until_the_user_confirms_it(client, make_case):
    case = make_case()
    view = preview(client, case, csv(sheet({"划付": OUT, "划收": IN, "余额": AFTER, **WAYS})), filename="合成.csv")
    assert view["table_summary"]["accepted"] == 0 and not view.get("automatic")
    found = offered(client, case, view)
    assert [(item["field"], item["column"], item["status"], item["admission"]) for item in found] == [
        ("expense_amt", 3, "suggested", "confirm_required"), ("income_amt", 4, "suggested", "confirm_required")]
    alone = repreview(client, case, view, column_decisions=[{"receipt_id": item["position"], "confirmed_by_user": False} for item in found])
    assert alone.status_code == 422 and alone.json()["error"]["code"] == "column_decision_unproven"
    ready = repreview(client, case, view, column_decisions=[
        {"receipt_id": item["position"], "confirmed_by_user": True} for item in found]).raise_for_status().json()
    assert {(row["field"], row["basis"]) for row in ready["table_summary"]["mapping_evidence"]
            if row["field"] in ("income_amt", "expense_amt")} == {("income_amt", "manual_override"), ("expense_amt", "manual_override")}
    job = complete(client, case, ready, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == len(SUMS)
    booked = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert sorted(row["amount"] for row in booked) == sorted(text for text, _ in SUMS)


def test_the_balance_rule_leaves_a_heading_found_by_the_cells_alone(client, make_case):
    """A table no rule sees a heading in: its row is taken for one, every posting stays held, and the user is offered the rest."""
    case, found = make_case(), sheet({"划付": OUT, "划收": IN, "余数": AFTER, **WAYS})
    found[2].update({1: "某日", 2: "某方"})
    view = preview(client, case, csv(found), filename="合成.csv")
    [document] = view["table_summary"]["documents"]
    assert document["header_rows"] == [2] and view["table_summary"]["accepted"] == 0
    assert {item["field"]: item["column"] for item in offered(client, case, view)} == {
        "expense_amt": 3, "income_amt": 4, "balance": 5, "trade_time": 1}
