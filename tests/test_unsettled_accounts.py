"""A posted record whose own account is not settled holds back the accounts it could belong to, and no other."""
from datetime import datetime

import pytest

from app import analysis_snapshot, db, principal_ledger

from test_folder_evidence import accepted, account, table, transaction

A, N, M = "100000000011110001", "100000000022220002", "100000000033330003"
CARD_A, CARD_N, PEER = "6222000011110001", "6222000022220002", "6222000099990009"
UNSETTLED = "account_ledger_identity_unknown"


def _row(own, card, clock, side, amount, balance, serial, **more):
    return transaction(**{"交易账号": own, "交易卡号": card, "交易时间": f"2026-01-0{clock}", "收付标志": side, "交易金额": amount,
                          "交易余额": balance, "交易对手账卡号": PEER, "交易流水号": f"SYN-{serial}", **more})


def _book(own, card, *, gap=0):
    """Four records of one account, closed by their balances unless ``gap`` is missing between the second and the third."""
    return [_row(own, card, "1 09:00:00", "进", "500.00", "500.00", f"{own}1"), _row(own, card, "3 09:00:00", "进", "100.00", "600.00", f"{own}2"),
            _row(own, card, "3 11:00:00", "出", "60.00", f"{540 + gap}.00", f"{own}3"), _row(own, card, "5 09:00:00", "出", "1.00", f"{539 + gap}.00", f"{own}4")]


def _case(client, make_case, others, registers=(), *, gap=0):
    cid = make_case("SYN unsettled accounts")
    accepted(client, cid, [("flows.csv", table("transaction", _book(A, CARD_A, gap=gap) + others)), ("accounts.csv", table("account", [
        account(number=A, card=CARD_A), *(account(number=number, card=card) for number, card in registers)]))])
    return cid


def _held(cid, own=A):
    found = principal_ledger.read(cid, own, "CNY", datetime(2026, 1, 3), datetime(2026, 1, 3, 23))
    assert set(found["reasons"]) <= {UNSETTLED}, found
    return bool(found["reasons"])


def _states(cid):
    return {row["own"]: row["state"] for row in db.q_raw("""select distinct f.self_account own,s.state from resolved_endpoints s
        join flows f on f.id=s.flow_id where s.case_id=? and s.role='self'""", [cid])}


def test_an_account_in_conflict_holds_back_itself_and_the_account_its_card_is_registered_to(client, make_case):
    """N's statement writes a card the register gives to M: its money may be M's, and nobody links it to A."""
    cid = _case(client, make_case, _book(N, CARD_N) + _book(M, ""), [(M, CARD_N)], gap=3)
    assert _states(cid) == {A: "resolved", N: "conflict", M: "resolved"}
    assert _held(cid, N) and _held(cid, M) and not _held(cid)


@pytest.mark.parametrize("card", [CARD_A, ""])
def test_a_conflicting_account_that_writes_the_accounts_card_holds_it_back(client, make_case, card):
    """Also by its record that leaves the card out, whatever the balances say."""
    others = [_row(N, CARD_A, "2 09:00:00", "进", "7.00", "7.00", "N0"), _row(N, card, "3 10:00:00", "出", "7.00", "0.00", "N1")]
    cid = _case(client, make_case, others)
    [entity] = db.q_raw("select json_extract_string(details_json,'$.status') status from resolution_entities where case_id=? and entity_id=?", [cid, N])
    assert entity["status"] == "conflict" and _held(cid)


@pytest.mark.parametrize("card,held", [("6222********0001", True), ("6222********0002", False),
                                       ("尾号0001", True), ("0001", True), ("6222…0001", True), ("*0001", True), ("尾号0002", False)])
def test_a_masked_card_that_fits_the_accounts_own_holds_it_back(client, make_case, card, held):
    cid = _case(client, make_case, _book(N, CARD_N) + [_row(N, card, "3 10:00:00", "出", "7.00", "", "N9")], [(M, CARD_N)])
    assert _held(cid) is held


@pytest.mark.parametrize("card,held", [("6222000011…", True), ("尾号0001 2026", True), ("尾号0002", False)])
def test_a_card_that_leaves_its_end_open_holds_back_where_the_balances_do_not_close(client, make_case, card, held):
    others = _book(N, CARD_N) + [_row(N, card, "3 10:00:00", "出", "7.00", "", "N9")]
    assert _held(_case(client, make_case, others, [(M, CARD_N)], gap=3)) is held


@pytest.mark.parametrize("day,held", [("4 08:00:00", True), ("9 08:00:00", False)])
def test_an_unsettled_record_beside_the_period_and_an_open_row_in_it_may_cancel(client, make_case, day, held):
    cid = _case(client, make_case, [_row("", CARD_N, day, "进", "3.00", "", "C0")])
    accepted(client, cid, [("open.csv", table("transaction", [_row("", "", "3 10:00:00", "出", "3.00", "", "W0")]))])
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [cid]) == [{"n": 1}]
    found = principal_ledger.read(cid, A, "CNY", datetime(2026, 1, 3), datetime(2026, 1, 3, 23))
    assert found["reasons"] == (["unresolved_source_records"] if held else [])


@pytest.mark.parametrize("verdict,held", [("copy_serial_differs", True), ("same", True), ("number_differs", False)])
def test_a_conflicting_account_that_may_be_one_book_with_the_account_holds_it_back(client, make_case, verdict, held):
    cid = _case(client, make_case, _book(N, CARD_N), [(M, CARD_N)])
    assert not _held(cid)
    db.x("insert into ledger_identity_pairs(case_id,left_key,right_key,verdict,shared,detail) values (?,?,?,?,9,'')", [cid, A, N, verdict])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    assert _held(cid) is held


@pytest.mark.parametrize("rows,gap,held", [
    # A card that no account is known for may be anyone's: the balances show one record to be missing nowhere,
    ([("出", "3.00")], 0, False), ([("出", "3.00"), ("进", "4.00")], 0, False),
    # unless they miss one, or several take each other back.
    ([("出", "3.00")], 3, True), ([("出", "3.00"), ("进", "3.00")], 0, True), ([("出", "3.00"), ("出", "4.00"), ("进", "7.00")], 0, True)])
def test_a_card_alone_is_left_aside_by_closed_balances_only(client, make_case, rows, gap, held):
    cid = _case(client, make_case, [_row("", CARD_N, f"3 10:0{place}:00", side, amount, "", f"C{place}")
                                    for place, (side, amount) in enumerate(rows)], gap=gap)
    assert _states(cid)[CARD_N] == "card_only"
    assert _held(cid) is held


def test_records_that_take_each_other_back_are_looked_for_around_the_period(client, make_case):
    """One stands on the day before the period."""
    cid = _case(client, make_case, [_row("", CARD_N, "2 10:00:00", "进", "3.00", "", "C0"), _row("", CARD_N, "3 10:00:00", "出", "3.00", "", "C1")])
    assert _held(cid)


def test_a_register_that_comes_later_ties_the_accounts(client, make_case):
    cid = _case(client, make_case, _book(N, CARD_N), [(M, CARD_N)])
    assert not _held(cid)
    batch = accepted(client, cid, [("late.csv", table("account", [account(number=A, card=CARD_N)]))])[1]["batch_id"]
    assert _held(cid)
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert not _held(cid)


S = "100000000044440004"


def _taken_back(own, card):
    """Two records at 10:00 that take each other back: no balance of another ledger shows them."""
    return [_row(own, card, "3 10:00:00", "出", "3.00", "", "T0"), _row(own, card, "3 10:01:00", "进", "3.00", "", "T1")]


@pytest.mark.parametrize("parents,held", [((M,), False), ((A,), True), ((S,), False), ((M, A), True), (("1000000000****0003",), True)],
                         ids=["another", "the_account", "itself", "two", "masked"])
def test_a_subaccount_is_of_the_account_it_is_declared_under(client, make_case, parents, held):
    """S writes a card the register gives to N, so whose it is stays open; the source writes the account it stands under."""
    others = _taken_back(S, CARD_N) + _book(N, "") + _book(M, "")
    cid = _case(client, make_case, others, [(N, CARD_N)])
    accepted(client, cid, [("sub.csv", table("subaccount", [{"银行名称": "Synthetic bank", "开户账号": parent, "子账户账号": S}
                                                            for parent in parents]))])
    assert _held(cid) is held


@pytest.mark.parametrize("own,card,held", [(N, CARD_N + "_1", False), (N, CARD_A + "_1", True), ("", CARD_N + "_1", True)],
                         ids=["another", "the_account", "card_alone"])
def test_a_card_numbered_within_is_read_with_the_account_written_beside_it(client, make_case, own, card, held):
    """One of several books under a card. Which account it is of says the account in the same row, and nothing where there is none."""
    others = _taken_back(own, card) + _book(N, CARD_N)
    assert _held(_case(client, make_case, others, [(M, CARD_N), (M, CARD_N + "_1")] if own else [(N, CARD_N)])) is held
