"""A step with no record past the anchor says how far the account's own ledger goes. Synthetic rows."""
import pytest

from app.services import export_limits
from test_automatic_table_import import preview
from test_export_limits import _feedback
from test_folder_evidence import complete
from test_proven_destinations import A, B, C, D, E, HEADER, imported, mixed_statement, rows_by, statement, trace


def _load(client, cid, content, name="a.csv"):
    job = complete(client, cid, preview(client, cid, content, filename=name), ready=True)
    assert job["stage"] == "done", job
    return job["result"]


def _end(client, cid, key, direction="target", account=A):
    """What the review says of that record's step, traced on a case whose main account is ``account``."""
    client.post("/api/main-accounts", json={"case_id": cid, "account": account})
    anchor = rows_by(client, cid)[key]
    trace(client, cid, anchor, direction)
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
    assert review.status_code == 200, review.text
    [step] = [step for step in review.json()["review"]["trace_steps"] if step["direction"] == direction]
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
    """The payment is of the other party's ledger alone; the account's own ends before it, begins after it, or skips it."""
    target = direction == "target"
    cid = make_case("SYN not listed")
    imported(client, cid, statement(A, *((f"2026-{day} 09:00:00", D, "进" if target else "出", "7.00") for day in days)), "a.csv")
    imported(client, cid, statement(B, ("2026-05-04 09:00:00", A, "出" if target else "进", "100.00")), "b.csv")
    assert _end(client, cid, IN if target else OUT, direction) == {"state": "unlisted"}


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
    assert export_limits.ledger_open(cid, A, "after") and export_limits.ledger_open(cid, C, "after")
    assert not export_limits.ledger_open(cid, E, "after")


@pytest.mark.parametrize("card,account,state", [("", "SYN-A1", "cut"), ("SYN-CARD", "", "cut"), ("", "", "cut"), ("", "SYN-Z9", "seen")])
def test_a_query_the_bank_says_went_past_its_limit_leaves_it_undecided(client, make_case, card, account, state):
    cid = make_case("SYN stated")
    paid = ("SYN-CARD", "SYN-A1", "2026-01-01 10:00:00", "10.00", "90.00", "进", "SYN-B2", "合成", "CNY", "SYN1", "成功")
    result = _load(client, cid, _feedback(paid, (card, account, *[""] * 8, "查询时间范围超限")).encode(), "反馈.csv")
    assert result["table_summary"]["query_limits"]
    [key] = rows_by(client, cid)
    assert _end(client, cid, key, account=key[1])["state"] == state
