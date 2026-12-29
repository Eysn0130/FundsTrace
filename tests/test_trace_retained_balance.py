"""An inflow followed by another inflow before any payment: the closed ledger says until when it was all still there.
The next debit is only named as the time limit, never as where the money went."""
from app import db, ledger_navigation, own_transfers
from app.services import tracing
from test_proven_destinations import A, B, C, D, E, NAMES, closed, drawn_by_amount, graph, imported, rows_by, statement, trace
from test_trace_refresh import refreshed, restored_from, settled
from test_trace_review import review
from test_trace_route import _reopen, model_path  # noqa: F401

import pytest

_ROWS = [("08:00:00", E, "出", "1.00", "99.00"),
         ("09:00:00", B, "进", "100.00", "199.00"),
         ("10:00:00", C, "进", "50.00", "249.00"),
         ("11:00:00", D, "出", "120.00", "129.00"),
         ("12:00:00", E, "出", "1.00", "128.00")]
_UNTIL = {"status": "none", "direction": "target", "rule": "retained_until",
          "basis": "retained_until", "until": "2026-05-19 11:00:00"}


def _book(*rows):
    lines = statement(A, *((f"2026-05-19 {clock}", peer, side, amount) for clock, peer, side, amount, _ in rows))
    return "".join(f"{line},{value}\n" for line, value in zip(
        lines.decode().splitlines(), ["余额", *(row[-1] for row in rows)], strict=True)).encode()


def _start(client, cid, rows=_ROWS):
    imported(client, cid, _book(*rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    return rows_by(client, cid)[B, A, "100.00"]


def _waiting(*rows, own=A):
    """Rows the import cannot post, for their direction is unreadable, beside one posted row far away."""
    lines = statement(own, ("2025-01-02 09:00:00", E, "出", "9.00"),
                      *((clock, E, "?", amount) for clock, amount, _ in rows)).decode().splitlines()
    lines = [f"{line},{'余额' if not index else ''}" for index, line in enumerate(lines)]
    for index, (_, _, currency) in enumerate(rows, 2):
        lines[index] = lines[index].replace(",CNY,", f",{currency},")
    return ("\n".join(lines) + "\n").encode()


def _step(client, cid, anchor):
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    return step


def _kept(client, cid, anchor):
    """The step without what the balances prove of the payments after the next one (``test_trace_later_shares``)."""
    step = _step(client, cid, anchor)
    assert ("proof" in step) == ("row_ids" in step) == (step.get("conditional_range") is True)
    return {key: value for key, value in step.items() if key not in {"conditional_range", "row_ids", "proof", "used_up", "left_out"}}


def test_it_names_the_next_debit_and_follows_imports_and_withdrawals(client, make_case):
    cid = make_case("SYN retained")
    anchor = _start(client, cid)
    detail = trace(client, cid, anchor)
    assert detail["picked_ids"] == []

    def retained():
        assert graph(client, cid)["trace_pending"] == []
        assert graph(client, cid)["tracked_ids"] == [int(anchor)]
        assert _kept(client, cid, anchor) == _UNTIL
    retained()
    _reopen()
    retained()
    dot = [{"anchor_id": anchor, "direction": "target", "reason": "window_empty"}]
    # Another ledger shows a payment this one does not have.
    batch = imported(client, cid, statement(E, ("2026-05-19 10:30:00", A, "进", "2.00")), "other.csv")
    assert graph(client, cid)["trace_pending"] == dot
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    retained()
    # The balances no longer close once a payment nobody accounted for appears.
    batch = imported(client, cid, statement(A, ("", E, "出", "3.00"), ("2026-06-02 09:00:00", E, "进", "4.00")), "gap.csv")
    assert graph(client, cid)["trace_pending"] == dot
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    retained()


def test_the_record_after_the_next_debit_is_part_of_the_proof(client, make_case):
    cid = make_case("SYN retained witness")
    imported(client, cid, _book(*_ROWS).replace(b"2026-05-19 12:", b"2026-05-24 12:"), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    trace(client, cid, anchor)
    assert _kept(client, cid, anchor) == _UNTIL
    batch = imported(client, cid, statement(A, ("2026-05-22 12:00:00", E, "出", "2.00")), "late.csv")
    assert _step(client, cid, anchor)["rule"] == "window_empty"
    assert [item["reason"] for item in graph(client, cid)["trace_pending"]] == ["window_empty"]
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _kept(client, cid, anchor) == _UNTIL
    assert not graph(client, cid)["trace_pending"]


@pytest.mark.parametrize("change", ["gap", "overdraft", "no_balance", "day_only"])
def test_an_open_ledger_stays_undecided(client, make_case, change):
    cid = make_case("SYN not retained")
    rows = list(_ROWS)
    if change == "gap":
        rows[2] = (*rows[2][:4], "249.01")
    elif change == "overdraft":
        rows = [(*row[:4], balance) for row, balance in zip(rows, ("-1.00", "99.00", "149.00", "29.00", "28.00"), strict=True)]
    elif change == "no_balance":
        rows[2] = (*rows[2][:4], "")
    elif change == "day_only":
        rows[3] = ("", *rows[3][1:])
    anchor = _start(client, cid, rows)
    trace(client, cid, anchor)
    [step] = [item for item in review(client, cid, anchor)["review"]["trace_steps"]]
    assert "until" not in step and step["rule"] != "retained_until"


def test_a_ledger_that_ends_with_the_next_debit_shows_it_still_there(client, make_case):
    """The balance runs on from the receipt to that payment. What the file does not reach any more changes none of it."""
    cid = make_case("SYN ends with it")
    anchor = _start(client, cid, _ROWS[:-1])
    trace(client, cid, anchor)
    assert _kept(client, cid, anchor) == _UNTIL and not graph(client, cid)["trace_pending"]


def test_a_ledger_that_begins_with_the_inflow_shows_it_still_there(client, make_case):
    """199.00 after 100.00 came in, and never less until the next payment: what came before the file does not matter."""
    cid = make_case("SYN begins with it")
    anchor = _start(client, cid, _ROWS[1:])
    trace(client, cid, anchor)
    assert _kept(client, cid, anchor) == _UNTIL and not graph(client, cid)["trace_pending"]
    # A record from years before that does not lead to its 99.00 reaches the step, though no day of it is near.
    early = statement(A, ("2024-01-02 09:00:00", E, "进", "5.00")).decode().splitlines()
    batch = imported(client, cid, f"{early[0]},余额\n{early[1]},5.00\n".encode(), "early.csv")["result"]["batch_id"]
    assert _step(client, cid, anchor)["rule"] == "window_empty" and graph(client, cid)["trace_pending"]
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert _kept(client, cid, anchor) == _UNTIL and not graph(client, cid)["trace_pending"]


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("memo,kept", [("冲正", False), ("退款", True)])
def test_an_inflow_that_says_it_is_a_reversal_is_not_shown_as_still_there(client, make_case, first, memo, kept):
    """Its flag may be that of the payment it takes back, and as the first record nothing before it tells."""
    cid = make_case("SYN begins with a reversal")
    raw = _book(*_ROWS[1 if first else 0:]).decode().splitlines()
    raw = [line.replace("转账", memo) if line.endswith(",199.00") else line for line in raw]
    imported(client, cid, ("\n".join(raw) + "\n").encode(), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    [anchor] = [row["id"] for row in db.q_raw("select id::varchar id from effective_flows where case_id=? and amount=100", [cid])]
    trace(client, cid, anchor)
    assert (_step(client, cid, anchor).get("rule") == "retained_until") is kept


NEAR = "2026-05-19 10:30:00"


@pytest.mark.parametrize("rows,own,blocked", [
    ([(NEAR, "3.00", "CNY")], A, False),                                      # alone, it would move the balance
    ([(NEAR, "3.00", "CNY"), (NEAR, "3.00", "CNY")], A, True),                # one in, one out: no balance shows it
    ([(NEAR, "3.00", "CNY"), (NEAR, "4.00", "CNY")], A, False),
    ([(NEAR, "3.00", "CNY"), (NEAR, "4.00", "CNY"), (NEAR, "7.00", "CNY")], A, True),
    ([(NEAR, "3.00", "CNY"), (NEAR, "4.00", "CNY"), (NEAR, "8.00", "CNY")], A, False),
    ([(NEAR, "3.00", "CNY"), (NEAR, "", "CNY")], A, True),                    # an amount nobody can read
    ([(NEAR, "3.00", "CNY"), ("2026-07-01 10:30:00", "3.00", "CNY")], A, False),
    ([("2026年5月2日00:30:00", "3.00", "CNY")] * 2, A, False),                # the 2nd, never the 20th inside the window
    ([(NEAR, "3.00", "CNY"), (NEAR, "3.00", "USD")], A, False),
    ([(NEAR, "3.00", "CNY"), (NEAR, "3.00", "CNY")], D, False),               # whichever way they went, they stand in the book of D
])
def test_waiting_rows_block_only_when_they_could_cancel_out(client, make_case, rows, own, blocked):
    cid = make_case("SYN waiting rows")
    anchor = _start(client, cid)
    trace(client, cid, anchor)
    assert _kept(client, cid, anchor) == _UNTIL
    batch = imported(client, cid, _waiting(*rows, own=own), "waiting.csv")
    assert db.q_raw("""select count(*) n from import_records where case_id=? and disposition in ('unresolved','review')""",
                    [cid]) == [{"n": len(rows)}]
    assert (_step(client, cid, anchor)["rule"] == "window_empty") is blocked
    assert bool(graph(client, cid)["trace_pending"]) is blocked
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _kept(client, cid, anchor) == _UNTIL


CARD = "6217000010000009"


def _carded(content):
    """The account's file with its card in a column of its own."""
    lines = content.decode().splitlines()
    return ("\n".join(f"{line},{CARD if index else '本方卡号'}" for index, line in enumerate(lines)) + "\n").encode()


@pytest.mark.parametrize("clock", ["09:30:00", "10:30:00"])
def test_a_transfer_to_the_accounts_own_card_is_still_a_debit(client, make_case, monkeypatch, clock):
    monkeypatch.setitem(NAMES, CARD, NAMES[A])
    after = clock > "10"
    rows = [_ROWS[0], _ROWS[1], (clock, CARD, "出", "190.00", "59.00" if after else "9.00"),
            ("10:00:00", C, "进", "50.00", "249.00" if after else "59.00"),
            ("11:00:00", D, "出", "20.00", "39.00"), ("12:00:00", E, "出", "1.00", "38.00")]
    cid = make_case("SYN own card")
    anchor = _start(client, cid, sorted(rows))
    trace(client, cid, anchor)
    imported(client, cid, _carded(statement(A, ("2025-01-02 09:00:00", E, "出", "9.00"))), "card.csv")
    # The card is the account's own by now: the ledger booked the move out of it once (own_transfers).
    assert db.q_raw("""select payer_account,payee_account,own_transfer from effective_flows
        where case_id=? and own_transfer is not null""", [cid]) == [{"payer_account": A, "payee_account": "", "own_transfer": "out"}]
    trace(client, cid, anchor)
    step = _step(client, cid, anchor)
    if after:  # 199.00, 249.00, then 59.00: all of it was there until the move.
        assert _kept(client, cid, anchor) == {**_UNTIL, "until": "2026-05-19 10:30:00"}
    else:  # 190.00 left out of 199.00, as in any debit of another amount: how much of the 100.00 went is not told.
        assert step["rule"] == "no_exact_amount"
        assert graph(client, cid)["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "no_exact_amount"}]


def _no_way(clock, amount="7.00"):
    """A second table of the account, with no flag and no balance: whether the move took money out is not told."""
    return ("交易时间,付款账号,付款户名,收款账号,收款户名,交易金额,币种\n"
            f"{clock},{A},{NAMES[A]},{A},{NAMES[A]},{amount},CNY\n").encode()


@pytest.mark.parametrize("clock,refused", [("2026-05-19 10:30:00", True), ("2026-05-19 09:00", True), ("2026-05-19", True),
                                           ("2026-05-18", False), ("2026-05-19 12:30:00", False)])
def test_a_move_inside_the_account_that_states_no_way_refuses(client, make_case, clock, refused):
    cid = make_case("SYN own move, no way")
    anchor = _start(client, cid)
    imported(client, cid, _no_way(clock), "ends.csv")
    assert db.q_raw("select own_transfer from effective_flows where case_id=? and own_transfer is not null", [cid]) == [{"own_transfer": "unknown"}]
    ids = [row["id"] for row in db.q_raw("select id from effective_flows where case_id=?", [cid])]
    assert len(own_transfers.unstated(cid)) == 1 and own_transfers.unstated(cid, ids) == own_transfers.unstated(cid)
    trace(client, cid, anchor)
    if refused:
        assert _step(client, cid, anchor)["rule"] == "window_empty"
        assert graph(client, cid)["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "window_empty"}]
    else:
        assert _kept(client, cid, anchor) == _UNTIL


@pytest.mark.parametrize("clock,proven", [("2026-05-19 09:30:00", False), ("2026-05-19", False), ("2026-05-17 09:30:00", True)])
def test_a_move_that_states_no_way_may_be_where_the_money_went(client, make_case, clock, proven):
    """100.00 came in and 100.00 was paid to D; a move of 100.00 inside the account may have taken it before."""
    cid = make_case("SYN own move, no way, equal amount")
    anchor = _start(client, cid, [("08:00:00", E, "出", "1.00", "0.00"), ("09:00:00", B, "进", "100.00", "100.00"),
                                  ("10:00:00", D, "出", "100.00", "0.00"), ("12:00:00", E, "进", "1.00", "1.00")])
    imported(client, cid, _no_way(clock, "100.00"), "ends.csv")
    trace(client, cid, anchor)
    step = _step(client, cid, anchor)
    assert (step["status"], step["rule"]) == (("proven", "exact_amount") if proven else ("pending", "order_unknown"))


@pytest.mark.parametrize("amount,drawn", [("100.00", True), ("7.00", False)])
def test_a_move_that_states_no_way_reaches_the_steps_already_decided(client, make_case, amount, drawn):
    """Traced first, imported after: the canvas follows without another trace, and again when it is withdrawn."""
    cid = make_case("SYN own move, no way, later")
    paid = [("08:00:00", E, "出", "1.00", "0.00"), ("09:00:00", B, "进", "100.00", "100.00"),
                                  ("10:00:00", D, "出", "100.00", "0.00"), ("12:00:00", E, "进", "1.00", "1.00")]
    anchor = _start(client, cid, paid if drawn else _ROWS)
    trace(client, cid, anchor)

    def shown():
        canvas = graph(client, cid)
        return len(canvas["tracked_ids"]), [item["reason"] for item in canvas["trace_pending"]]
    settled = (2, []) if drawn else (1, [])
    assert shown() == settled
    batch = imported(client, cid, _no_way("2026-05-19 09:30:00", amount), "ends.csv")
    assert shown() == (1, ["order_unknown" if drawn else "window_empty"])
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert shown() == settled


@pytest.mark.parametrize("card_first", [True, False])
def test_a_transfer_to_the_own_card_at_the_time_of_the_next_debit_does_not_depend_on_the_order(client, make_case, monkeypatch, card_first):
    monkeypatch.setitem(NAMES, CARD, NAMES[A])
    tied = ([("11:00:00", CARD, "出", "3.00", "246.00"), ("11:00:00", D, "出", "120.00", "126.00")] if card_first else
            [("11:00:00", D, "出", "120.00", "129.00"), ("11:00:00", CARD, "出", "3.00", "126.00")])
    cid = make_case("SYN own card tied")
    anchor = _start(client, cid, [*_ROWS[:3], *tied, ("12:00:00", E, "出", "1.00", "125.00")])
    imported(client, cid, _carded(statement(A, ("2025-01-02 09:00:00", E, "出", "9.00"))), "card.csv")
    trace(client, cid, anchor)
    assert _kept(client, cid, anchor) == _UNTIL


@pytest.mark.parametrize("raw", [A, " ".join(A[i:i + 4] for i in range(0, len(A), 4))], ids=["plain", "spaced"])
@pytest.mark.parametrize("shown,receipt", [(("10:30:00", C, "80.00"), False), (("10:30:00", C, "80.00"), True)], ids=["other", "receipt"])
def test_a_payment_in_a_table_with_no_own_column_refuses_however_the_own_file_spells_the_number(client, make_case, raw, shown, receipt):
    cid = make_case("SYN no own column")
    imported(client, cid, _book(*_ROWS).replace(A.encode(), raw.encode()), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": raw}).raise_for_status()
    [row] = db.q_raw("select id from effective_flows where case_id=? and payer_account=? and amount=100", [cid, B])
    trace(client, cid, row["id"])
    assert _kept(client, cid, row["id"]) == _UNTIL
    clock, payee, amount = shown
    imported(client, cid, f"交易时间,付款账号,收款账号,交易金额\n2026-05-19 {clock},{A},{payee},{amount}\n".encode(), "two.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    if receipt:
        # The payee's own statement shows the same payment; the two become one event.
        imported(client, cid, statement(C, ("2026-05-19 10:30:00", A, "进", "80.00")), "c.csv")
    trace(client, cid, row["id"])
    if raw == A and payee == D:
        # The table of payers and payees prints the next debit itself: one payment (the ruling of 2026-12-24).
        printed = {row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=120", [cid])}
        assert len(printed) == 2 and {row["flow_id"] for row in db.q_raw("select flow_id from same_side_folds where case_id=?", [cid])} == printed
        assert _kept(client, cid, row["id"]) == _UNTIL
    else:
        assert _step(client, cid, row["id"])["rule"] == "window_empty"


@pytest.mark.parametrize("raw", [A, " ".join(A[i:i + 4] for i in range(0, len(A), 4))], ids=["plain", "spaced"])
def test_the_next_debit_in_a_table_with_no_own_column_is_that_debit_however_the_number_is_spelled(client, make_case, raw):
    """Both tables write both ends whole, one second and one amount: one payment, counted once, and the proof stands."""
    cid = make_case("SYN next debit again")
    imported(client, cid, _book(*_ROWS).replace(A.encode(), raw.encode()), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": raw}).raise_for_status()
    [row] = db.q_raw("select id from effective_flows where case_id=? and payer_account=? and amount=100", [cid, B])
    imported(client, cid, f"交易时间,付款账号,收款账号,交易金额\n2026-05-19 11:00:00,{A},{D},120.00\n".encode(), "two.csv")
    trace(client, cid, row["id"])
    assert _kept(client, cid, row["id"]) == _UNTIL
    assert db.q_raw("select count(*) n,count(distinct kept_id) kept from same_side_folds where case_id=?", [cid]) == [{"n": 2, "kept": 1}]


@pytest.mark.parametrize("own,counter,blocked", [(CARD, E, True), (D, CARD, True), (A, E, True), (D, E, False)])
def test_untimed_rows_are_the_accounts_under_any_number_it_is_known_by(client, make_case, monkeypatch, own, counter, blocked):
    monkeypatch.setitem(NAMES, CARD, NAMES[A])
    cid = make_case("SYN untimed card")
    imported(client, cid, _carded(_book(*_ROWS)), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    trace(client, cid, anchor)
    assert _kept(client, cid, anchor) == _UNTIL
    waiting = statement(own, ("", counter, "进", "80.00"), ("", counter, "出", "80.00")).split(b"\n", 1)[1]
    imported(client, cid, statement(D, ("2025-01-02 09:00:00", E, "出", "9.00")) + waiting, "untimed.csv")
    assert (_step(client, cid, anchor)["rule"] == "window_empty") is blocked
    assert bool(graph(client, cid)["trace_pending"]) is blocked


# Until the case knows whose card it is, rows under it are of its own ledger: under a number no ledger is booked under they
# may be of any account (trace-window-v35).
def _book_of_card():
    return statement(CARD, ("2025-01-03 09:00:00", E, "出", "8.00"))


def test_a_card_learnt_or_forgotten_decides_the_step_again(client, make_case, monkeypatch):
    """The untimed rows under the card concern the account only while the case knows the card is its own."""
    monkeypatch.setitem(NAMES, CARD, NAMES[A])
    untimed = statement(CARD, ("", E, "进", "80.00"), ("", E, "出", "80.00")).split(b"\n", 1)[1]
    learnt = _carded(statement(A, ("2025-01-02 09:00:00", E, "出", "9.00")))

    def shows(rule):
        value = graph(client, cid)
        assert _step(client, cid, anchor)["rule"] == rule and not value["trace_stale"]
        assert [item["reason"] for item in value["trace_pending"]] == (["window_empty"] if rule == "window_empty" else [])

    for together in (False, True):
        cid = make_case(f"SYN card comes and goes {together}")
        anchor = _start(client, cid)
        trace(client, cid, anchor)
        if together:
            line = b"".join(row + b"," + CARD.encode() + b"\n" for row in untimed.splitlines())
            batch = imported(client, cid, learnt + line, "both.csv")
        else:
            imported(client, cid, _book_of_card() + untimed, "untimed.csv")
            shows("retained_until")
            batch = imported(client, cid, learnt, "card.csv")
        shows("window_empty")
        client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
        shows("retained_until")


def test_a_card_stated_by_records_the_case_already_has_or_by_two_accounts(client, make_case, monkeypatch):
    """Whose the card is may change with no new record; a card two accounts claim may be either's."""
    monkeypatch.setitem(NAMES, CARD, NAMES[A])
    base = ("2025-01-02 09:00:00", E, "出", "9.00")
    untimed = statement(CARD, ("", E, "进", "80.00"), ("", E, "出", "80.00")).split(b"\n", 1)[1]
    cid = make_case("SYN card on known records")
    anchor = _start(client, cid)

    def shows(rule):
        value = graph(client, cid)
        assert _step(client, cid, anchor)["rule"] == rule and not value["trace_stale"]
        assert [item["reason"] for item in value["trace_pending"]] == (["window_empty"] if rule == "window_empty" else [])

    def withdraw(job):
        client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": cid}).raise_for_status()

    imported(client, cid, statement(A, base), "plain.csv")
    imported(client, cid, _book_of_card() + untimed, "untimed.csv")
    trace(client, cid, anchor)
    shows("retained_until")
    records = db.q_raw("select count(*) n from flows where case_id=?", [cid])
    owned = imported(client, cid, _carded(statement(A, base)), "carded.csv")
    assert db.q_raw("select count(*) n from flows where case_id=?", [cid]) == records
    shows("window_empty")
    disputed = imported(client, cid, _carded(statement(B, base)), "disputed.csv")
    assert db.q_raw("select count(*) n from card_account_conflicts where case_id=?", [cid]) == [{"n": 1}]
    shows("window_empty")
    trace(client, cid, anchor)
    shows("window_empty")
    withdraw(disputed)
    shows("window_empty")
    withdraw(owned)
    shows("retained_until")


@pytest.mark.parametrize("own,peer,together", [(CARD, E, False), (CARD, "", False), (CARD, E, True), (A, E, True), (A, "", True)])
def test_a_proven_destination_follows_an_untimed_rival_and_the_card_it_is_written_under(client, make_case, monkeypatch, own, peer, together):
    monkeypatch.setitem(NAMES, CARD, NAMES[A])
    monkeypatch.setitem(NAMES, "", "")
    base = ("2025-01-02 09:00:00", E, "出", "9.00")
    cid = make_case("SYN proven and a rival")
    imported(client, cid, closed(A, base, ("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00"), held="9.00"), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, paid = ids[B, A, "100.00"], ids[A, D, "100.00"]
    rival, carded = statement(own, ("", peer, "出", "100.00")).split(b"\n", 1)[1], _carded(statement(A, base))
    if not together:
        imported(client, cid, statement(D, base) + rival, "untimed.csv")
    trace(client, cid, anchor)

    def shows(status):
        value = graph(client, cid)
        assert _step(client, cid, anchor)["status"] == status and not value["trace_stale"]
        assert (int(paid) in value["tracked_ids"], bool(value["trace_pending"])) == (status == "proven", status == "pending")

    shows("proven")
    batch = imported(client, cid, carded + rival.rstrip(b"\n") + b"," + CARD.encode() + b"\n" if together else carded, "carded.csv")
    shows("pending")
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    shows("proven")


@pytest.mark.parametrize("income,expense", [
    ("80.00", "80.00"), ("80.001", "80.001"), ("80.001", "80.00"), ("八十x", "八十x"),
    ("99999999999999999999.00", "99999999999999999999.00")])
def test_one_row_that_may_write_money_both_ways_hides_from_the_balances(client, make_case, income, expense):
    cid = make_case("SYN both ways")
    anchor = _start(client, cid)
    trace(client, cid, anchor)
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,收入金额,支出金额,交易币种,摘要\n"
    row = f",{A},甲,{E},戊,{income},{expense},CNY,转账\n"
    for clock, hides in ((NEAR, True), ("2026-07-01 10:30:00", False)):
        batch = imported(client, cid, (head + f"2025-01-02 09:00:00,{A},甲,{E},戊,,9.00,CNY,转账\n" + clock + row).encode(), "legs.csv")
        assert db.q_raw("""select count(*) n from import_records r join import_source_operations o using(case_id,source_id)
            where case_id=? and disposition='unresolved' and o.active""", [cid]) == [{"n": 1}]
        assert (_step(client, cid, anchor)["rule"] == "window_empty") is hides
        assert bool(graph(client, cid)["trace_pending"]) is hides
        client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()


def test_only_rows_kept_waiting_for_another_reason_count_as_one_movement():
    """Every reason an amount is not read leaves open whether the row writes both ways; so does an unknown one."""
    from app import ledger_navigation
    assert ledger_navigation._ONE_WAY == {
        "missing_identity", "missing_direction", "invalid_direction", "missing_time", "invalid_time", "conflicting_time",
        "invalid_currency", "unknown_status"}


def test_adding_a_record_by_hand_does_not_replace_a_proven_destination(client, make_case, monkeypatch):
    """Balances that prove the 100.00 leave nothing for another payment of the window; so the case is one drawn before
    v38, by its amount."""
    cid = make_case("SYN proven by hand")
    imported(client, cid, statement(A, ("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "30.00"),
                                    ("2026-05-01 11:00:00", D, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, proven = ids[B, A, "100.00"], ids[A, D, "100.00"]
    with drawn_by_amount(monkeypatch):
        client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [int(proven)]}).raise_for_status()
        trace(client, cid, anchor)
        current = graph(client, cid)["tracked_ids"]
        client.put("/api/track/state", json={
            "case_id": cid, "canvas_id": 0, "expected_ids": current, "desired_ids": sorted({*current, int(ids[A, C, "30.00"])}),
            "review_token": review(client, cid, anchor)["review"]["token"]}).raise_for_status()
        step = _step(client, cid, anchor)
        assert (step["status"], step["row_ids"]) == ("proven", [proven])
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


def _zoned(*rows):
    return b"\n".join(
        line if not index or not line else line.replace(b",", b"+08:00,", 1).replace(b" ", b"T", 1)
        for index, line in enumerate(_book(*rows).split(b"\n")))


@pytest.mark.parametrize("closed", [True, False])
def test_a_ledger_with_a_stated_zone_is_read_in_its_own_written_time(client, make_case, closed):
    cid = make_case("SYN zoned")
    # Eight hours earlier the same ledger closes; where the money went unrecorded it does not.
    rows = _ROWS if closed else [
        ("00:30:00", E, "出", "1.00", "99.00"), ("01:30:00", E, "进", "1.00", "100.00"), ("02:30:00", E, "出", "2.00", "98.00"),
        ("04:00:00", E, "出", "3.00", "95.00"), ("09:00:00", B, "进", "100.00", "195.00"), ("10:00:00", C, "进", "50.00", "165.00"),
        ("11:00:00", D, "出", "20.00", "145.00"), ("12:00:00", E, "出", "1.50", "143.50")]
    imported(client, cid, _zoned(*rows), "zoned.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    trace(client, cid, anchor)
    step = _step(client, cid, anchor)
    assert step["rule"] == ("retained_until" if closed else "window_empty")
    if closed:
        [debit] = [row for row in review(client, cid, anchor)["rows"] if row["amount"] == "120.00"]
        assert step["until"] == debit["trade_time"] and "11:00:00" in step["until"]


def test_the_answer_is_named_kept_in_a_package_and_open_to_the_user(client, make_case):
    cid = make_case("SYN retained answer")
    anchor = _start(client, cid)
    assert trace(client, cid, anchor)["reason"] == "retained_until"
    imported(client, cid, _waiting(("2026-08-01 10:30:00", "4.00", "CNY"), ("2026-08-01 10:40:00", "4.00", "CNY")), "later.csv")
    restored = restored_from(client, cid)
    moved = rows_by(client, restored)[B, A, "100.00"]
    assert _kept(client, cid, anchor) == _kept(client, restored, moved) == _UNTIL
    assert not graph(client, restored)["trace_pending"]
    # The user may still say where the money went; the answer is kept as theirs.
    chosen = rows_by(client, cid)[A, D, "120.00"]
    current = graph(client, cid)["tracked_ids"]
    client.put("/api/track/state", json={
        "case_id": cid, "canvas_id": 0, "expected_ids": current, "desired_ids": sorted({*current, int(chosen)}),
        "review_token": review(client, cid, anchor)["review"]["token"]}).raise_for_status()
    assert _step(client, cid, anchor)["status"] == "judged"


def test_a_waiting_row_decides_again_only_the_steps_it_can_reach_and_many_in_the_background(client, make_case, monkeypatch):
    cid = make_case("SYN many retained")
    rows, balance = [("00:00:30", E, "出", "1.00", "100.00")], 100
    for index in range(12):
        balance += 100 + index
        rows.append((f"01:{index:02d}:10", B, "进", f"{100 + index}.00", f"{balance}.00"))
    rows += [("11:00:00", D, "出", "111.00", f"{balance - 111}.00"), ("12:00:00", E, "出", "1.00", f"{balance - 112}.00")]
    _start(client, cid, rows)
    ids = [row["id"] for row in db.q_raw("select id from flows where case_id=? and payee_account=?", [cid, A])]
    client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": ids, "direction": "target", "x": 1}).raise_for_status()
    assert not graph(client, cid)["trace_pending"]                      # eleven kept, of the last a range
    working, decided, later = tracing.decide, [], []
    monkeypatch.setattr(tracing, "decide", lambda *args, **kwargs: decided.append(args[2]["id"]) or working(*args, **kwargs))
    monkeypatch.setattr(tracing, "refresh_later", later.append)
    last = max(ids)
    imported(client, cid, _waiting(("2026-08-01 10:30:00", "4.00", "CNY"), ("2026-08-01 10:30:00", "4.00", "CNY")), "far.csv")
    # The last: no next credit ends its window. Older money makes it a range, which the import and the waiting rows each
    # decide again. The background, asked for by the ledger's reading before the import's own following, finds nothing
    # left to decide.
    assert decided == [last, last] and not tracing.needs_refresh(cid)
    decided.clear()
    later.clear()
    imported(client, cid, _waiting((NEAR, "4.00", "CNY"), (NEAR, "4.00", "CNY")), "near.csv")
    # Of the twelve only the range is decided at once; the eleven kept ones are left to the background.
    assert set(decided) <= {last} and tracing.needs_refresh(cid) and set(later) == {cid}
    refreshed(client, cid)
    assert not graph(client, cid)["trace_stale"]
    assert sum(item["reason"] == "window_empty" for item in graph(client, cid)["trace_pending"]) == 11


def test_narrow_re_decision_of_kept_balances_equals_the_full_one(client, database, make_case):
    from test_automatic_table_import import preview
    from test_folder_evidence import complete
    from test_rederive_equivalence import narrow, state
    book, balance = [], 1000
    for day in range(1, 6):
        for clock, peer, side, amount in (("09:00:00", B, "进", 100 + day), ("10:00:00", C, "进", 50 + day), ("23:50:00", D, "出", 30 + day)):
            balance += amount if side == "进" else -amount
            book.append((f"2026-07-{day:02d} {clock}", peer, side, f"{amount}.00", f"{balance}.00"))
    lines = statement(A, *(row[:4] for row in book)).decode().splitlines()
    content = "".join(f"{line},{value}\n" for line, value in zip(lines, ["余额", *(row[4] for row in book)], strict=True)).encode()
    changes = [statement(A, ("2026-07-03 09:30:00", E, "出", "2.00")), statement(E, ("2026-07-04 00:01:00", A, "进", "2.00")),
               statement(A, ("2026-07-05 08:00:00", E, "进", "2.00")),
               _waiting(("2026-07-02 09:30:00", "3.00", "CNY"), ("2026-07-02 09:40:00", "3.00", "CNY"))]
    cases = {on: make_case(f"SYN kept {on}") for on in (False, True)}
    for on, cid in cases.items():
        imported(client, cid, content, "base.csv")
        client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
        ids = [row["id"] for row in database.q_raw("select id from flows where case_id=? and payee_account=?", [cid, A])]
        client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": ids, "direction": "target", "x": 3}).raise_for_status()
    base, seen = state(client, database, cases[True]), set()
    for number, change in enumerate(changes):
        batches = {}
        for on, cid in cases.items():
            with narrow(on):
                # The full pass decides every step again, longer than a small import is given elsewhere.
                job = complete(client, cid, preview(client, cid, change, f"x{number}.csv"), timeout=90)
                assert job["stage"] == "done", job
                batches[on] = job["result"]["batch_id"]
            settled(client, cid)
        during = state(client, database, cases[True])
        assert during == state(client, database, cases[False])
        seen.add(during != base)
        for on, cid in cases.items():
            with narrow(on):
                client.delete(f"/api/batches/{batches[on]}", params={"case_id": cid}).raise_for_status()
            settled(client, cid)
        assert state(client, database, cases[True]) == state(client, database, cases[False]) == base
    assert True in seen


def test_steps_decided_together_answer_as_each_does_from_the_views(client, make_case, monkeypatch):
    """One round copies an account's records once, keeps the copies of the last few and leaves none behind."""
    cid = make_case("SYN one reading")
    _start(client, cid)
    for index, own in enumerate((B, C, D)):
        imported(client, cid, statement(own, ("2026-05-19 09:00:00", A, "出" if own != D else "进", "100.00"),
                                        ("2026-05-19 11:00:00", E, "进", "30.00"), ("2026-05-19 11:30:00", A, "出", "30.00")), f"{index}.csv")
    # A table with no own column, whose records are nobody's own ledger.
    imported(client, cid, f"交易时间,付款账号,收款账号,交易金额\n2026-05-19 11:10:00,{E},{C},5.00\n".encode(), "two.csv")
    anchors = db.q("select * from effective_flows where case_id=? and trade_time is not null order by payee_account,id", [cid])
    steps = [(row[side], row, direction) for row in [*anchors, *anchors[:3]]
             for side, direction in (("payee_account", "target"), ("payer_account", "source"))]
    assert len({account for account, _, _ in steps}) > 2

    def answers():
        return [(ledger_navigation.proven(cid, account, dict(row), direction),
                 ledger_navigation.neighbors(cid, account, dict(row), direction, 3)) for account, row, direction in steps]
    with monkeypatch.context() as patch:
        patch.setattr(ledger_navigation, "_flows", lambda case_id, account, view="effective_flows", ids=(): view)
        expected = answers()
    assert len({decision["rule"] for decision, _ in expected}) > 1
    monkeypatch.setattr(ledger_navigation, "_TABLES_KEPT", 2)
    held = "select table_name from duckdb_tables() where temporary and table_name like 'trace_read_%'"
    with ledger_navigation.one_reading():
        assert answers() == expected
        assert len(db.q_raw(held)) == 2
    assert not db.q_raw(held)
    # The same inside a transaction, where a dropped copy keeps its memory.
    with db.transaction(), ledger_navigation.one_reading():
        assert answers() == expected
    assert not db.q_raw(held)
    # An account with more records than there is room for is read from the view, and one that fits is still copied.
    sizes = sorted(row["n"] for row in db.q_raw("""select count(*) n from (select id,unnest(list_distinct([payer_account,payee_account])) a
        from effective_flows where case_id=?) where a<>'' group by a""", [cid]))
    assert sizes[0] < sizes[-1]
    for room, copied in ((0, False), (sizes[0], True)):
        with monkeypatch.context() as patch:
            patch.setattr(ledger_navigation, "_copy_room", lambda: room)
            made, drop = [], ledger_navigation._drop
            patch.setattr(ledger_navigation, "_drop", lambda name: (made.append(db.q_raw(f"select count(*) n from {name}")[0]["n"]), drop(name)))
            with db.transaction(), ledger_navigation.one_reading():
                assert answers() == expected
                assert bool(db.q_raw(held)) is copied
            # None is made too large and dropped again: in a transaction it would keep its memory.
            assert bool(made) is copied and all(size <= room for size in made)
        assert not db.q_raw(held)


def test_the_room_for_copies_is_what_the_engine_still_holds_free(client, make_case, monkeypatch):
    """Measured, not counted: a copy dropped inside a transaction gives its memory back only at the end."""
    monkeypatch.setattr(ledger_navigation, "_COPY_BYTES", 1)
    make_case("SYN room")
    with db.read_lock(), db.transaction():
        before = ledger_navigation._copy_room()
        assert 0 < before <= db.memory_bytes(db._limit_text(db.con())) // 8
        db.con().execute("create temp table syn_room as select range id, repeat('x', 200) || range text from range(20000)")
        assert before - ledger_navigation._copy_room() > 20000 * 200
        db.con().execute("drop table temp.syn_room")
        assert before - ledger_navigation._copy_room() > 20000 * 200


@pytest.mark.parametrize("count", [6, 8, 40])
@pytest.mark.parametrize("missing", [False, True])
def test_many_credits_of_one_second_are_read_by_their_balances(client, make_case, count, missing):
    """100.00 in at 09:00, then ``count`` credits of one second listed backwards, then a debit at 11:00."""
    balance, ties = 199, []
    for amount in range(1, count + 1):
        balance += amount
        ties.append(("10:00:00", C, "进", f"{amount}.00", f"{balance}.00"))
    if missing:
        ties.pop(2)
    cid = make_case("SYN many of one second")
    anchor = _start(client, cid, [("08:00:00", E, "出", "1.00", "99.00"), ("09:00:00", B, "进", "100.00", "199.00"),
                                  *ties[::-1], ("11:00:00", D, "出", "120.00", f"{balance - 120}.00"),
                                  ("12:00:00", E, "出", "1.00", f"{balance - 121}.00")])
    trace(client, cid, anchor)
    assert _step(client, cid, anchor)["rule"] == ("window_empty" if missing else "retained_until")


@pytest.mark.usefixtures("read_from")
@pytest.mark.parametrize("rows,clock", [
    ([("00:00:10", E, "出", "1.00", "0.00"), ("00:00:30", B, "进", "100.00", "100.00"), ("10:00:00", D, "出", "100.00", "0.00")],
     "2026-05-18 23:59:30"),
    ([("22:00:00", E, "出", "1.00", "0.00"), ("23:57:00", B, "进", "100.00", "100.00"), ("23:59:00", D, "出", "100.00", "0.00"),
      ("23:59:30", C, "进", "1.00", "1.00")],
     "2026-05-20 00:00:30")], ids=["day_before", "day_after"])
def test_a_move_that_states_no_way_across_midnight_reaches_the_step(client, make_case, rows, clock):
    cid = make_case("SYN own move, no way, midnight")
    anchor = _start(client, cid, rows)
    trace(client, cid, anchor)
    assert len(graph(client, cid)["tracked_ids"]) == 2
    batch = imported(client, cid, _no_way(clock, "100.00"), "ends.csv")
    canvas = graph(client, cid)
    assert canvas["tracked_ids"] == [int(anchor)] and [item["reason"] for item in canvas["trace_pending"]] == ["order_unknown"]
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    canvas = graph(client, cid)
    assert len(canvas["tracked_ids"]) == 2 and canvas["trace_pending"] == []


@pytest.mark.parametrize("rows, last, rule, destination", [
    # The other credit of 09:00 came after it: all of it is still there at the next debit.
    ([("09:00:00", C, "进", "50.00", "249.00"), ("09:00:00", B, "进", "100.00", "199.00"),
      ("11:00:00", D, "出", "100.00", "149.00")], 149, "retained_until", None),
    # It came last: the debits up to the next credit are read for it. Older money may have paid
    # them, and the file lists the second the other way round: the share is left to the reading of the originals.
    ([("09:00:00", B, "进", "100.00", "249.00"), ("09:00:00", C, "进", "50.00", "149.00"),
      ("11:00:00", D, "出", "100.00", "149.00")], 149, "equal_sum_alone", D),
    # So may the other credit's money, of the same amount, have paid it.
    ([("09:00:00", B, "进", "100.00", "299.00"), ("09:00:00", C, "进", "100.00", "199.00"),
      ("11:00:00", D, "出", "100.00", "199.00")], 199, "reverse_ambiguous", None),
    # The debit left before the credit of its second, whichever the file lists first.
    ([("09:00:00", B, "进", "100.00", "199.00"), ("10:00:00", C, "进", "50.00", "149.00"),
      ("10:00:00", D, "出", "100.00", "99.00")], 149, "equal_sum_alone", D),
    # It left after it: nothing was paid before the next credit.
    ([("09:00:00", B, "进", "100.00", "199.00"), ("10:00:00", D, "出", "100.00", "149.00"),
      ("10:00:00", C, "进", "50.00", "249.00")], 149, "retained_until", None),
    # Two debits of that second, one on either side of the credit.
    ([("09:00:00", B, "进", "100.00", "199.00"), ("10:00:00", E, "出", "30.00", "119.00"),
      ("10:00:00", C, "进", "50.00", "149.00"), ("10:00:00", D, "出", "100.00", "99.00")], 119, "equal_sum_alone", D),
    # Between two credits of that second.
    ([("09:00:00", B, "进", "100.00", "199.00"), ("10:00:00", C, "进", "50.00", "169.00"),
      ("10:00:00", D, "出", "100.00", "119.00"), ("10:00:00", C, "进", "20.00", "219.00")], 169, "retained_until", None),
])
@pytest.mark.parametrize("missing", [False, True])
def test_records_of_one_second_are_placed_by_their_balances(client, make_case, rows, last, rule, destination, missing):
    """Without a record between the last of them and the next, the ledger is open and its balances place nothing."""
    cid = make_case("SYN placed by balances")
    shut = last - 6 if missing else last - 1
    if missing:
        rows = [(*row[:4], f"{float(row[4]) - 5:.2f}") if row[0] == rows[-1][0] else row for row in rows]
    anchor = _start(client, cid, [("08:00:00", E, "出", "1.00", "99.00"), *rows, ("12:00:00", E, "出", "1.00", f"{shut}.00")])
    row = db.q("select *,cast(trade_time as varchar) _precise_time from effective_flows where case_id=? and id=?", [cid, int(anchor)])[0]
    decision = ledger_navigation.proven(cid, A, tracing._anchor(row), "target")
    assert decision["rule"] == ("order_unknown" if missing else rule)
    assert decision["rows"] == []
    if destination and not missing:
        assert destination in [found["payee_account"] for found in decision["candidates"]]


def _dated_book(*rows):
    lines = statement(A, *(row[:4] for row in rows)).decode().splitlines()
    return "".join(f"{line},{value}\n" for line, value in zip(lines, ["余额", *(row[4] for row in rows)], strict=True)).encode()


@pytest.mark.parametrize("ties", ["debit", "credit"])
def test_what_places_records_of_one_second_is_followed(client, make_case, ties):
    """Drawn once the balances close (at the next credit, with a later day's record), taken back while waiting rows
    could hide from them."""
    cid = make_case("SYN placed and followed")
    rows = [("2026-05-19 08:00:00", E, "出", "1.00", "0.00" if ties == "debit" else "99.00")]
    rows += ([("2026-05-19 09:00:00", B, "进", "100.00", "100.00"), ("2026-05-19 10:00:00", C, "进", "50.00", "50.00"),
              ("2026-05-19 10:00:00", D, "出", "100.00", "0.00")] if ties == "debit" else
             [("2026-05-19 09:00:00", B, "进", "100.00", "249.00"), ("2026-05-19 09:00:00", C, "进", "50.00", "149.00"),
              ("2026-05-19 10:00:00", D, "出", "100.00", "149.00")])
    imported(client, cid, _dated_book(*rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    found = rows_by(client, cid)
    anchor, paid = int(found[B, A, "100.00"]), int(found[A, D, "100.00"])
    trace(client, cid, anchor)

    def shown():
        settled(client, cid)
        state = graph(client, cid)
        return set(state["tracked_ids"]), [dot["reason"] for dot in state["trace_pending"]]
    # With older money there the payment is a range: no dot, and not drawn.
    open_, drawn = ({anchor}, ["order_unknown"]), ({anchor, paid} if ties == "debit" else {anchor}, [])
    # The file lists the two credits the other way round: their order is read from the whole ledger, once a record follows.
    first = open_ if ties == "debit" else ({anchor}, ["equal_sum_alone"])
    assert shown() == first
    later = imported(client, cid, _dated_book(("2026-06-25 12:00:00", E, *(("出", "1.00", "49.00") if ties == "debit" else
                                                                         ("进", "1.00", "150.00")))), "b.csv")
    assert shown() == drawn
    waiting = imported(client, cid, _waiting(("2026-05-19 09:00:00", "3.00", "CNY"), ("2026-05-19 09:00:00", "3.00", "CNY")), "w.csv")
    assert shown() == open_
    for batch, expected in ((waiting, drawn), (later, first)):
        client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
        assert shown() == expected


def test_another_ledger_is_read_up_to_the_credit_after_the_payments(client, make_case, monkeypatch, model_path):  # noqa: F811
    """A credit of the inflow's own second that came first ends no window: a rival after the payments still counts."""
    from app.services.decisions import trace_route
    monkeypatch.setattr(trace_route, "MODEL_PATH", False)
    cid = make_case("SYN rival after the payments")
    anchor = _start(client, cid, [("08:00:00", E, "进", "10.00", "10.00"), ("09:00:00", C, "进", "50.00", "60.00"),
                                  ("09:00:00", B, "进", "100.00", "160.00"), ("10:00:00", C, "出", "20.00", "140.00"),
                                  ("11:00:00", D, "出", "30.00", "110.00"), ("12:00:00", E, "进", "5.00", "115.00")])
    trace(client, cid, anchor)

    def bounds():
        step = _step(client, cid, anchor)
        assert bool(graph(client, cid)["trace_pending"]) == ("proof" not in step)
        return (step["proof"]["lower"], step["proof"]["upper"]) if "proof" in step else None
    assert bounds() == ("0.00", "50.00")
    other = imported(client, cid, statement(E, ("2026-05-19 11:30:00", A, "进", "2.00")), "other.csv")["result"]
    assert bounds() is None
    client.delete(f"/api/batches/{other['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert bounds() == ("0.00", "50.00")


@pytest.mark.parametrize("clock,hidden", [("07:30:00", False), ("08:30:00", True), ("11:00:00", True), ("12:30:00", False)])
@pytest.mark.parametrize("ties", ["debit", "credit"])
def test_a_move_that_states_no_way_places_nothing_beside_it(client, make_case, ties, clock, hidden):
    """Between the records alone at their time whose balances pin the order, it leaves that order open, in the money's
    own window or not; when it goes, the step stands again."""
    # Of the credits, the payment alone at 10:00 pins the order: what comes later says nothing of it.
    hidden = hidden and (ties, clock) != ("credit", "11:00:00")
    cid = make_case("SYN no way beside one second")
    rows = ([("08:00:00", E, "出", "1.00", "0.00"), ("09:00:00", B, "进", "100.00", "100.00"), ("10:00:00", C, "进", "50.00", "50.00"),
             ("10:00:00", D, "出", "100.00", "0.00"), ("12:00:00", E, "出", "1.00", "49.00")]
            if ties == "debit" else
            [("08:00:00", E, "出", "1.00", "99.00"), ("09:00:00", B, "进", "100.00", "249.00"), ("09:00:00", C, "进", "50.00", "149.00"),
             ("10:00:00", D, "出", "100.00", "149.00"), ("12:00:00", E, "进", "1.00", "150.00")])
    anchor = _start(client, cid, rows)
    trace(client, cid, anchor)
    # Beside C's money of the same second the payment is a range: no dot, and not drawn.
    paid = {int(anchor), int(rows_by(client, cid)[A, D, "100.00"])} if ties == "debit" else {int(anchor)}

    def shown():
        settled(client, cid)
        state = graph(client, cid)
        return set(state["tracked_ids"]), [dot["reason"] for dot in state["trace_pending"]]
    assert shown() == (paid, [])
    batch = imported(client, cid, _no_way(f"2026-05-19 {clock}"), "ends.csv")
    # After the payment and before the next balance, the range cannot be read past it. With no later receipt nothing ends
    # the window, and a move that may have taken money out stands in it: the balances are not asked, and it stays open.
    unread = (ties, clock) in (("credit", "11:00:00"), ("debit", "12:30:00"))
    assert shown() == (({int(anchor)}, ["order_unknown"]) if hidden else ({int(anchor)}, ["equal_sum_alone"]) if unread else (paid, []))
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert shown() == (paid, [])


@pytest.mark.parametrize("far,hidden", [("2026-05-20 09:30:00", True), ("2026-05-27 09:30:00", True), ("2026-06-08 09:30:00", False)])
def test_waiting_rows_are_read_up_to_the_records_that_pin_the_order(client, make_case, far, hidden):
    """D left before C came in, unless 100.00 and 50.00 nobody posted moved among them and 50.00 left before the next record."""
    cid = make_case("SYN waiting beyond the second")
    imported(client, cid, _dated_book(
        ("2026-05-19 08:00:00", E, "出", "1.00", "0.00"), ("2026-05-19 09:00:00", B, "进", "100.00", "100.00"),
        ("2026-05-19 10:00:00", D, "出", "100.00", "0.00"), ("2026-05-19 10:00:00", C, "进", "50.00", "50.00"),
        ("2026-05-29 12:00:00", E, "出", "1.00", "49.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    found = rows_by(client, cid)
    anchor, paid = int(found[B, A, "100.00"]), int(found[A, D, "100.00"])
    trace(client, cid, anchor)
    assert set(graph(client, cid)["tracked_ids"]) == {anchor, paid}
    imported(client, cid, _waiting(("2026-05-19 09:30:00", "100.00", "CNY"), ("2026-05-19 10:00:00", "50.00", "CNY"), (far, "50.00", "CNY")), "w.csv")
    settled(client, cid)
    state = graph(client, cid)
    assert set(state["tracked_ids"]) == ({anchor} if hidden else {anchor, paid})
    assert [dot["reason"] for dot in state["trace_pending"]] == (["order_unknown"] if hidden else [])


@pytest.mark.parametrize("waiting,inside", [(("2026-05-25 09:30:00", "2026-05-26 09:30:00"), True), (("2026-05-25 09:30:00",), False),
                                            (("2026-05-25 09:30:00", "2026-08-01 09:30:00"), False)], ids=["both", "one alone", "one far away"])
def test_waiting_rows_before_the_credit_after_the_payments_are_inside_the_window(client, make_case, monkeypatch, model_path, waiting, inside):  # noqa: F811
    """Only two that undo each other could hide from balances that follow one another."""
    from app.services.decisions import trace_route
    monkeypatch.setattr(trace_route, "MODEL_PATH", False)
    cid = make_case("SYN waiting inside the window")
    imported(client, cid, _dated_book(
        ("2026-05-18 08:00:00", E, "进", "10.00", "10.00"), ("2026-05-19 09:00:00", C, "进", "50.00", "60.00"),
        ("2026-05-19 09:00:00", B, "进", "100.00", "160.00"), ("2026-05-19 10:00:00", C, "出", "20.00", "140.00"),
        ("2026-05-27 11:00:00", D, "出", "30.00", "110.00"), ("2026-06-05 12:00:00", E, "进", "5.00", "115.00"),
        *((clock, E, "?", "40.00", "") for clock in waiting)), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    trace(client, cid, anchor)
    assert ("proof" in _step(client, cid, anchor)) == (not inside)
    assert [dot["reason"] for dot in graph(client, cid)["trace_pending"]] == (["no_exact_amount"] if inside else [])


# Books printed partly to the minute, and the file whose coming and going decides the step of B's 100.00 otherwise.
_MIXED = {
    "a credit of the inflow's minute came first": ([
        [("2026-05-18 08:00", E, "出", "1.00", "99.00"), ("2026-05-19 10:00", B, "进", "100.00", "249.00"),
         ("2026-05-20 10:00", E, "出", "7.00", "242.00"), ("2026-05-21 10:00", D, "出", "100.00", "142.00")],
        [("2026-05-19 10:00:30", C, "进", "50.00", "149.00")]], [("2026-05-26 10:00", E, "出", "100.00", "42.00")]),
    "the record after the next credit's minute": ([
        [("2026-05-18 08:00:01", E, "出", "1.00", "99.00"), ("2026-05-19 10:00:01", B, "进", "100.00", "199.00"),
         ("2026-05-19 12:00:01", E, "出", "7.00", "192.00"), ("2026-05-20 10:00:20", D, "出", "100.00", "92.00")],
        [("2026-05-20 10:00", C, "进", "50.00", "142.00")]], [("2026-05-28 10:00:01", E, "出", "1.00", "141.00")]),
    "the record before the inflow's minute": ([
        [("2026-05-19 10:00:10", E, "出", "7.00", "142.00"), ("2026-05-19 10:00:30", B, "进", "100.00", "242.00"),
         ("2026-05-19 11:00:01", D, "出", "100.00", "142.00"), ("2026-05-19 12:00:01", E, "出", "1.00", "141.00")],
        [("2026-05-19 10:00", C, "进", "50.00", "149.00")]], [("2026-05-17 09:00:01", E, "出", "1.00", "99.00")]),
}


@pytest.mark.parametrize("files,change", _MIXED.values(), ids=_MIXED)
def test_narrow_re_decision_reaches_all_that_places_records_of_one_minute(client, database, make_case, files, change):
    from test_rederive_equivalence import narrow, state
    seen = {}
    for on in (False, True):
        cid, states = make_case(f"SYN one minute {on}"), []
        with narrow(on):
            for number, rows in enumerate(files):
                imported(client, cid, _dated_book(*rows), f"{number}.csv")
            client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
            trace(client, cid, rows_by(client, cid)[B, A, "100.00"])
            for _ in range(2):
                states.append(state(client, database, cid))
                batch = imported(client, cid, _dated_book(*change), "change.csv")["result"]["batch_id"]
                settled(client, cid)
                states.append(state(client, database, cid))
                client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
                settled(client, cid)
        assert states[0] == states[2] and states[1] == states[3] and states[0] != states[1]
        seen[on] = states
    assert seen[True] == seen[False]


@pytest.mark.parametrize("seed", range(4))
def test_narrow_re_decision_equals_the_full_one_where_balances_place_the_records(client, database, make_case, seed):
    """Random books with balances, crowded into a few minutes, one file to the minute and one to the second."""
    import random
    from test_rederive_equivalence import narrow, state
    rng, balance, rows = random.Random(seed), 500, []
    for day in range(1, 5):
        for minute in sorted(rng.choices(range(4), k=6)):
            side, amount = rng.choice(["进", "进", "出"]), rng.choice([100, 50, 30, 20])
            balance += amount if side == "进" else -amount
            rows.append((f"2026-07-{day:02d} 10:{minute:02d}:{rng.randrange(60):02d}", rng.choice([B, C] if side == "进" else [D, E]),
                         side, f"{amount}.00", f"{balance}.00"))
    parts = [[], [], []]
    for row in rows:
        part = rng.randrange(3)
        parts[part].append(row if part else (row[0][:16], *row[1:]))
    contents = [_dated_book(*rng.sample(part, len(part))) for part in parts if part]
    seen = {}
    for on in (False, True):
        cid, seen[on] = make_case(f"SYN placed {seed} {on}"), []
        with narrow(on):
            batches = [imported(client, cid, raw, f"{number}.csv")["result"]["batch_id"] for number, raw in enumerate(contents)]
            client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
            ids = [row["id"] for row in database.q_raw("select id from flows where case_id=? and payee_account=? order by trade_time,id", [cid, A])]
            client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": ids, "direction": "target", "x": 3}).raise_for_status()
            seen[on].append(state(client, database, cid))
            for number, raw in enumerate(contents):
                client.delete(f"/api/batches/{batches[number]}", params={"case_id": cid}).raise_for_status()
                settled(client, cid)
                seen[on].append(state(client, database, cid))
                imported(client, cid, raw, f"{number}.csv")
                settled(client, cid)
                seen[on].append(state(client, database, cid))
    assert seen[True] == seen[False]


@pytest.mark.parametrize("tie", ["next", "own"])
@pytest.mark.parametrize("listed_first", ["payment", "credit"])
@pytest.mark.parametrize("marked", ["before", "after"])
def test_the_automatic_step_does_not_depend_on_which_record_of_one_second_a_file_lists_first(client, make_case, monkeypatch, tie, listed_first, marked):
    """The order is asked for by itself: as before v38, an equal amount is enough to draw."""
    cid = make_case("SYN automatic one second")

    def mark():
        for account in (A, D):
            client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
        settled(client, cid)
    with drawn_by_amount(monkeypatch):
        if marked == "before":
            imported(client, cid, _dated_book(("2026-01-02 08:00:00", E, "进", "100.00", "100.00")), "0.csv")
            imported(client, cid, statement(D, ("2026-01-02 08:00:00", E, "进", "7.00")), "d.csv")
            mark()
        if tie == "next":
            pair = [("2026-05-19 10:00:00", D, "出", "100.00", "99.00"), ("2026-05-19 10:00:00", C, "进", "50.00", "149.00")]
            rows = [("2026-05-19 09:00:00", B, "进", "100.00", "199.00"), *(pair if listed_first == "payment" else pair[::-1])]
        else:
            pair = [("2026-05-19 09:00:00", B, "进", "100.00", "249.00"), ("2026-05-19 09:00:00", C, "进", "50.00", "149.00")]
            rows = [*(pair if listed_first == "payment" else pair[::-1]), ("2026-05-19 10:00:00", D, "出", "100.00", "149.00")]
        imported(client, cid, _dated_book(("2026-05-19 08:00:00", E, "出", "1.00", "99.00"), *rows,
                                          ("2026-05-19 12:00:00", E, "出", "1.00", "148.00")), "a.csv")
        if marked == "after":
            mark()
        settled(client, cid)
        found = rows_by(client, cid)
        assert set(graph(client, cid)["tracked_ids"]) == {int(found[B, A, "100.00"]), int(found[A, D, "100.00"])}


@pytest.mark.parametrize("early,hidden", [("2026-05-14 09:00:00", True), ("2026-05-01 09:00:00", False)])
def test_a_record_that_states_only_its_day_pins_no_order(client, make_case, early, hidden):
    """The record of 05-19 may have come between the two credits: what pins them is the one of 05-10."""
    cid = make_case("SYN a day before the second")
    imported(client, cid, _dated_book(
        ("2026-05-10 08:00:01", E, "出", "1.00", "100.00"), ("2026-05-19", E, "出", "1.00", "99.00"),
        ("2026-05-19 09:00:01", C, "进", "50.00", "149.00"), ("2026-05-19 09:00:01", B, "进", "100.00", "249.00"),
        ("2026-05-20 10:00:01", D, "出", "100.00", "149.00"), ("2026-05-21 10:00:01", E, "进", "1.00", "150.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    found = rows_by(client, cid)
    anchor = int(found[B, A, "100.00"])
    trace(client, cid, anchor)
    # Placed behind C's, B's money is one of several that may have paid D: a range, no dot and no line.
    assert set(graph(client, cid)["tracked_ids"]) == {anchor} and not graph(client, cid)["trace_pending"]
    imported(client, cid, _waiting((early, "49.00", "CNY"), ("2026-05-19 09:00:01", "149.00", "CNY"),
                                   ("2026-05-19 09:00:01", "100.00", "CNY")), "w.csv")
    settled(client, cid)
    # Without the 49.00 the other two bring no sum back to nothing.
    assert set(graph(client, cid)["tracked_ids"]) == {anchor}
    assert [dot["reason"] for dot in graph(client, cid)["trace_pending"]] == (["order_unknown"] if hidden else [])


@pytest.mark.parametrize("marked", [(A, D), (D, A)], ids=["payer first", "payee first"])
def test_the_automatic_step_of_an_inflow_that_states_only_its_day_is_registered_either_way(client, make_case, monkeypatch, marked):
    """The registering is asked for by itself: as before v38, an equal amount is enough to draw."""
    cid = make_case("SYN automatic day")
    imported(client, cid, _dated_book(
        ("2026-05-10 08:00:01", E, "出", "1.00", "99.00"), ("2026-05-19 09:00:01", C, "进", "50.00", "149.00"),
        ("2026-05-19", B, "进", "100.00", "249.00"), ("2026-05-20 10:00:01", D, "出", "100.00", "149.00"),
        ("2026-05-21 10:00:01", E, "出", "1.00", "148.00")), "a.csv")
    with drawn_by_amount(monkeypatch):
        for account in marked:
            client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
        settled(client, cid)
        found = rows_by(client, cid)
        assert set(graph(client, cid)["tracked_ids"]) == {int(found[B, A, "100.00"]), int(found[A, D, "100.00"])}


@pytest.mark.parametrize("tied", [False, True])
def test_a_far_record_reaches_only_the_steps_whose_window_holds_records_of_one_time(client, make_case, monkeypatch, tied):
    cid = make_case("SYN far record")
    imported(client, cid, _dated_book(
        ("2026-05-10 08:00:01", E, "出", "1.00", "99.00"), ("2026-05-11 09:00:01" if tied else "2026-05-11 08:00:01", C, "进", "50.00", "149.00"),
        ("2026-05-11 09:00:01", B, "进", "100.00", "249.00"), ("2026-05-12 10:00:01", D, "出", "100.00", "149.00"),
        ("2026-05-13 09:00:01", C, "进", "50.00", "199.00"), ("2026-05-14 10:00:01", E, "出", "1.00", "198.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    # By the amount, as before v38: beside older money the step is a range, which is read up to the next record.
    with drawn_by_amount(monkeypatch):
        trace(client, cid, rows_by(client, cid)[B, A, "100.00"])
        decided, working = [], tracing.decide
        monkeypatch.setattr(tracing, "decide", lambda *args, **kwargs: decided.append(1) or working(*args, **kwargs))
        imported(client, cid, _dated_book(("2026-08-14 10:00:01", E, "出", "3.00", "195.00")), "far.csv")
        settled(client, cid)
        assert bool(decided) == tied


def _undone(raw):
    """The negative payment states that it undoes the one before it."""
    return "".join(line.replace("转账", "冲正") if ",-100.00," in line else line for line in raw.decode().splitlines(keepends=True)).encode()


@pytest.mark.parametrize("day,hidden", [("2026-05-19", True), ("2026-05-02", False)])
def test_a_payment_undone_since_may_hide_which_of_one_second_came_first(client, make_case, day, hidden):
    """C's 100.00 left and came back around 10:00, when E's came in before D's left: by the balances D's left first,
    and with the 50.00 before it would be all of B's money."""
    cid = make_case("SYN undone around the second")
    imported(client, cid, _dated_book(
        ("2026-05-19 08:00:00", E, "出", "1.00", "0.00"), ("2026-05-19 09:00:00", B, "进", "150.00", "150.00"),
        ("2026-05-19 09:10:00", D, "出", "50.00", "100.00"), ("2026-05-19 10:00:00", E, "进", "100.00", "100.00"),
        ("2026-05-19 10:00:00", D, "出", "100.00", "0.00"), ("2026-05-19 12:00:00", E, "出", "1.00", "99.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    found = rows_by(client, cid)
    anchor, paid = int(found[B, A, "150.00"]), {int(found[A, D, "50.00"]), int(found[A, D, "100.00"])}
    trace(client, cid, anchor)

    def shown():
        settled(client, cid)
        state = graph(client, cid)
        return set(state["tracked_ids"]), [dot["reason"] for dot in state["trace_pending"]]
    drawn = {anchor, *paid}, []
    assert shown() == drawn
    pair = imported(client, cid, _undone(_dated_book(
        ("2026-04-01 08:00:00", E, "进", "7.00", "199.00"), (f"{day} 09:30:00", C, "出", "100.00", "99.00"),
        (f"{day} 10:30:00", C, "出", "-100.00", "199.00"))), "pair.csv")["result"]
    assert db.q_raw("select count(*) n from import_records where case_id=? and reason_code='reversal_pair'", [cid])[0]["n"] == 2
    assert shown() == (({anchor}, ["order_unknown"]) if hidden else drawn)
    client.delete(f"/api/batches/{pair['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert shown() == drawn


@pytest.mark.parametrize("tied", [True, False])
@pytest.mark.parametrize("heading", ["时区", "备用"])
def test_a_zone_written_apart_leaves_what_came_after_open(client, make_case, tied, heading):
    """The second file's times are of +05:50: D was paid at 10:30 of the first one's, right after B's money came."""
    cid = make_case("SYN zone apart")

    def book(zone, *rows):
        lines = _dated_book(*(("2026-05-19 " + row[0], *row[1:]) for row in rows)).decode().splitlines()
        return "".join(f"{line},{zone if index else heading}\n" for index, line in enumerate(lines)).encode()
    imported(client, cid, book("+08:00", ("07:00:00", E, "出", "1.00", "99.00"), ("08:00:00", E, "进", "150.00", "249.00"),
                               ("09:00:00", E, "出", "150.00", "99.00"), ("10:00:00" if tied else "09:50:00", C, "进", "50.00", "149.00"),
                               ("10:00:00", B, "进", "100.00", "249.00"), ("12:00:00", C, "出", "100.00", "149.00"),
                               ("13:00:00", E, "出", "1.00", "148.00")), "a.csv")
    imported(client, cid, book("+05:50", ("08:20:00", D, "出", "100.00", "149.00"), ("08:30:00", E, "进", "60.00", "209.00"),
                               ("08:40:00", E, "进", "40.00", "249.00")), "b.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = int(rows_by(client, cid)[B, A, "100.00"])
    row = db.q("select *,cast(trade_time as varchar) _precise_time from effective_flows where case_id=? and id=?", [cid, anchor])[0]
    decision = ledger_navigation.proven(cid, A, tracing._anchor(row), "target")
    assert decision["rule"] == ("order_unknown" if heading == "时区" else "balance_share")
    if heading != "时区":
        assert [found["payee_account"] for found in decision["candidates"]] == [C, E]


def test_a_file_with_a_zone_apart_decides_the_steps_of_the_ledger_again(client, make_case):
    cid = make_case("SYN zone apart comes later")
    anchor = _start(client, cid, [("08:00:00", E, "出", "1.00", "0.00"), ("09:00:00", B, "进", "100.00", "100.00"),
                                  ("10:00:00", D, "出", "100.00", "0.00")])
    paid = int(rows_by(client, cid)[A, D, "100.00"])
    trace(client, cid, anchor)
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), paid}
    lines = _dated_book(("2026-01-05 08:00:00", E, "进", "3.00", "3.00")).decode().splitlines()
    far = imported(client, cid, f"{lines[0]},时区\n{lines[1]},+05:50\n".encode(), "far.csv")["result"]
    settled(client, cid)
    assert [dot["reason"] for dot in graph(client, cid)["trace_pending"]] == ["order_unknown"]
    client.delete(f"/api/batches/{far['batch_id']}", params={"case_id": cid}).raise_for_status()
    settled(client, cid)
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), paid} and not graph(client, cid)["trace_pending"]


def _zone_apart(raw, zone):
    return "".join(f"{line},{zone if index else '时区'}\n" for index, line in enumerate(raw.decode().splitlines())).encode()


_PLAIN = [("2026-05-19 07:00:00", E, "出", "1.00", "0.00"), ("2026-05-19 10:00:00", B, "进", "100.00", "100.00"),
          ("2026-05-19 12:00:00", C, "出", "100.00", "0.00"), ("2026-05-19 13:00:00", E, "进", "1.00", "1.00")]


@pytest.mark.parametrize("zone", [False, True])
def test_another_ledger_with_a_zone_apart_bars_or_starts_no_step(client, make_case, zone):
    """D's ledger, of +05:50, received from A inside the window; B's paid A, who keeps no ledger, after A paid D."""
    wrap = (lambda raw: _zone_apart(raw, "+05:50")) if zone else (lambda raw: raw)
    barred, started = make_case("SYN zone apart bars"), make_case("SYN zone apart starts")
    imported(client, barred, _dated_book(*_PLAIN), "a.csv")
    imported(client, barred, wrap(statement(D, ("2026-05-19 08:20:00", A, "进", "55.00"))), "d.csv")
    imported(client, started, wrap(statement(B, ("2026-05-19 08:20:00", A, "出", "100.00"))), "b.csv")
    rows = [("2026-05-18 08:00:00", A, E, "3.00"), ("2026-05-19 09:00:00", A, D, "100.00"), ("2026-05-20 09:00:00", E, A, "7.00")]
    imported(client, started, ("交易时间,付款账号,收款账号,交易金额,币种\n" + "".join(f"{at},{out},{into},{much},CNY\n" for at, out, into, much in rows)).encode(), "two.csv")
    for cid in (barred, started):
        client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
        rule = trace(client, cid, int(rows_by(client, cid)[B, A, "100.00"]))["decision"]["rule"]
        # A keeps no ledger in the second case: no balance shows what paid D.
        assert rule == ("order_unknown" if zone else "exact_amount" if cid == barred else "equal_sum_alone")


def test_an_archive_with_something_else_in_it_is_traced(client, make_case):
    import io
    import zipfile
    cid, data = make_case("SYN attachment"), io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("a.csv", _dated_book(*_PLAIN))
        archive.writestr("letter.bin", b"\x00\x01synthetic")
    imported(client, cid, data.getvalue(), "a.zip")
    [row] = db.q("select id,self_account from effective_flows where case_id=? and payee_account=self_account and amount=100", [cid])
    client.post("/api/main-accounts", json={"case_id": cid, "account": row["self_account"]}).raise_for_status()
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [row["id"]], "direction": "target", "x": 5})
    assert response.status_code == 200, response.text
    imported(client, cid, statement(D, ("2026-03-01 08:00:00", E, "进", "7.00")), "d.csv")
    settled(client, cid)
    assert not graph(client, cid)["trace_stale"] and len(graph(client, cid)["tracked_ids"]) == 2


@pytest.mark.parametrize("told", [False, True])
def test_a_direction_the_balances_gave_proves_no_ledger_whole(client, make_case, told):
    """C's 30.00 is marked out and written negative. Read by the balance as money in, it may as well have left while
    60.00 the file lacks came in; then not all of B's 100.00 was there until D was paid."""
    cid = make_case("SYN told by balances")
    imported(client, cid, _dated_book(
        ("2026-05-19 08:00:00", E, "出", "1.00", "99.00"), ("2026-05-19 09:00:00", B, "进", "100.00", "199.00"),
        ("2026-05-19 10:00:00", C, *(("出", "-30.00") if told else ("进", "30.00")), "229.00"), ("2026-05-19 11:00:00", D, "出", "77.00", "152.00"),
        ("2026-05-19 12:00:00", E, "出", "1.00", "151.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    from app import balance_chain
    ids = rows_by(client, cid)
    assert (int(ids[C, A, "30.00"]) in balance_chain.read_from_balances(cid)) == told
    rule = trace(client, cid, int(ids[B, A, "100.00"]))["decision"]["rule"]
    assert (rule == "retained_until") == (not told)


@pytest.mark.parametrize("told", [False, True])
def test_a_direction_the_balances_gave_neither_shares_nor_orders(client, make_case, monkeypatch, model_path, told):  # noqa: F811
    """The same of the shares of B's 100.00 in two payments, and of which came first of two receipts of one second."""
    from app import balance_chain
    from app.services.decisions import trace_route
    monkeypatch.setattr(trace_route, "MODEL_PATH", False)
    out = ("进", "-30.00") if told else ("出", "30.00")
    shared, ordered = make_case("SYN told shares"), make_case("SYN told order")
    imported(client, shared, _dated_book(
        ("2026-05-19 08:00:00", E, "进", "10.00", "10.00"), ("2026-05-19 09:00:00", B, "进", "100.00", "110.00"),
        ("2026-05-19 10:00:00", C, *out, "80.00"), ("2026-05-19 11:00:00", D, "出", "20.00", "60.00"),
        ("2026-05-19 12:00:00", E, "进", "5.00", "65.00")), "a.csv")
    imported(client, ordered, _dated_book(
        ("2026-05-19 07:00:00", E, "进", "9.00", "129.00"), ("2026-05-19 08:00:00", C, *out, "99.00"), ("2026-05-19 09:00:00", B, "进", "100.00", "249.00"),
        ("2026-05-19 09:00:00", C, "进", "50.00", "149.00"), ("2026-05-19 11:00:00", D, "出", "100.00", "149.00"),
        ("2026-05-19 12:00:00", E, "进", "5.00", "154.00")), "a.csv")
    for cid in (shared, ordered):
        client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
        ids = rows_by(client, cid)
        trace(client, cid, int(ids[B, A, "100.00"]))
        assert (int(ids[A, C, "30.00"]) in balance_chain.read_from_balances(cid)) == told
    assert ("proof" in _step(client, shared, rows_by(client, shared)[B, A, "100.00"])) == (not told)
    # Older money and C's may have paid D: placed, B's 100.00 is a range and no dot is left.
    assert [dot["reason"] for dot in graph(client, ordered)["trace_pending"]] == (["order_unknown"] if told else [])


@pytest.mark.parametrize("told", [False, True])
def test_the_card_gives_no_share_by_a_direction_the_balances_gave(client, make_case, told):
    from test_trace_review import review
    cid = make_case("SYN told card")
    imported(client, cid, _dated_book(
        ("2026-05-19 07:00:00", E, "进", "30.00", "30.00"), ("2026-05-19 08:00:00", E, "出", "30.00", "0.00"),
        ("2026-05-19 09:00:00", B, "进", "100.00", "100.00"), ("2026-05-19 10:00:00", C, *(("进", "-30.00") if told else ("出", "30.00")), "70.00"),
        ("2026-05-19 11:00:00", D, "出", "70.00", "0.00"), ("2026-05-19 12:00:00", E, "进", "5.00", "5.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    trace(client, cid, int(anchor))
    clues = [item["evidence"] for item in review(client, cid, anchor, x=5)["suggestions"]["targets"] if item["account"] == D]
    assert clues
    for clue in clues:
        assert (clue["conditional_group_share"] is None) == told and ("全部来自" in clue["judgment"]) == (not told)


@pytest.mark.parametrize("minus", ["", "-"])
def test_a_ledger_that_writes_every_payment_with_a_minus_states_its_ways(client, make_case, minus):
    cid = make_case("SYN minus is out")
    imported(client, cid, _dated_book(
        ("2026-05-19 08:00:00", E, "出", minus + "1.00", "99.00"), ("2026-05-19 09:00:00", B, "进", "100.00", "199.00"),
        ("2026-05-19 10:00:00", C, "进", "50.00", "249.00"), ("2026-05-19 11:00:00", D, "出", minus + "120.00", "129.00"),
        ("2026-05-19 12:00:00", E, "出", minus + "1.00", "128.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    assert trace(client, cid, int(rows_by(client, cid)[B, A, "100.00"]))["decision"]["rule"] == "retained_until"


def test_a_receipt_written_with_a_minus_among_such_payments_is_still_told_by_the_balances(client, make_case):
    from test_trace_review import review
    cid = make_case("SYN minus on a receipt")
    imported(client, cid, _dated_book(
        ("2026-05-19 07:00:00", E, "进", "30.00", "30.00"), ("2026-05-19 08:00:00", E, "出", "-30.00", "0.00"),
        ("2026-05-19 09:00:00", B, "进", "100.00", "100.00"), ("2026-05-19 10:00:00", C, "进", "-30.00", "70.00"),
        ("2026-05-19 11:00:00", D, "出", "-70.00", "0.00"), ("2026-05-19 12:00:00", E, "进", "5.00", "5.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    found = rows_by(client, cid)
    assert ledger_navigation._told(cid, A) == {int(found[A, C, "30.00"])}
    trace(client, cid, int(found[B, A, "100.00"]))
    clues = [item["evidence"] for item in review(client, cid, found[B, A, "100.00"], x=5)["suggestions"]["targets"] if item["account"] == D]
    assert clues and all(clue["conditional_group_share"] is None and "全部来自" not in clue["judgment"] for clue in clues)
    step = _step(client, cid, found[B, A, "100.00"])
    assert step["rule"] == "equal_sum_alone" and "proof" not in step


def test_a_direction_the_balances_gave_is_known_under_the_account_the_case_joins(client, make_case):
    """Two files write one account in two ways: which of its records were told is asked of the joined account."""
    from app import balance_chain
    cid = make_case("SYN told and joined")
    imported(client, cid, _dated_book(("2026-06-19 09:00:00", E, "进", "3.00", "8.00"), ("2026-06-19 10:00:00", E, "出", "1.00", "7.00"),
                                      ("2026-06-19 11:00:00", E, "出", "1.00", "6.00")), "plain.csv")
    apart = "-".join(A[at:at + 4] for at in range(0, len(A), 4))
    imported(client, cid, _dated_book(
        ("2026-05-19 07:00:00", E, "进", "30.00", "30.00"), ("2026-05-19 08:00:00", E, "出", "30.00", "0.00"),
        ("2026-05-19 09:00:00", B, "进", "100.00", "100.00"), ("2026-05-19 10:00:00", C, "进", "-30.00", "70.00"),
        ("2026-05-19 11:00:00", D, "出", "70.00", "0.00"), ("2026-05-19 12:00:00", E, "进", "5.00", "5.00")).replace(A.encode(), apart.encode()), "a.csv")
    packed = client.get(f"/api/cases/{cid}/export").content
    restored = client.post("/api/cases/import", files={"file": ("told.fundcase", packed)}).json()["case_id"]
    for case_id in (cid, restored):
        [account] = {row["self_account"] for row in db.q_raw("select self_account from effective_flows where case_id=?", [case_id])}
        assert len({row["self_account"] for row in db.q_raw("select self_account from flows where case_id=?", [case_id])}) == 2
        client.post("/api/main-accounts", json={"case_id": case_id, "account": account}).raise_for_status()
        [told] = balance_chain.read_from_balances(case_id)
        assert ledger_navigation._told(case_id, account) == {told}
        [anchor] = db.q_raw("select id from effective_flows where case_id=? and amount=100", [case_id])
        trace(client, case_id, anchor["id"])
        step = _step(client, case_id, anchor["id"])
        assert step["rule"] == "equal_sum_alone" and "proof" not in step
