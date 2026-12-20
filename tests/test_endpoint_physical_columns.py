"""An instrument belongs to its physical column, even after a user edits the mapping."""
import io
import json

import pytest

from app import import_preview_cache, table_archive, table_import
from test_automatic_table_import import preview
from test_bank_endpoint_competition import BAD, GOOD, HEAD as COUNTER
from test_bank_own_mixed import ACCOUNT, CARD, HEAD, LEG, OTHER, PEER, _open
from test_cross_source_support import cold_reopen
from test_folder_evidence import archive, complete
from test_import_bank_column_roles import _selection
from test_signed_amount_direction import _csv, _observations, _records


def _post(client, database, cid, view, expected):
    import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == len(expected)
    cold_reopen(database)
    receipt = job["result"]
    base = f"/api/v1/cases/{cid}"
    assert client.get(base + f"/imports/{view['import_id']}").raise_for_status().json()["result"] == receipt
    assert receipt["readings"]["bank_endpoints"] == "bank-endpoints-v9"
    rows = sorted(_observations(client, cid), key=lambda r: r["trade_time"])
    assert [(r["raw_payer_account"], r["raw_payee_account"], r["currency"], r["amount"])
            for r in rows] == expected
    return receipt, _records(client, cid, view)


def _withdraw(client, cid, view, receipt):
    client.delete(f"/api/v1/cases/{cid}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": receipt["batch_id"]}).raise_for_status()
    assert not _observations(client, cid)


@pytest.mark.parametrize("carrier,heading", [
    ("csv", "交易帐号"), ("xlsx", "本方银行账号"), ("zip_csv", "本人账号"), ("dir_csv", "客户帐号")])
def test_joined_card_and_account_follow_the_physical_columns(client, database, make_case, carrier, heading):
    cid = make_case()
    rows = [LEG, [OTHER, ACCOUNT, "20260721 10:15:51", *LEG[3:]], [ACCOUNT, ACCOUNT, "20260721 10:16:00", *LEG[3:]]]
    view = _open(client, cid, carrier, [HEAD[0], heading, *HEAD[2:]], rows)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2, "conflicting_field": 1}
    assert view["table_summary"]["currency_totals"] == {"USD": "24.68"}
    receipt, records = _post(client, database, cid, view, [(ACCOUNT, PEER, "USD", "12.34")] * 2)
    assert records[3]["flow_id"] is None
    cells = database.q_raw("""select account_column,account_value,joined_column,joined_value,joined_shape
        from import_identity_cells where case_id=? and side='self' order by record_no""", [cid])
    assert [(r["account_column"], r["account_value"], r["joined_column"], r["joined_value"], r["joined_shape"])
            for r in cells] == [(2, ACCOUNT, 1, value, shape)
                                for value, shape in [(CARD, "card"), (OTHER, "account"), (ACCOUNT, "account")]]
    assert not database.q_raw("select 1 from flow_source_cards where case_id=?", [cid])
    assert not database.q_raw("select 1 from card_account_bindings where case_id=?", [cid])
    _withdraw(client, cid, view, receipt)


@pytest.mark.parametrize("carrier", ["csv", "zip_csv"])
@pytest.mark.parametrize("heading", ["交易对手方账号", "对方账户余额"])
def test_counterparty_full_label_and_balance(client, database, make_case, carrier, heading):
    cid = make_case()
    amounts = heading.endswith("余额")
    rows = [[*BAD[:-1], "3.50"], [*GOOD[:-1], "7.25"]] if amounts else [BAD, GOOD]
    view = _open(client, cid, carrier, [*COUNTER, heading], rows)
    expected = [("000202", "000101", "USD", "2.01")]
    if amounts:
        expected.insert(0, ("000101", "000201", "CNY", "1.02"))
    receipt, records = _post(client, database, cid, view, expected)
    if not amounts:
        assert (records[2]["reason_code"], records[2]["flow_id"]) == ("conflicting_field", None)
    _withdraw(client, cid, view, receipt)


@pytest.mark.parametrize("other", ["本端账号", "交易账号", "本人账号"])
def test_third_column_cannot_remove_a_same_tier_contradiction(client, database, make_case, other):
    cid = make_case()
    header = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", other, "往来编号"]
    raw = _csv(header, [["2026-07-01 10:00:00", "111111", "222222", "123.41", "付", "333333", "444444"]])
    view = preview(client, cid, raw)
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1}
    base = f"/api/v1/cases/{cid}"
    api = base + f"/imports/{view['import_id']}"
    body = _selection(view, self_account="往来编号")
    edited = client.post(api + "/preview", json=body).raise_for_status().json()
    assert edited["mapping"]["self_account"] == "往来编号" and not edited["automatic"]
    assert edited["table_summary"]["reason_counts"] == {"conflicting_field": 1}
    assert client.post(api + "/commit", json=body).status_code == 409
    receipt, records = _post(client, database, cid, edited, [])
    assert records[2]["flow_id"] is None
    evidence = json.loads(records[2]["details"]["source_field_evidence"])
    assert {(2, "111111"), (6, "333333"), (7, "444444")} <= {(c["column_index"], c["raw"]) for c in evidence}
    [choice] = [e for e in receipt["table_summary"]["mapping_evidence"]
                if e["field"] == "self_account" and e["basis"] == "manual_override"]
    assert (choice["column_index"], choice["original_column_index"]) == ("7", "2")
    assert client.get(base + f"/sources/{view['import_id']}/file").raise_for_status().content == raw
    _withdraw(client, cid, view, receipt)


@pytest.mark.parametrize("carrier", ["csv", "zip_csv"])
def test_each_region_rebinds_all_three_own_columns(client, database, make_case, carrier):
    cid = make_case()
    head = [*HEAD, "本方银行账号", "本人账号"]
    order = [8, 5, 0, 3, 9, 1, 4, 2, 6, 7]
    first = [*LEG, ACCOUNT, ACCOUNT]
    second = [CARD, OTHER, "20260721 10:16:00", *LEG[3:], OTHER, OTHER]
    bad = [*second[:2], "20260721 10:17:00", *second[3:-2], ACCOUNT, OTHER]
    rows = [first, *[[row[i] for i in order] for row in (head, second, bad)]]
    view = _open(client, cid, carrier, head, rows)
    assert view["table_summary"]["reason_counts"] == {
        "transaction_valid": 2, "repeated_header": 1, "conflicting_field": 1}
    receipt, records = _post(client, database, cid, view, [
        (ACCOUNT, PEER, "USD", "12.34"), (OTHER, PEER, "USD", "12.34")])
    assert records[5]["flow_id"] is None
    assert {c["column_index"] for c in json.loads(records[5]["details"]["source_field_evidence"])} >= {1, 3, 5, 6}
    _withdraw(client, cid, view, receipt)


@pytest.mark.parametrize("carrier", ["csv", "zip_csv"])
def test_two_independent_checked_accounts_cannot_be_lost_behind_a_card(client, database, make_case, carrier):
    cid = make_case()
    head = [HEAD[0], "本人账号", *HEAD[2:], "客户帐号"]
    rows = [[*LEG, ACCOUNT], [CARD, OTHER, "20260721 10:16:00", *LEG[3:], ACCOUNT]]
    view = _open(client, cid, carrier, head, rows)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1, "conflicting_field": 1}
    receipt, records = _post(client, database, cid, view, [(ACCOUNT, PEER, "USD", "12.34")])
    assert records[3]["flow_id"] is None
    _withdraw(client, cid, view, receipt)


def test_only_an_independent_card_binds_and_card_shaped_accounts_still_compete(client, database, make_case):
    cid = make_case()
    head = [HEAD[0], "交易帐号", *HEAD[2:], "交易卡号", "本方银行账号"]
    rows = [[*LEG, CARD, ACCOUNT],
            [CARD, ACCOUNT, "20260721 10:16:00", *LEG[3:], "5555555555554444", ACCOUNT],
            [CARD, CARD, "20260721 10:17:00", *LEG[3:], CARD, ACCOUNT]]
    view = _open(client, cid, "xlsx", head, rows)
    receipt, records = _post(client, database, cid, view, [(ACCOUNT, PEER, "USD", "12.34")])
    assert [records[n]["reason_code"] for n in (3, 4)] == ["conflicting_field"] * 2
    assert database.q_raw("select card, account from card_account_bindings where case_id=?", [cid]) == [
        {"card": CARD, "account": ACCOUNT}]
    _withdraw(client, cid, view, receipt)
    assert not database.q_raw("select 1 from card_account_bindings where case_id=?", [cid])


def test_manual_correction_of_a_single_column_still_works(client, database, make_case):
    cid = make_case()
    raw = _csv([*COUNTER, "往来编号"], [[*BAD[:-1], "000777"]])
    view = preview(client, cid, raw)
    api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    for field, column in [("self_account", "交易对方账号"), ("counter_account", "本方账号")]:
        view = client.post(api + "/preview", json=_selection(view, **{field: column})).raise_for_status().json()
        assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1}
    view = client.post(api + "/preview", json=_selection(
        view, self_account="往来编号", counter_account="交易对方账号")).raise_for_status().json()
    receipt, records = _post(client, database, cid, view, [("000777", "000201", "CNY", "1.02")])
    [choice] = [e for e in receipt["table_summary"]["mapping_evidence"] if e["field"] == "self_account"]
    assert (choice["basis"], choice["original_column_index"], choice["column_index"]) == ("manual_override", "2", "10")
    assert "resolution_evidence" not in records[2]["details"]
    _withdraw(client, cid, view, receipt)


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5])
def test_registered_endpoint_reading_replays_its_own_counterparty(version):
    raw = _csv([*COUNTER, "交易对手方账号"], [BAD, GOOD])
    single = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                                _auto_event_profile=True, _structure_reading=True, _bank_endpoints=version)
    zipped = table_archive.parse(io.BytesIO(archive([("rows.csv", raw)])), structure_reading=True, bank_endpoints=version)
    assert [(r["payer_account"], r["payee_account"]) for r in single["rows"]] == (
        [("000202", "000101")] if version == 5 else [("000101", ""), ("", "000101")])
    assert [(r["payer_account"], r["payee_account"]) for r in zipped["rows"]] == (
        [("000202", "000101")] if version == 5 else [("000101", "000201"), ("000202", "000101")])


def _padded_book():
    from openpyxl import Workbook
    from test_flag_inverted_dots import HEADING, _lines

    book = Workbook()
    sheet = book.active
    sheet.append([*HEADING.strip().split(","), "交易账卡号"])
    for n, line in enumerate(_lines(), 2):
        row = line.split(",")
        row[4] = 123
        sheet.append([*row, "0000123" if n == 12 else CARD])
        sheet.cell(n, 5).number_format = "0000000"
    out = io.BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()


def test_joined_shape_does_not_split_the_padded_ledger(client, database, make_case):
    from app import balance_chain
    from test_direction_cell_display import _pages
    from test_signed_amount_direction import _stats, _totals

    cid = make_case()
    raw = _padded_book()
    # The frozen endpoint reader put the row without a closing balance
    # into a separate book and accepted its contradicted debit flag.
    previous = table_import.parse(io.BytesIO(raw), suffix=".xlsx", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                                  _structure_reading=True, _amount_sign=10, _ordinary_source_posting=True,
                                  _bank_endpoints=4)
    assert len(previous["rows"]) == 24
    [wrong] = [r for r in previous["rows"] if r["payee_account"] == "SYN-P10"]
    assert (wrong["payer_account"], str(wrong["amount"])) == ("0000123", "3.00")
    pages = _pages(client, cid, "roles.xlsx", raw)
    cold_reopen(database)
    source = pages[0]["locator"]["source_id"]
    receipt = client.get(f"/api/v1/cases/{cid}/imports/{source}").raise_for_status().json()["result"]
    assert receipt["ok"] == 23 and _totals(_stats(client, cid)) == {"CNY": "1510.13"}
    records = _records(client, cid, {"import_id": source})
    assert {n for n, row in records.items() if row["flow_id"] is None} == {2, 12, 13}
    for n in (2, 12, 13):
        pending = json.loads(records[n]["details"][balance_chain.PENDING_FIELD])
        assert pending["account"] == balance_chain.account_key("0000123")
    flows = {r["id"]: r for r in _observations(client, cid)}
    for n, row in records.items():
        if row["flow_id"] is not None:
            flow = flows[row["flow_id"]]
            own, peer = "0000123", f"SYN-P{n - 2}"
            assert (flow["raw_payer_account"], flow["raw_payee_account"]) == (
                (own, peer) if (n - 2) % 3 == 2 else (peer, own))
            assert row["details"]["direction_basis"] == "source_running_balance"
    assert not database.q_raw("select 1 from flow_source_cards where case_id=?", [cid])
    [cells] = database.q_raw("""select account_column,account_value,joined_column,joined_value,joined_shape,
        card_column,others_json from import_identity_cells where case_id=? and side='self' and record_no=?""",
        [cid, records[12]["record_no"]])
    assert cells == dict(account_column=5, account_value="123", joined_column=7, joined_value="0000123",
                         joined_shape=None, card_column=None, others_json="[]")
    _withdraw(client, cid, {"import_id": source}, receipt)


def test_a_manual_number_beside_a_card_is_not_a_new_binding(client, database, make_case):
    cid = make_case()
    head = [*COUNTER, "交易卡号", "往来编号"]
    raw = _csv(head, [[*GOOD[:-1], CARD, "000777"]])
    view = preview(client, cid, raw)
    api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    revised = client.post(api + "/preview", json=_selection(view, self_account="往来编号")).raise_for_status().json()
    receipt, _ = _post(client, database, cid, revised, [("000202", "000777", "USD", "2.01")])
    assert not database.q_raw("select 1 from card_account_bindings where case_id=?", [cid])
    _withdraw(client, cid, revised, receipt)


def test_unresolved_balance_row_uses_the_same_independent_account(client, database, make_case):
    from app import balance_chain

    cid = make_case()
    head = [*HEAD, "交易余额"]
    rows = [[*LEG, "111.11"], [CARD, ACCOUNT, "20260721 10:16:00", "1234", "USD", "", PEER, "", "115.11"]]
    view = _open(client, cid, "csv", head, rows)
    receipt, records = _post(client, database, cid, view, [(ACCOUNT, PEER, "USD", "12.34")])
    assert records[3]["flow_id"] is None
    pending = json.loads(records[3]["details"][balance_chain.PENDING_FIELD])
    assert pending["account"] == balance_chain.account_key(ACCOUNT)
    _withdraw(client, cid, view, receipt)


def test_checked_numbers_cannot_disagree_behind_a_blank_primary(client, make_case):
    head = [*COUNTER, "本人账号", "客户帐号", "交易卡号"]
    first = [BAD[0], "", *BAD[2:-1], ACCOUNT, OTHER, CARD]
    second = [*GOOD[:-1], GOOD[1], GOOD[1], CARD]
    view = preview(client, make_case(), _csv(head, [first, second]))
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 1}


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip_csv", "dir_csv"])
def test_repeating_an_account_heading_preserves_physical_vetoes(client, database, make_case, carrier):
    cid = make_case()
    head = [HEAD[0], "本人账号", *HEAD[2:], "本人账号"]
    rows = [[*LEG, "暂无"], [OTHER, ACCOUNT, "20260721 10:16:00", *LEG[3:], ACCOUNT],
            [CARD, ACCOUNT, "20260721 10:17:00", *LEG[3:], OTHER]]
    view = _open(client, cid, carrier, head, rows)
    receipt, records = _post(client, database, cid, view, [(ACCOUNT, PEER, "USD", "12.34")])
    assert [records[n]["reason_code"] for n in (3, 4)] == ["conflicting_field"] * 2
    assert {int(e["column_index"]) for e in receipt["table_summary"]["mapping_evidence"]
            if e["field"] == "self_account"} == {1, 2, 9}
    assert not database.q_raw("select 1 from flow_source_cards where case_id=?", [cid])
    _withdraw(client, cid, view, receipt)


def test_repeated_near_end_account_still_vetoes_a_manual_override(client, database, make_case):
    cid = make_case()
    header = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "本端账号", "本端账号", "往来编号"]
    row = ["2026-07-01 10:00:00", "111111", "222222", "123.41", "付", "333333", "333333", "444444"]
    view = preview(client, cid, _csv(header, [row]))
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1}
    url = f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview"
    edited = client.post(url, json=_selection(view, self_account="往来编号")).raise_for_status().json()
    receipt, records = _post(client, database, cid, edited, [])
    assert records[2]["reason_code"] == "conflicting_field"
    _withdraw(client, cid, edited, receipt)


@pytest.mark.parametrize("carrier,heading,value", [
    ("csv", "对方账户开户行", "合成行"), ("xlsx", "对方账户余额单位", "分"),
    ("zip_csv", "对方账户币种", "USD"), ("dir_csv", "对方账户余额（角）", "300"),
    ("csv", "对方账户余额〔元〕", "300"), ("zip_csv", "对方账户余额：元", "300"),
    ("csv", "对方账户状态", "正常"), ("zip_csv", "对方账户币种(Currency)", "USD"),
    ("csv", "对方账户币种代码", "USD"), ("zip_csv", "对方账户当前余额", "200.01"),
    ("csv", "对方账户余额 单位：元", "4444.25"), ("dir_csv", "对方账户余额：人民币（元）", "4444.25"),
])
def test_peer_attributes_cannot_clear_a_verified_account(client, database, make_case, carrier, heading, value):
    cid = make_case()
    view = _open(client, cid, carrier, [*COUNTER, heading], [[*row[:-1], value] for row in (BAD, GOOD)])
    receipt, _ = _post(client, database, cid, view, [
        ("000101", "000201", "CNY", "1.02"), ("000202", "000101", "USD", "2.01")])
    _withdraw(client, cid, view, receipt)


@pytest.mark.parametrize("heading", [
    "交易后账户余额", "账户余额：元", "账户余额〔元〕", "账户余额：人民币（元）", "账户余额 单位：元",
    "账户余额 单位=元", "账户余额 计量单位＝未知", "账户余额 单位=未知（待核）",
])
def test_a_book_balance_cannot_replace_the_peer_on_repreview(client, database, make_case, heading):
    cid = make_case()
    head = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", heading, "交易流水号", "凭证号"]
    rows = [["2026-07-01 10:00:00", "111111", "222222", "123.41", "付", "4444.25", "T1", "T1"],
            ["2026-07-01 10:01:00", "111111", "222222", "1.00", "付", "4443.25", "T2", "V2"]]
    view = preview(client, cid, _csv(head, rows))
    assert not view["automatic"]
    api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    for field in ("counter_account", "self_card", "counter_bank"):
        bad = _selection(view, **{field: head[5]})
        assert client.post(api + "/preview", json=bad).status_code == 422
        assert client.post(api + "/commit", json=bad).status_code == 409
    receipt, records = _post(client, database, cid, view, [("111111", "222222", "CNY", "123.41")])
    assert records[3]["flow_id"] is None
    if heading != "交易后账户余额":
        assert _observations(client, cid)[0]["balance"] is None
    _withdraw(client, cid, view, receipt)


@pytest.mark.parametrize("heading,withheld", [
    ("本方账号", "******"), ("本人账号", "0000000"), ("客户帐号", "******"), ("本人账号", ACCOUNT),
])
def test_independent_account_cells_control_card_binding(client, make_case, database, heading, withheld):
    case = make_case()
    header = ["交易卡号", heading, *HEAD[2:7], heading]
    view = preview(client, case, _csv(header, [[*LEG[:7], withheld]]))
    receipt, records = _post(client, database, case, view, [(ACCOUNT, PEER, "USD", "12.34")])
    aliases = database.q_raw("select card,account from card_account_aliases where case_id=?", [case])
    if withheld == ACCOUNT:
        assert aliases == [{"card": CARD, "account": ACCOUNT}]
    else:
        assert not aliases
        [mark] = json.loads(records[2]["details"]["identity_conflict"])
        assert (mark["column"], mark["heading"], mark["kind"]) == (8, heading, "not_literal")
        assert not database.q_raw("select 1 from flow_source_cards where case_id=?", [case])
    _withdraw(client, case, view, receipt)


@pytest.mark.parametrize("heading", ["本人账号", "本人银行账号", "我方账号", "本端账户"])
def test_an_invalid_sibling_row_does_not_erase_a_valid_account_veto(client, database, make_case, heading):
    case = make_case()
    rows = [[OTHER, ACCOUNT, "20260721 10:16:00", *LEG[3:]], [CARD, "甲", *LEG[2:]]]
    view = _open(client, case, "csv", [HEAD[0], heading, *HEAD[2:]], rows)
    receipt, records = _post(client, database, case, view, [(CARD, PEER, "USD", "12.34")])
    assert records[2]["reason_code"] == "conflicting_field" and records[2]["flow_id"] is None
    assert not database.q_raw("select 1 from flow_source_cards where case_id=?", [case])
    _withdraw(client, case, view, receipt)


@pytest.mark.parametrize("other", ["******", "0000000", ACCOUNT])
def test_directory_cannot_recreate_a_withheld_ledger_card(client, make_case, database, other):
    from test_folder_evidence import preview as directory

    case = make_case()
    head = ["交易卡号", "本方账号", *HEAD[2:7], "本方账号", "本方开户行"]
    raw = _csv(head, [[*LEG[:7], other, "合成行"]])
    view = directory(client, case, [("proof.csv", raw)], scope_bank=None)
    receipt, records = _post(client, database, case, view, [(ACCOUNT, PEER, "USD", "12.34")])
    details = records[2]["details"]
    expected = CARD if other == ACCOUNT else ""
    assert json.loads(details["source_ledger_evidence"])["own_card"] == expected
    endpoints = json.loads(details["resolution_evidence"])["endpoints"]
    for role in ("payer", "self"):
        assert (endpoints[role]["account"], endpoints[role]["card"]) == (ACCOUNT, expected)
    resolved = database.q_raw("""select role,endpoint_account,endpoint_card,card_state from resolved_endpoints
        where case_id=? and role in ('payer','self') order by role""", [case])
    assert resolved == [dict(role=role, endpoint_account=ACCOUNT, endpoint_card=expected,
                             card_state="confirmed" if expected else "missing") for role in ("payer", "self")]
    _withdraw(client, case, view, receipt)
    assert not database.q_raw("select 1 from resolved_endpoints where case_id=?", [case])


def test_v7_and_v8_do_not_share_the_manual_balance_column_restriction():
    heading = "账户余额 单位：元"
    assert not table_import.bank_role_conflict("counter_account", heading, physical=7)
    assert table_import.bank_role_conflict("counter_account", heading, physical=8)


def test_v8_keeps_the_former_assigned_unit_endpoint_reading():
    heading = "账户余额 单位=元"
    assert not table_import.bank_role_conflict("counter_account", heading, physical=8)
    assert table_import.bank_role_conflict("counter_account", heading, physical=9)
