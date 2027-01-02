"""An explicit two-ended reversal must have the same effect in every export."""
import json
from decimal import Decimal

import pytest

from app import source_ledger, table_import
from test_cross_file_reversal_124 import _get, _money, _originals, _settle, _upload, _withdraw, csv_rows
from test_cross_source_support import cold_reopen, register
from test_mirror_pending_groups import export_import


def _csv(rows):
    columns = dict.fromkeys((k for row in rows for k in row), "")
    return csv_rows([{**columns, **row} for row in rows])


def _plan(rows, *, version=None, structure=True):
    return table_import.parse(_csv(rows), suffix=".csv", _amount_sign=True,
                              _structure_reading=structure, _return_interval=version)


def _read(rows, kept):
    plan = _plan(rows)
    assert len(plan["records"]) == len(rows)
    assert [(row["payer_account"], row["payee_account"], row["trade_no"], row["amount"], row["currency"])
            for row in plan["rows"]] == [(r["付款账号"], r["收款账号"], r["交易流水号"], Decimal(r["交易金额"]), r["交易币种"])
                                         for r in kept]
    return plan["records"]


@pytest.mark.parametrize("side,change", [
    ("back", {"本方开户银行": "Other synthetic bank"}),
    ("back", {"收款人开户行": "Other synthetic bank"}),
    ("back", {"交易时间": "2026-02-04 10:00:00"}),
    ("back", {"交易时间": "2026-02-04 10:06"}),
    ("debit", {"交易时间": "2026-02-04"}),
    ("back", {"交易状态": "处理中"}),
    ("debit", {"交易状态": "处理中"}),
    ("debit", {"摘要": "冲正手续费"}),
    ("back", {"本笔交易前账面余额": "89.98"}),
    ("debit", {"本笔交易前账面余额": "99.99"}),
    ("back", {"跨账簿事件参考号": "SYN-E4"}),
    ("back", {"摘要": "冲正 原交易流水号：SYN-4-SYN-A；原交易编号：SYN-ALT-2"}),
    ("back", {"摘要": "冲正后重发 原交易流水号：SYN-4-SYN-A"}),
    ("back", {"摘要": "冲正 原交易流水号：SYN-4-SYN-A；还款"}),
    ("back", {"摘要": "冲正"}),
    ("back", {"付款账号": "SYN-A", "收款账号": "SYN-B"}),
    ("back", {"付款账号": "SY-NB"}),
    ("back", {"付款账号": "SYN-B000"}),
], ids=["own-bank", "receiving-bank", "tie", "minute", "date", "pending-return", "pending-payment",
        "fee-payment", "return-before", "payment-before", "same-reference", "two-claims", "reissued",
        "also-repayment", "no-citation", "copied-owned-ends", "other-short", "longer-account"])
def test_disputed_payment_and_return_stay_separate(side, change):
    debit, back = _originals()
    (debit if side == "debit" else back).update(change)
    records = _read([debit, back], [debit, back])
    assert all(r["disposition"] == "accepted" and "reversal_pair_row" not in r["details"] for r in records)


@pytest.mark.parametrize("kind", ["failed", "damaged", "unknown-owner", "masked", "second-return"])
def test_no_current_row_may_win_by_being_nearest(kind):
    debit, back = _originals()
    rival = dict(debit, 交易时间="2026-02-04 09:00:00", 记账顺序号="3",
                 本笔交易后账面余额="100.00", 跨账簿事件参考号="")
    if kind == "failed":
        rival["交易状态"] = "失败"
    elif kind == "damaged":
        rival["交易时间"] = "2026-02-31 09:00:00"
    elif kind == "unknown-owner":
        rival["本方账号"] = ""
    elif kind == "masked":
        rival["收款账号"] = "SYN-***"
    else:
        rival = dict(back, 交易时间="2026-02-04 10:10:00", 本笔交易后账面余额="110.01",
                     交易流水号="SYN-OTHER-5", 记账顺序号="6")
    rows = [debit, back, rival]
    records = _read(rows, rows[:2] if kind in {"failed", "damaged"} else rows)
    assert not any(r["reason_code"] == "reversal_pair" for r in records)
    assert records[1]["details"]["reversal_role"] == "reversal"
    if kind in {"failed", "damaged"}:
        assert records[-1]["reason_code"] == ("failed_transaction" if kind == "failed" else "invalid_time")


@pytest.mark.parametrize("fee_balance,closing,paired", [
    ("89.96", "99.97", True), ("89.98", "99.97", False), ("89.96", "100.00", False),
])
def test_the_balance_must_run_through_a_fee(fee_balance, closing, paired):
    debit, back = _originals()
    fee = dict(debit, 交易时间="2026-02-04 10:01:00", 收款账号="SYN-BANK", 交易金额="0.03", 摘要="手续费",
               交易流水号="SYN-FEE-101", 记账顺序号="5", 本笔交易后账面余额=fee_balance, 跨账簿事件参考号="")
    rows = [dict(back, 本笔交易后账面余额=closing, 记账顺序号="6"), fee, debit]
    records = _read(rows, [fee] if paired else rows)
    assert [r["source_row"] for r in records if r["reason_code"] == "reversal_pair"] == ([2, 4] if paired else [])


@pytest.mark.parametrize("side,complete_first", [("debit", False), ("return", True)])
def test_a_complete_pair_supports_only_its_own_print(client, database, make_case, side, complete_first):
    cid = make_case()
    debit, back = _originals()
    single = debit if side == "debit" else back
    pair = ("whole.csv", _csv([back, debit]))
    short = ("one.csv", _csv([single]))
    first, second = (pair, short) if complete_first else (short, pair)
    one = register(client, cid, first)
    _settle(cid)
    if complete_first:
        assert _money(client, cid, 0) == []
    else:
        _money(client, cid, 1, CNY="10.01")
    two = register(client, cid, second)
    whole, partial = (one, two) if complete_first else (two, one)
    _settle(cid)
    for case in (cid, export_import(client, cid)[1]):
        cold_reopen(database)
        _settle(case)
        [observed] = _money(client, case, 0)
        assert observed["trade_no"] == single["交易流水号"]
        assert observed["source_ledger"]["economic_effect"] == "paired_cancellation"
        assert observed["balance"] == single["本笔交易后账面余额"]
        assert source_ledger.reversal_counts(int(case))["possible_reversal"] == 0
        assert "同一对冲正" in source_ledger.direction_question_note(int(case), int(observed["id"]))
        [source] = database.q_raw("select distinct source_id from import_records where case_id=? and reason_code='reversal_pair'", [case])
        assert (source["source_id"] == whole["source_id"]) == (case == cid)
        assert client.get(f"/api/v1/cases/{case}/sources/{source['source_id']}/file").status_code == (200 if case == cid else 404)
    _withdraw(client, cid, whole)
    [survivor] = _money(client, cid, 1, CNY="10.01")
    assert survivor["trade_no"] == single["交易流水号"] and survivor["source_ledger"] is None
    assert survivor["id"] == partial["rows"][2]["flow_id"]
    _withdraw(client, cid, partial)
    assert _money(client, cid, 0) == []


@pytest.mark.parametrize("zipped", [False, True])
def test_pair_evidence_is_bound_to_its_member(client, database, make_case, zipped):
    cid = make_case()
    debit, back = _originals()
    # Another member shifts the absolute record numbers in the ZIP.
    unrelated = dict(debit, 交易流水号="SYN-413178-USD", 交易金额="0.09", 交易币种="USD",
                     跨账簿事件参考号="", 收款账号="SYN-D")
    members = [("a.csv", _csv([unrelated])), ("pair.csv", _csv([back, debit]))]
    view, receipt = _upload(client, cid, members, zipped=zipped)
    assert receipt["readings"]["return_interval"] == "return-interval-v6"
    _, restored = export_import(client, cid)
    for case in (cid, restored):
        _settle(case)
        [only] = _money(client, case, 1, USD="0.09")
        assert only["trade_no"] == unrelated["交易流水号"]
        [source] = database.q_raw("select distinct source_id from import_records where case_id=? and reason_code='reversal_pair'", [case])
        journal = _get(client, case, f"imports/{source['source_id']}/records", member_path="pair.csv")["items"]
        assert [(r["record_no"], r["source_row"], r["flow_id"], r["details"]["reversal_pair_row"]) for r in journal] == [
            (2, 2, None, "3"), (3, 3, None, "2")]
        for r, row in zip(journal, [back, debit]):
            fact = json.loads(r["details"]["reversal_endpoints"])["flow"]
            assert (fact["payer_account"], fact["payee_account"]) == (row["付款账号"], row["收款账号"])
            assert (fact["trade_time"], fact["amount"], fact["balance"]) == (
                row["交易时间"], "10.01", row["本笔交易后账面余额"])
            assert fact["self_account"] == "SYN-A" and fact["currency"] == "CNY"
        assert (source["source_id"] == view["import_id"]) == (case == cid)


def _different_book():
    debit, back = _originals()
    back["本方账号"] = "SYN-B"
    fee = dict(debit, 交易时间="2026-02-04 10:07:00", 收款账号="SYN-BANK", 交易金额="0.03", 摘要="手续费",
               交易流水号="SYN-FEE-101", 记账顺序号="6", 本笔交易后账面余额="89.96", 跨账簿事件参考号="")
    return [debit, back, fee]


def test_each_frozen_reading_keeps_its_old_dispositions():
    rows = _different_book()
    for version in (False, 1, 2, 3):
        for structure in (*range(24, 33), True):
            prior = _plan(rows, version=version, structure=structure)
            assert [r["reason_code"] for r in prior["records"]] == ["reversal_pair", "reversal_pair", "transaction_valid"]
            assert [row["amount"] for row in prior["rows"]] == [Decimal("0.03")]
            assert not any("reversal_endpoints" in r["details"] or "reversal_book" in r["details"]
                           for r in prior["records"])
            assert "return_interval" not in table_import.source_readings(prior)
    current = _plan(rows)
    assert [row["amount"] for row in current["rows"]] == [Decimal("10.01"), Decimal("10.01"), Decimal("0.03")]
    assert table_import.source_readings(current)["return_interval"] == "return-interval-v6"


@pytest.fixture
def generation_115(monkeypatch):
    from contextlib import contextmanager
    from contextvars import ContextVar
    from app import return_interval
    from app.services import imports, upgrade_reread

    @contextmanager
    def previous():
        with monkeypatch.context() as old:
            old.setattr(return_interval, "_ACTIVE", ContextVar("return_v3", default=3))
            old.setattr(upgrade_reread, "REREAD_GENERATION", 115)
            old.setitem(imports._READING_GATES, return_interval.RECEIPT_KEY, (3, return_interval.REPREVIEW))
            yield
    return previous


@pytest.mark.parametrize("same_book", [True, False])
def test_previous_preview_has_no_authority_over_new_evidence(client, database, make_case, generation_115, same_book):
    from app import return_interval
    from test_automatic_table_import import preview
    from test_review_direction_fixes import _commit
    from test_upgrade_reread import facts

    cid = make_case()
    rows = _originals() if same_book else _different_book()
    with generation_115():
        view = preview(client, cid, _csv(rows))
    job = _commit(client, cid, view)
    assert job["stage"] == "error" and return_interval.REPREVIEW in json.dumps(job), job
    assert not any(facts(database, cid).values())


def test_p5_reread_then_one_click_return(client, database, make_case, generation_115):
    from app.services import upgrade_reread
    from test_repayment_lifecycle import receipt as active_reading
    from test_table_currency_region_lifecycle import receipt
    from test_upgrade_reread import facts, revert_current, status

    cid = make_case()
    raw = _csv(_different_book())
    with generation_115():
        original = register(client, cid, ("numbered.csv", raw))
    _settle(cid)
    [fee] = _money(client, cid, 1, CNY="0.03")
    assert fee["trade_no"] == "SYN-FEE-101"
    old = active_reading(database, cid)
    assert "return_interval" not in old and "table_structure" not in old
    assert original["profile"] == "funds-trace-table-v71" and old["table_decoding"] == "funds-trace-table-v69"
    saved, previous = facts(database, cid), receipt(client, cid, original["source_id"])
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    _settle(cid)
    now = status(client, cid)
    assert (now["state"], now["generation"]) == ("current", 128), now
    assert now["summary"]["by_currency"] == [
        {"currency": "CNY", "added": 2, "added_amount": "20.02", "removed": 0, "removed_amount": "0.00", "changed": 0}]
    assert active_reading(database, cid)["return_interval"] == "return-interval-v6"
    assert receipt(client, cid, original["source_id"]) == previous
    cold_reopen(database)
    _settle(cid)
    _money(client, cid, 3, CNY="20.05")
    assert not upgrade_reread.run_pending()["reread"]
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    _settle(cid)
    assert active_reading(database, cid) == old and facts(database, cid) == saved
    assert receipt(client, cid, original["source_id"]) == previous
    assert client.get(f"/api/v1/cases/{cid}/sources/{original['source_id']}/file").raise_for_status().content == raw
    _money(client, cid, 1, CNY="0.03")
    assert not upgrade_reread.run_pending()["reread"]


def test_late_rival_and_withdrawal_recheck_all_linked_originals(client, database, make_case):
    cid = make_case()
    debit, back = _originals()
    parts = [("d.csv", _csv([debit])), ("r.csv", _csv([back]))]
    _, short = _upload(client, cid, parts)
    original_ids = {r["id"] for r in _money(client, cid, 0)}
    assert len(original_ids) == 2
    _, whole = _upload(client, cid, [("full.csv", _csv([debit, back]))], zipped=True)
    assert {r["id"] for r in _money(client, cid, 0)} == original_ids
    rival = dict(debit, 交易时间="2026-02-04 09:00:00", 记账顺序号="3", 本笔交易后账面余额="100.00", 跨账簿事件参考号="")
    _, later = _upload(client, cid, [("rival.csv", _csv([rival]))])
    cold_reopen(database)
    _settle(cid)
    items = _money(client, cid, 3, CNY="30.03")
    assert all(r["source_ledger"] is None for r in items) and original_ids < {r["id"] for r in items}
    assert _get(client, cid, "stats")["certainty"]["open"]["cnt"] == 3
    _, disputed = export_import(client, cid)
    _settle(disputed)
    _money(client, disputed, 3, CNY="30.03")
    _withdraw(client, cid, later)
    assert {r["id"] for r in _money(client, cid, 0)} == original_ids
    _withdraw(client, cid, whole)
    assert {r["id"] for r in _money(client, cid, 0)} == original_ids
    _withdraw(client, cid, short)
    assert _money(client, cid, 0) == []
    _money(client, disputed, 3, CNY="30.03")


def test_tampered_pair_cannot_remove_a_payment_or_create_a_case(client, database, make_case, tmp_path):
    from test_feedback_package import _archive, _members, _mutate

    cid = make_case()
    debit, back = _originals()
    _upload(client, cid, [("prior.csv", _csv([debit]))])
    _upload(client, cid, [("full.csv", _csv([debit, back]))])
    _money(client, cid, 0)
    package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
    before = database.q_raw("select id from cases order by id")
    for sql in (
        """update entries set details_json=replace(details_json, 'SYN-B','SYN-C')
             where reason_code='reversal_pair' and source_row=2""",
        """update entries set details_json=json_merge_patch(details_json,'{"reversal_pair_row":"2"}')
             where reason_code='reversal_pair' and source_row=2""",
        """update entries set details_json=json_merge_patch(details_json,'{"reversal_endpoints":null}')
             where reason_code='reversal_pair' and source_row=3""",
    ):
        members = _members(package)
        _mutate(members, "import_records", sql, tmp_path)
        # Reseal the outer package, so the inner journal has to refuse it.
        denied = client.post("/api/cases/import", files={"file": ("proof.fundcase", _archive(members))})
        assert denied.status_code == 400 and "冲正原行" in denied.text, denied.text
        assert database.q_raw("select id from cases order by id") == before
    _money(client, cid, 0)


def test_damaged_write_rolls_back_before_retry(client, database, make_case, monkeypatch):
    from test_folder_evidence import complete, preview
    from test_upgrade_reread import facts

    cid = make_case()
    debit, back = _originals()
    _upload(client, cid, [("prior.csv", _csv([debit]))])
    original = facts(database, cid)
    view = preview(client, cid, [("pair.csv", _csv([debit, back]))], scope_bank=None, zipped=True)
    insert = database.insert_dataframe
    changed = []

    def damage(name, frame, columns):
        if name == "import_records" and not changed:
            for i, text in frame["details_json"].items():
                row = json.loads(text)
                if "reversal_endpoints" in row:
                    row["reversal_endpoints"] = row["reversal_endpoints"].replace("SYN-B", "SYN-other")
                    frame.at[i, "details_json"] = json.dumps(row, ensure_ascii=False)
                    changed.append(i)
                    break
        return insert(name, frame, columns)

    with monkeypatch.context() as broken:
        broken.setattr(database, "insert_dataframe", damage)
        outcome = complete(client, cid, view)
    assert changed and outcome["stage"] == "error", outcome
    cold_reopen(database)
    _settle(cid)
    assert facts(database, cid) == original
    _money(client, cid, 1, CNY="10.01")
    _upload(client, cid, [("pair.csv", _csv([debit, back]))], zipped=True)
    _money(client, cid, 0)


def test_new_debit_after_a_repeated_pair_survives(client, database, make_case):
    cid = make_case()
    debit, back = _originals()
    retry = dict(debit, 交易时间="2026-02-04 11:00:00", 本笔交易后账面余额="89.99",
                 记账顺序号="6", 摘要="重新支付", 跨账簿事件参考号="SYN-E6")
    _, prior = _upload(client, cid, [("d.csv", _csv([debit]))])
    view, whole = _upload(client, cid, [("detailed.csv", _csv([debit, back, retry]))], zipped=True)
    journal = _get(client, cid, f"imports/{view['import_id']}/records")["items"]
    assert [(r["source_row"], r["reason_code"]) for r in journal] == [
        (2, "reversal_pair"), (3, "reversal_pair"), (4, "transaction_valid")]
    cold_reopen(database)
    _settle(cid)
    for case in (cid, export_import(client, cid)[1]):
        _settle(case)
        both = _money(client, case, 1, CNY="10.01")
        assert len(both) == 2
        [new] = [row for row in both if not row["source_ledger"]]
        assert (new["trade_time"], new["summary"]) == (retry["交易时间"], "重新支付")
    _withdraw(client, cid, prior)
    [remaining] = _money(client, cid, 1, CNY="10.01")
    assert remaining["trade_time"] == retry["交易时间"]
    _withdraw(client, cid, whole)
    assert _money(client, cid, 0) == []


@pytest.mark.parametrize("whole_first", [False, True])
def test_either_export_can_precede_restore(client, database, make_case, whole_first):
    cid = make_case()
    debit, back = _originals()
    whole, single = ("whole.csv", _csv([debit, back])), ("single.csv", _csv([debit]))
    first, second = (whole, single) if whole_first else (single, whole)
    _upload(client, cid, [first], zipped=True)
    _, restored = export_import(client, cid)
    _settle(restored)
    later = register(client, restored, second)
    _settle(restored)
    cold_reopen(database)
    _settle(restored)
    [observed] = _money(client, restored, 0)
    assert observed["trade_no"] == debit["交易流水号"]
    assert observed["source_ledger"]["economic_effect"] == "paired_cancellation"
    _withdraw(client, restored, later)
    for case in (cid, restored):
        if whole_first:
            assert _money(client, case, 0) == []
        else:
            [payment] = _money(client, case, 1, CNY="10.01")
            assert payment["source_ledger"] is None


@pytest.mark.parametrize("folder", [True, False])
def test_a_previous_complete_pair_has_no_new_authority_until_reread(client, database, make_case, generation_115, folder):
    from app.services import upgrade_reread
    from test_table_currency_region_lifecycle import receipt
    from test_upgrade_reread import facts, revert_current, status

    cid = make_case()
    debit, back = _originals()
    inputs = [("d.csv", _csv([debit])), ("both.csv", _csv([debit, back]))]
    with generation_115():
        ids = [(_upload(client, cid, [part])[1] if folder else register(client, cid, part))["source_id"] for part in inputs]
    _settle(cid)
    saved = facts(database, cid)
    previous = {key: receipt(client, cid, key) for key in ids}
    assert all("return_interval" not in r["readings"] for r in previous.values())
    cold_reopen(database)
    _settle(cid)
    _money(client, cid, 1, CNY="10.01")
    _, old_copy = export_import(client, cid)
    _settle(old_copy)
    _money(client, old_copy, 1, CNY="10.01")
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    _settle(cid)
    current = status(client, cid)
    if folder:
        # A folder cannot be reproduced by a fresh single-file upload. P5
        # must keep the old interpretation until the operator checks it.
        from test_review_direction_fixes import _commit
        assert current["state"] == "none" and not current["revert_available"]
        assert {(r["source_id"], r["reason"]) for r in current["needs_review"]} == {
            (key, "reread_needs_review") for key in ids}
        assert facts(database, cid) == saved
        _money(client, cid, 1, CNY="10.01")
        for key in ids:
            view = client.post(f"/api/v1/cases/{cid}/reread/sources/{key}/preview").raise_for_status().json()
            assert _commit(client, cid, view)["stage"] == "done"
            _settle(cid)
        _money(client, cid, 0)
        _money(client, old_copy, 1, CNY="10.01")
        assert not status(client, cid)["needs_review"]
        assert all(receipt(client, cid, key) == value for key, value in previous.items())
        return
    assert (current["state"], current["generation"]) == ("current", 128), current
    assert current["summary"]["by_currency"] == [
        {"currency": "CNY", "added": 0, "added_amount": "0.00", "removed": 1, "removed_amount": "10.01", "changed": 0}]
    cold_reopen(database)
    _settle(cid)
    _money(client, cid, 0)
    _money(client, old_copy, 1, CNY="10.01")
    assert not upgrade_reread.run_pending()["reread"]
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    _settle(cid)
    _money(client, cid, 1, CNY="10.01")
    assert facts(database, cid) == saved
    assert all(receipt(client, cid, key) == value for key, value in previous.items())
    assert not upgrade_reread.run_pending()["reread"]


def _no_book(*rows):
    fields = ("交易时间", "付款账号", "收款账号", "交易金额", "交易币种", "交易流水号", "摘要")
    return [{key: r[key] for key in fields} for r in rows]


def test_two_numbered_ends_without_a_stated_owner_never_gain_one(client, database, make_case):
    cid = make_case()
    debit, back = _no_book(*_originals())
    single = register(client, cid, ("single.csv", _csv([debit])))
    _settle(cid)
    whole = register(client, cid, ("pair.csv", _csv([debit, back])))
    _settle(cid)
    assert len(whole["rows"]) == 2
    assert all(r["reason_code"] == "reversal_pair" for r in whole["rows"].values())
    _, restored = export_import(client, cid)
    for case in (cid, restored):
        _settle(case)
        [entry] = _money(client, case, 0)
        assert not entry["self_account"] and entry["balance"] is None
        assert entry["source_ledger"]["direction"] == "unknown"
    _withdraw(client, cid, whole)
    [again] = _money(client, cid, 1, CNY="10.01")
    assert again["id"] == single["rows"][2]["flow_id"] and again["source_ledger"] is None


@pytest.mark.parametrize("conflict", ["masked", "same-number-twice", "truncated", "name-contradiction"])
def test_missing_book_never_proves_an_uncertain_citation(conflict):
    debit, back = _no_book(*_originals())
    rows = [debit, back]
    if conflict == "masked":
        debit["收款账号"] = back["付款账号"] = "SYN-***123"
    elif conflict == "same-number-twice":
        rows.append(dict(debit, 交易时间="2026-02-04 09:30:00"))
    elif conflict == "truncated":
        back["摘要"] += "***"
    else:
        debit["收款人名称"] = "合成甲"
        back["付款人名称"] = "合成乙"
    _read(rows, rows)


@pytest.mark.parametrize("direct", [False, True])
def test_a_retained_old_payment_can_be_verified_by_a_new_complete_statement(
        client, database, make_case, generation_115, direct):
    from test_table_currency_region_lifecycle import receipt

    cid = make_case()
    debit, back = _originals()
    part = ("first.csv", _csv([debit]))
    with generation_115():
        if direct:
            source = register(client, cid, part)["source_id"]
            _settle(cid)
            old = receipt(client, cid, source)
            assert old["readings"]["table_decoding"] == "funds-trace-table-v69"
        else:
            first, old = _upload(client, cid, [part])
            source = first["import_id"]
    assert "return_interval" not in old["readings"]
    _, restored = export_import(client, cid)
    _settle(restored)
    [alone] = _money(client, restored, 1, CNY="10.01")
    _, full = _upload(client, restored, [("both.csv", _csv([debit, back]))], zipped=True)
    [removed] = _money(client, restored, 0)
    assert (removed["id"], removed["trade_time"], removed["balance"]) == (
        alone["id"], debit["交易时间"], "89.99")
    cold_reopen(database)
    _settle(restored)
    _money(client, restored, 0)
    _withdraw(client, restored, full)
    [previous] = _money(client, restored, 1, CNY="10.01")
    assert previous["id"] == alone["id"] and previous["source_ledger"] is None
    assert receipt(client, cid, source) == old


@pytest.mark.parametrize("different", ["owner", "balance", "subaccount", "bank", "direction", "event", "clock"])
def test_a_similar_booked_line_is_not_the_cancelled_print(different):
    from app import two_ended_reversals as evidence

    debit, back = _originals()
    prior = dict(debit)
    if different == "owner":
        prior["本方账号"] = "SYN-B"
    if different == "balance":
        prior["本笔交易后账面余额"] = "89.98"
    if different == "subaccount":
        prior["本方卡号"] = "SYN000991_2"
        debit["本方卡号"] = back["本方卡号"] = "SYN000991_1"
    if different == "bank":
        prior["本方开户银行"] = "Other synthetic bank"
    if different == "direction":
        prior.update(付款账号="SYN-B", 收款账号="SYN-A")
    if different == "event":
        prior["跨账簿事件参考号"] = "SYN-E7"
    if different == "clock":
        prior["交易时间"] += "+08:00"
    statement = _plan([debit, back])
    assert not statement["rows"]
    pair = json.loads(statement["records"][0]["details"]["reversal_endpoints"])
    short = _plan([prior])
    [row] = short["rows"]
    context = evidence.read_book(short["records"][0]["details"]["reversal_book"])
    assert context != pair["book"] or table_import.flow_digest(row) != table_import.flow_digest(pair["flow"])


def test_conflicting_prints_survive_together_in_the_restored_case(client, make_case):
    # Seven distinct serials. In each case a fact of the independently
    # registered row contradicts the otherwise matching complete statement.
    debit, back = _originals()
    prior, pairs = [], []
    # The other endpoint's own book with the same scoped reference
    # would independently corroborate the payment (FT124).
    variants = [{"本方账号": "SYN-OTHER-9"}, {"本笔交易后账面余额": "89.98"}, {"本方卡号": "SYN000991_2"},
                {"本方开户银行": "Other synthetic bank"}, {"收款账号": "SY-NB"}, {"跨账簿事件参考号": "SYN-OTHER-42"},
                {"交易时间": "2026-02-10 10:00:00+08:00"}]
    for i, change in enumerate(variants):
        day = f"2026-02-{4 + i:02d}"
        number = f"SYN-NEW-10{i}"
        one = dict(debit, 交易时间=f"{day} 10:00:00", 交易流水号=number, 跨账簿事件参考号=f"SYN-R{i}1")
        other = dict(back, 交易时间=f"{day} 10:06:00", 交易流水号=f"SYN-CANCEL-10{i}", 摘要=f"冲正 原交易流水号：{number}")
        if "本方卡号" in change:
            one["本方卡号"] = other["本方卡号"] = "SYN000991_1"
        pairs.extend([one, other])
        prior.append(dict(one, **change))
    cid = make_case()
    _upload(client, cid, [("separate.csv", _csv(prior))])
    view, _ = _upload(client, cid, [("long.csv", _csv(pairs))], zipped=True)
    records = _get(client, cid, f"imports/{view['import_id']}/records")["items"]
    assert len(records) == 14 and all(r["reason_code"] == "reversal_pair" for r in records)
    _, restored = export_import(client, cid)
    for case in (cid, restored):
        _settle(case)
        kept = _money(client, case, 7, CNY="70.07")
        assert {r["trade_no"] for r in kept} == {r["交易流水号"] for r in prior}
        assert all(r["source_ledger"] is None for r in kept)


@pytest.mark.parametrize("citation", ["原交易流水号", "原交易编号", "原业务流水号"])
def test_cited_number_retains_its_meaning_after_the_parser_returns(citation):
    from app import two_ended_reversals as evidence

    debit, back = _originals()
    back["摘要"] = f"冲正 {citation}：SYN-4-SYN-A"
    plan = _plan([debit, back])
    assert not plan["rows"] and len(plan["records"]) == 2
    [member] = plan["members"]
    pairs = evidence.Pairs()
    saved = []
    for r in plan["records"]:
        pair = pairs.add("test", r["member_path"], member["sha256"], r["source_row"], r["record_no"],
                         r["disposition"], r["reason_code"], r["details"])
        if pair:
            saved.append(pair)
    pairs.finish()
    [(original, returned)] = saved
    assert original["trade_no"] == debit["交易流水号"] and returned["summary"] == back["摘要"]


@pytest.mark.parametrize("changes,reason", [
    ({"交易状态": "失败"}, "failed_transaction"),
    ({"交易状态": "处理中"}, "transaction_valid"),
    ({"摘要": "冲正失败 原交易流水号：SYN-4-SYN-A"}, "transaction_valid"),
    ({"是否冲正": "否"}, "transaction_valid"),
    ({"系统提示": "支付失败"}, "transaction_valid"),
    ({"交易流水号": "SYN-CANCELLED-101"}, "transaction_valid"),
    ({"交易流水号": "FAILED-CANCEL-101"}, "transaction_valid"),
])
def test_a_number_cannot_override_a_failed_or_uncertain_return(changes, reason):
    debit, back = _originals()
    back["交易流水号"] = "BANK-CANCEL-1442"
    back.update(changes)
    rows = [debit, back]
    records = _read(rows, [debit] if reason == "failed_transaction" else rows)
    assert records[0]["reason_code"] == "transaction_valid" and records[1]["reason_code"] == reason
    assert not any("reversal_endpoints" in row["details"] for row in records)


@pytest.mark.parametrize("state", ["failed", "unread"])
@pytest.mark.parametrize("different", ["currency", "amount"])
def test_a_different_known_movement_cannot_compete_by_number_alone(state, different):
    debit, back = _originals()
    rival = dict(debit, 交易时间="2026-02-04 09:50:00", 记账顺序号="3", 跨账簿事件参考号="")
    if different == "currency":
        rival["交易币种"] = "USD"
    else:
        rival["交易金额"] = "0.07"
    if state == "failed":
        rival["交易状态"] = "失败"
    else:
        rival["交易时间"] = "2026-13-04 10:00:00"
    first = _read([rival, debit, back], [])
    if state == "unread":
        # The FT164 header exception requires a readable clock. Here the
        # entire region waits, so no row is even eligible for pairing.
        assert [(r["disposition"], r["reason_code"]) for r in first] == [("unresolved", "ambiguous_region_header")] * 3
    else:
        assert [(r["source_row"], r["reason_code"]) for r in first] == [
            (2, "failed_transaction"), (3, "reversal_pair"), (4, "reversal_pair")]
    last = _read([debit, back, rival], [])
    assert [(r["source_row"], r["reason_code"]) for r in last] == [
        (2, "reversal_pair"), (3, "reversal_pair"), (4, "failed_transaction" if state == "failed" else "invalid_time")]


@pytest.mark.parametrize("kind", ["ordinary", "bare"])
def test_an_unqualified_midnight_cannot_prove_a_numbered_same_day_return(kind):
    rows = list(_originals())
    if kind == "bare":
        rows = _no_book(*rows)
    rows[0]["交易时间"] = "2026-02-04 00:00:00"
    _read(rows, rows)


def test_repeated_proof_is_rechecked_after_each_withdrawal(client, database, make_case):
    cid = make_case()
    debit, back = _originals()
    one = ("debit.csv", _csv([debit]))
    _, old = _upload(client, cid, [one])
    [before] = _money(client, cid, 1, CNY="10.01")
    _, complete = _upload(client, cid, [("complete.csv", _csv([debit, back]))])
    _, more = _upload(client, cid, [("other.csv", _csv([back, debit]))], zipped=True)
    _money(client, cid, 0)
    _withdraw(client, cid, complete)
    cold_reopen(database)
    _settle(cid)
    [copy] = _money(client, cid, 0)
    assert copy["id"] == before["id"]
    assert "other.csv" in source_ledger.direction_question_note(int(cid), int(copy["id"]))
    _withdraw(client, cid, more)
    [kept] = _money(client, cid, 1, CNY="10.01")
    assert kept["id"] == before["id"] and kept["source_ledger"] is None
    _withdraw(client, cid, old)
    assert _money(client, cid, 0) == []


def test_changed_clock_cells_are_not_a_second_proof():
    from app.two_ended_reversals import Pairs

    plan = _plan(_originals())
    [member] = plan["members"]
    paid, back = plan["records"]
    before = dict(paid["details"])
    clock = json.loads(before["source_time_evidence"])
    [cell] = clock["values"]
    assert cell["raw"] == cell["wall_clock"] == "2026-02-04 10:00:00"
    cell["raw"] = cell["wall_clock"] = "2026-02-04 11:00:00"
    before["source_time_evidence"] = json.dumps(clock, separators=(",", ":"), ensure_ascii=False)
    pairs = Pairs()
    with pytest.raises(ValueError):
        for r, details in ((paid, before), (back, back["details"])):
            pairs.add("one", r["member_path"], member["sha256"], r["source_row"], r["record_no"],
                      r["disposition"], r["reason_code"], details)
        pairs.finish()


@pytest.mark.parametrize("prior", ["neither", "payment", "return"])
def test_late_original_reopens_the_physical_pair_exactly_once(client, database, make_case, prior):
    from test_table_currency_region_lifecycle import receipt
    from app.services import upgrade_reread

    cid = make_case()
    debit, back = _originals()
    rival = dict(debit, 交易时间="2026-02-04 09:00:00", 记账顺序号="3",
                 本笔交易后账面余额="100.00", 跨账簿事件参考号="")
    single = None
    if prior != "neither":
        _, single = _upload(client, cid, [("one.csv", _csv([debit if prior == "payment" else back]))])
    view, complete = _upload(client, cid, [("both.csv", _csv([debit, back]))])
    path = f"imports/{view['import_id']}/records"
    journal = _get(client, cid, path)["items"]
    assert len(journal) == 2 and all(r["flow_id"] is None for r in journal)
    _money(client, cid, 0)
    _, later = _upload(client, cid, [("rival.csv", _csv([rival]))])
    originals = _get(client, cid, path)["items"]
    assert [(r["disposition"], r["reason_code"], r["details"]) for r in originals] == [
        ("non_transaction", "reversal_pair", r["details"]) for r in journal]
    assert receipt(client, cid, view["import_id"]) == complete
    expected = [(r["交易时间"], r["付款账号"], r["收款账号"], r["本笔交易后账面余额"]) for r in (rival, debit, back)]
    _, restored = export_import(client, cid)
    expected_ids = None
    for case in (cid, restored, cid):
        cold_reopen(database)
        _settle(case)
        items = _money(client, case, 3, CNY="30.03")
        assert sorted((r["trade_time"], r["raw_payer_account"], r["raw_payee_account"], r["balance"]) for r in items) == expected
        certainty = _get(client, case, "stats")["certainty"]
        assert certainty["confirmed"]["cnt"] == 0
        assert certainty["open"] == {"cnt": 3, "amount_totals": [{"currency": "CNY", "count": 3, "amount": "30.03"}]}
        for item in items:
            sources = _get(client, case, f"flows/{item['id']}/sources")["items"]
            assert sources and all(s["source_available"] == (case == cid) for s in sources)
        if case == cid:
            ids = {r["id"] for r in items}
            if expected_ids is not None:
                assert ids == expected_ids
            expected_ids = ids
    assert not upgrade_reread.run_pending()["reread"]
    _withdraw(client, cid, later)
    _money(client, cid, 0)
    _money(client, restored, 3, CNY="30.03")
    _withdraw(client, cid, complete)
    if single:
        [remaining] = _money(client, cid, 1, CNY="10.01")
        assert remaining["trade_time"] == (debit if prior == "payment" else back)["交易时间"]
        _withdraw(client, cid, single)
    assert _money(client, cid, 0) == []
    _, empty = export_import(client, cid)
    _settle(empty)
    assert _money(client, empty, 0) == []


@pytest.mark.parametrize("kind,expected", [
    ("failed", 2), ("bad-clock", 2), ("other-amount", 0), ("other-currency", 0), ("second-return", 3),
])
def test_a_held_rival_cannot_win_or_disappear_on_another_export(client, make_case, kind, expected):
    cid = make_case()
    debit, back = _originals()
    rival = dict(debit, 交易时间="2026-02-04 09:00:00", 记账顺序号="3",
                 本笔交易后账面余额="100.00", 跨账簿事件参考号="")
    if kind == "second-return":
        rival = dict(back, 交易时间="2026-02-04 11:00:00", 本笔交易后账面余额="110.01",
                     交易流水号="SYN-SECOND-RETURN", 记账顺序号="6")
    elif kind == "bad-clock":
        rival["交易时间"] = "2026-13-04 09:00:00"
    else:
        rival["交易状态"] = "失败"
        if kind == "other-amount":
            rival["交易金额"] = "0.07"
        if kind == "other-currency":
            rival["交易币种"] = "USD"
    _, pair = _upload(client, cid, [("whole.csv", _csv([debit, back]))])
    view, later = _upload(client, cid, [("additional.csv", _csv([rival]))])
    [attempt] = _get(client, cid, f"imports/{view['import_id']}/records")["items"]
    assert attempt["reason_code"] == {"second-return": "transaction_valid", "bad-clock": "invalid_time"}.get(
        kind, "failed_transaction")
    if expected:
        items = _money(client, cid, expected, CNY="20.02" if expected == 2 else "30.03")
        # A word without a digit is not an issued number. The journal
        # must nevertheless retain its full original text.
        numbers = {debit["交易流水号"], back["交易流水号"]}
        if kind == "second-return":
            numbers.add("")
            [cell] = json.loads(attempt["details"]["source_field_evidence"])
            assert (cell["field"], cell["raw"]) == ("trade_no", rival["交易流水号"])
        assert {r["trade_no"] for r in items} == numbers
    else:
        assert _money(client, cid, 0) == []
    _withdraw(client, cid, later)
    _money(client, cid, 0)
    _withdraw(client, cid, pair)
    assert not _money(client, cid, 0)


def test_a_previous_rival_counts_when_the_full_statement_arrives(client, make_case):
    cid = make_case()
    debit, back = _originals()
    rival = dict(debit, 交易时间="2026-02-04 09:00:00", 记账顺序号="3",
                 本笔交易后账面余额="100.00", 跨账簿事件参考号="")
    _, first = _upload(client, cid, [("earlier.csv", _csv([rival]))])
    _, pair = _upload(client, cid, [("both.csv", _csv([debit, back]))], zipped=True)
    items = _money(client, cid, 3, CNY="30.03")
    assert {r["trade_time"] for r in items} == {r["交易时间"] for r in (rival, debit, back)}
    _withdraw(client, cid, pair)
    [left] = _money(client, cid, 1, CNY="10.01")
    assert left["trade_time"] == rival["交易时间"]
    _withdraw(client, cid, first)
    assert not _money(client, cid, 0)


@pytest.mark.parametrize("kind", ["ownerless", "masked-owner", "masked-party", "other-time-basis", "second-serial"])
def test_an_unexcluded_claimant_keeps_every_original_open(client, database, make_case, kind):
    cid = make_case()
    debit, back = _originals()
    other = dict(debit, 交易时间="2026-02-04 09:00:00", 记账顺序号="3",
                 本笔交易后账面余额="100.00", 跨账簿事件参考号="")
    if kind == "ownerless":
        del other["本方账号"], other["本方开户银行"]
    elif kind == "masked-owner":
        other["本方账号"] = "SYN-***"
    elif kind == "masked-party":
        other["收款账号"] = "SYN-B***"
    elif kind == "other-time-basis":
        other["交易时间"] += "+08:00"
    else:
        other = dict(back, 交易流水号="SYN-SECOND-124")
    _upload(client, cid, [("pair.csv", _csv([debit, back]))])
    _, additional = _upload(client, cid, [("other.csv", _csv([other]))])
    cold_reopen(database)
    _settle(cid)
    rows = _money(client, cid, 3, CNY="30.03")
    assert {row["trade_no"] for row in rows} == {r["交易流水号"] for r in (debit, back, other)}
    assert {q["flow_id"] for q in source_ledger.open_questions(int(cid))} == {r["id"] for r in rows}
    certainty = _get(client, cid, "stats")["certainty"]
    assert certainty["confirmed"]["cnt"] == 0 and certainty["open"]["cnt"] == 3
    _withdraw(client, cid, additional)
    _money(client, cid, 0)
    assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == 0


def test_the_counterparty_receipt_in_the_same_statement_survives(client, make_case):
    cid = make_case()
    debit, back = _originals()
    received = dict(debit, 本方账号="SYN-B", 交易流水号="SYN-CREDIT-4", 本笔交易后账面余额="210.01")
    _upload(client, cid, [("both-books.csv", _csv([debit, back, received]))])
    rows = _money(client, cid, 2, CNY="20.02")
    assert sum(r["granularity"] == "confirmed_event" for r in rows) == 1
    assert all(r["source_ledger"] is None for r in rows)
    assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == 1


@pytest.mark.parametrize("rival,short_first", [("payment", False), ("return", False), ("payment", True), ("return", True)])
def test_two_complete_exports_cannot_both_cancel_the_same_original(client, database, make_case, rival, short_first):
    cid = make_case()
    debit, back = _originals()
    if rival == "payment":
        additional = dict(debit, 交易时间="2026-02-04 09:00:00", 记账顺序号="3", 跨账簿事件参考号="SYN-E3")
        shared, pair = back, [additional, back]
    else:
        additional = dict(back, 交易时间="2026-02-04 11:06:00", 记账顺序号="6", 交易流水号="SYN-RETURN114")
        shared, pair = debit, [debit, additional]
    if short_first:
        _, part = _upload(client, cid, [("one.csv", _csv([shared]))])
        [prior] = _money(client, cid, 1, CNY="10.01")
    _, first = _upload(client, cid, [("both.csv", _csv([debit, back]))])
    _money(client, cid, 0)
    _, second = _upload(client, cid, [("other.csv", _csv(pair))], zipped=True)
    _, restored = export_import(client, cid)
    for case in (cid, restored):
        cold_reopen(database)
        _settle(case)
        rows = _money(client, case, 3, CNY="30.03")
        assert sorted((r["trade_no"], r["trade_time"]) for r in rows) == sorted(
            (r["交易流水号"], r["交易时间"]) for r in (debit, back, additional))
        assert _get(client, case, "stats")["certainty"]["open"]["cnt"] == 3
        if short_first and case == cid:
            assert prior["id"] in {r["id"] for r in rows}
    # In either withdrawal order a single local proof remains.
    removed, remaining = (first, second) if short_first else (second, first)
    _withdraw(client, cid, removed)
    _money(client, cid, 0)
    _money(client, restored, 3, CNY="30.03")
    _withdraw(client, cid, remaining)
    if short_first:
        [kept] = _money(client, cid, 1, CNY="10.01")
        assert kept["id"] == prior["id"] and kept["source_ledger"] is None
        _withdraw(client, cid, part)
    assert _money(client, cid, 0) == []


def test_disjoint_pairs_reusing_a_serial_do_not_contest_each_other(client, make_case):
    cid = make_case()
    debit, back = _originals()
    later = [dict(debit, 交易时间="2026-05-04 10:00:00", 跨账簿事件参考号="SYN-E54"),
             dict(back, 交易时间="2026-05-04 10:06:00", 交易流水号="SYN-RETURN543")]
    view, _ = _upload(client, cid, [("first.csv", _csv([debit, back])), ("later.csv", _csv(later))], zipped=True)
    records = _get(client, cid, f"imports/{view['import_id']}/records")["items"]
    assert len(records) == 4 and all(r["reason_code"] == "reversal_pair" and not r["flow_id"] for r in records)
    assert not _money(client, cid, 0) and not source_ledger.open_questions(int(cid))


def test_a_new_print_while_the_original_is_disputed_is_no_fourth_payment(client, database, make_case):
    cid = make_case()
    debit, back = _originals()
    rival = dict(debit, 交易时间="2026-02-04 09:00:00", 记账顺序号="3",
                 本笔交易后账面余额="100.00", 跨账簿事件参考号="")
    _, pair = _upload(client, cid, [("both.csv", _csv([debit, back]))])
    _, doubt = _upload(client, cid, [("earlier.csv", _csv([rival]))])
    _money(client, cid, 3, CNY="30.03")
    _, printed = _upload(client, cid, [("reprint.csv", _csv([debit]))], zipped=True)
    _money(client, cid, 3, CNY="30.03")
    _, restored = export_import(client, cid)
    _settle(restored)
    _money(client, restored, 3, CNY="30.03")
    _withdraw(client, cid, doubt)
    _money(client, cid, 0)
    _withdraw(client, cid, pair)
    cold_reopen(database)
    _settle(cid)
    [survivor] = _money(client, cid, 1, CNY="10.01")
    assert (survivor["trade_time"], survivor["trade_no"]) == (debit["交易时间"], debit["交易流水号"])
    _withdraw(client, cid, printed)
    assert not _money(client, cid, 0)


def test_a_separately_identified_subaccount_is_no_rival(client, make_case):
    debit, back = _originals()
    debit["本方卡号"] = back["本方卡号"] = "SYN000991_1"
    independent = dict(debit, 交易时间="2026-02-04 09:00:00", 本方卡号="SYN000991_2",
                       本笔交易后账面余额="100.00", 记账顺序号="3", 跨账簿事件参考号="")
    cid = make_case()
    _upload(client, cid, [("one.csv", _csv([debit, back]))])
    _upload(client, cid, [("two.csv", _csv([independent]))])
    [other] = _money(client, cid, 1, CNY="10.01")
    assert other["trade_time"] == independent["交易时间"]
    all_rows = _read([independent, debit, back], [independent])
    assert [r["source_row"] for r in all_rows if r["reason_code"] == "reversal_pair"] == [3, 4]


@pytest.mark.parametrize("retry_first", [False, True])
def test_each_complete_member_can_locate_the_new_debit(client, make_case, retry_first):
    debit, back = _originals()
    later = dict(debit, 交易时间="2026-02-04 11:00:00", 记账顺序号="6",
                 摘要="重新支付", 跨账簿事件参考号="SYN-E6")
    pair = [debit, back]
    extended = [*pair, later]
    cid = make_case()
    _upload(client, cid, [("prior.csv", _csv([debit]))])
    a, b = (extended, pair) if retry_first else (pair, extended)
    view, _ = _upload(client, cid, [("a.csv", _csv(a)), ("b.csv", _csv(b))], zipped=True)
    records = _get(client, cid, f"imports/{view['import_id']}/records")["items"]
    assert len(records) == 5 and sum(r["reason_code"] == "reversal_pair" for r in records) == 4
    items = _money(client, cid, 1, CNY="10.01")
    [active] = [r for r in items if not r["source_ledger"]]
    assert active["trade_time"] == later["交易时间"] and active["summary"] == later["摘要"]


@pytest.mark.parametrize("field,mask", [
    ("本方卡号", "0008****27"), ("子账号", "9**7"), ("交易流水号", "12345X67890")])
def test_repeating_a_mask_cannot_supply_a_whole_number(field, mask):
    debit, back = _originals()
    debit[field] = mask
    if field == "交易流水号":
        back["摘要"] = "冲正 原交易流水号：" + mask
    else:
        back[field] = mask
    records = _read([debit, back], [debit, back])
    assert not any(r["reason_code"] == "reversal_pair" for r in records)


def test_an_interruption_after_reopening_is_atomic(client, database, make_case, monkeypatch):
    from test_folder_evidence import complete, preview
    from test_upgrade_reread import facts

    cid = make_case()
    debit, back = _originals()
    rival = dict(debit, 交易时间="2026-02-04 09:00:00", 记账顺序号="3",
                 本笔交易后账面余额="100.00", 跨账簿事件参考号="")
    _upload(client, cid, [("both.csv", _csv([debit, back]))])
    assert _money(client, cid, 0) == []
    registered = facts(database, cid)
    member = ("earlier.csv", _csv([rival]))
    view = preview(client, cid, [member], scope_bank=None)
    publish = source_ledger.reopen_numbered_return
    created = []

    def interrupted(case_id, originals):
        publish(case_id, originals)
        created.extend((o["position"], o["amount"]) for o in originals)
        raise RuntimeError("Synthetic stop after publication of the two observations")

    with monkeypatch.context() as stop:
        stop.setattr(source_ledger, "reopen_numbered_return", interrupted)
        result = complete(client, cid, view)
    assert result["stage"] == "error" and sorted(created) == [(2, Decimal("10.01")), (3, Decimal("10.01"))]
    cold_reopen(database)
    _settle(cid)
    assert facts(database, cid) == registered and not _money(client, cid, 0)
    _, retried = _upload(client, cid, [member])
    _money(client, cid, 3, CNY="30.03")
    _withdraw(client, cid, retried)
    _money(client, cid, 0)


def test_a_v89_cache_cannot_hide_masked_parties_on_open(client, database, make_case, generation_115, monkeypatch):
    from app import account_keys, counterparty, mirror_pairs, two_ended_reversals

    debit, back = _originals()
    debit["收款账号"] = back["付款账号"] = "SYN-??123"
    cid = make_case()
    # The literal condition of v89 accepted these question marks. A closed
    # database written by that version was independently checked on upgrade.
    with generation_115(), monkeypatch.context() as old:
        old.setattr(mirror_pairs, "POLICY", "ledger-mirror-pairs-v89")
        old.setattr(two_ended_reversals, "whole", lambda end: counterparty.given(end) and
                    not account_keys.masked(end) and account_keys.partial_number(end) is None)
        _upload(client, cid, [("debit.csv", _csv([debit])), ("back.csv", _csv([back]))])
        assert len(_money(client, cid, 0)) == 2
        assert database.q_raw("select policy from mirror_state where case_id=?", [cid]) == [
            {"policy": "ledger-mirror-pairs-v89"}]
    for _ in range(2):
        cold_reopen(database)
        _settle(cid)
        assert len(_money(client, cid, 2, CNY="20.02")) == 2
        assert database.q_raw("select policy from mirror_state where case_id=?", [cid]) == [
            {"policy": "ledger-mirror-pairs-v101"}]
