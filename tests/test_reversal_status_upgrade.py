"""Frozen 125 statements, generation 128 re-read, affected-row protection and one-click return."""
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
    assert (current["state"], current["generation"]) == ("current", 128)
    sid = source(database, cid)
    assert sid != old
    assert imports.progress(cid, sid)["result"]["readings"]["amount_sign"] == "amount-sign-reading-v35"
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


def prior_offset(old):
    old.setattr(upgrade_reread, "REREAD_GENERATION", 126)
    old.setitem(imports._READING_GATES, structure.RECEIPT_KEY, (37, structure.REPREVIEW))
    old.setattr(structure, "VERSION", 37)
    old.setattr(structure, "POLICY", "table-structure-reading-v37")
    old.setitem(imports._READING_GATES, sign.RECEIPT_KEY, (33, sign.REPREVIEW))
    old.setattr(sign, "VERSION", 33)
    old.setattr(sign, "READING", "amount-sign-reading-v33")


def test_only_the_changed_offset_requires_a_new_preview(client, make_case, monkeypatch):
    from test_automatic_table_import import preview
    from test_feedback_import_api import complete
    from test_reversal_spellings import one_way_steps

    for word, changed in (("冲账", True), ("撤销", False)):
        case = make_case(f"Synthetic offset {word}")
        with monkeypatch.context() as old:
            prior_offset(old)
            view = preview(client, case, one_way_steps(word))
        job = complete(client, case, view)
        if changed:
            assert (job["stage"], job["error_code"]) == ("error", "amount_sign_repreview")
            assert funds(client, case) == (0, [])
        else:
            assert job["stage"] == "done"
            assert funds(client, case) == (3, [{"currency": "CNY", "amount": "64.38"}])


def test_only_the_offset_hint_changes_on_reread_and_return(client, database, make_case, monkeypatch):
    import json

    from test_reversal_spellings import one_way_steps
    from test_same_ledger_repeat import _records
    from test_upgrade_reread import check_batch_switch

    case = int(make_case())
    raw = one_way_steps("冲账")
    with monkeypatch.context() as old:
        prior_offset(old)
        first = register(client, case, ("steps.csv", raw))
        assert account_identity.wait_idle(60)
    sid = first["source_id"]
    cold_reopen(database)
    before = facts(database, case)
    receipt = imports.progress(case, sid)["result"]
    assert receipt["readings"]["amount_sign"] == "amount-sign-reading-v33"
    assert receipt["readings"]["table_structure"] == "table-structure-reading-v37"
    totals = 3, [{"currency": "CNY", "amount": "64.38"}]

    def evidence(active, hinted):
        assert funds(client, case) == totals
        assert client.get(f"/api/v1/cases/{case}/sources/{active}/file").raise_for_status().content == raw
        rows = _records(case, active)
        assert set(rows) == {2, 3, 4}
        for n, item in rows.items():
            assert item["disposition"] == "imported"
            detail = json.loads(item.pop("details_json"))
            assert (sign.SUSPECT_FIELD in detail) == (hinted and n == 4)
            if hinted and n == 4:
                assert detail.pop(sign.SUSPECT_FIELD) == ""
                assert detail.pop(sign.SUSPECT_REASON_FIELD) == sign.MENTION_ONLY.format(3)
            item["details"] = detail
        return rows

    records = evidence(sid, True)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    now = source(database, case)
    fresh = imports.progress(case, now)["result"]
    assert now != sid and fresh["batch_id"] != receipt["batch_id"]
    assert fresh["readings"]["amount_sign"] == "amount-sign-reading-v35"
    assert status(client, case)["generation"] == 128
    check_batch_switch(client, database, case, fresh, receipt)
    assert evidence(now, False) == records
    assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert source(database, case) == sid and facts(database, case) == before
    assert evidence(sid, True) == records
    check_batch_switch(client, database, case, receipt, fresh, returned=True)
    assert upgrade_reread.run_pending()["reread"] == 0
    assert withdraw(client, case, first) == 200
    cold_reopen(database)
    assert funds(client, case) == (0, [])


@pytest.mark.parametrize("word,changed", [("冲正", True), ("未冲正", False)])
def test_a_saved_bank_profile_rechecks_the_remark_before_commit(client, database, make_case, monkeypatch, word, changed):
    import csv
    import io

    from openpyxl import Workbook
    from app import import_preview_cache, table_import
    from test_automatic_table_import import preview
    from test_feedback_import_api import complete
    from test_reversal_spellings import bank_extension

    book = Workbook()
    book.remove(book.active)
    for i, data in enumerate((bank("转账"), bank_extension(word, "备注1"))):
        page = book.create_sheet(f"Bank {i}")
        head, *items = csv.reader(io.StringIO(data.decode("utf-8-sig")))
        page.append(head)
        for row in items:
            if i == 0:
                for title in ("交易账号", "交易卡号"):
                    row[head.index(title)] = "6000000000000000044"
                row[head.index("交易流水号")] = "FIRST-" + row[head.index("交易流水号")]
            page.append(row)
    raw = io.BytesIO()
    book.save(raw)
    case = make_case()
    with monkeypatch.context() as old:
        prior_offset(old)
        view = preview(client, case, raw.getvalue(), "banks.xlsx")
        assert view["table_summary"]["profile"] in table_import.BANK_SOURCE_PROFILES
        assert view["stats"]["ok"] == 8
    import_preview_cache.discard(view["import_id"])
    job = complete(client, case, view)
    if changed:
        assert job["stage"] == "error" and job["error_code"] in (structure.REPREVIEW, "reading_repreview")
        assert not facts(database, case)["operations"] and funds(client, case) == (0, [])
        again = complete(client, case, preview(client, case, raw.getvalue(), "banks.xlsx"))
        assert again["stage"] == "done" and again["result"]["ok"] == 6
        assert funds(client, case) == (6, [{"currency": "CNY", "amount": "130.00"}])
    else:
        assert job["stage"] == "done" and job["result"]["ok"] == 8
        assert funds(client, case) == (8, [{"currency": "CNY", "amount": "150.00"}])
