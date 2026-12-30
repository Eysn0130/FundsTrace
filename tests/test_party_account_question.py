"""An open column that may be the other party's account is asked, checked whole and only offered (F85). Synthetic."""
import pytest

from app import db
from test_automatic_table_import import preview
from test_decisions_import_queue import asked_column, models, staged  # noqa: F401
from test_folder_evidence import complete
from test_import_column_decision import repreview
from test_party_account import HEAD, account
from test_same_file_twice import book
from app.services.decisions import import_queue


def lines(head, value, extra=lambda i: ()):
    out, balance = [head], 100000
    for i in range(24):
        amount, side = 100 + i, "收" if i % 3 == 0 else "付"
        balance += amount if side == "收" else -amount
        out.append([f"2026-03-{i + 1:02d} 10:00:00", "6222000099990001", "合成甲", value(i), f"合成乙{i % 6}", side, f"{amount}.00",
                    f"{balance}.00", "合成往来", f"SYN{i:05d}", *extra(i)])
    return out


def ask(client, make_case, models, rows, answer, name="合成对方账号案"):
    models[1]["answer"] = lambda _role, text: (answer.get(asked_column(text), "NONE"), 0.99)
    case = make_case(name)
    view = preview(client, case, book(rows), filename="合成.xlsx")
    assert import_queue.settle(client.app, 60)
    return case, view, staged(client, case, view).json()


TWO = [*HEAD, "对方编码"]


def test_two_candidate_columns_are_asked_and_the_offered_one_is_booked_on_the_users_word(client, make_case, models):
    case, view, held = ask(client, make_case, models, lines(TWO, account, lambda i: (f"{i % 6}",)), {"C4": "counter_account"})
    # The heading names no account: the values alone settle nothing, the column that fits is offered.
    assert not view["mapping"].get("counter_account") and [item["column"] for item in held["decisions"]] == [4]
    case, view, held = ask(client, make_case, models, lines(TWO, account, lambda i: (account(i + 1),)), {"C4": "counter_account"},
                           name="合成两列案")
    assert not view["mapping"].get("counter_account")
    [offered] = held["decisions"]
    assert (offered["field"], offered["column"], offered["admission"]) == ("counter_account", 4, "confirm_required")
    taken = repreview(client, case, view, column_decisions=[
        {"receipt_id": offered["position"], "confirmed_by_user": True}]).raise_for_status().json()
    assert complete(client, case, taken, ready=True, timeout=60)["result"]["ok"] == 24
    ends = db.q_raw("select payer_account a, payee_account b from flows where case_id=?", [case])
    assert {value for row in ends for value in row.values()} == {"6222000099990001", *map(account, range(6))}


@pytest.mark.parametrize("value", [lambda i: "6222000099990001", lambda i: f"11010119900101{i % 6:03d}X", lambda i: f"C{i % 6:03d}"],
                         ids=["own account", "identity number", "code"])
def test_an_answer_the_whole_column_refutes_is_never_offered(client, make_case, models, value):
    _case, view, held = ask(client, make_case, models, lines(HEAD, value), {"C4": "counter_account"})
    assert not view["mapping"].get("counter_account") and not held["decisions"]
    assert {item["reason"] for item in held["questions"] if item["column"] == 4} == {import_queue.SHAPE_VETO}


def test_own_identity_and_plain_columns_stay_with_the_rules(client, make_case, models):
    head = [*HEAD[:3], "单位代码", *HEAD[4:]]
    _case, _view, held = ask(client, make_case, models, lines(head, account), {"C4": "counter_account"})
    assert not held["decisions"]
    assert ("counter_account", import_queue.RULE_ONLY) in {(item["field"], item["reason"]) for item in held["questions"]}
