"""Synthetic native bank fields agree across ordinary user upload formats."""
from collections import Counter
import io
import json
from types import SimpleNamespace

import pytest

from app import feedback_import, table_archive, table_import
from test_automatic_table_import import preview
from test_feedback31_reference import COLUMNS as COLUMNS31, payload, row as row31
from test_folder_evidence import account, archive, complete, table, transaction
from test_source_ledger import add_source
from test_source_ledger_main_flags import graph, mark, track


def upload_bytes(rows, kind="csv", headers=feedback_import.COLUMNS):
    if kind == "xls":
        from xls_fixtures import workbook
        raw = workbook([("Synthetic native bank", [headers, *[[row.get(key, "") for key in headers] for row in rows]])])
    else:
        raw = payload(rows, headers, "xlsx" if kind == "xlsx" else "csv")
    return (archive([("SYN-REQUEST/Synthetic bank交易明细信息.csv", raw)]), "native.zip") if kind == "zip" else (raw, "native." + kind)


@pytest.mark.parametrize("kind", ["csv", "zip", "xlsx", "xls"])
@pytest.mark.parametrize("invalid_value,invalid_reason", [("NaN", "missing_amount"), ("SYN-NOT-A-MONEY", "invalid_amount")])
def test_native28_public_reference_text_signed_source_and_invalid_amount(client, make_case, kind, invalid_value, invalid_reason):
    cid = make_case("SYN native28 source roles")
    rows = [transaction(**{"交易金额": "12.34", "交易流水号": "SYN-PRIMARY1", "凭证号": "SYN-VOUCHER1",
                          "凭证种类": "", "摘要说明": " SYN original summary\t", "备注": "SYN independent remark",
                          "传票号": "SYN-SLIP1", "日志号": "SYN-LOG1"}),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "7.89", "交易流水号": "",
                           "凭证号": "SYN-VOUCHER-ONLY1", "摘要说明": "", "备注": "SYN remark only"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-2.30", "交易流水号": "SYN-NEG1",
                           "凭证号": "SYN-NEG-VOUCHER1"}),
            transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "0.00", "交易流水号": "SYN-ZERO1"}),
            transaction(**{"交易时间": "2026-01-01 10:04:00", "交易金额": invalid_value, "交易流水号": "SYN-INVALID1"})]
    raw, name = upload_bytes(rows, kind)
    _, job = add_source(client, cid, raw, name)
    base = f"/api/v1/cases/{cid}"
    page = client.get(base + "/flows", params={"granularity": "observations"}).json()
    assert page["total"] == 4
    flows = {item["trade_no"]: item for item in page["items"]}
    # D4 (2026-12-04): -2.30 with 出 agrees in flag and sign, a booked outflow.
    assert {key: item["amount"] for key, item in flows.items()} == {
        "SYN-PRIMARY1": "12.34", "": "7.89", "SYN-NEG1": "2.30", "SYN-ZERO1": "0.00"}
    assert flows["SYN-PRIMARY1"]["summary"] == " SYN original summary\t"
    assert flows[""]["summary"] == ""
    assert all(item["raw_self_account"] == "SYN-A" for item in flows.values())
    assert flows["SYN-NEG1"]["source_ledger"] is None
    assert flows["SYN-NEG1"]["payer_account"] == "SYN-A"
    report = client.get(base + f"/sources/{job['result']['source_id']}/report").json()["items"]
    assert len(report) == 5
    assert [item["reason_code"] for item in report] == ["transaction_valid", "transaction_valid", "transaction_valid", "zero_amount", invalid_reason]
    assert report[2]["disposition"] == "imported" and report[2]["details"]["source_signed_amount"] == "-2.30"
    assert report[-1]["disposition"] == "unresolved"
    evidence = {item["column"]: item for item in json.loads(report[0]["details"]["source_field_evidence"])}
    assert evidence["交易流水号"]["role"] == "source_transaction_id"
    assert evidence["凭证号"]["role"] == "independent_voucher_reference"
    for column in ("摘要说明", "备注", "传票号", "日志号"):
        assert evidence[column]["raw"] == rows[0][column]
    assert all("bank_posting_pair_evidence" not in item["details"] for item in report)
    assert client.get(base + "/stats").json()["amount_total"] == "22.53"
    assert client.get(base + f"/sources/{job['result']['source_id']}/file").content == raw
    packed = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("native.fundcase", packed.content)})
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/v1/cases/{restored.json()['case_id']}/flows", params={"granularity": "observations"}).json()["total"] == 4


@pytest.mark.parametrize("direction", ["进", "出"])
@pytest.mark.parametrize("kind", ["csv", "zip"])
def test_missing_counterparty_retains_own_node_and_exact_view_totals(client, make_case, direction, kind):
    cid = make_case("SYN one known endpoint")
    raw, name = upload_bytes([transaction(**{"收付标志": direction, "交易金额": "13.47", "交易对手账卡号": ""})], kind)
    add_source(client, cid, raw, name)
    mark(client, cid, "SYN-A")
    rows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    track(client, cid, rows)
    result = graph(client, cid)
    # The counterparty is known by name only: a grey leaf under the own account (F37).
    leaf, = [item for item in result["nodes"] if item.get("name_leaf")]
    node, = [item for item in result["nodes"] if not item.get("name_leaf")]
    assert node["account"] == "SYN-A" and node["is_main"] == 1
    assert (leaf["name"], leaf["name_leaf"]) == ("Synthetic counterparty", {"own_account": "SYN-A"})
    ends = (leaf["account"], "SYN-A") if direction == "进" else ("SYN-A", leaf["account"])
    edge, = result["edges"]
    assert (edge["source"], edge["target"], edge["amount_totals"]) == (*ends, [{"currency": "CNY", "amount": "13.47"}])
    assert result["transaction_count"] == 1
    side = "in" if direction == "进" else "out"
    assert node[side + "_amt"] == "13.47"
    assert node[("out" if side == "in" else "in") + "_amt"] == "0.00"
    view = client.post("/api/graph/view", json={"case_id": cid, "canvas_id": 0, "scope": "visible",
        "visible_accounts": ["SYN-A", leaf["account"]], "visible_edges": [{"source": ends[0], "target": ends[1]}],
        "include_undated": True})
    assert view.status_code == 200, view.text
    shown = {item["account"]: item for item in view.json()["nodes"]}
    assert shown["SYN-A"][side + "_amt"] == "13.47"
    assert [(item["source"], item["target"]) for item in view.json()["edges"]] == [ends]
    # Hiding the leaf's relation hides its money from the view, as for any relation.
    hidden = client.post("/api/graph/view", json={"case_id": cid, "canvas_id": 0, "scope": "visible",
        "visible_accounts": ["SYN-A"], "visible_edges": [], "include_undated": True}).json()
    assert hidden["edges"] == [] and hidden["nodes"][0][side + "_amt"] == "0.00"


def test_native28_old_reference_receipt_interpretation_is_preserved():
    raw = payload([transaction(**{"凭证号": "SYN-INDEPENDENT1", "凭证种类": ""})], feedback_import.COLUMNS)
    old = table_import.parse(raw, suffix=".csv", profile=table_import.AUXILIARY_SCOPE_PROFILE)
    assert old["records"][0]["reason_code"] == "conflicting_field" and not old["rows"]
    new = table_import.parse(raw, suffix=".csv")
    assert len(new["rows"]) == 1 and new["rows"][0]["trade_no"] == "SYN-T1"


@pytest.mark.parametrize("kind", ["csv", "zip"])
def test_registered_native31_blank_currency_is_cny_and_a_zero_row_keeps_it_blank(client, database, make_case, kind):
    # Maintainer rule (2026-12-02): a stated currency is followed; a blank one
    # on a movement row is CNY. A zero row has no money effect and keeps it blank.
    rows = [row31(**{"交易流水号": "SYN-NO-CURRENCY1", "交易币种": ""}),
            row31(**{"交易流水号": "SYN-NO-MOVEMENT1", "交易金额": "0.00", "交易币种": ""}),
            row31(**{"交易流水号": "SYN-DECLARED-JPY1", "交易币种": "JPY"})]
    raw, name = upload_bytes(rows, kind, COLUMNS31)
    cid = make_case("Synthetic source currency required")
    _, job = add_source(client, cid, raw, name)
    base = f"/api/v1/cases/{cid}"
    items = client.get(base + f"/sources/{job['result']['source_id']}/report").json()["items"]
    assert [r["reason_code"] for r in items] == ["transaction_valid", "zero_amount", "transaction_valid"]
    assert [r["disposition"] for r in items] == ["imported", "non_monetary", "imported"]
    assert items[0]["flow_id"] is not None
    assert items[0]["details"]["currency_basis"] == "原表币种栏本行为空，按人民币计"
    assert json.loads(items[0]["details"]["source_ledger_evidence"])["row"]["currency"] == "CNY"
    assert json.loads(items[1]["details"]["source_ledger_evidence"])["row"]["currency"] == ""
    assert items[1]["details"]["currency_basis"] == "来源币种未明确，按原始记录保留"
    flows = database.q_raw("select trade_no,currency from source_effective_flows where case_id=? order by trade_no", [cid])
    assert [(flow["trade_no"], flow["currency"]) for flow in flows] == [
        ("SYN-DECLARED-JPY1", "JPY"), ("SYN-NO-CURRENCY1", "CNY")]


@pytest.mark.parametrize("kind", ["csv", "zip"])
def test_a_zero_without_a_direction_is_kept_as_a_zero_and_asks_nothing(client, make_case, kind):
    """What moved nothing has no direction to find. An amount that is not written is no zero."""
    cid = make_case("SYN zero without a direction")
    rows = [transaction(**{"交易流水号": "SYN-MOVED1", "交易金额": "10.00"}),
            *(transaction(**{"交易流水号": f"SYN-ZERO-{n}", "交易金额": amount, "收付标志": ""}) for n, amount in enumerate(("0", "0.00"))),
            *(transaction(**{"交易流水号": f"SYN-NONE-{n}", "交易时间": f"2026-01-02 10:0{n}:00", "交易金额": amount, "收付标志": ""}) for n, amount in enumerate(("", "-")))]
    raw, name = upload_bytes(rows, kind)
    _, job = add_source(client, cid, raw, name)
    base = f"/api/v1/cases/{cid}"
    items = client.get(base + f"/sources/{job['result']['source_id']}/report").json()["items"]
    assert [(item["disposition"], item["reason_code"]) for item in items] == [
        ("imported", "transaction_valid"), *[("non_monetary", "zero_amount")] * 2, *[("unresolved", "missing_amount")] * 2]
    flows = client.get(base + "/flows", params={"granularity": "observations"}).json()["items"]
    zeros = [item for item in flows if item["trade_no"].startswith("SYN-ZERO")]
    assert [(item["amount"], item["source_ledger"]["direction"]) for item in zeros] == [("0.00", "unknown")] * 2


@pytest.mark.parametrize("kind", ["csv", "zip"])
def test_native28_zero_identifier_and_currency_are_literal_source_fields(client, make_case, kind):
    cid = make_case("SYN zero reference and separate currencies")
    rows = [transaction(**{"交易流水号": "0", "凭证号": "SYN-INDEPENDENT1", "交易金额": "10.00", "交易币种": "CNY", "交易是否成功": "99"}),
            transaction(**{"交易流水号": "SYN-USD1", "交易金额": "2.34", "交易币种": "USD"}),
            transaction(**{"交易流水号": "SYN-EUR1", "交易金额": "3.45", "交易币种": "EUR"}),
            transaction(**{"交易流水号": "SYN-NO-CCY1", "交易金额": "6.00", "交易币种": ""}),
            transaction(**{"交易流水号": "SYN-NO-DIR1", "交易金额": "7.00", "收付标志": ""})]
    raw, name = upload_bytes(rows, kind)
    _, job = add_source(client, cid, raw, name)
    base = f"/api/v1/cases/{cid}"
    flows = client.get(base + "/flows", params={"granularity": "observations"}).json()["items"]
    # The blank SYN-NO-CCY1 cell is CNY (maintainer rule 2026-12-02). A serial of zeros alone is no number (2026-12-25).
    assert {item["trade_no"]: (item["amount"], item["currency"]) for item in flows} == {
        "": ("10.00", "CNY"), "SYN-USD1": ("2.34", "USD"), "SYN-EUR1": ("3.45", "EUR"),
        "SYN-NO-CCY1": ("6.00", "CNY"), "SYN-NO-DIR1": ("7.00", "CNY")}
    unknown = next(item for item in flows if item["trade_no"] == "SYN-NO-DIR1")
    assert unknown["raw_self_account"] == "SYN-A"
    assert all(unknown[side + "_" + field] == "" for side in ("payer", "payee")
               for field in ("account", "name", "bank"))
    info = unknown["source_ledger"]
    assert (info["signed_amount"], info["direction"], info["source_direction"]) == ("7.00", "unknown", "")
    assert (info["counter_account"], info["counter_name"], info["counter_bank"]) == (
        "SYN-B", "Synthetic counterparty", "Synthetic other bank")
    assert (info["economic_effect"], info["economic_amount"]) == ("unknown", None)
    records = client.get(base + f"/sources/{job['result']['source_id']}/report").json()["items"]
    assert records[0]["details"]["reported_status"] == "unknown"
    assert records[3]["reason_code"] == "transaction_valid"
    assert records[3]["disposition"] == "imported" and records[3]["flow_id"] is not None
    assert records[4]["reason_code"] == "missing_direction"
    assert json.loads(records[3]["details"]["source_ledger_evidence"])["row"]["currency"] == "CNY"
    stats = client.get(base + "/stats").json()
    assert stats["amount_total"] is None
    assert {item["currency"]: item["amount"] for item in stats["amount_totals"]} == {
        "CNY": "16.00", "USD": "2.34", "EUR": "3.45"}
    track(client, cid, [unknown])
    result = graph(client, cid)
    assert result["edges"] == [] and result["transaction_count"] == 0
    assert client.get(base + f"/sources/{job['result']['source_id']}/file").content == raw


@pytest.mark.parametrize("kind,profile", [("csv", "funds-trace-table-v69"), ("zip", "funds-trace-table-archive-v66")])
def test_public_native28_preview_decodes_each_ledger_observation_once(client, make_case, monkeypatch, kind, profile):
    cid = make_case("SYN source observation reuse")
    stamp = "2026-02-03T00:10:00.123456+08:00"
    raw, name = upload_bytes([
        transaction(**{"交易流水号": "SYN-FINANCIAL1", "交易时间": stamp}),
        transaction(**{"交易流水号": "SYN-NEUTRAL1", "收付标志": ""}),
        transaction(**{"交易流水号": "SYN-NO-EVIDENCE1", "交易金额": ""}),
        {header: header for header in feedback_import.COLUMNS},
        transaction(**{"交易流水号": "SYN-CONTEXT1", "交易币种": ""}),
    ], kind)
    loads = Counter()

    def decode(encoded):
        value = json.loads(encoded)
        if isinstance(value, dict) and value.get("policy") in {"source-ledger-observations-v1", "source-ledger-unoriented-v2"}:
            loads[value["row"]["trade_no"]] += 1
        return value

    with monkeypatch.context() as parser:
        parser.setattr(table_import, "json", SimpleNamespace(dumps=json.dumps, loads=decode))
        view = preview(client, cid, raw, name)
    assert view["table_summary"]["profile"] == profile
    assert view["table_summary"]["documents"][0]["header_rows"] == [1, 5]
    # SYN-FINANCIAL1 and the blank-currency SYN-CONTEXT1 (CNY since 2026-12-02), 10.25 each.
    assert view["table_summary"]["currency_totals"] == {"CNY": "20.50"}

    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    report = client.get(f"/api/v1/cases/{cid}/sources/{job['result']['source_id']}/report")
    assert report.status_code == 200, report.text
    financial, neutral, no_evidence, header, context = report.json()["items"]
    assert [record["reason_code"] for record in (financial, neutral, no_evidence, header, context)] == [
        "transaction_valid", "missing_direction", "missing_amount", "repeated_header", "transaction_valid"]
    posting = json.loads(financial["details"]["source_ledger_evidence"])
    assert (posting["kind"], posting["direction"], posting["header_scope"]) == ("financial", "out", 1)
    assert (posting["row"]["trade_time_utc"], posting["row"]["trade_time_original"], posting["row"]["trade_time_offset"]) == (
        "2026-02-02 16:10:00.123456", stamp, "+08:00")
    unknown = json.loads(neutral["details"]["source_ledger_evidence"])
    assert (unknown["kind"], unknown["direction"], unknown["header_scope"]) == ("ledger", "unknown", 1)
    identity = json.loads(neutral["details"]["resolution_evidence"])
    assert identity["own_side"] == "" and identity["endpoints"]["counter"]["account"] == "SYN-B"
    assert all(identity["endpoints"][side]["account"] == "" for side in ("payer", "payee"))
    assert all("source_ledger_evidence" not in item["details"] and "resolution_evidence" not in item["details"]
               for item in (no_evidence, header))
    witness = json.loads(context["details"]["source_ledger_evidence"])
    assert (witness["kind"], witness["direction"], witness["header_scope"]) == ("financial", "out", 5)
    assert "resolution_evidence" not in context["details"]
    assert loads == {"SYN-FINANCIAL1": 1, "SYN-NEUTRAL1": 1, "SYN-CONTEXT1": 1}


def test_native28_reciprocal_balance_witnesses_do_not_authorize_posting_pair(client, make_case):
    cid = make_case("SYN native28 has no paired-postings authority")
    rows = [transaction(**{"交易账号": "SYN-A", "交易金额": "0.00", "交易余额": "100.00", "交易流水号": "SYN-BEFORE-A1"}),
            transaction(**{"交易账号": "SYN-B", "交易对手账卡号": "SYN-A", "收付标志": "进", "交易金额": "0.00", "交易余额": "0.00", "交易流水号": "SYN-BEFORE-B1"}),
            transaction(**{"交易时间": "2026-01-01 11:00:00", "交易账号": "SYN-A", "交易金额": "10.00", "交易余额": "90.00", "交易流水号": "SYN-SHARED1"}),
            transaction(**{"交易时间": "2026-01-01 11:00:00", "交易账号": "SYN-B", "交易对手账卡号": "SYN-A", "收付标志": "进", "交易金额": "10.00", "交易余额": "10.00", "交易流水号": "SYN-SHARED2"})]
    raw, name = upload_bytes(rows, "zip")
    _, job = add_source(client, cid, raw, name)
    base = f"/api/v1/cases/{cid}"
    assert client.get(base + "/stats").json()["amount_total"] == "20.00"
    from test_mirror_pending_groups import confirm_local_pair
    confirm_local_pair(client, cid, [r["id"] for r in client.get(base + "/flows").json()["items"] if r["amount"] == "10.00"])
    assert client.get(base + "/stats").json()["amount_total"] == "10.00"
    records = client.get(base + f"/sources/{job['result']['source_id']}/report").json()["items"]
    assert all("bank_posting_pair_evidence" not in item["details"] for item in records)


@pytest.mark.parametrize("bound", [True, False])
def test_full_closed31_auxiliary_variants_have_explicit_zip_scope(client, make_case, bound):
    cid = make_case("SYN native auxiliary variants")
    path = "SYN-REQUEST/Synthetic bank交易明细信息.csv" if bound else "arbitrary/rows.csv"
    account_headers = next(tuple(sorted(signature)) for signature, role in table_archive._SOURCE_AUXILIARY.items()
                           if role == "account" and len(signature) == 45)
    sub_headers = next(tuple(sorted(signature)) for signature, role in table_archive._SOURCE_AUXILIARY.items()
                       if role == "subaccount" and len(signature) == 13)
    members = [(path, payload([row31()], COLUMNS31)),
               ("SYN-REQUEST/Synthetic bank账户信息.csv", payload([account()], account_headers)),
               ("SYN-REQUEST/Synthetic bank关联子账户信息.csv", payload([{"开户账号": "SYN-A", "子账户账号": "SYN-SUB", "银行名称": "Synthetic bank", "币种": "CNY"}], sub_headers)),
               ("manifest.csv", table("task", [{"请求单号": "SYN-REQUEST", "银行名称": "Synthetic bank"}]))]
    raw = archive(members)
    view, job = add_source(client, cid, raw, "complete.zip")
    assert view["table_summary"]["profile"] == (table_archive.BANK_SOURCE_EVIDENCE_PROFILE if bound else table_archive.PROFILE)
    report = client.get(f"/api/v1/cases/{cid}/sources/{job['result']['source_id']}/report").json()["items"]
    assert len(report) == 4 and sum(item["disposition"] == "auxiliary" for item in report) == 3
    entities = client.get(f"/api/v1/cases/{cid}/resolution").json().get("entities", [])
    if bound:
        flow = client.get(f"/api/v1/cases/{cid}/flows").json()["items"][0]
        assert any(item["entity_id"] == flow["payer_account"] and item["bank"] == "Synthetic bank" for item in entities)
        assert any(item["kind"] == "subaccount" for item in entities)
    else:
        assert not entities
