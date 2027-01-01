"""Frozen 125 statements, generation 126 re-read, affected-row protection and one-click return."""
import pytest

from app import account_identity, table_amount_sign as sign, table_structure_reading as structure
from app.services import imports, upgrade_reread
from test_cross_source_support import cold_reopen, funds, register, withdraw
from test_reported_success_roles import _source
from test_reversal_spelling_delivery import check_receipt
from test_reversal_spellings import COUNTED, bank, statement
from test_row_direction_answer import source
from test_upgrade_reread import facts, revert_current, status


def previous(old):
    # Select the real earlier interpreters while writing the historical
    # receipt labels and the generation the prior source would have recorded.
    old.setattr(upgrade_reread, "REREAD_GENERATION", 125)
    old.setitem(imports._READING_GATES, structure.RECEIPT_KEY, (36, structure.REPREVIEW))
    old.setitem(imports._READING_GATES, sign.RECEIPT_KEY, (32, sign.REPREVIEW))
    old.setattr(structure, "VERSION", 36)
    old.setattr(structure, "POLICY", "table-structure-reading-v36")
    old.setattr(sign, "VERSION", 32)
    old.setattr(sign, "READING", "amount-sign-reading-v32")


def old_book(client, database, case, monkeypatch, filename, raw):
    with monkeypatch.context() as old:
        previous(old)
        saved = register(client, case, (filename, raw), timeout=60)
        assert account_identity.wait_idle(60)
        cold_reopen(database)
        before = facts(database, case)
        sid = saved["source_id"]
        frozen = imports.progress(case, sid)["result"]
        assert frozen["readings"]["amount_sign"] == "amount-sign-reading-v32"
        assert client.get(f"/api/v1/cases/{case}/sources/{sid}/file").raise_for_status().content == raw
    return saved, before, frozen


def test_a_charge_is_restored_by_rereading_and_keeps_the_prior_receipt_on_return(client, database, make_case, monkeypatch):
    cid = int(make_case("Synthetic charge on a bank statement"))
    word = "冲正手续费"
    raw = bank(word)
    registered, before, frozen = old_book(client, database, cid, monkeypatch, "fees.csv", raw)
    old = registered["source_id"]
    assert "table_structure" not in frozen["readings"]
    assert frozen["readings"]["table_decoding"] == "funds-trace-table-v69"
    assert funds(client, cid) == (2, [{"currency": "CNY", "amount": "55.00"}])
    assert upgrade_reread.run_pending()["reread"] == 1
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    current = status(client, cid)
    assert (current["state"], current["generation"]) == ("current", 126)
    sid = source(database, cid)
    assert sid != old
    assert imports.progress(cid, sid)["result"]["readings"]["amount_sign"] == "amount-sign-reading-v33"
    check_receipt(client, cid, "csv", word, COUNTED, True, source_id=sid)
    assert client.get(f"/api/v1/cases/{cid}/sources/{sid}/file").raise_for_status().content == raw
    assert imports.progress(cid, old)["result"] == frozen
    assert not upgrade_reread.run_pending()["reread"]
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    assert facts(database, cid) == before
    assert imports.progress(cid, old)["result"] == frozen
    assert funds(client, cid) == (2, [{"currency": "CNY", "amount": "55.00"}])
    assert withdraw(client, cid, registered) == 200
    assert account_identity.wait_idle(60)
    assert funds(client, cid) == (0, [])


@pytest.mark.parametrize("negative", [False, True])
def test_reread_cannot_silently_drop_an_existing_booking(client, database, make_case, monkeypatch, negative):
    cid = int(make_case("Synthetic status scope"))
    if negative:
        raw = _source(["success_flag"], {3: ["否"], 5: ["失败"]})
        filename, ccy, total = "reported.csv", "USD", "40.48"
    else:
        raw = statement("消费撤消")
        filename, ccy, total = "previous.xlsx", "CNY", "75.00"
    saved, before, frozen = old_book(client, database, cid, monkeypatch, filename, raw)
    sid = saved["source_id"]
    assert frozen["readings"]["table_structure"] == "table-structure-reading-v36"
    assert funds(client, cid) == (4, [{"currency": ccy, "amount": total}])
    assert upgrade_reread.run_pending()["reread"] == 1
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    [review] = status(client, cid)["needs_review"]
    assert review["filename"] == filename and review["reason"] == "reread_loses_payments"
    assert facts(database, cid) == before
    assert imports.progress(cid, sid)["result"] == frozen
    assert client.get(f"/api/v1/cases/{cid}/sources/{sid}/file").raise_for_status().content == raw
    assert withdraw(client, cid, saved) == 200
    assert account_identity.wait_idle(60)
    assert funds(client, cid) == (0, [])


def test_a_frozen_receipt_label_cannot_be_given_a_new_ordinary_reading(monkeypatch):
    import io

    from app import reversal_support, table_import
    from test_reversal_active_support import entries
    from test_reversal_rivals import HEAD
    from test_signed_amount_direction import _csv

    rows = entries()
    payload = _csv(HEAD, [rows["P"], rows["R"]])
    for old_sign, old_table in ((False, False), (True, False), (False, True), (True, True), (False, False)):
        with monkeypatch.context() as m:
            if old_sign:
                m.setattr(sign, "READING", "amount-sign-reading-v4")
            if old_table:
                m.setattr(structure, "POLICY", "table-structure-reading-v36")
            plan = table_import.parse(io.BytesIO(payload), suffix=".csv", _source_name="PR.csv",
                                      _structure_reading=True, _amount_sign=True)
            assert len(plan["records"]) == 2
            assert all((reversal_support.FIELD in r["details"]) is (not old_sign and not old_table)
                       for r in plan["records"])
