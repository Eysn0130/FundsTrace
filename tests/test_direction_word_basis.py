"""The review of a record names what its direction rests on. Synthetic originals only."""
import pytest

from app import db
from test_automatic_table_import import preview
from test_direction_values import reread, table, values
from test_folder_evidence import complete
from test_trace_review import review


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
    shown = [(row["review_fields"]["book_direction"], row["review_fields"]["book_direction_basis"])
             for row in sorted(review(client, case, credit["id"])["rows"], key=lambda row: row["trade_time"])]
    assert shown == [("out", basis), ("in", basis), ("out", basis)]
