"""An own joined identifier labels a value, never establishes a card/account link."""
import pytest

from app import account_keys, import_preview_cache
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_folder_evidence import complete, preview as member_preview
from test_signed_amount_direction import _csv, _observations, _records, _xlsx


CARD = "4111111111111111"
ACCOUNT = "001234567899"
OTHER = "471101234500"
PEER = "001234000003"
HEAD = ["交易账卡号", "交易账号", "交易时间", "交易金额（分）", "交易币种", "收付标志", "交易对方账号", "交易对方卡号"]
LEG = [CARD, ACCOUNT, "20260721 10:15:42", "1234", "USD", "付", PEER, ""]


def _open(client, cid, carrier, headings, rows):
    data = (_xlsx if carrier.endswith("xlsx") else _csv)(headings, rows)
    if carrier.startswith(("zip", "dir")):
        return member_preview(client, cid, [("rows." + carrier.split("_")[1], data)],
                              zipped=carrier.startswith("zip"), scope_bank=None)
    return preview(client, cid, data, "rows." + carrier)


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "dir_csv", "zip_xlsx"])
def test_joined_card_is_not_a_competing_account_or_a_card_binding(client, database, make_case, carrier):
    assert account_keys.identifier_shape(CARD) == "card"
    assert account_keys.identifier_shape(ACCOUNT) == "account"
    cid = make_case()
    view = _open(client, cid, carrier, HEAD, [LEG])
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1}
    import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 1
    cold_reopen(database)
    [row] = _observations(client, cid)
    assert (row["raw_payer_account"], row["raw_payee_account"], row["currency"], row["amount"]) == (
        ACCOUNT, PEER, "USD", "12.34")
    assert _records(client, cid, view)[2]["flow_id"] == row["id"]
    [cells] = database.q_raw("""select account_column,account_value,joined_column,joined_value,
        joined_shape,key_from from import_identity_cells where case_id=? and side='self'""", [cid])
    assert cells == dict(account_column=2, account_value=ACCOUNT, joined_column=1, joined_value=CARD,
                         joined_shape="card", key_from="account")
    for table in ("card_account_bindings", "flow_source_cards"):
        assert not database.q_raw(f"select 1 from {table} where case_id=?", [cid])
    client.delete(f"/api/v1/cases/{cid}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not _observations(client, cid)


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "dir_csv", "zip_xlsx"])
def test_each_mixed_value_still_checks_for_a_second_account(client, database, make_case, carrier):
    cid = make_case()
    conflict = [OTHER, ACCOUNT, "20260721 10:16:01", *LEG[3:]]
    same = [ACCOUNT, ACCOUNT, "20260721 10:16:09", *LEG[3:]]
    view = _open(client, cid, carrier, HEAD, [LEG, conflict, same])
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2, "conflicting_field": 1}
    job = complete(client, cid, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    cold_reopen(database)
    assert _records(client, cid, view)[3]["flow_id"] is None
    assert [r["raw_payer_account"] for r in _observations(client, cid)] == [ACCOUNT, ACCOUNT]


def test_before_and_after_the_per_row_kind_reading():
    from app import table_import
    data = _csv(HEAD, [LEG, [OTHER, *LEG[1:]]])
    for version, valid in ((3, 0), (4, 1)):
        plan = table_import.parse(data, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                                  _auto_event_profile=True, _structure_reading=True, _bank_endpoints=version)
        assert plan["bank_endpoints"] == f"bank-endpoints-v{version}"
        assert len(plan["rows"]) == valid
        assert plan["stats"]["reason_counts"]["conflicting_field"] == 2 - valid


@pytest.mark.parametrize("carrier", ["csv", "xlsx"])
@pytest.mark.parametrize("column", [0, 1])
def test_repreview_cannot_suppress_the_second_own_number(client, make_case, carrier, column):
    cid = make_case()
    view = _open(client, cid, carrier, HEAD, [LEG, [OTHER, ACCOUNT, "20260721 11:23:05", *LEG[3:]]])
    task = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    chosen = {**view["mapping"], "self_account": HEAD[column]}
    fresh = client.post(task + "/preview", json={"mode": view["mode"], "mapping": chosen}).raise_for_status().json()
    assert fresh["table_summary"]["reason_counts"] == {"transaction_valid": 1, "conflicting_field": 1}
    assert complete(client, cid, fresh, ready=True)["result"]["ok"] == 1
    [row] = _observations(client, cid)
    assert row["raw_payer_account"] == ACCOUNT and row["raw_payee_account"] == PEER


@pytest.mark.parametrize("heading", ["交易对方账卡号", "交易对手账卡号"])
def test_an_ambiguous_counterparty_is_not_an_own_joined_column(client, make_case, heading):
    cid = make_case()
    heads = [heading, *HEAD[1:]]
    view = _open(client, cid, "csv", heads, [LEG])
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1}
    assert not _observations(client, cid)


def test_multiple_region_csv_never_borrows_the_first_account_column(client, database, make_case):
    cid = make_case()
    order = [1, 0, 3, 4, 2, 5, 7, 6]
    next_row = [CARD, OTHER, "20260722 12:30:02", "100", "CNY", "收", PEER, ""]
    conflict = [ACCOUNT, OTHER, "20260722 12:33:01", *next_row[3:]]
    raw = _csv(HEAD, [LEG, *[[r[i] for i in order] for r in (HEAD, next_row, conflict)]])
    view = preview(client, cid, raw)
    assert view["table_summary"]["reason_counts"] == {
        "transaction_valid": 2, "conflicting_field": 1, "repeated_header": 1}
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 2
    cold_reopen(database)
    assert {(r["raw_payer_account"], r["raw_payee_account"], r["currency"], r["amount"])
            for r in _observations(client, cid)} == {(ACCOUNT, PEER, "USD", "12.34"), (PEER, OTHER, "CNY", "1.00")}
    assert _records(client, cid, view)[5]["flow_id"] is None
    assert not database.q_raw("select 1 from card_account_bindings where case_id=?", [cid])
