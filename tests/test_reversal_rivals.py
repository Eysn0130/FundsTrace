"""An unresolved posting can be the original, whichever row a reversal chose first."""
from decimal import Decimal
import io
import json

import pytest

from app import table_amount_sign as sign, table_import
from test_signed_amount_direction import _csv

OWN, PEER = "6200123400000001", "6200123400000002"
HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "冲正标志", "交易状态", "币种", "交易流水号", "交易后余额"]


def posted(clock, status, *, day=12, flag="出", number="", balance="", mark=""):
    return [f"2026-08-{day:02d} {clock}", OWN, PEER, flag, "7.19", mark, status, "CNY", number, balance]


def read(lines, structure=True, signs=True, head=HEAD):
    data = _csv(head, lines)
    plan = table_import.parse(io.BytesIO(data), suffix=".csv", _source_name="ledger.csv",
                              _structure_reading=structure, _amount_sign=signs)
    records = {r["record_no"]: r for r in plan["records"]}
    assert len(records) == len(lines)
    kept = {records[row["_source_row"]]["source_row"]: row for row in plan["rows"]}
    assert len(kept) == len(plan["rows"])
    return kept, {r["source_row"]: r["details"] for r in records.values()}


@pytest.mark.parametrize("flag", ["出", "进"])
@pytest.mark.parametrize("paid_day,waits_day,waits_time,reverse", [
    (12, 12, "09:05:00", False),  # Pending first, same date.
    (12, 12, "09:15:00", True),   # Pending nearer, printed in descending order.
    (10, 11, "09:15:00", False),  # Moving only the success to a prior date cannot decide the outcome.
    (5, 5, "09:15:00", True),     # Both exactly seven calendar days before the reversal.
])
def test_no_selection_between_an_open_posting_and_an_ordinary_one(flag, paid_day, waits_day, waits_time, reverse):
    rows = [posted("09:10:00", "成功", day=paid_day), posted(waits_time, "处理中", day=waits_day),
            posted("09:20:00", "", flag=flag, mark="冲正")]
    if reverse:
        rows.reverse()
    kept, details = read(rows)
    assert set(kept) == {2, 3, 4}
    for i, row in enumerate(rows, 2):
        assert (kept[i]["amount"], kept[i]["currency"]) == (Decimal("7.19"), "CNY")
        assert (kept[i]["payer_account"], kept[i]["payee_account"]) == ((OWN, PEER) if row[3] == "出" else (PEER, OWN))
        assert "reversal_pair_row" not in details[i]
        if row[5]:
            assert details[i]["reversal_role"] == "reversal" and details[i]["possible_reversal_pair"] == ""
        if row[6] == "处理中":
            assert json.loads(details[i][sign.QUESTION])["field"] == "status"


@pytest.mark.parametrize("waits,paid,back,selected", [
    (posted("09:05:00", "处理中", day=11), "", "", 3),
    (posted("09:05:00", "处理中", day=4, number="ST202608040022"), "ST202608120011", "", 3),
    (posted("09:25:00", "处理中"), "", "", 3),
    (posted("09:05:00", "处理中", number="ST202608120011"), "ST202608120011", "", 3),
    (posted("09:15:00", "处理中", number="ST202608120022"), "ST202608120011", "ST202608120011", 3),
    (posted("09:15:00", "处理中", number="ST202608120022"), "ST202608120011", "ST202608120022", 2),
    (posted("09:05:00", "成功"), "", "", 3),
])
def test_an_ineligible_rival_or_a_decisive_number_preserves_the_pair(waits, paid, back, selected):
    kept, details = read([waits, posted("09:10:00", "成功", number=paid),
                          posted("09:20:00", "", number=back, mark="冲正")])
    assert set(kept) == {2, 3} - {selected}
    assert sign.reversal_marks(details[selected]) == ("reversed", 4, True)
    assert sign.reversal_marks(details[4]) == ("reversal", selected, True)


def test_distinct_numbers_do_not_select_a_payment_and_a_replay_keeps_its_own_reading():
    rows = [posted("09:10:00", "成功", day=11, number="ST202608110011"),
            posted("09:15:00", "处理中", number="ST202608120022"), posted("09:20:00", "", mark="冲正")]
    for structure, signs in ((36, 32), (True, True), (36, True), (True, 32), (35, 31), (True, True)):
        kept, details = read(rows, structure, signs)
        if structure is signs is True:
            assert set(kept) == {2, 3, 4} and details[4]["possible_reversal_pair"] == ""
        else:
            assert set(kept) == {2}
            assert sign.reversal_marks(details[3]) == ("reversed", 4, True)
            assert sign.reversal_marks(details[4]) == ("reversal", 3, True)


def test_an_incoming_pending_entry_is_not_a_competing_debit():
    kept, details = read([posted("09:10:00", "成功"), posted("09:15:00", "处理中", flag="进"),
                          posted("09:20:00", "", flag="进", mark="冲正")])
    assert set(kept) == {3} and kept[3]["payee_account"] == OWN
    assert sign.reversal_marks(details[4]) == ("reversal", 2, True)


def test_a_proved_return_stands_beside_an_unresolved_posting():
    kept, details = read([posted("09:05:00", "已受理"), posted("09:10:00", "成功", balance="85.62"),
                          posted("09:20:00", "", flag="进", mark="冲正", balance="92.81")])
    assert set(kept) == {2} and json.loads(details[2][sign.QUESTION])["field"] == "status"
    assert sign.reversal_marks(details[4]) == ("reversal", 3, True)


@pytest.mark.parametrize("after,payer", [("107.19", PEER), ("92.81", OWN)])
def test_the_direction_of_the_reversal_does_not_identify_which_debit_it_returned(after, payer):
    step = posted("09:17:01", "成功", flag="进", balance="100.00")
    step[2], step[4] = "6200123400000099", "1.01"
    kept, details = read([posted("09:10:01", "成功"), posted("09:15:01", "处理中"), step,
                          posted("09:20:01", "", mark="冲正", balance=after)])
    assert set(kept) == {2, 3, 4, 5}
    assert kept[5]["payer_account"] == payer and kept[5]["amount"] == Decimal("7.19")
    assert details[5]["possible_reversal_pair"] == "" and "reversal_pair_row" not in details[5]
    assert json.loads(details[3][sign.QUESTION])["field"] == "status"


def test_a_different_subaccount_does_not_block_the_payments_own_reversal():
    rows = [posted("09:05:00", "处理中"), posted("09:10:00", "成功"), posted("09:20:00", "", mark="冲正")]
    for row, sub in zip(rows, ("2", "1", "1"), strict=True):
        row.append("6200123400000099_" + sub)
    kept, details = read(rows, head=[*HEAD, "本方卡号"])
    assert set(kept) == {2}
    assert sign.reversal_marks(details[4]) == ("reversal", 3, True)


def statement(success_time):
    return _csv(HEAD[:7], [
        ["2026-05-01 10:00:00", OWN, PEER, "出", "12.34", "冲正", ""],
        [success_time, OWN, PEER, "出", "12.34", "交易成功", "交易成功"],
        ["2026-05-03 10:00:00", OWN, PEER, "出", "12.34", "冲正", ""],
        ["2026-05-04 10:00:00", OWN, PEER, "出", "12.34", "交易成功", "交易成功"],
        ["2026-05-03 09:59:00", OWN, PEER, "出", "12.34", "", "处理中"],
    ])


@pytest.mark.parametrize("success_time", ["2026-05-02 10:00:00", "2026-05-03 09:59:30"])
def test_both_originals_and_the_reversal_remain_traceable(client, database, make_case, success_time):
    from app import account_identity
    from test_cross_source_support import cold_reopen, funds, register

    cid = make_case()
    raw = statement(success_time)
    sid = register(client, cid, ("ledger.csv", raw))["source_id"]
    assert account_identity.wait_idle(20)
    cold_reopen(database)
    base = f"/api/v1/cases/{cid}"
    assert funds(client, cid) == (5, [{"currency": "CNY", "amount": "61.70"}])
    assert client.get(base + f"/sources/{sid}/file").raise_for_status().content == raw
    page = client.get(base + f"/imports/{sid}/records", params={"include_preview": False}).raise_for_status().json()
    rows = {r["source_row"]: r for r in page["items"]}
    assert set(rows) == {2, 3, 4, 5, 6}
    assert len({r["flow_id"] for r in rows.values() if r["disposition"] == "imported" and r["flow_id"]}) == 5
    assert all("reversal_pair_row" not in r["details"] for r in rows.values())
    assert [i for i in sorted(rows) if rows[i]["details"].get("possible_reversal_pair") == ""] == [2, 4]
    assert json.loads(rows[6]["details"][sign.QUESTION])["field"] == "status"


def test_a_reread_unpairs_only_the_disputed_rows_and_return_restores_the_receipt(client, database, make_case, monkeypatch):
    from app import account_identity, table_structure_reading as structure
    from app.services import imports, upgrade_reread
    from test_cross_source_support import cold_reopen, funds, register
    from test_row_direction_answer import source
    from test_upgrade_reread import check_batch_switch, facts, revert_current

    cid = make_case()
    raw = statement("2026-05-02 10:00:00")
    with monkeypatch.context() as old:
        old.setattr(upgrade_reread, "REREAD_GENERATION", 125)
        old.setattr(structure, "POLICY", "table-structure-reading-v36")
        old.setattr(imports, "AMOUNT_SIGN_READING", 32)
        old.setitem(imports._READING_GATES, "table_structure", (36, structure.REPREVIEW))
        old.setitem(imports._READING_GATES, "amount_sign", (32, sign.REPREVIEW))
        doc = register(client, cid, ("ledger.csv", raw))
        assert account_identity.wait_idle(20)
    sid = doc["source_id"]
    receipt = imports.progress(cid, sid)["result"]
    assert receipt["readings"]["amount_sign"] == "amount-sign-reading-v32"
    assert receipt["readings"]["table_structure"] == "table-structure-reading-v36"
    assert funds(client, cid) == (3, [{"currency": "CNY", "amount": "37.02"}])
    assert sign.reversal_marks(doc["rows"][4]["details"]) == ("reversal", 6, True)
    before = facts(database, cid)

    assert upgrade_reread.run_pending()["reread"] == 1
    assert account_identity.wait_idle(20)
    cold_reopen(database)
    now = source(database, cid)
    current = imports.progress(cid, now)["result"]
    assert now != sid and current["batch_id"] != doc["batch_id"]
    check_batch_switch(client, database, cid, current, receipt)
    assert funds(client, cid) == (5, [{"currency": "CNY", "amount": "61.70"}])
    assert client.get(f"/api/v1/cases/{cid}/sources/{now}/file").raise_for_status().content == raw
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    assert account_identity.wait_idle(20)
    cold_reopen(database)
    assert source(database, cid) == sid and facts(database, cid) == before
    assert imports.progress(cid, sid)["result"] == receipt
    check_batch_switch(client, database, cid, receipt, current, returned=True)
    assert funds(client, cid) == (3, [{"currency": "CNY", "amount": "37.02"}])
    assert upgrade_reread.run_pending()["reread"] == 0
