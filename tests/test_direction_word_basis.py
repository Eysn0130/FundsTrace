"""The review of a record names what its direction rests on. Synthetic originals only."""
import pytest

from app import db
from test_automatic_table_import import preview
from test_direction_values import reread, table, values
from test_folder_evidence import complete
from test_trace_review import review
from test_trace_turned_flags import _bases, _case


def shown(client, case, anchor):
    return [(row["review_fields"]["book_direction"], row["review_fields"]["book_direction_basis"])
            for row in sorted(review(client, case, anchor)["rows"], key=lambda row: row["trade_time"])]


@pytest.mark.parametrize("words,basis", [("进出", "source_marker"), ("来去", "source_words"), ("甲乙", "user_word")])
def test_the_review_says_who_gave_the_direction(client, make_case, words, basis):
    """Only a word that says the way itself is the original's own; one the user explained is the user's word."""
    case, (into, out) = make_case(), words
    view = preview(client, case, table([out, into, out], balances=[0, 100, 0], amounts=[10, 100, 100]))
    if basis == "user_word":
        member = view["table_summary"]["documents"][0]["member_path"]
        view = reread(client, case, view, direction_values=values({into: "in", out: "out"}, member=member)).raise_for_status().json()
    assert complete(client, case, view, ready=True)["result"]["ok"] == 3
    client.post("/api/main-accounts", json={"case_id": case, "account": "SYN-A"}).raise_for_status()
    [credit] = db.q_raw("select id from flows where case_id=? and payee_account='SYN-A'", [case])
    assert shown(client, case, credit["id"]) == [("out", basis), ("in", basis), ("out", basis)]


def test_two_words_the_balances_explain_rest_on_the_balances(client, make_case):
    # 甲 raises the balance and 乙 lowers it.
    case = make_case()
    complete(client, case, preview(client, case, table(["甲", "乙", "甲", "乙", "甲"], [100, 80, 110, 100, 140], amounts=[50, 20, 30, 10, 40])), ready=True)
    client.post("/api/main-accounts", json={"case_id": case, "account": "SYN-A"}).raise_for_status()
    assert _bases(case) == {"source_code_balance_chain", "source_running_balance"}
    [row] = db.q_raw("select id from flows where case_id=? and amount=30", [case])
    assert shown(client, case, row["id"]) == [(way, "balances") for way in ("out", "in", "out")]  # The row and its neighbours.


def test_flags_the_whole_ledger_turns_rest_on_the_balances(client, make_case):
    case, ids = _case(client, make_case, wrong=True)
    assert _bases(case) == {"source_flag_reversed_by_balances"}
    own = {str(row["id"]): "in" if row["payee_account"] == row["self_account"] else "out" for row in db.q_raw(
        "select id,payee_account,self_account from effective_flows where case_id=?", [case])}
    rows = review(client, case, next(iter(ids.values())))["rows"]
    assert rows and all((row["review_fields"]["book_direction"], row["review_fields"]["book_direction_basis"])
                        == (own[row["id"]], "balances") for row in rows)
