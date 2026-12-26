"""Exact observed uniform-37 reference roles; query annotations stay annotations."""
import io
import json
import zipfile

import pytest

from app import identity_complement, import_preview_cache, table_import
from test_automatic_table_import import preview as preview_table
from test_feedback31_reference import payload
from test_folder_evidence import accepted, account, complete, table


COLUMNS = tuple("姓名(查询条件) 证件号码(查询条件) 查询账号 查询卡号 交易类型 借贷标志 币种 交易金额 交易余额 交易时间 交易流水号 交易对方名称 交易对方账号 交易对方卡号 交易对方证件号码 交易对手余额 交易对方账号开户行 交易摘要 交易网点名称 交易网点代码 日志号 传票号 凭证种类 凭证号 终端号 交易是否成功 交易发生地 商户名称 商户号 IP地址 MAC地址 交易柜员号 备注 本方账号 本方卡号".split()) + ("Unnamed: 35", "Unnamed: 36")
SECOND_ORDER = ("查询账号", "姓名(查询条件)", "证件号码(查询条件)") + COLUMNS[3:]


def row(**changes):
    return {"姓名(查询条件)": "Synthetic query annotation", "证件号码(查询条件)": "SYN-QUERY-DOCUMENT",
            "查询账号": "SYN-A", "查询卡号": "SYN-C1", "本方账号": "SYN-A", "本方卡号": "SYN-C1",
            "交易时间": "2026-01-01 10:00:00.123456", "交易金额": "12.34", "交易余额": "222.34",
            "借贷标志": "出", "币种": "CNY", "交易流水号": "SYN-PRIMARY1", "凭证号": "SYN-VOUCHER1",
            "交易是否成功": "1", "交易对方账号": "SYN-B", "交易对方卡号": "SYN-CB",
            "交易对方名称": "Synthetic counterparty", "交易对方账号开户行": "Synthetic other bank", **changes}


def counted(client, cid):
    """(number, own account, amount, direction) of the payments the case counts."""
    page = client.get(f"/api/v1/cases/{cid}/flows").json()
    assert page["funds"]["observation_count"] == page["total"]
    return [(flow["trade_no"], flow["raw_self_account"], flow["amount"],
             "out" if flow["payer_account"] == flow["self_account"] else "in") for flow in page["items"]]


def asked(client, cid, receipt):
    """The fields the records of a source put a question on."""
    records = client.get(f"/api/v1/cases/{cid}/sources/{receipt['source_id']}/report").json()["items"]
    return [json.loads(record["details"]["amount_sign_question"])["field"] for record in records
            if "amount_sign_question" in record["details"]]


@pytest.mark.parametrize("suffix,headers,predecessor,successor", [
    ("csv", COLUMNS, table_import.VOUCHER_REFERENCE_PROFILE, table_import.BANK_SOURCE_PROFILE),
    ("xlsx", SECOND_ORDER, table_import.VOUCHER_REFERENCE_PROFILE, table_import.BANK_SOURCE_PROFILE),
    ("xls", COLUMNS, table_import.VOUCHER_REFERENCE_XLS_PROFILE, table_import.BANK_SOURCE_XLS_PROFILE),
])
def test_standalone_exact37_uses_source_reference_roles_without_changing_pinned_replay(client, make_case, suffix, headers, predecessor, successor):
    rows = [row(), row(**{"交易流水号": "SYN-PADDING1", "Unnamed: 35": "0"}),
            row(**{"交易流水号": "SYN-QUERY1", "本方账号": "", "本方卡号": ""})]
    if suffix == "xls":
        from xls_fixtures import workbook
        raw = workbook([("Synthetic reference roles", [headers, *[[r.get(name, "") for name in headers] for r in rows]])])
    else:
        raw = payload(rows, headers, suffix)
    legacy = table_import.parse(raw, suffix="." + suffix, profile=predecessor)
    assert not legacy["rows"] and legacy["records"][0]["reason_code"] == "conflicting_field"
    # Before the same-class identity reading (I1) the third row, whose own
    # columns are blank, had no own account; its query columns now supply it.
    with identity_complement.reading(False):
        former = table_import.parse(raw, suffix="." + suffix, profile=successor)
    assert [record["reason_code"] for record in former["records"]][-1] == "missing_identity"
    cid = make_case("Synthetic standalone uniform reference roles")
    view = preview_table(client, cid, raw, "synthetic." + suffix)
    # A cell under a heading that names nothing keeps no payment out (ruling of 2026-12-24).
    assert view["automatic"] and view["stats"]["ok"] == 3
    assert view["table_summary"]["profile"] == successor
    import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view)
    assert job["stage"] == "done"
    sid = job["result"]["source_id"]
    base = f"/api/v1/cases/{cid}"
    flows = sorted(client.get(base + "/flows").json()["items"], key=lambda flow: flow["trade_no"])
    assert [(flow["trade_no"], flow["raw_self_account"], flow["amount"]) for flow in flows] == [
        ("SYN-PADDING1", "SYN-A", "12.34"), ("SYN-PRIMARY1", "SYN-A", "12.34"), ("SYN-QUERY1", "SYN-A", "12.34")]
    journal = client.get(base + f"/sources/{sid}/report").json()["items"]
    assert [r["reason_code"] for r in journal] == ["transaction_valid"] * 3
    assert client.get(base + f"/sources/{sid}/file").content == raw


@pytest.mark.parametrize("headers", [COLUMNS, SECOND_ORDER])
def test_public_exact37_orders_separate_reference_roles_and_keep_originals(client, make_case, headers):
    cid = make_case("Synthetic observed uniform reference contract")
    raw = payload([row()], headers)
    view, receipt = accepted(client, cid, [("rows.csv", raw)], scope_bank=None)
    assert view["stats"]["ok"] == receipt["ok"] == 1
    flow = client.get(f"/api/v1/cases/{cid}/flows").json()["items"][0]
    assert flow["trade_no"] == "SYN-PRIMARY1" and flow["raw_self_account"] == "SYN-A" and flow["amount"] == "12.34"
    roles = {item["column"]: item for item in view["table_summary"]["mapping_evidence"] if item["column"] in {"交易流水号", "凭证号"}}
    assert roles["交易流水号"]["basis"] == "source_transaction_id" and roles["凭证号"]["basis"] == "independent_voucher_reference"
    assert int(roles["凭证号"]["column_index"]) == headers.index("凭证号") + 1
    original = client.get(f"/api/v1/cases/{cid}/sources/{receipt['source_id']}/file")
    with zipfile.ZipFile(io.BytesIO(original.content)) as source:
        assert source.read("rows.csv") == raw
    package = client.get(f"/api/cases/{cid}/export").content
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package)})
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/v1/cases/{restored.json()['case_id']}/flows").json()["items"][0]["trade_no"] == "SYN-PRIMARY1"


@pytest.mark.parametrize("headers", [COLUMNS[:-1], COLUMNS + ("extra",),
    tuple("交易流水号" if name == "备注" else name for name in COLUMNS),
    tuple("Unnamed:35" if name == "Unnamed: 35" else name for name in COLUMNS)])
def test_incomplete_extra_duplicate_or_similar37_headers_count_the_payment_once(client, make_case, headers):
    """Ruling of 2026-12-24: the headings say what each column is, whatever columns the layout lacks or adds."""
    cid = make_case("Synthetic unknown uniform layout")
    _, receipt = accepted(client, cid, [("rows.csv", payload([row()], headers))], scope_bank=None)
    assert receipt["ok"] == 1 and receipt["table_summary"]["unresolved"] == 0
    assert counted(client, cid) == [("SYN-PRIMARY1", "SYN-A", "12.34", "out")]


@pytest.mark.parametrize("changes", [{"Unnamed: 35": "SYN-UNKNOWN-CELL"}, {"Unnamed: 36": "0"}, {"交易是否成功": "unknown"}])
def test_unknown_padding_and_an_unread_status_keep_no_payment_out(client, make_case, changes):
    """Ruling of 2026-12-24: only a written failure is one, so a status nobody can read counts and is asked about."""
    cid = make_case("Synthetic uniform padding and status")
    _, receipt = accepted(client, cid, [("rows.csv", payload([row(**changes)], COLUMNS))], scope_bank=None)
    assert receipt["ok"] == 1 and receipt["table_summary"]["unresolved"] == 0
    assert counted(client, cid) == [("SYN-PRIMARY1", "SYN-A", "12.34", "out")]
    assert asked(client, cid, receipt) == (["status"] if "交易是否成功" in changes else [])


@pytest.mark.parametrize("changes", [{"交易金额": "12.345"}, {"借贷标志": "unknown"}])
def test_invalid_financial_values_are_not_admitted(client, make_case, changes):
    _, receipt = accepted(client, make_case("Synthetic uniform financial controls"), [("rows.csv", payload([row(**changes)], COLUMNS))], scope_bank=None)
    assert receipt["ok"] == 0 and receipt["table_summary"]["unresolved"] == 1


def test_a_currency_nobody_can_read_counts_as_written_and_is_asked_about(client, make_case):
    """Ruling of 2026-12-24: the row counts in no known currency, never in yuan."""
    cid = make_case("Synthetic uniform open currency")
    _, receipt = accepted(client, cid, [("rows.csv", payload([row(**{"币种": "unknown"})], COLUMNS))], scope_bank=None)
    assert receipt["ok"] == 1 and receipt["table_summary"]["unresolved"] == 0
    assert receipt["table_summary"]["currency_totals"] == {"UNKNOWN": "12.34"}
    assert asked(client, cid, receipt) == ["currency"]


def test_query_only_owner_takes_its_identity_from_the_query_columns(client, make_case):
    """Ruling of 2026-12-10 (I1): a directory member of this family reads its
    query columns like the same table alone; the former reading left it unresolved."""
    files = [("rows.csv", payload([
        row(**{"本方账号": "", "本方卡号": "", "查询账号": "SYN-QUERY-ONLY", "查询卡号": "SYN-QUERY-CARD"})], COLUMNS))]
    with identity_complement.reading(False):
        _, former = accepted(client, make_case("Synthetic former query only"), files, scope_bank=None)
    assert former["ok"] == 0 and former["table_summary"]["unresolved"] == 1
    _, receipt = accepted(client, make_case("Synthetic query only"), files, scope_bank=None)
    assert receipt["ok"] == 1


def test_reference37_does_not_inherit31_institution_or_select_a_query_ledger(client, make_case):
    cid = make_case("Synthetic reference role is not an institution contract")
    _, receipt = accepted(client, cid, [("SYN-REQUEST/Synthetic bank交易明细信息.csv", payload([
        row(**{"本方账号": "", "查询账号": "SYN-QUERY-PARENT"})], COLUMNS)),
        ("accounts.csv", table("account", [account()])),
        ("manifest.csv", table("task", [{"请求单号": "SYN-REQUEST", "银行名称": "Synthetic bank"}]))], scope_bank=None)
    assert receipt["ok"] == 1
    flow = client.get(f"/api/v1/cases/{cid}/flows").json()["items"][0]
    # The account class comes first (I1; coordinator ruling of 2026-12-10 on
    # 178c29c0: any blank own cell takes the same row's class, nodes keyed by
    # account): the query account, not the card, is the own account; the row
    # is marked card_over_query and the card is bound to no account. It
    # inherits no institution from the 31-column contract.
    assert flow["raw_self_account"] == "SYN-QUERY-PARENT"
    own = next(item for item in client.get(f"/api/v1/cases/{cid}/resolution").json()["entities"] if item["entity_id"] == flow["payer_account"])
    assert own["bank"] == "" and own["parent_entity_id"] is None


def test_old_profile_keeps37_reference_conflict():
    plan = table_import.parse(payload([row()], COLUMNS), suffix=".csv", profile=table_import.CURRENCY_REGION_PROFILE,
                              reference_policy=table_import.TRANSACTION_REFERENCE_POLICY)
    assert not plan["rows"] and plan["records"][0]["reason_code"] == "conflicting_field"


def test_another_number_beside_the_same_payment_counts_it_once(client, make_case):
    """Ruling of 2026-12-24: numbers that differ are no reason to hold a payment."""
    cid = make_case("Synthetic uniform two numbers")
    _, receipt = accepted(client, cid, [("rows.csv", payload([
        row(**{"交易流水号": "SYN-SAME1", "凭证号": "SYN-SAME1", "transaction id": "SYN-DIFFERENT1"})], COLUMNS + ("transaction id",)))],
        scope_bank=None)
    assert receipt["ok"] == 1 and receipt["table_summary"]["unresolved"] == 0
    assert counted(client, cid) == [("SYN-SAME1", "SYN-A", "12.34", "out")]


@pytest.mark.parametrize("column,value", [("amount", "19.99"),
                                        ("收支方向", "入"), ("transaction time", "2026-01-02 10:00:00")])
def test_extra_same_role_candidates_cannot_be_hidden_by37_reference_roles(client, make_case, column, value):
    _, receipt = accepted(client, make_case("Synthetic uniform same-role conflict"), [("rows.csv", payload([
        row(**{"交易流水号": "SYN-SAME1", "凭证号": "SYN-SAME1", column: value})], COLUMNS + (column,)))], scope_bank=None)
    assert receipt["ok"] == 0 and receipt["table_summary"]["unresolved"] == 1
