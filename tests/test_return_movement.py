"""A reversal can copy a flag. Its proved movement constrains every proposed original."""
from decimal import Decimal
import itertools

import pytest

from app import table_amount_sign as sign
from test_reversal_rivals import OWN, posted, read


def movement(day, ordinary, pending, actual, printed):
    step = posted("09:17:01", "成功", flag="进", balance="100.00")
    step[2], step[4] = "6200123400000099", "1.01"
    return [posted("09:10:01", "成功", day=day, flag=ordinary), posted("09:15:01", "处理中", flag=pending),
            step, posted("09:20:01", "", mark="冲正", flag=printed, balance="107.19" if actual == "进" else "92.81")]


@pytest.mark.parametrize("day,ordinary,pending,actual,printed",
                         list(itertools.product((11, 12), *[("进", "出")] * 4)))
def test_only_an_opposite_movement_can_be_the_original(day, ordinary, pending, actual, printed):
    rows = movement(day, ordinary, pending, actual, printed)
    eligible = [n for n in (2, 3) if rows[n - 2][3] != actual]
    booked, details = read(rows)
    expected = {2, 3, 4, 5}
    if len(eligible) == 1:
        [partner] = eligible
        expected -= {partner, 5}
        assert sign.reversal_marks(details[5]) == ("reversal", partner, True)
        assert sign.reversal_marks(details[partner]) == ("reversed", 5, True)
    else:
        assert not sign.reversal_marks(details[5])[2]
    assert set(booked) == expected
    for number, flow in booked.items():
        row = rows[number - 2]
        flag = actual if number == 5 else row[3]
        assert (flow["payer_account"], flow["payee_account"]) == ((OWN, row[2]) if flag == "出" else (row[2], OWN))
        assert (flow["amount"], flow["currency"]) == (Decimal(row[4]), "CNY")


@pytest.mark.parametrize("parts", [((0, 1, 2, 3),), ((0, 1), (2, 3)), ((2, 3), (0, 1))])
def test_a_printed_debit_return_proved_incoming_can_only_take_the_debit(
        client, database, make_case, parts):
    from app import account_identity
    from test_cross_source_support import cold_reopen, funds, register
    from test_reversal_rivals import HEAD
    from test_signed_amount_direction import _csv

    cid = make_case()
    rows = movement(11, "进", "出", "进", "出")
    for n, group in enumerate(parts):
        register(client, cid, (f"part-{n}.csv", _csv(HEAD, [rows[i] for i in group])))
        assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert funds(client, cid) == (2, [{"currency": "CNY", "amount": "8.20"}])
    base = f"/api/v1/cases/{cid}"
    flows = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
    # On separate imports the two observations still exist as a proved
    # cancellation. In a single file they are journal-only from the start.
    cancelled, counted = [], []
    for flow in flows:
        ledger = flow.get("source_ledger") or {}
        if ledger.get("economic_effect") == "paired_cancellation":
            assert ledger["economic_amount"] == "0.00"
            cancelled.append((flow["trade_time"], flow["amount"], flow["currency"]))
        else:
            counted.append(flow)
    assert sorted(cancelled) == ([(rows[k][0], "7.19", "CNY") for k in (1, 3)] if len(parts) == 2 else [])
    assert sorted((v["trade_time"], v["amount"], v["payer_account"], v["payee_account"]) for v in counted) == [
        (rows[k][0], rows[k][4], rows[k][2], OWN) for k in (0, 2)]


@pytest.mark.parametrize("actual,printed,both_pending,descending",
                         list(itertools.product(("进", "出"), ("进", "出"), (False, True), (False, True))))
def test_pending_status_cannot_make_a_proved_credit_take_back_a_credit(
        actual, printed, both_pending, descending):
    other = "出" if actual == "进" else "进"
    first, candidate, step, back = movement(12, actual, other, actual, printed)
    if both_pending:
        first[6] = "处理中"
    step[3] = actual
    rows = [first, candidate, step, back]
    if descending:
        rows.reverse()
    booked, details = read(rows)
    first_pos, candidate_pos, step_pos, back_pos = (rows.index(row) + 2 for row in (first, candidate, step, back))
    assert sign.reversal_marks(details[back_pos]) == ("reversal", candidate_pos, True)
    assert sign.reversal_marks(details[candidate_pos]) == ("reversed", back_pos, True)
    assert set(booked) == {first_pos, step_pos}
    assert sum(r["amount"] for r in booked.values()) == Decimal("8.20")
    for r in booked.values():
        assert r["currency"] == "CNY" and r["payee_account" if actual == "进" else "payer_account"] == OWN


@pytest.mark.parametrize("actual,copied,state,descending",
                         list(itertools.product(("进", "出"), (False, True), ("处理中", "已受理"), (False, True))))
def test_two_open_debits_share_the_same_eligibility_under_a_copied_return_flag(actual, copied, state, descending):
    debit = "出" if actual == "进" else "进"
    rows = movement(12, debit, debit, actual, debit if copied else actual)
    rows[0][6], rows[1][6] = "处理中", state
    rows[2][3] = actual
    for n, record in enumerate(rows[:3], 1):
        record[8] = f"SYN-20260812-{n:06d}"
    if descending:
        rows.reverse()
    booked, details = read(rows)
    assert set(booked) == {2, 3, 4, 5}
    assert sum(v["amount"] for v in booked.values()) == Decimal("22.58")
    for n, row in enumerate(rows, 2):
        assert not sign.reversal_marks(details[n])[2]
        direction = actual if row[5] else row[3]
        assert booked[n]["payee_account" if direction == "进" else "payer_account"] == OWN
        assert booked[n]["currency"] == "CNY" and booked[n]["amount"] == Decimal(row[4])
