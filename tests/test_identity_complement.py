"""Same-class own identity columns are read row by row (I1, identity-column-complement-v2).

Maintainer ruling of 2026-12-10: 本方账号, 本端账号, 账号 and 查询账号 are one
kind of column; 本方卡号, 本端卡号, 卡号 and 查询卡号 likewise. A row whose own
cell is blank takes the same row's value of the same class. The advisor's
review of the design (B1-B3, H1-H4, M1-M6) fixes the tiers, what only marks a
row, and which card becomes the row's own card. All data is synthetic and the
expected values are read by hand from the rows written here.
"""
from decimal import Decimal
import io
import json
import zipfile

import pytest

from app import case_packages, db, identity_complement, table_import
import time

from earlier_program import earlier_program
from test_table_structure_reading import WORKBOOK_CARRIERS, assert_same_everywhere, lines, records, workbook_bytes
from test_automatic_table_import import preview


def complete(client, case, view):
    """Commit a preview as the interface does, citing its ready revision."""
    base = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    response = client.post(base + "/commit", json=body)
    assert response.status_code == 200, response.text
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    return job


def committed(client, case, view):
    job = complete(client, case, view)
    assert job["stage"] == "done", job
    base = f"/api/v1/cases/{case}"
    flows = client.get(base + "/flows?granularity=observations").json()["items"]
    return job, flows, client.get(base + "/stats").json()


def carried(client, make_case, filename, payload):
    """{carrier: outcome} after committing the table alone, in a ZIP and under the directory entry."""
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr(filename, payload)
    results = {}
    for carrier in WORKBOOK_CARRIERS if filename.endswith(".xlsx") else ("alone", "zip", "directory"):
        case = make_case(f"{carrier} {filename}")
        base = f"/api/v1/cases/{case}/imports"
        if carrier == "directory":
            response = client.post(base + "/directory/preview", files=[("files", (filename, payload))])
        else:
            upload = (filename, payload) if carrier == "alone" else ("carrier.zip", zipped.getvalue())
            response = client.post(base + "/preview", files={"file": upload})
        assert response.status_code == 200, (carrier, response.text)
        view = response.json()
        summary = view["stats"]
        job = complete(client, case, view)
        assert job["stage"] == "done", (carrier, job)
        flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
        results[carrier] = (summary["ok"], summary.get("unresolved"), summary.get("reason_counts"),
                            summary.get("currency_totals"),
                            sorted((row["raw_payer_account"], row["raw_payee_account"], row["amount"],
                                    row["trade_time"].replace("T", " ")[:19]) for row in flows))
    return results


HEAD = ["交易时间", "本方账号", "查询账号", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "余额", "摘要"]


def row(day, own, query, counter, direction, amount, balance, summary="转账"):
    return [f"2024-01-{day:02d} 09:00:00", own, query, counter, "合成对手", direction, amount, "CNY", balance, summary]


R2_ROWS = [row(5, "SYN-OWN-1", "SYN-OWN-1", "SYN-PEER-1", "收", "100.00", "1100.00"),
           row(6, "", "SYN-OWN-1", "SYN-PEER-2", "付", "20.00", "1080.00")]


def edges(flows):
    return sorted((item["payer_account"], item["payee_account"], item["amount"]) for item in flows)


def details(record, field):
    value = record["details"].get(field)
    return json.loads(value) if value else None


def parse(payload, *, enabled, suffix=".csv"):
    with identity_complement.reading(enabled):
        return table_import.parse(io.BytesIO(payload), suffix=suffix, _structure_reading=True)


def outcome(plan):
    return ([(record["source_row"], record["disposition"], record["reason_code"]) for record in plan["records"]],
            [{key: str(value) for key, value in item.items() if not key.startswith("_")} for item in plan["rows"]])


# R2: a blank own cell takes the same row's query value -----------------------

def test_a_blank_own_account_takes_the_same_rows_query_account(client, make_case):
    case = make_case()
    view = preview(client, case, lines(HEAD, *R2_ROWS))
    assert view["table_summary"]["accepted"] == 2, view["table_summary"]["reason_counts"]
    job, flows, stats = committed(client, case, view)
    assert edges(flows) == [("SYN-OWN-1", "SYN-PEER-2", "20.00"), ("SYN-PEER-1", "SYN-OWN-1", "100.00")]
    assert stats["import_coverage"]["unresolved_records"] == 0
    second = records(client, case, view)[-1]
    assert details(second, identity_complement.COLUMNS_FIELD)["self_account"] == {
        "column": 3, "heading": "查询账号", "rank": 2}
    assert job["result"]["readings"][identity_complement.RECEIPT_KEY] == identity_complement.POLICY


def test_the_former_reading_held_that_row(client, make_case):
    plan = parse(lines(HEAD, *R2_ROWS), enabled=False)
    assert [record["reason_code"] for record in plan["records"]] == ["transaction_valid", "missing_identity"]
    assert parse(lines(HEAD, *R2_ROWS), enabled=True)["records"][1]["disposition"] == "accepted"


def test_a_card_class_fills_a_blank_own_card_and_stands_for_a_missing_account(client, make_case):
    head = ["交易时间", "本方卡号", "查询卡号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-CARD-1", "SYN-CARD-1", "SYN-PEER-1", "收", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "", "SYN-CARD-1", "SYN-PEER-2", "付", "2.00", "CNY"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["accepted"] == 2
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("SYN-CARD-1", "SYN-PEER-2", "2.00"), ("SYN-PEER-1", "SYN-CARD-1", "10.00")]


def test_a_near_end_account_is_an_own_account(client, make_case):
    head = ["交易时间", "本端账号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-END-1", "SYN-PEER-1", "收", "10.00", "CNY"]]
    assert parse(lines(head, *rows), enabled=False)["records"][0]["reason_code"] == "unknown_table"
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["accepted"] == 1
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("SYN-PEER-1", "SYN-END-1", "10.00")]


def test_a_query_column_with_several_values_is_read_row_by_row(client, make_case):
    head = ["查询账号", "交易时间", "交易金额", "收付标志", "交易流水号", "交易币种", "对方账号"]
    rows = [["SYN-Q-1", "2025-01-03 10:12:13", "100.10", "入", "SYN-CLR-1", "CNY", "SYN-CREDIT"],
            ["SYN-Q-2", "2025-01-03 11:23:24", "25.45", "出", "SYN-CLR-2", "CNY", "SYN-DEBIT"]]
    case = make_case()
    summary = preview(client, case, lines(head, *rows))["table_summary"]
    assert summary["accepted"] == 2
    assert not summary["documents"][0].get("pending_mapping")


# R3: an enterprise statement with only query columns ---------------------------

R3_HEAD = ["交易时间", "查询帐号", "查询卡号", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "余额"]
R3_ROWS = [["2024-03-01 09:00:00", "SYN-CORP-1", "SYN-CORP-CARD", "SYN-PEER-1", "合成甲", "收", "500.00", "CNY", "1500.00"],
           ["2024-03-02 09:00:00", "SYN-CORP-1", "SYN-CORP-CARD", "SYN-PEER-2", "合成乙", "付", "50.00", "CNY", "1450.00"]]


def test_r3_a_statement_with_only_query_columns_is_read(client, make_case):
    assert {record["reason_code"] for record in parse(lines(R3_HEAD, *R3_ROWS), enabled=False)["records"]} == {
        "unknown_table"}
    case = make_case()
    view = preview(client, case, lines(R3_HEAD, *R3_ROWS))
    assert view["table_summary"]["accepted"] == 2
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("SYN-CORP-1", "SYN-PEER-2", "50.00"), ("SYN-PEER-1", "SYN-CORP-1", "500.00")]


def test_r3_reads_alike_in_every_carrier(client, make_case):
    payload = lines(R3_HEAD, *R3_ROWS)
    assert_same_everywhere(carried(client, make_case, "r3.csv", payload), 2)
    assert_same_everywhere(carried(client, make_case, "r3.xlsx", workbook_bytes([("明细", [R3_HEAD, *R3_ROWS])])), 2)


def test_r2_reads_alike_in_every_carrier(client, make_case):
    assert_same_everywhere(carried(client, make_case, "r2.csv", lines(HEAD, *R2_ROWS)), 2)
    assert_same_everywhere(carried(client, make_case, "r2.xlsx", workbook_bytes([("明细", [HEAD, *R2_ROWS])])), 2)


# Conflicts (H1, B3) ------------------------------------------------------------

def test_two_different_values_of_one_tier_count_by_the_first_heading_and_are_marked(client, make_case):
    head = ["交易时间", "本方账号", "本端账号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-A-1", "SYN-A-2", "SYN-PEER-1", "收", "10.00", "CNY"],
            # One number written with spaces and hyphens is the same number (F15).
            ["2024-01-06 09:00:00", "6222 0000 1111", "6222-0000-1111", "SYN-PEER-2", "付", "2.00", "CNY"],
            # A masked number is no value (B-1): the full one is taken.
            ["2024-01-07 09:00:00", "6222****1111", "622200001111", "SYN-PEER-3", "付", "3.00", "CNY"],
            # Two numbers without a letters-and-digits key compare by their text (B3).
            ["2024-01-08 09:00:00", "合成甲号", "合成乙号", "SYN-PEER-4", "付", "4.00", "CNY"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 4}
    _job, flows, _stats = committed(client, case, view)
    # The ledger keeps one spelling of a number that the case writes two ways.
    assert edges(flows) == sorted([("SYN-PEER-1", "SYN-A-1", "10.00"), ("622200001111", "SYN-PEER-2", "2.00"),
                                   ("622200001111", "SYN-PEER-3", "3.00"), ("合成甲号", "SYN-PEER-4", "4.00")])
    marked = [details(record, identity_complement.CONFLICT_FIELD) for record in records(client, case, view)]
    assert [[mark["kind"] for mark in marks or ()] for marks in marked] == [["differs"], [], ["not_literal"], ["differs"]]


def test_a_lower_tier_that_differs_only_marks_the_row(client, make_case):
    rows = [row(5, "SYN-OWN-1", "SYN-OTHER-1", "SYN-PEER-1", "收", "100.00", "1100.00")]
    case = make_case()
    view = preview(client, case, lines(HEAD, *rows))
    assert view["table_summary"]["accepted"] == 1
    assert view["table_summary"]["question_counts"][identity_complement.CONFLICT_FIELD] == 1
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("SYN-PEER-1", "SYN-OWN-1", "100.00")]
    [record] = records(client, case, view)
    assert details(record, identity_complement.CONFLICT_FIELD) == [
        {"column": 3, "heading": "查询账号", "kind": "differs", "rank": 2}]


# Layouts that keep their reading or only mark (B2, M2, M6) ---------------------

def test_a_payment_layout_never_fills_from_its_query_card(client, make_case):
    head = ["支付账号", "查询卡号", "交易时间", "交易金额", "收付标志", "交易流水号", "交易币种", "对方账号"]
    rows = [["SYN-WALLET-1", "SYN-QUERY-CARD", "2025-01-03 10:12:13", "100.10", "入", "SYN-CLR-1", "CNY", "SYN-CREDIT"],
            ["", "SYN-QUERY-CARD", "2025-01-03 11:23:24", "25.45", "出", "SYN-CLR-2", "CNY", "SYN-DEBIT"]]
    assert outcome(parse(lines(head, *rows), enabled=True)) == outcome(parse(lines(head, *rows), enabled=False))
    summary = preview(client, make_case(), lines(head, *rows))["table_summary"]
    assert summary["accepted"] == 1


@pytest.mark.parametrize("fields", [{"商户号": "SYN-M"}, {"终端号": "SYN-T-1"}, {"商户名称": "合成商户", "商户号": "SYN-M", "终端号": "SYN-T-1"}],
                         ids=["merchant", "terminal", "both"])
@pytest.mark.parametrize("countered", [True, False], ids=["counterparty", "no-counterparty"])
def test_a_query_column_is_the_own_one_whatever_merchant_or_terminal_a_row_writes(client, make_case, fields, countered):
    """User ruling of 2026-12-24 (F85): a heading says what its column holds; a card payment often writes both."""
    keep = [index for index, name in enumerate(HEAD) if countered or name != "对方账号"]
    head = [HEAD[index] for index in keep] + [*fields, "查询卡号"]
    rows = [[item[index] for index in keep] + [*(fields.values() if written else [""] * len(fields)), "SYN-QCARD"]
            for item, written in ((R2_ROWS[0], False), (R2_ROWS[1], True))]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    _job, flows, _stats = committed(client, case, view)
    peers = ("SYN-PEER-1", "SYN-PEER-2") if countered else ("", "")
    assert edges(flows) == sorted([(peers[0], "SYN-OWN-1", "100.00"), ("SYN-OWN-1", peers[1], "20.00")])
    # Only the query card is written: it is the row's own card.
    rows[1][keep.index(HEAD.index("查询账号"))] = ""
    assert preview(client, make_case("Synthetic query card"), lines(head, *rows))["table_summary"]["accepted"] == 2


def test_a_terminal_header_let_a_query_column_only_mark_under_an_earlier_program(client, make_case, monkeypatch):
    # Without a counterparty account column a terminal marked a payment-style statement.
    earlier_program(monkeypatch)
    keep = [index for index, name in enumerate(HEAD) if name != "对方账号"]
    head = [HEAD[index] for index in keep] + ["终端号"]
    rows = [[item[index] for index in keep] + ["SYN-T-1"] for item in R2_ROWS]
    summary = preview(client, make_case(), lines(head, *rows))["table_summary"]
    assert summary["reason_counts"] == {"transaction_valid": 1, "missing_identity": 1}
    plan = parse(lines(head, *rows), enabled=True)
    assert json.loads(plan["records"][1]["details"][identity_complement.CONFLICT_FIELD]) == [
        {"column": 3, "heading": "查询账号", "kind": "unfilled", "rank": 2}]


def test_a_bare_account_beside_a_counterparty_name_without_its_account_only_marks(client, make_case):
    head = ["交易时间", "本方账号", "账号", "对方户名", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-OWN-1", "SYN-OWN-1", "合成甲", "收", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "", "SYN-MAYBE-PEER", "合成乙", "付", "2.00", "CNY"]]
    summary = preview(client, make_case(), lines(head, *rows))["table_summary"]
    assert summary["reason_counts"] == {"transaction_valid": 1, "missing_identity": 1}


def test_a_two_ended_table_reads_its_directions_as_before():
    head = ["交易时间", "付款人账号", "收款人账号", "卡号", "查询账号", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-PAYER", "SYN-PAYEE", "SYN-CARD", "SYN-Q", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "SYN-PAYEE", "SYN-PAYER", "", "SYN-Q", "2.00", "CNY"]]
    on, off = parse(lines(head, *rows), enabled=True), parse(lines(head, *rows), enabled=False)
    assert outcome(on) == outcome(off)
    assert [(item["payer_account"], item["payee_account"]) for item in on["rows"]] == [
        ("SYN-PAYER", "SYN-PAYEE"), ("SYN-PAYEE", "SYN-PAYER")]
    assert not identity_complement.applies(on)


# The own account stated above the header (M1) ----------------------------------

def test_an_account_above_the_header_fills_rows_whose_class_is_blank(client, make_case):
    rows = [row(5, "6222000011112222", "", "SYN-PEER-1", "收", "100.00", "1100.00"),
            row(6, "", "", "SYN-PEER-2", "付", "20.00", "1080.00"),
            row(7, "6222000099998888", "", "SYN-PEER-3", "付", "1.00", "1079.00")]
    case = make_case()
    view = preview(client, case, lines(["账号：6222000011112222"], HEAD, *rows))
    assert view["table_summary"]["accepted"] == 3
    _job, flows, _stats = committed(client, case, view)
    assert ("6222000011112222", "SYN-PEER-2", "20.00") in edges(flows)
    third = records(client, case, view)[-1]
    assert details(third, identity_complement.CONFLICT_FIELD)[0]["kind"] == "differs"


# The own card and the card's account (B1) --------------------------------------

def card_table(account, card):
    head = ["交易时间", "本方账号", "本方卡号", "查询账号", "对方账号", "收付标志", "交易金额", "币种"]
    return lines(head, ["2024-01-05 09:00:00", account, card, account, "SYN-PEER-1", "收", "10.00", "CNY"],
                 ["2024-01-06 09:00:00", "", card, "", "SYN-PEER-2", "付", "2.00", "CNY"])


def test_a_card_beside_one_account_is_read_on_that_account(client, make_case):
    case = make_case()
    committed(client, case, preview(client, case, card_table("SYN-ACC-A", "SYN-CARD-K")))
    aliases = db.q("select card,account from card_account_aliases where case_id=?", [case])
    assert aliases == [{"card": "SYN-CARD-K", "account": "SYN-ACC-A"}]
    assert db.q("select * from card_account_conflicts where case_id=?", [case]) == []


def test_a_card_beside_two_accounts_names_neither_and_waits(client, make_case):
    case = make_case()
    committed(client, case, preview(client, case, card_table("SYN-ACC-A", "SYN-CARD-K"), "a.csv"))
    committed(client, case, preview(client, case, card_table("SYN-ACC-B", "SYN-CARD-K"), "b.csv"))
    assert db.q("select card,account from card_account_aliases where case_id=?", [case]) == []
    [conflict] = db.q("select card,accounts from card_account_conflicts where case_id=?", [case])
    assert conflict["card"] == "SYN-CARD-K" and list(conflict["accounts"]) == ["SYN-ACC-A", "SYN-ACC-B"]


def test_a_query_card_never_becomes_an_alias(client, make_case):
    head = ["交易时间", "本方账号", "查询卡号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-ACC-A", "SYN-QCARD", "SYN-PEER-1", "收", "10.00", "CNY"]]
    case = make_case()
    committed(client, case, preview(client, case, lines(head, *rows)))
    assert db.q("select card from card_account_bindings where case_id=?", [case]) == []


# Balance alert (section 3, H2) -------------------------------------------------

def interleaved(count=24, *, two_accounts=True):
    rows, balance = [], Decimal("1000.00")
    for number in range(count):
        amount = Decimal(10 + number)
        incoming = number % 3 != 0
        balance = balance + amount if incoming else balance - amount
        own = "SYN-ACC-A" if not two_accounts or number % 2 == 0 else "SYN-ACC-B"
        rows.append([f"2024-02-01 {9 + number // 60:02d}:{number % 60:02d}:00", own, own, f"SYN-PEER-{number}", "合成",
                     "收" if incoming else "付", f"{amount}.00" if amount == int(amount) else str(amount), "CNY",
                     str(balance), "转账"])
    return rows


def test_a_grouping_that_breaks_one_running_balance_marks_the_table(client, make_case):
    summary = preview(client, make_case(), lines(HEAD, *interleaved()))["table_summary"]
    assert summary["accepted"] == 24
    assert summary["question_counts"][identity_complement.BALANCE_FIELD] == 24


def test_one_account_with_a_running_balance_is_not_marked(client, make_case):
    summary = preview(client, make_case(), lines(HEAD, *interleaved(two_accounts=False)))["table_summary"]
    assert summary["accepted"] == 24
    assert identity_complement.BALANCE_FIELD not in summary.get("question_counts", {})


# Reading gate, receipt, package, withdrawal (H3) -------------------------------

def _forget_reading(view):
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request["_readings"][identity_complement.RECEIPT_KEY] == identity_complement.VERSION
    del request["_readings"][identity_complement.RECEIPT_KEY]
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False),
                                                                          view["import_id"]])


def test_a_ready_saved_before_the_reading_asks_for_a_new_preview(client, make_case):
    case = make_case()
    view = preview(client, case, lines(HEAD, *R2_ROWS))
    _forget_reading(view)
    job = complete(client, case, view)
    assert (job["stage"], job["error_code"]) == ("error", identity_complement.REPREVIEW), job
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0
    again = preview(client, case, lines(HEAD, *R2_ROWS))
    assert complete(client, case, again)["stage"] == "done"


def test_a_ready_saved_before_the_reading_commits_where_it_reads_alike(client, make_case):
    rows = [row(5, "SYN-OWN-1", "SYN-OWN-1", "SYN-PEER-1", "收", "100.00", "1100.00")]
    case = make_case()
    view = preview(client, case, lines(HEAD, *rows))
    _forget_reading(view)
    job = complete(client, case, view)
    assert job["stage"] == "done", (job.get("error_code"), job.get("message"))
    plain = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种"]
    view = preview(client, case, lines(plain, ["2024-01-09 09:00:00", "SYN-OWN-1", "SYN-PEER-9", "收", "1.00", "CNY"]))
    _forget_reading(view)
    job = complete(client, case, view)
    assert job["stage"] == "done" and identity_complement.RECEIPT_KEY not in job["result"]["readings"]


def test_the_reading_travels_with_the_source_through_a_package(client, make_case, database):
    case = make_case()
    view = preview(client, case, lines(HEAD, *R2_ROWS))
    job, flows, _stats = committed(client, case, view)
    package = client.get(f"/api/cases/{case}/export")
    restored = client.post("/api/cases/import", files={"file": ("identity.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    [source] = database.q("select readings_json from import_sources where case_id=?", [restored.json()["case_id"]])
    assert json.loads(source["readings_json"])[identity_complement.RECEIPT_KEY] == identity_complement.POLICY
    query = "select source_row,disposition,reason_code,details_json from import_records where case_id=? order by source_row"
    assert ([tuple(item.values()) for item in database.q(query, [restored.json()["case_id"]])]
            == [tuple(item.values()) for item in database.q(query, [case])])


def test_withdrawing_and_importing_again_reads_the_same_rows_in_the_same_order(client, make_case):
    case = make_case()
    payload = lines(HEAD, *R2_ROWS)
    view = preview(client, case, payload)
    job, flows, _stats = committed(client, case, view)
    first = [(item["source_row"], item["disposition"], item["details"].get(identity_complement.COLUMNS_FIELD))
             for item in records(client, case, view)]
    assert client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": case}).status_code == 200
    again = preview(client, case, payload)
    _job, flows_again, _stats = committed(client, case, again)
    assert edges(flows_again) == edges(flows)
    assert [(item["source_row"], item["disposition"], item["details"].get(identity_complement.COLUMNS_FIELD))
            for item in records(client, case, again)] == first


def test_a_package_naming_an_unknown_version_of_the_reading_is_refused(client, make_case, tmp_path):
    from test_feedback_package import _archive, _members, _mutate
    case = make_case()
    committed(client, case, preview(client, case, lines(HEAD, *R2_ROWS)))
    members = _members(client.get(f"/api/cases/{case}/export").content)
    _mutate(members, "import_sources",
            """update entries set readings_json='{"identity_complement":"identity-column-complement-v0"}'""", tmp_path)
    response = client.post("/api/cases/import", files={"file": ("identity.fundcase", _archive(members))})
    assert response.status_code == 400, response.text


# Review of 95d5c5bb (B-1, B-2, H-1, H-2) and the coordinator's replay ------------

def test_an_all_zero_first_tier_gives_way_to_a_real_query_number(client, make_case):
    rows = [row(5, "0000000000", "SYN-OWN-1", "SYN-PEER-1", "收", "100.00", "1100.00")]
    case = make_case()
    view = preview(client, case, lines(HEAD, *rows))
    assert view["table_summary"]["accepted"] == 1
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("SYN-PEER-1", "SYN-OWN-1", "100.00")]
    [record] = records(client, case, view)
    assert details(record, identity_complement.CONFLICT_FIELD)[0]["kind"] == "not_literal"


def test_masked_numbers_in_every_tier_leave_no_own_account(client, make_case):
    rows = [row(5, "6222****1111", "****", "SYN-PEER-1", "收", "100.00", "1100.00")]
    summary = preview(client, make_case(), lines(HEAD, *rows))["table_summary"]
    assert summary["reason_counts"] == {"missing_identity": 1}


def test_a_terminal_table_takes_its_query_card_for_a_blank_trade_account(client, make_case):
    # F85: until then the terminal column kept the row out (missing_identity).
    head = ["交易账号", "查询卡号", "终端号", "交易时间", "交易金额", "收付标志", "交易币种"]
    rows = [["SYN-PAY-A", "SYN-QCARD", "SYN-T", "2025-01-03 10:12:13", "100.10", "入", "CNY"],
            ["", "SYN-QCARD", "SYN-T", "2025-01-03 11:23:24", "25.45", "出", "CNY"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("", "SYN-PAY-A", "100.10"), ("SYN-QCARD", "", "25.45")]


def test_a_bare_card_beside_a_counterparty_name_without_its_account_never_fills(client, make_case):
    head = ["交易时间", "本方账号", "卡号", "对方户名", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-OWN-1", "SYN-CARD-1", "合成甲", "收", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "", "SYN-MAYBE-PEER", "合成乙", "付", "2.00", "CNY"]]
    summary = preview(client, make_case(), lines(head, *rows))["table_summary"]
    assert summary["reason_counts"] == {"transaction_valid": 1, "missing_identity": 1}


def test_an_own_account_and_an_own_card_alone_are_read_by_tier(client, make_case):
    head = ["交易时间", "本方账号", "本方卡号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-ACC-A", "SYN-CARD-K", "SYN-PEER-1", "收", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "", "SYN-CARD-K", "SYN-PEER-2", "付", "2.00", "CNY"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["accepted"] == 2
    assert (view["mapping"]["self_account"], view["mapping"]["self_card"]) == ("本方账号", "本方卡号")
    committed(client, case, view)
    assert db.q("select card,account from card_account_aliases where case_id=?", [case]) == [
        {"card": "SYN-CARD-K", "account": "SYN-ACC-A"}]


def test_the_cited_own_column_is_the_one_the_account_came_from(client, make_case):
    head = ["交易时间", "本方账号", "本方卡号", "查询卡号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-ACC-A", "", "SYN-QCARD", "SYN-PEER-1", "收", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "", "", "SYN-QCARD", "SYN-PEER-2", "付", "2.00", "CNY"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["mapping"]["self_account"] == "本方账号"
    committed(client, case, view)
    first, second = records(client, case, view)
    assert first["details"]["source_account_column"] != "查询卡号"
    assert second["details"]["source_account_column"] == "查询卡号"


def test_a_near_end_table_names_its_counterparty_by_the_far_end(client, make_case):
    head = ["交易时间", "本端账号", "对端账号", "对端户名", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-END-1", "SYN-FAR-1", "合成远端", "收", "10.00", "CNY"]]
    case = make_case()
    _job, flows, _stats = committed(client, case, preview(client, case, lines(head, *rows)))
    assert [(item["payer_account"], item["payer_name"], item["payee_account"]) for item in flows] == [
        ("SYN-FAR-1", "合成远端", "SYN-END-1")]


def test_long_workbook_numbers_in_a_query_column_are_no_own_account(client, make_case):
    head = ["交易时间", "本方账号", "查询账号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "", 6222000033334440, "SYN-PEER-1", "收", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "6222000033334440", 6222000033334440, "SYN-PEER-2", "付", "2.00", "CNY"]]
    case = make_case()
    view = preview(client, case, workbook_bytes([("明细", [head, *rows])]), "long.xlsx")
    # Row 1 writes no number out: its scientific query value is booked and marked (F12, G-2).
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    _job, flows, _stats = committed(client, case, view)
    assert ("6222000033334440", "SYN-PEER-2", "2.00") in edges(flows)
    assert details(records(client, case, view)[0], identity_complement.CONFLICT_FIELD)[0]["kind"] == "not_literal"
    second = records(client, case, view)[-1]
    assert details(second, identity_complement.CONFLICT_FIELD) == [
        {"column": 3, "heading": "查询账号", "kind": "not_literal", "rank": 2}]


def test_the_uniform_bank_feedback_family_reads_its_query_columns(client, make_case):
    from test_feedback31_reference import payload
    from test_uniform37_reference import COLUMNS, row as feedback_row
    rows = [feedback_row(), feedback_row(**{"交易流水号": "SYN-QUERY1", "本方账号": "", "本方卡号": ""})]
    for suffix in ("csv", "xlsx"):
        raw = payload(rows, COLUMNS, suffix)
        with identity_complement.reading(False):
            former = table_import.parse(raw, suffix="." + suffix, profile=table_import.BANK_SOURCE_PROFILE)
        assert [record["reason_code"] for record in former["records"]][-1] == "missing_identity"
        case = make_case(f"uniform {suffix}")
        view = preview(client, case, raw, "feedback." + suffix)
        assert view["table_summary"]["profile"] == table_import.BANK_SOURCE_PROFILE
        assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
        job, flows, _stats = committed(client, case, view)
        assert {item["raw_self_account"] for item in flows} == {"SYN-A"}
        assert job["result"]["readings"][identity_complement.RECEIPT_KEY] == identity_complement.POLICY


ENTERPRISE = ("企业名称(查询条件) 未知(查询条件) 交易时间 交易金额 借贷标志 交易余额 交易对方名称 交易对方证件号码 交易对方账号开户行 "
              "交易类型 交易摘要 交易流水号 任务流水号 传票号 凭证号 IP地址 MAC地址 交易对手余额 终端号 商户名称 商户号 查询反馈结果 "
              "查询帐号 交易网点名称 交易对方账卡号 交易柜员号 交易是否成功 查询卡号 现金标志 交易对方帐卡号类型 日志号 币种 凭证种类 "
              "备注 交易网点代码 交易发生地").split()


def enterprise_row(day, direction, amount, balance):
    cells = dict.fromkeys(ENTERPRISE, "")
    cells.update({"企业名称(查询条件)": "合成公司", "交易时间": f"2024-03-0{day} 09:00:00", "交易金额": amount,
                  "借贷标志": direction, "交易余额": balance, "交易对方名称": "合成乙", "交易流水号": f"SYN-{day}",
                  "查询帐号": "SYN-CORP", "查询卡号": "SYN-CORP-CARD", "交易对方账卡号": f"SYN-PEER-{day}",
                  "币种": "CNY", "交易是否成功": "成功"})
    return [cells[name] for name in ENTERPRISE]


def test_an_enterprise_query_feedback_with_empty_merchant_fields_is_read(client, make_case):
    payload = lines(ENTERPRISE, enterprise_row(1, "贷", "100.00", "1100.00"), enterprise_row(2, "借", "20.00", "1080.00"))
    case = make_case()
    view = preview(client, case, payload)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    _job, flows, _stats = committed(client, case, view)
    assert {item["raw_self_account"] for item in flows} == {"SYN-CORP"}


# Review of f5ba202a (Z-1, Z-2, G-1, G-2) ----------------------------------------

def uniform_rows():
    from test_uniform37_reference import row as feedback_row
    return [feedback_row(),
            feedback_row(**{"交易流水号": "SYN-Q1", "本方账号": "", "本方卡号": "SYN-C1", "查询账号": "SYN-A"}),
            feedback_row(**{"交易流水号": "SYN-Q2", "本方账号": "", "本方卡号": "", "查询账号": "SYN-A", "查询卡号": ""}),
            feedback_row(**{"交易流水号": "SYN-Q3", "本方账号": "0000", "本方卡号": "", "查询账号": "SYN-A"}),
            feedback_row(**{"交易流水号": "SYN-Q4", "本方账号": "", "本方卡号": "", "查询账号": "", "查询卡号": "SYN-C9"})]


@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
def test_the_uniform_feedback_family_reads_alike_alone_in_a_zip_and_in_a_directory(client, make_case, suffix):
    from test_feedback31_reference import payload
    from test_uniform37_reference import COLUMNS
    raw = payload(uniform_rows(), COLUMNS, suffix)
    results = carried(client, make_case, "feedback." + suffix, raw)
    assert results["alone"][0] == 5, results["alone"]
    assert results["directory"] == results["alone"], results
    assert sorted(item[0] for item in results["alone"][4]) == ["SYN-A"] * 4 + ["SYN-C9"]
    if "zip" in results:
        # Its voucher and transaction numbers are two kinds of number (F85):
        # until then every row of a plain ZIP member was conflicting_field.
        assert results["zip"] == results["alone"], results


@pytest.mark.parametrize("head", [
    ["账号", "查询卡号", "商户号", "交易时间", "交易金额", "收付标志", "交易币种", "对方账号"],
    ["交易账号", "查询卡号", "终端号", "交易时间", "交易金额", "收付标志", "交易币种", "对方账号"]])
def test_a_payment_style_table_takes_its_query_card_only_where_its_own_account_is_blank(client, make_case, head):
    """F85: the query card is the own card by its heading; until then the merchant column kept the row out."""
    rows = [["SYN-PAY-A", "SYN-QCARD", "SYN-M", "2025-01-03 10:12:13", "100.10", "入", "CNY", "SYN-CREDIT"],
            ["", "SYN-QCARD", "SYN-M", "2025-01-03 11:23:24", "25.45", "出", "CNY", "SYN-DEBIT"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("SYN-CREDIT", "SYN-PAY-A", "100.10"), ("SYN-QCARD", "SYN-DEBIT", "25.45")]


@pytest.mark.parametrize("wallet", ["用户ID", "微信号", "财付通账号"])
def test_a_wallet_account_heading_never_takes_the_bound_query_card_for_its_own(client, make_case, wallet):
    head = [wallet, "查询卡号", "商户号", "交易时间", "交易金额", "收付标志", "交易币种", "对方账号"]
    rows = [["SYN-USER", "SYN-QCARD", "SYN-M", "2025-01-03 10:12:13", "100.10", "入", "CNY", "SYN-CREDIT"],
            ["", "SYN-QCARD", "SYN-M", "2025-01-03 11:23:24", "25.45", "出", "CNY", "SYN-DEBIT"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    flows = committed(client, case, view)[1] if view["table_summary"]["accepted"] else []
    assert "SYN-QCARD" not in {account for item in flows for account in (item["payer_account"], item["payee_account"])}


def test_a_first_tier_card_beside_a_query_account_is_no_alias(client, make_case):
    head = ["交易时间", "本方账号", "本方卡号", "查询账号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "", "SYN-C1", "SYN-A1", "SYN-PEER-1", "收", "10.00", "CNY"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("SYN-PEER-1", "SYN-A1", "10.00")]
    assert db.q("select card,account from card_account_bindings where case_id=?", [case]) == []
    # The account from the query column is the node key; the row is marked.
    [record] = records(client, case, view)
    assert {"column": 3, "heading": "本方卡号", "kind": "card_over_query", "rank": 1} in details(
        record, identity_complement.CONFLICT_FIELD)


def test_a_session_prepared_under_the_endpoint_layout_asks_for_a_new_preview(client, make_case, monkeypatch):
    from app import import_preview_cache
    head = ["交易时间", "本方账号", "本方卡号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-ACC-A", "SYN-CARD-K", "SYN-PEER-1", "收", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "", "SYN-CARD-K", "SYN-PEER-2", "付", "2.00", "CNY"]]
    case = make_case()
    with monkeypatch.context() as patch:
        earlier_program(patch)
        patch.setattr(identity_complement, "active", lambda: False)
        view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["profile"] == table_import.TYPED_ENDPOINT_PROFILE
    _forget_reading(view)
    import_preview_cache.discard()
    job = complete(client, case, view)
    # Several readings of that session have changed since; the answer names them.
    assert (job["stage"], job["error_code"]) == ("error", "reading_repreview"), job
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0


def test_a_scientific_own_number_alone_is_still_booked_and_marked(client, make_case):
    head = ["交易时间", "本方账号", "本方卡号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", 6222000033334440, "", "SYN-PEER-1", "收", "10.00", "CNY"]]
    case = make_case()
    view = preview(client, case, workbook_bytes([("明细", [head, *rows])]), "scientific.xlsx")
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1}
    _job, flows, _stats = committed(client, case, view)
    [record] = records(client, case, view)
    assert details(record, identity_complement.CONFLICT_FIELD)[0]["kind"] == "not_literal"


@pytest.mark.parametrize("variant", ["query_spelling", "extra_column", "missing_column"])
def test_an_enterprise_query_feedback_outside_the_contract_is_still_read(client, make_case, variant):
    """Replay of 178c29c0: the enterprise query feedback (two query annotations,
    a counterparty account-card column, empty merchant and terminal fields)
    whose header misses the uniform query contract by one word stayed an
    unknown table. It is a bank query feedback, not a payment statement."""
    head, rows = list(ENTERPRISE), [enterprise_row(1, "贷", "100.00", "1100.00"),
                                    enterprise_row(2, "借", "20.00", "1080.00")]
    if variant == "query_spelling":
        head[head.index("查询帐号")] = "查询账号"
    elif variant == "extra_column":
        head.append("附加说明")
        rows = [item + [""] for item in rows]
    else:
        drop = head.index("现金标志")
        head = head[:drop] + head[drop + 1:]
        rows = [item[:drop] + item[drop + 1:] for item in rows]
    payload = lines(head, *rows)
    assert {record["reason_code"] for record in parse(payload, enabled=False)["records"]} == {"unknown_table"}
    case = make_case()
    view = preview(client, case, payload)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    _job, flows, _stats = committed(client, case, view)
    assert {item["raw_self_account"] for item in flows} == {"SYN-CORP"}



@pytest.mark.parametrize("own,extra,wallet", [("账号", "商户号", False), ("用户ID", "商户号", True), ("支付帐号", "商户号", True),
                                              ("交易账号", "商户名称", False)])
def test_query_annotations_never_turn_a_payment_table_into_a_query_feedback(client, make_case, own, extra, wallet):
    """Review of af656bc1: two query annotations and a counterparty account do not make a wallet's
    statement a bank query feedback. Elsewhere the query card is the own one by its heading (F85)."""
    head = ["姓名(查询条件)", "证件号码(查询条件)", own, "查询卡号", extra, *(["终端号"] if own == "交易账号" else []),
            "交易时间", "交易金额", "收付标志", "交易币种", "对方账号"]
    def cells(first, number, amount, direction):
        values = ["合成甲", "SYN-ID", first, "SYN-QCARD", "SYN-MERCHANT", *(["SYN-T"] if own == "交易账号" else []),
                  f"2025-01-03 1{number}:12:13", amount, direction, "CNY", f"SYN-PEER-{number}"]
        return values
    rows = [cells("SYN-PAY-A", 0, "100.10", "入"), cells("", 1, "25.45", "出")]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    flows = []
    if view["table_summary"]["accepted"]:
        _job, flows, _stats = committed(client, case, view)
    assert ("SYN-QCARD" in {item["payer_account"] for item in flows}) is not wallet and (wallet or len(flows) == 2)


def test_a_query_feedback_row_writing_a_merchant_counts_by_its_query_account(client, make_case):
    head, rows = list(ENTERPRISE), [enterprise_row(1, "贷", "100.00", "1100.00"),
                                    enterprise_row(2, "借", "20.00", "1080.00")]
    head[head.index("查询帐号")] = "查询账号"
    rows[1][ENTERPRISE.index("商户名称")] = "合成商户"
    summary = preview(client, make_case(), lines(head, *rows))["table_summary"]
    assert summary["reason_counts"] == {"transaction_valid": 2}


@pytest.mark.parametrize("columns,values,owns", [
    (["查询账号", "查询卡号", "收单机构"], ["", "SYN-QCARD", "合成收单"], True),
    (["财付通账号", "查询账号", "查询卡号", "商户号"], ["SYN-TENPAY", "", "SYN-QCARD", ""], False),
    (["查询账号", "查询卡号", "微信号", "商户单号"], ["", "SYN-QCARD", "SYN-WECHAT", ""], False)])
def test_only_a_wallet_heading_keeps_a_query_card_from_owning_the_row(client, make_case, columns, values, owns):
    """Review of cb9d1dea kept the query card out wherever another column was written on the row; by the
    ruling of 2026-12-24 only another account's heading does (F85)."""
    head = ["姓名(查询条件)", "证件号码(查询条件)", *columns, "交易时间", "交易金额", "收付标志", "交易币种", "交易对方账号"]
    rows = [["合成甲", "SYN-ID", *values, "2025-01-03 10:12:13", "100.10", "入", "CNY", "SYN-PEER-1"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    flows = committed(client, case, view)[1] if view["table_summary"]["accepted"] else []
    assert edges(flows) == ([("SYN-PEER-1", "SYN-QCARD", "100.10")] if owns else [])


def test_a_query_account_is_read_before_a_bare_one_that_differs(client, make_case):
    head = ["交易时间", "账号", "查询账号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-WALLET", "SYN-BANK", "SYN-PEER-1", "收", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "SYN-BANK", "SYN-BANK", "SYN-PEER-2", "付", "2.00", "CNY"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("SYN-BANK", "SYN-PEER-2", "2.00"), ("SYN-PEER-1", "SYN-BANK", "10.00")]
    assert [mark["kind"] for mark in details(records(client, case, view)[0], identity_complement.CONFLICT_FIELD)] == ["differs"]


def test_a_blank_first_tier_yields_to_the_query_account_beside_a_bare_one_that_differs(client, make_case):
    head = ["交易时间", "本方账号", "账号", "查询账号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "", "SYN-WALLET", "SYN-BANK", "SYN-PEER-1", "收", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "SYN-OWN", "SYN-WALLET", "SYN-BANK", "SYN-PEER-2", "付", "2.00", "CNY"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("SYN-OWN", "SYN-PEER-2", "2.00"), ("SYN-PEER-1", "SYN-BANK", "10.00")]


# Review of 48caec55 (high 1, medium 2, medium 4) -----------------------------------

def remap(client, case, view, *, revision=None, **mapping):
    base = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": {**view["mapping"], **mapping}}
    if revision is not None:
        body["ready_revision"] = revision
    response = client.post(base + "/preview", json=body)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("field,column,expected", [
    ("self_account", "本方卡号", {"SYN-CARD-K"}),
    ("self_card", "本方账号", {"SYN-ACC-A"}),
    ("self_account", "查询卡号", {"SYN-QCARD"})])
def test_a_cross_class_remap_reads_only_the_mapped_column(client, make_case, field, column, expected):
    head = ["交易时间", "本方账号", "本方卡号", "查询卡号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-ACC-A", "SYN-CARD-K", "SYN-QCARD", "SYN-PEER-1", "收", "10.00", "CNY"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    changed = remap(client, case, view, **{field: column})
    assert changed["mapping"][field] == column
    _job, flows, _stats = committed(client, case, changed)
    [stored] = db.q_raw("select mapping_json from import_sessions where import_id=?", [view["import_id"]])
    assert json.loads(stored["mapping_json"])[field] == column
    if field == "self_account":
        assert {item["raw_self_account"] for item in flows} == expected


def test_after_a_remap_a_blank_query_account_is_not_filled_from_the_query_card(client, make_case):
    head = ["交易时间", "本方账号", "查询账号", "查询卡号", "对方账号", "收付标志", "交易金额", "币种"]
    rows = [["2024-01-05 09:00:00", "SYN-OWN", "SYN-QACC", "SYN-QCARD", "SYN-PEER-1", "收", "10.00", "CNY"],
            ["2024-01-06 09:00:00", "SYN-OWN", "", "SYN-QCARD", "SYN-PEER-2", "付", "2.00", "CNY"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    changed = remap(client, case, view, self_account="查询账号")
    assert changed["table_summary"]["reason_counts"] == {"transaction_valid": 1, "missing_identity": 1}
    _job, flows, _stats = committed(client, case, changed)
    assert {item["raw_self_account"] for item in flows} == {"SYN-QACC"}


def test_identity_marks_are_counted_alike_in_every_carrier(client, make_case):
    rows = [row(5, "SYN-OWN-1", "SYN-OTHER-1", "SYN-PEER-1", "收", "100.00", "1100.00"),
            row(6, "SYN-OWN-1", "SYN-OWN-1", "SYN-PEER-2", "付", "20.00", "1080.00")]
    payload = lines(HEAD, *rows)
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as target:
        target.writestr("marks.csv", payload)
    counts = {}
    for carrier in ("alone", "zip", "directory"):
        base = f"/api/v1/cases/{make_case(carrier)}/imports"
        if carrier == "directory":
            response = client.post(base + "/directory/preview", files=[("files", ("marks.csv", payload))])
        else:
            upload = ("marks.csv", payload) if carrier == "alone" else ("marks.zip", zipped.getvalue())
            response = client.post(base + "/preview", files={"file": upload})
        assert response.status_code == 200, response.text
        counts[carrier] = response.json()["table_summary"].get("question_counts", {}).get(identity_complement.CONFLICT_FIELD)
    assert counts == {"alone": 1, "zip": 1, "directory": 1}, counts


# A row of no balance stream between two rows of one (a blank or text-only
# line) is a break balance_chain.streams marks with an item-less entry; the
# balance alert read that entry as a record and the parse failed (measured on
# an archive member during the generation-6 re-read).
NOTE_ROW = ["2024-02-01 09:30:00", "", "", "", "", "", "", "", "", "冲销说明"]


@pytest.mark.parametrize("extra", [[""] * len(HEAD), NOTE_ROW], ids=["blank", "text"])
def test_a_break_inside_a_stream_never_fails_the_balance_alert(client, make_case, monkeypatch, extra):
    rows = interleaved()
    payload = lines(HEAD, *rows[:10], extra, *rows[10:])
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as target:
        target.writestr("ledger.csv", payload)

    def read(carrier, case):
        base = f"/api/v1/cases/{case}/imports"
        if carrier == "directory":
            response = client.post(base + "/directory/preview", files=[("files", ("ledger.csv", payload))])
        else:
            upload = ("ledger.csv", payload) if carrier == "alone" else ("ledger.zip", zipped.getvalue())
            response = client.post(base + "/preview", files={"file": upload})
        assert response.status_code == 200, response.text
        return response.json()

    for carrier in ("alone", "zip", "directory"):
        view = read(carrier, make_case(f"alert {carrier} {extra[0]}"))
        summary = view["table_summary"]
        assert summary["accepted"] == 24, (carrier, summary["reason_counts"])
        assert summary["question_counts"][identity_complement.BALANCE_FIELD] == 24, carrier
        _job, flows, _stats = committed(client, int(view["case_id"]), view)
        with monkeypatch.context() as quiet:
            quiet.setattr(identity_complement, "ALERT_MIN_ROWS", 10 ** 6)
            plain = read(carrier, make_case(f"no alert {carrier} {extra[0]}"))
            assert identity_complement.BALANCE_FIELD not in plain["table_summary"].get("question_counts", {})
            _job, plain_flows, _stats = committed(client, int(plain["case_id"]), plain)
        assert edges(flows) == edges(plain_flows), carrier


def test_bare_card_and_account_have_separate_preview_evidence(client, database, make_case):
    case = make_case()
    head = ["交易时间", "账号", "卡号", "对方账号", "收付标志", "交易金额", "币种", "自定附录"]
    data = ["2024-01-05 09:00:00", "SYN-ACC-1", "SYN-CARD-1", "SYN-PEER-1", "收", "10.00", "CNY", "合成文字"]
    view = preview(client, case, lines(head, data))
    changed = remap(client, case, view, summary="自定附录")
    for check in (view, changed):
        assert (check["mapping"]["self_account"], check["mapping"]["self_card"]) == ("账号", "卡号")
        assert [(int(e["column_index"]), e["field"], int(e["candidate_count"]))
                for e in check["table_summary"]["mapping_evidence"] if e["field"] in {"self_account", "self_card"}] == [
                    (2, "self_account", 1), (3, "self_card", 1)]
    _job, flows, _stats = committed(client, case, changed)
    assert [f["raw_self_account"] for f in flows] == ["SYN-ACC-1"]
    with database._lock:
        database._con.close()
        database._con = None
    review = f"/api/v1/cases/{case}/imports/{view['import_id']}/review"
    [record] = client.get(review, params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
    assert [(cell["value"], cell["fields"]) for cell in record["original"][1:3]] == [
        ("SYN-ACC-1", ["self_account"]), ("SYN-CARD-1", ["self_card"])]


@pytest.mark.parametrize("first,second,shown,own", [
    ("卡号", "查询卡号", "查询卡号", "SYN-BARE-12"),
    ("本方卡号", "卡号", "本方卡号", "SYN-PRI-11"),
])
def test_summary_change_does_not_remap_two_card_columns(client, make_case, first, second, shown, own):
    case = make_case()
    head = ["交易时间", first, second, "对方账号", "收付标志", "交易金额", "币种", "自定附录"]
    data = ["2024-01-05 09:00:00", "SYN-PRI-11", "SYN-BARE-12", "SYN-PEER-1", "收", "10.00", "CNY", "合成文字"]
    view = preview(client, case, lines(head, data))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1}
    changed = remap(client, case, view, summary="自定附录")
    assert changed["table_summary"]["reason_counts"] == {"transaction_valid": 1}
    for check in (view, changed):
        assert "self_account" not in check["mapping"]
        assert check["mapping"]["self_card"] == shown
        assert sorted((int(e["column_index"]), e["field"], int(e["candidate_count"]))
                      for e in check["table_summary"]["mapping_evidence"] if e["field"] in {"self_account", "self_card"}) == [
                          (2, "self_card", 2), (3, "self_card", 2)]
    _job, flows, _stats = committed(client, case, changed)
    assert [f["raw_self_account"] for f in flows] == [own]


def test_old_automatic_card_echo_never_becomes_an_account_on_summary_edit(client, make_case, monkeypatch):
    from app.services import imports

    case = make_case()
    head = ["交易时间", "卡号", "查询卡号", "对方账号", "收付标志", "交易金额", "币种", "自定附录"]
    first = ["2024-01-05 09:00:00", "SYN-BARE-11", "SYN-QUERY-12", "SYN-PEER-1", "收", "10.00", "CNY", "合成文字"]
    second = ["2024-01-06 09:00:00", "SYN-SAME", "SYN-SAME", "SYN-PEER-2", "付", "5.00", "???", "合成二"]
    key = identity_complement.RECEIPT_KEY
    with identity_complement.reading(1), monkeypatch.context() as old:
        earlier_program(old)
        old.setitem(imports._READING_GATES, key, (1, identity_complement.REPREVIEW))
        view = preview(client, case, lines(head, first, second))
    assert view["automatic"] is False
    assert view["mapping"]["self_account"] == "卡号"
    assert view["mapping"]["self_card"] == "查询卡号"
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1, "invalid_currency": 1}
    changed = remap(client, case, view, summary="自定附录")
    assert "self_account" not in changed["mapping"]
    # Read again, the query card is the own one and the bare card only marks it.
    assert changed["table_summary"]["reason_counts"] == {"transaction_valid": 2}  # ??? counts, its currency open (2026-12-24).
    job, flows, _stats = committed(client, case, changed)
    assert [f["raw_self_account"] for f in flows if f["currency"] == "CNY"] == ["SYN-QUERY-12"]
    assert job["result"]["readings"][key] == identity_complement.POLICY


@pytest.mark.parametrize("card", ["", "SYN-CARD"])
def test_old_mark_only_account_cannot_replace_card_after_summary_edit(client, make_case, monkeypatch, card):
    from app.services import imports

    case = make_case()
    head = ["交易时间", "账号", "本方卡号", "对方户名", "收付标志", "交易金额", "币种", "自定附录"]
    data = ["2024-01-05 09:00:00", "SYN-ABC", card, "合成对手", "收", "10.00", "CNY", "合成文字"]
    with identity_complement.reading(1), monkeypatch.context() as old:
        old.setitem(imports._READING_GATES, identity_complement.RECEIPT_KEY, (1, identity_complement.REPREVIEW))
        view = preview(client, case, lines(head, data))
    assert view["mapping"]["self_account"] == "账号"
    changed = remap(client, case, view, summary="自定附录")
    assert changed["table_summary"]["reason_counts"] == {"transaction_valid" if card else "missing_identity": 1}
    assert "self_account" not in changed["mapping"]
    _job, flows, _stats = committed(client, case, changed)
    assert [f["raw_self_account"] for f in flows] == ([card] if card else [])


def test_v1_merchant_query_card_is_the_own_one_on_repreview(client, make_case, monkeypatch):
    from app.services import imports

    case = make_case()
    head = ["交易时间", "本方账号", "查询卡号", "商户附注", "对方账号", "收付标志", "交易金额", "币种", "自定附录"]
    data = ["2024-01-05 09:00:00", "", "SYN-222", "合成文字", "SYN-PEER", "收", "10.00", "CNY", "合成文字"]
    with identity_complement.reading(1), monkeypatch.context() as old:
        old.setitem(imports._READING_GATES, identity_complement.RECEIPT_KEY, (1, identity_complement.REPREVIEW))
        view = preview(client, case, lines(head, data))
    assert view["mapping"]["self_card"] == "查询卡号"
    changed = remap(client, case, view, summary="自定附录")
    # A merchant column beside it does not change whose card the heading names.
    assert changed["mapping"]["self_card"] == "查询卡号"
    assert changed["table_summary"]["reason_counts"] == {"transaction_valid": 1}
    _job, flows, _stats = committed(client, case, changed)
    assert [f["raw_self_account"] for f in flows] == ["SYN-222"]


@pytest.mark.parametrize("row_proved", [False, True])
def test_v1_cleared_account_cannot_restore_an_alias_when_committing_or_editing(client, make_case, monkeypatch, row_proved):
    from app.services import imports

    case = make_case()
    head = ["交易时间", "卡号", "查询卡号", "对方账号", "收付标志", "交易金额", "币种", "自定附录"]
    data = ["2024-01-05 09:00:00", "SYN-BARE-11", "SYN-QUERY-12", "SYN-PEER-1", "收", "10.00", "CNY", "合成文字"]
    rows = [data]
    if row_proved:
        head[1:4] = ["本人卡号", "账号", "对方户名"]
        rows = [["2024-01-05 09:00:00", "", "7890586541", "合成对手", "收", "10.00", "CNY", "合成文字"],
                ["2024-01-06 09:00:00", "234567891010", "", "合成对手", "付", "5.00", "???", "合成二"]]
    with identity_complement.reading(1), monkeypatch.context() as old:
        earlier_program(old)
        old.setitem(imports._READING_GATES, identity_complement.RECEIPT_KEY, (1, identity_complement.REPREVIEW))
        view = preview(client, case, lines(head, *rows))
        del view["mapping"]["self_account"]
        saved = remap(client, case, view)
    assert saved["mapping"]["self_account"] == ("账号" if row_proved else "卡号")
    expected = {"missing_identity": 1, "invalid_currency": 1} if row_proved else {"conflicting_field": 1}
    assert saved["table_summary"]["reason_counts"] == expected
    body = {"mode": saved["mode"], "mapping": saved["mapping"], "mark_accounts": [],
            "ready_revision": saved["ready_evidence"]["revision"]}
    url = f"/api/v1/cases/{case}/imports/{saved['import_id']}/commit"
    response = client.post(url, json=body)
    assert response.status_code == 409, response.text
    assert "identity_complement_repreview" in response.text
    assert not db.q("select id from flows where case_id=?", [case])
    changed = remap(client, case, saved, revision=saved["ready_evidence"]["revision"], summary="自定附录")
    assert "self_account" not in changed["mapping"]
    # Two cards that differ withhold nothing: the query card is the own one. Nor does a currency written ???.
    expected = {"missing_identity": 1, "transaction_valid": 1} if row_proved else {"transaction_valid": 1}
    assert changed["table_summary"]["reason_counts"] == expected
    _job, flows, _stats = committed(client, case, changed)
    assert [f["raw_self_account"] for f in flows] == (["234567891010"] if row_proved else ["SYN-QUERY-12"])


def test_manual_v1_account_choice_survives_summary_edit(client, make_case, monkeypatch):
    from app.services import imports

    case = make_case()
    head = ["交易时间", "本方账号", "本方卡号", "查询账号", "对方账号", "收付标志", "交易金额", "币种", "自定附录"]
    data = ["2024-01-05 09:00:00", "SYN-A", "SYN-K", "SYN-Q", "SYN-OTHER", "收", "10.00", "CNY", "合成文字"]
    with identity_complement.reading(1), monkeypatch.context() as old:
        old.setitem(imports._READING_GATES, identity_complement.RECEIPT_KEY, (1, identity_complement.REPREVIEW))
        view = preview(client, case, lines(head, data))
        saved = remap(client, case, view, self_account="查询账号")
    assert saved["mapping"]["self_account"] == "查询账号"
    changed = remap(client, case, saved, revision=saved["ready_evidence"]["revision"], summary="自定附录")
    assert changed["mapping"]["self_account"] == "查询账号"
    _job, flows, _stats = committed(client, case, changed)
    assert [f["raw_self_account"] for f in flows] == ["SYN-Q"]


# v6: a bank's query feedback without query annotations (coordinator, 2026-12-16).
BANK_QUERY_HEAD = ["银行", "查询账号", "查询卡号", "客户名称", "交易对方卡号", "交易时间", "借贷标志", "交易对方名称",
                   "交易金额", "交易余额", "币种", "交易对方账号", "交易流水号", "交易网点名称", "交易网点代码",
                   "传票号", "凭证号", "现金标志", "终端号", "商户名称", "商户号"]


def _bank_query_row(n, flag, amount, balance):
    values = {"银行": "合成银行", "查询账号": "SYN-QACCT", "查询卡号": "SYN-QCARD", "客户名称": "合成甲",
              "交易时间": f"2025-01-0{n} 10:00:00", "借贷标志": flag, "交易对方名称": "合成乙", "交易金额": amount,
              "交易余额": balance, "币种": "CNY", "交易对方账号": f"SYN-PEER-{n}", "交易流水号": f"SYN-{n}",
              "交易网点名称": "合成网点", "交易网点代码": "001", "传票号": f"P{n}", "现金标志": "转"}
    return [values.get(name, "") for name in BANK_QUERY_HEAD]


def test_a_bank_query_feedback_with_branch_fields_is_read_by_its_query_account(client, make_case):
    rows = [_bank_query_row(1, "贷", "100.00", "1100.00"), _bank_query_row(2, "借", "20.00", "1080.00")]
    view = preview(client, make_case(), lines(BANK_QUERY_HEAD, *rows))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    assert view["mapping"]["self_account"] == "查询账号"


def test_a_query_account_beside_merchant_fields_needs_no_branch_fields(client, make_case):
    head = [name for name in BANK_QUERY_HEAD if name not in ("交易网点名称", "交易网点代码", "传票号", "凭证号", "现金标志")]
    rows = [[value for name, value in zip(BANK_QUERY_HEAD, _bank_query_row(1, "贷", "100.00", "1100.00"))
             if name in head]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    _job, flows, _stats = committed(client, case, view)
    assert edges(flows) == [("SYN-PEER-1", "SYN-QACCT", "100.00")]


def test_a_query_account_is_the_own_one_without_any_other_bank_field(client, make_case):
    head = ["序号", "查询账号", "交易时间", "交易金额", "收付标志", "交易对方账号", "凭证号", "对方开户行", "商户名称"]
    row = ["1", "SYN-QACCT", "2025-01-03 10:12:13", "100.10", "入", "SYN-PEER-1", "V1", "合成银行", ""]
    view = preview(client, make_case(), lines(head, row))
    assert view["mapping"]["self_account"] == "查询账号"
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1}
