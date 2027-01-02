"""Withdrawing a registration does not certify the same posting in another copy."""
import json

import pytest

from app import account_identity, unit_statement_reading as units
from app.services import imports, upgrade_reread as reread
from test_confirmed_totals import read, shown
from test_cross_source_support import base_rows, cold_reopen, csv_carrier, register, withdraw
from test_intervening_unit import statement
from test_reread_money_effects import _original_warning, _warnings
from test_table_currency_region_lifecycle import receipt


def _copy(client, cid, data, monkeypatch, *, trial, name="copy.csv"):
    with monkeypatch.context() as profile:
        if trial:
            # Select the intake profile on the public upload route, without a model.
            profile.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
        return register(client, cid, (name, data))


def _stats(client, cid):
    assert account_identity.wait_idle(60)
    return read(client, f"/api/v1/cases/{cid}/stats")["certainty"]


def _refused(client, cid):
    response = client.get(f"/api/cases/{cid}/export")
    assert response.status_code == 409 and "核对" in response.json()["detail"]


def test_v5_trial_cannot_certify_a_lost_payment_on_withdrawal(client, database, make_case, monkeypatch):
    cid = make_case("Two registered v5 originals")
    base = f"/api/v1/cases/{cid}"
    data = statement(["单位：元"], ".csv")
    with units.reading(5):
        old = register(client, cid, ("former.csv", data))
        copy = _copy(client, cid, data, monkeypatch, trial=True)
    receipts = {s["source_id"]: receipt(client, cid, s["source_id"]) for s in (old, copy)}
    assert len(receipts) == 2
    assert all(item["readings"]["unit_statement"] == "unit-statement-reading-v5" for item in receipts.values())
    row = copy["rows"][4]
    assert row["record_no"] != 4 and row["disposition"] == "duplicate"
    assert row["flow_id"] and row["flow_id"] == old["rows"][4]["flow_id"]
    assert shown(_stats(client, cid)) == (3, "12900.75", 0, "0.00")
    assert reread.run_pending() == {"reread": 1, "skipped": 0}
    held = _stats(client, cid)
    assert shown(held) == (2, "12500.75", 1, "400.00")
    listed = read(client, base + "/flows")["certainty"]
    assert listed == {**held, "confirmed": {"cnt": 2, "amount_totals": [
        {"currency": "CNY", "amount": "12500.75", "count": None}]}}
    reasons = {item["source_id"]: item["reason"] for item in read(client, base + "/reread")["needs_review"]}
    assert reasons == {old["source_id"]: reread.LOSES, copy["source_id"]: "reread_needs_review"}
    _refused(client, cid)

    def saved_copy():
        [saved] = database.q_raw("""select request_json,result_json,revoked_revision,updated_at from import_sessions
            where case_id=? and import_id=?""", [cid, copy["source_id"]])
        return json.loads(saved.pop("request_json")), saved

    request, approvals = saved_copy()
    assert withdraw(client, cid, old) == 200
    for step in ("withdrawn", "reopened", "refused again"):
        if step == "reopened":
            cold_reopen(database)
        if step == "refused again":
            assert reread.run_pending() == {"reread": 1, "skipped": 0}
        assert _stats(client, cid) == held, step
        page = read(client, base + "/flows")
        assert page["certainty"] == listed
        assert [item["amount"] for item in page["items"] if item.get("undecided")] == ["400.00"]
        [active] = read(client, base + "/reread")["needs_review"]
        assert active["source_id"] == copy["source_id"] and active["reason"] == "reread_needs_review"
        assert "_affected_records" not in active
        assert saved_copy() == ({**request, reread._PENDING_COPY: True}, approvals)
        assert reread.disputed_payments(cid) == {int(row["flow_id"])}
        _refused(client, cid)
    assert reread.run_pending() == {"reread": 0, "skipped": 0}
    for source, result in receipts.items():
        assert receipt(client, cid, source) == result
        assert client.get(f"{base}/sources/{source}/file").raise_for_status().content == data
    assert withdraw(client, cid, copy) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert read(client, base + "/stats")["flows"] == 0
    assert read(client, base + "/reread")["needs_review"] == []
    assert not reread.has_pending_payment_review(cid)
    assert client.get(f"/api/cases/{cid}/export").status_code == 200


@pytest.mark.parametrize("trial", [False, True])
def test_current_copy_needs_a_successful_comparison(client, database, make_case, monkeypatch, trial):
    cid = make_case("T6 same original")
    data = csv_carrier(base_rows())[1]
    old = register(client, cid, ("original.csv", data))
    copy = _copy(client, cid, data, monkeypatch, trial=trial)
    fid = int(old["rows"][2]["flow_id"])
    assert int(copy["rows"][2]["flow_id"]) == fid and copy["rows"][2]["disposition"] == "duplicate"
    _warnings(cid, _original_warning(cid, old, 2))
    held = _stats(client, cid)
    assert held["confirmed"] == {"cnt": 3, "amount_totals": [
        {"currency": "CNY", "amount": "24.60", "count": 2}, {"currency": "USD", "amount": "9.36", "count": 1}]}
    assert held["open"] == {"cnt": 1, "amount_totals": [{"currency": "CNY", "amount": "40.21", "count": 1}]}
    assert withdraw(client, cid, old) == 200
    assert _stats(client, cid) == held
    cold_reopen(database)
    assert _stats(client, cid) == held and reread.disputed_payments(cid) == {fid}
    _refused(client, cid)
    # A missing original is no comparison. Put back exactly the synthetic bytes.
    path = imports._path(copy["source_id"], ".csv")
    away = path.with_suffix(".away")
    path.rename(away)
    try:
        assert reread.run_pending() == {"reread": 0, "skipped": 0}
        assert _stats(client, cid) == held
        _refused(client, cid)
    finally:
        away.rename(path)
    assert reread.run_pending() == {"reread": 1, "skipped": 0}
    current = _stats(client, cid)
    if trial:
        assert current == held and reread.disputed_payments(cid) == {fid}
        _refused(client, cid)
    else:
        from test_mirror_pending_groups import export_import

        assert current["confirmed"] == {"cnt": 4, "amount_totals": [
            {"currency": "CNY", "amount": "64.81", "count": 3}, {"currency": "USD", "amount": "9.36", "count": 1}]}
        assert current["open"] == {"cnt": 0, "amount_totals": []}
        assert not reread.has_pending_payment_review(cid)
        _, restored = export_import(client, cid)
        assert account_identity.wait_idle(60)
        cold_reopen(database)
        assert _stats(client, restored) == current == _stats(client, cid)
        assert reread.run_pending() == {"reread": 0, "skipped": 0}


@pytest.mark.parametrize("trial", [False, True])
def test_corrected_copy_never_supported_the_disputed_row(client, database, make_case, monkeypatch, trial):
    cid = make_case("Fresh reading omits the challenged payment")
    data = statement(["单位：元"], ".csv")
    with units.reading(5):
        old = register(client, cid, ("former.csv", data))
    assert reread.run_pending() == {"reread": 1, "skipped": 0}
    assert shown(_stats(client, cid)) == (2, "12500.75", 1, "400.00")
    copy = _copy(client, cid, data, monkeypatch, trial=trial)
    assert copy["rows"][4]["disposition"] == "unresolved" and not copy["rows"][4]["flow_id"]
    for n in (2, 6):
        assert copy["rows"][n]["flow_id"] == old["rows"][n]["flow_id"]
    assert withdraw(client, cid, old) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert shown(_stats(client, cid)) == (2, "12500.75", 0, "0.00")
    assert not reread.has_pending_payment_review(cid)
    assert client.get(f"/api/cases/{cid}/export").status_code == 200


def test_disputes_union_across_repeated_withdrawal_and_rollback(client, database, make_case, monkeypatch):
    from app.services import withdrawal_rejudge

    cid = make_case("Three copies, two different disputes")
    data = csv_carrier(base_rows())[1]
    first = register(client, cid, ("first.csv", data))
    second = _copy(client, cid, data, monkeypatch, trial=True)
    last = _copy(client, cid, data, monkeypatch, trial=True, name="last.csv")
    other = make_case("Independent copy in another case")
    register(client, other, ("other.csv", data))
    clean = _stats(client, other)
    _warnings(cid, _original_warning(cid, first, 2), _original_warning(cid, second, 3))
    held = _stats(client, cid)
    assert held["open"] == {"cnt": 2, "amount_totals": [{"currency": "CNY", "amount": "53.65", "count": 2}]}
    expected = {int(first["rows"][i]["flow_id"]) for i in (2, 3)}
    assert reread.disputed_payments(cid) == expected
    before = reread._row(cid)
    requests = database.q_raw("select import_id,request_json from import_sessions where case_id=? order by 1", [cid])
    withdraw_real = withdrawal_rejudge.withdraw

    def interrupt(*args):
        withdraw_real(*args)
        assert reread.disputed_payments(cid) == expected
        raise imports.ServiceError(409, "interrupted", "合成测试中断")

    with monkeypatch.context() as fail:
        fail.setattr(withdrawal_rejudge, "withdraw", interrupt)
        assert withdraw(client, cid, first) == 409
    cold_reopen(database)
    assert reread._row(cid) == before
    assert database.q_raw("select import_id,request_json from import_sessions where case_id=? order by 1", [cid]) == requests
    assert _stats(client, cid) == held
    assert withdraw(client, other, first) == 404
    for removed in (first, second):
        if removed is second:
            reread._mark_due()  # The next start has queued the copies, before it can compare them.
            assert read(client, f"/api/v1/cases/{cid}/reread")["state"] == "pending"
        result = client.delete(f"/api/v1/cases/{cid}/sources/{removed['source_id']}/operation",
                               params={"expected_batch_id": removed["batch_id"]})
        assert result.status_code == 200, result.text
        assert _stats(client, cid) == held and reread.disputed_payments(cid) == expected
        _refused(client, cid)
    cold_reopen(database)
    assert reread.run_pending() == {"reread": 1, "skipped": 0}
    assert _stats(client, cid) == held and reread.disputed_payments(cid) == expected
    assert reread._money_reviews(reread._row(cid)) == {last["source_id"]: [last["rows"][n]["record_no"] for n in (2, 3)]}
    assert _stats(client, other) == clean and not reread.has_pending_payment_review(other)
    assert withdraw(client, cid, last) == 200
    assert not reread.has_pending_payment_review(cid) and not reread.disputed_payments(cid)


def test_confirmed_replacement_cannot_leave_a_disputed_old_copy_certified(client, database, make_case, monkeypatch):
    from test_feedback_import_api import complete

    cid = make_case("Review of one registration out of two")
    base = f"/api/v1/cases/{cid}"
    data = statement(["单位：元"], ".csv")
    with units.reading(5):
        old = register(client, cid, ("former.csv", data))
        copy = _copy(client, cid, data, monkeypatch, trial=True)
    assert reread.run_pending() == {"reread": 1, "skipped": 0}
    held = _stats(client, cid)
    assert shown(held) == (2, "12500.75", 1, "400.00")
    preview = client.post(f"{base}/reread/sources/{old['source_id']}/preview").raise_for_status().json()
    assert _stats(client, cid) == held
    updated = complete(client, cid, preview)
    assert updated["stage"] == "done", updated
    assert read(client, f"{base}/imports/{old['source_id']}")["withdrawn"]
    assert not read(client, f"{base}/imports/{copy['source_id']}")["withdrawn"]
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert _stats(client, cid) == held
    _refused(client, cid)
    assert withdraw(client, cid, copy) == 200
    assert shown(_stats(client, cid)) == (2, "12500.75", 0, "0.00")
    assert client.get(f"/api/cases/{cid}/export").status_code == 200


@pytest.mark.parametrize("repacked", [False, True])
def test_repeated_archive_member_uses_only_its_own_occurrence(client, database, make_case, repacked):
    from test_recheck_carriers import _zip
    from test_same_ledger_repeat import TWICE
    from test_same_side_pending import _upload
    from test_table_contract_lifecycle import source_records

    cid = make_case("Two identical members, two prints of the same posting")
    members = [("a.csv", TWICE), ("b.csv", TWICE)]
    data = _zip(members)
    _, old = _upload(client, cid, "first.zip", data)
    _, copy = _upload(client, cid, "again.zip", _zip([("0.csv", TWICE), *members]) if repacked else data)

    def postings(source):
        return {(r["member_path"], r["source_row"]): r for r in source_records(client, cid, source["source_id"])}

    first, second = postings(old), postings(copy)
    # Rows 3 and 4 of each member print the same CNY 100 at the same balance.
    # The question is about just the second print in the second member.
    location = "b.csv", 4
    target = first[location]
    assert target["flow_id"]
    assert {rows[member, line]["flow_id"] for rows in (first, second)
            for member in ("a.csv", "b.csv") for line in (3, 4)} == {target["flow_id"]}
    assert int(target["record_no"]) != 4
    if repacked:
        assert target["record_no"] != second[location]["record_no"]
    _warnings(cid, {"source_id": old["source_id"], "filename": "first.zip", "reason": reread.LOSES,
                    "_affected_records": [int(target["record_no"])]})
    assert shown(_stats(client, cid)) == (2, "1050.00", 1, "100.00")
    assert withdraw(client, cid, old) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert shown(_stats(client, cid)) == (2, "1050.00", 1, "100.00")
    assert reread._money_reviews(reread._row(cid))[copy["source_id"]] == [int(second[location]["record_no"])]
    _refused(client, cid)


@pytest.mark.parametrize("paths", [("folder/ledger.csv",), ("a.csv", "b.csv")])
def test_the_same_table_alone_and_inside_an_archive(client, database, make_case, paths):
    from test_recheck_carriers import _zip
    from test_same_ledger_repeat import TWICE
    from test_same_side_pending import _upload
    from test_table_contract_lifecycle import source_records

    cid = make_case("Same table standalone and packed")
    loose = register(client, cid, ("ledger.csv", TWICE))
    _, packed = _upload(client, cid, "packed.zip", _zip([(name, TWICE) for name in paths]))
    fid = int(loose["rows"][4]["flow_id"])
    assert loose["rows"][4]["member_path"] == "table.csv"
    assert [(item["member_path"], item["source_member"]) for item in packed["table_summary"]["member_repeats"]] == [
        (name, "table.csv") for name in paths]
    print_rows = [r for r in source_records(client, cid, packed["source_id"]) if r["flow_id"] == str(fid)]
    assert [(r["member_path"], r["source_row"]) for r in print_rows] == [
        (name, line) for name in paths for line in (3, 4)]
    _warnings(cid, _original_warning(cid, loose, 4))
    assert reread.disputed_payments(cid) == {fid}
    assert withdraw(client, cid, loose) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert reread.disputed_payments(cid) == {fid}
    assert reread._money_reviews(reread._row(cid))[packed["source_id"]] == [
        row["record_no"] for row in print_rows if row["source_row"] == 4]
    assert shown(_stats(client, cid)) == (2, "1050.00", 1, "100.00")
    _refused(client, cid)


def test_revert_of_a_new_generation_restores_the_survivors_review(client, database, make_case, monkeypatch):
    from test_upgrade_reread import HEADER, ROWS, revert_current

    cid = make_case("Revert to the retained copy, never to the withdrawn one")
    data = (HEADER + ROWS).encode()
    with monkeypatch.context() as former:
        # The historical profile omits the signed CNY 20.00 debit. Its return
        # forces a real revision as well as a comparison of the CNY 100.00 credit.
        former.setattr(imports, "AMOUNT_SIGN_READING", False)
        first = register(client, cid, ("former.csv", data))
        copy = register(client, cid, ("again.csv", data))
    _warnings(cid, _original_warning(cid, first, 2))
    assert shown(_stats(client, cid)) == (1, "30.00", 1, "100.00")
    assert withdraw(client, cid, first) == 200
    assert shown(_stats(client, cid)) == (1, "30.00", 1, "100.00")
    _refused(client, cid)
    assert reread.run_pending() == {"reread": 1, "skipped": 0}
    assert shown(_stats(client, cid)) == (3, "150.00", 0, "0.00")
    assert not reread.has_pending_payment_review(cid)
    assert read(client, f"/api/v1/cases/{cid}/reread")["needs_review"] == []
    assert client.get(f"/api/cases/{cid}/export").status_code == 200
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert reread.run_pending() == {"reread": 0, "skipped": 0}
    assert shown(_stats(client, cid)) == (1, "30.00", 1, "100.00")
    assert reread.disputed_payments(cid) == {int(copy["rows"][2]["flow_id"])}
    [active] = read(client, f"/api/v1/cases/{cid}/reread")["needs_review"]
    assert active["source_id"] == copy["source_id"]
    _refused(client, cid)
    assert withdraw(client, cid, copy) == 200
    assert read(client, f"/api/v1/cases/{cid}/stats")["flows"] == 0
    assert not reread.has_pending_payment_review(cid)


def test_matching_balance_alone_cannot_verify_the_disputed_print(client, database, make_case):
    from test_cross_source_support import workbook_carrier

    cid = make_case("Two equal payments at alternate balances")
    rows = base_rows()
    rows.insert(1, {**rows[0], "交易流水号": "PUBLIC-ALT", "交易余额": "240.21"})
    data = csv_carrier(rows)[1]
    original = register(client, cid, ("first.csv", data))
    copy = register(client, cid, ("copy.csv", data))
    witness = register(client, cid, workbook_carrier(rows))
    fid, other = (int(original["rows"][i]["flow_id"]) for i in (2, 3))
    assert fid != other
    for source in (copy, witness):
        assert [int(source["rows"][i]["flow_id"]) for i in (2, 3)] == [fid, other]
    _warnings(cid, _original_warning(cid, original, 2))
    before = _stats(client, cid)
    assert reread.disputed_payments(cid) == {fid}
    assert withdraw(client, cid, original) == 200
    assert _stats(client, cid) == before and reread.disputed_payments(cid) == {fid}
    _refused(client, cid)
    assert withdraw(client, cid, witness) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert reread.disputed_payments(cid) == {fid}
    assert _stats(client, cid)["open"] == {"cnt": 1, "amount_totals": [
        {"currency": "CNY", "amount": "40.21", "count": 1}]}
    assert withdraw(client, cid, copy) == 200
    assert not reread.has_pending_payment_review(cid)


def test_independent_support_remains_effective_beside_a_retained_dispute(client, database, make_case):
    from test_cross_source_support import pair

    cid = make_case("Two independently verified carriers and a repeated CSV")
    original, witness = pair(client, cid, True)
    copy = register(client, cid, ("copy.csv", csv_carrier(base_rows())[1]))
    fid = int(original["rows"][2]["flow_id"])
    assert int(copy["rows"][2]["flow_id"]) == int(witness["rows"][2]["flow_id"]) == fid
    _warnings(cid, _original_warning(cid, original, 2))
    before = _stats(client, cid)
    assert before["open"]["cnt"] == 0 and not reread.disputed_payments(cid)
    assert withdraw(client, cid, original) == 200
    assert _stats(client, cid) == before and not reread.disputed_payments(cid)
    _refused(client, cid)  # The package cannot preserve the independent original.
    assert withdraw(client, cid, witness) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert reread.disputed_payments(cid) == {fid}
    assert _stats(client, cid)["open"] == {"cnt": 1, "amount_totals": [
        {"currency": "CNY", "amount": "40.21", "count": 1}]}
    assert withdraw(client, cid, copy) == 200
    assert not reread.has_pending_payment_review(cid)
