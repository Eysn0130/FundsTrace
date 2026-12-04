"""Regressions for the independent review of the amount-sign reading (2026-12-04).

Each test states one finding (B1-B3, M4-M9, L1-L9) and its ruling; every
expected value is worked by hand from synthetic rows. Carriers are a plain
CSV, an XLSX workbook, a ZIP member and a directory upload where the finding
is about carriers.
"""
import io
import json
import time
import zipfile

import pytest

from test_signed_amount_direction import (A, B, C, D, _csv, _import, _money_flows, _observations, _records, _stats,
                                          _totals, _xlsx)

X = "0000SYNX"


def _zip(name, body):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, body)
    return stream.getvalue()


def _commit(client, case_id, view):
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    started = client.post(base + "/commit", json=body)
    assert started.status_code == 200, started.text
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    return job


def _directory(client, case_id, files):
    response = client.post(f"/api/v1/cases/{case_id}/imports/directory/preview",
                           files=[("files", item) for item in files])
    assert response.status_code == 200, response.text
    view = response.json()
    job = _commit(client, case_id, view)
    assert job["stage"] == "done", str(job)[:2000]
    return view, job


def _carriers(client, make_case, label, headers, rows):
    """(case, view) per carrier: CSV, XLSX, ZIP member and directory."""
    body = _csv(headers, rows)
    results = []
    for carrier in ("csv", "xlsx", "zip", "directory"):
        case_id = make_case(f"{label} {carrier}")
        if carrier == "directory":
            view, _ = _directory(client, case_id, [("synthetic/table.csv", body)])
        elif carrier == "zip":
            view, _ = _import(client, case_id, "table.zip", _zip("table.csv", body))
        elif carrier == "xlsx":
            view, _ = _import(client, case_id, "table.xlsx", _xlsx(headers, rows, text=True))
        else:
            view, _ = _import(client, case_id, "table.csv", body)
        results.append((carrier, case_id, view))
    return results


def _raw_flows(client, case_id):
    """Money flows by their source accounts (a directory upload resolves
    accounts to typed entities)."""
    return sorted((row.get("raw_payer_account") or row["payer_account"], row.get("raw_payee_account") or row["payee_account"],
                   row["amount"]) for row in _observations(client, case_id) if row.get("source_ledger") is None)


def _dispositions(client, case_id, view):
    return {row: (item["disposition"], item["reason_code"]) for row, item in _records(client, case_id, view).items()}


# B1: a liability book is recognised only from header or pre-table markers.

@pytest.mark.parametrize("balances", [True, False], ids=["balances", "no-balances"])
def test_b1_a_debit_ledger_with_interest_and_salary_rows_is_not_a_card_ledger(client, make_case, balances):
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种", "摘要"]
    rows = [["2030-06-01 09:00:00", A, X, "1000.00", "1000.00", "CNY", "转账"],
            ["2030-06-02 09:00:00", A, B, "5000.00", "6000.00", "CNY", "工资"],
            ["2030-06-03 09:00:00", A, C, "-100.00", "5900.00", "CNY", "转账"],
            ["2030-06-04 09:00:00", A, X, "1.50", "5901.50", "CNY", "利息"]]
    if not balances:
        rows = [row[:4] + [""] + row[5:] for row in rows]
    case_id = make_case(f"B1 debit {balances}")
    view, job = _import(client, case_id, "debit.csv", _csv(headers, rows))
    assert _money_flows(client, case_id) == sorted([(X, A, "1000.00"), (B, A, "5000.00"), (A, C, "100.00"),
                                                    (X, A, "1.50")])
    assert not any("source_book_kind" in item["details"] for item in _records(client, case_id, view).values())


# B2: an inferred code meaning never overrides a written sign.

def test_b2_p25_a_negative_against_its_codes_inferred_meaning_waits(client, make_case):
    """Code 1 is proved incoming by row 3 (balance 100 -> 150); the -20.00 row
    with code 1 has no balance: its sign says out, the inferred meaning in."""
    case_id = make_case("B2 P25")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "借贷标志", "余额", "交易币种"]
    view, job = _import(client, case_id, "codes.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "1", "100.00", "CNY"],
        ["2030-06-01 10:00:00", A, B, "50.00", "1", "150.00", "CNY"],
        ["2030-06-01 11:00:00", A, B, "-20.00", "1", "", "CNY"]]))
    records = _records(client, case_id, view)
    assert records[4]["disposition"] == "unresolved" and "amount_sign_question" in records[4]["details"]
    assert _money_flows(client, case_id) == [(B, A, "100.00"), (B, A, "50.00")]


def test_b2_p25b_a_written_sign_is_read_by_step_two_beside_unproved_codes(client, make_case):
    case_id = make_case("B2 P25b")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "借贷标志", "交易币种"]
    view, job = _import(client, case_id, "codes.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "-20.00", "2", "CNY"],
        ["2030-06-01 10:00:00", A, B, "35.00", "1", "CNY"]]))
    assert _money_flows(client, case_id) == [(A, B, "20.00")]
    assert _records(client, case_id, view)[3]["disposition"] == "unresolved"


def test_b2_a_reversal_worded_row_never_takes_the_code_branch(client, make_case):
    """Code 2 is proved outgoing; the reversal-worded -30 with code 2 is held
    (its balance rose by 30: the money came back)."""
    case_id = make_case("B2 held")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "借贷标志", "余额", "交易币种", "摘要"]
    view, job = _import(client, case_id, "codes.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "1", "100.00", "CNY", "转账"],
        ["2030-06-01 10:00:00", A, B, "30.00", "2", "70.00", "CNY", "转账"],
        ["2030-06-01 11:00:00", A, B, "-30.00", "2", "100.00", "CNY", "冲正"]]))
    records = _records(client, case_id, view)
    assert records[4]["details"].get("direction_basis") != "source_code_balance_chain"
    assert (B, A, "30.00") in _money_flows(client, case_id)


# B3: one table reads the same in every carrier.

def test_b3_p13_a_reversal_pair_reads_alike_as_csv_xlsx_zip_member_and_directory(client, make_case):
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号", "摘要"]
    rows = [["2030-06-01 09:00:00", A, B, "50.00", "出", "CNY", "SYN-N1", "转账"],
            ["2030-06-01 10:00:00", A, B, "-50.00", "出", "CNY", "SYN-N1", "冲正"],
            ["2030-06-01 11:00:00", A, C, "20.00", "出", "CNY", "SYN-N2", "转账"]]
    seen = []
    for carrier, case_id, view in _carriers(client, make_case, "B3 P13", headers, rows):
        outcome = (_raw_flows(client, case_id), sorted(_dispositions(client, case_id, view).values()))
        assert outcome[0] == [(A, C, "20.00")], carrier
        seen.append(outcome)
    assert all(item == seen[0] for item in seen)


def test_b3_a_strict_archive_row_left_unpaired_goes_on_to_the_chain(client, make_case):
    """32-column archive: the reversal's issued number differs from its
    original, so the strict pairing leaves it; its balance rose 90 -> 100,
    so the chain reads the 10.00 as received."""
    from test_table_cancellations import source, transaction
    rows = [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00",
                           "交易流水号": "SYN-PAIR"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "摘要说明": "冲正",
                           "交易余额": "100.00", "交易流水号": "SYN-OTHER"})]
    case_id = make_case("B3 strict unpaired")
    view, job = _import(client, case_id, "synthetic.zip", source(rows, path="table.csv")[1])
    records = _records(client, case_id, view)
    assert records[4]["disposition"] == "imported"
    assert ("SYN-COUNTER", "SYN-OWN", "10.00") in _money_flows(client, case_id)
    from test_mirror_pending_groups import export_import
    _, restored = export_import(client, case_id)
    assert _money_flows(client, restored) == _money_flows(client, case_id)


def test_b3_a_pair_the_strict_pairing_refuses_is_not_paired_again_by_d6(client, make_case):
    """Weaker evidence never overturns a stronger refusal (ruling of
    2026-12-04): the original and its reversal share one clock, so the strict
    pairing cannot prove the order and refuses the pair. D6 would pair the
    same rows in an ordinary table (same number, amount, opposite signs);
    inside the 32-column archive it does not: the original stays counted and
    the reversal waits (the chain has no unique earlier balance either)."""
    from test_table_cancellations import COLUMNS, source, transaction
    rows = [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00",
                           "交易流水号": "SYN-PAIR"}),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "-10.00", "摘要说明": "冲正",
                           "交易余额": "100.00", "交易流水号": "SYN-PAIR"})]
    case_id = make_case("B3 refused pair")
    view, job = _import(client, case_id, "synthetic.zip", source(rows, path="table.csv")[1])
    records = _records(client, case_id, view)
    assert "reversal_pair" not in {item["reason_code"] for item in records.values()}
    assert records[3]["disposition"] == "imported" and records[4]["disposition"] == "unresolved"
    assert ("SYN-OWN", "SYN-COUNTER", "10.00") in _money_flows(client, case_id)
    # The same rows uploaded as an ordinary table pair by D6.
    plain = make_case("B3 refused pair as a plain table")
    view, job = _import(client, plain, "synthetic.csv", source(rows, path="table.csv")[0])
    records = _records(client, plain, view)
    assert {records[row]["reason_code"] for row in (3, 4)} == {"reversal_pair"}


# M4: a ready prepared before the reading is read both ways.

def test_m4_p12_split_columns_with_same_entry_balances_ask_for_a_new_preview(client, database, make_case):
    from app import table_amount_sign
    case_id = make_case("M4 P12")
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "收付标志", "交易前账面余额",
               "交易后账面余额", "交易币种"]
    blob = _csv(headers, [["2030-06-01 09:00:00", A, B, "20.00", "", "出", "100.00", "120.00", "CNY"]])
    view = client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": ("p12.csv", blob)}).json()
    stored = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                       [view["import_id"]])[0]["request_json"])
    stored.pop(table_amount_sign.SESSION_KEY)
    database.x("update import_sessions set request_json=? where import_id=?",
               [json.dumps(stored, ensure_ascii=False), view["import_id"]])
    job = _commit(client, case_id, view)
    assert job["stage"] == "error" and "amount_sign_repreview" in json.dumps(job, ensure_ascii=False)
    assert _money_flows(client, case_id) == []
    again, job = _import(client, case_id, "p12.csv", blob)
    assert _money_flows(client, case_id) == [(B, A, "20.00")]


# M5: D6 pairs by the directions read.

@pytest.mark.parametrize("expense", ["-100.00", "100.00"])
def test_m5_an_income_and_expense_pair_pairs_alike_however_the_expense_is_written(client, make_case, expense):
    case_id = make_case(f"M5 {expense}")
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "交易币种", "交易流水号"]
    view, job = _import(client, case_id, "pair.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "", "CNY", "SYN-N1"],
        ["2030-06-01 10:00:00", A, B, "", expense, "CNY", "SYN-N1"],
        ["2030-06-01 11:00:00", A, C, "30.00", "", "CNY", "SYN-N2"]]))
    records = _records(client, case_id, view)
    assert {records[row]["reason_code"] for row in (2, 3)} == {"reversal_pair"}
    assert _money_flows(client, case_id) == [(C, A, "30.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "30.00"}


# M6: a blank currency counts as CNY for the chain and never unlocates a region.

def test_m6_p21_a_held_row_with_a_blank_currency_does_not_unlocate_its_region(client, make_case):
    """All positive, no flag: the chain reads row 3 (100 -> 70, out) and row 4
    (70 -> 90, in); the reversal-worded -5.00 with a blank currency is held
    but must not take the region's chain away."""
    case_id = make_case("M6 P21")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种", "摘要"]
    view, job = _import(client, case_id, "blank.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "100.00", "CNY", "转账"],
        ["2030-06-01 10:00:00", A, B, "30.00", "70.00", "CNY", "转账"],
        ["2030-06-01 11:00:00", A, B, "20.00", "90.00", "CNY", "转账"],
        ["2030-06-01 12:00:00", A, C, "-5.00", "", "", "冲正"]]))
    assert _money_flows(client, case_id) == [(A, B, "30.00"), (B, A, "20.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "50.00"}


def test_m6_p23_a_blank_currency_conflict_is_settled_by_the_chain(client, make_case):
    case_id = make_case("M6 P23")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种"]
    view, job = _import(client, case_id, "blank.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "进", "100.00", "CNY"],
        ["2030-06-01 10:00:00", A, B, "-30.00", "进", "70.00", ""]]))
    assert _money_flows(client, case_id) == [(A, B, "30.00"), (B, A, "100.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "130.00"}


# M7: a closed declaration decides a card ledger's declared rows.

def test_m7_p24_a_declared_row_of_a_card_ledger_follows_its_declaration(client, make_case):
    statement = "本文件交易金额负值表示本方支出，绝对值为元；正值表示本方收入。"
    case_id = make_case("M7 P24")
    rows = [["信用卡交易明细（合成）", "", "", "", "", ""],
            ["交易时间", "本方账号", "对方账号", "交易金额", "备注", "摘要"],
            ["2030-06-01 09:00:00", A, B, "12.34", statement, "消费"],
            ["2030-06-01 10:00:00", A, B, "-5.00", statement, "还款"]]
    view, job = _import(client, case_id, "card.csv", _csv(rows[0], rows[1:]))
    assert _money_flows(client, case_id) == [(A, B, "5.00"), (B, A, "12.34")]


# M8: 是否冲正=是 in split columns looks for its original by D6.

def test_m8_p26_a_marked_split_row_pairs_with_its_original_or_waits(client, make_case):
    case_id = make_case("M8 P26")
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "交易币种", "交易流水号", "是否冲正"]
    view, job = _import(client, case_id, "marked.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "", "CNY", "SYN-N1", "否"],
        ["2030-06-01 10:00:00", A, B, "", "100.00", "CNY", "SYN-N1", "是"],
        ["2030-06-01 11:00:00", A, C, "", "30.00", "CNY", "SYN-N2", "否"],
        ["2030-06-01 12:00:00", A, D, "40.00", "", "CNY", "SYN-N3", "是"]]))
    records = _records(client, case_id, view)
    assert {records[row]["reason_code"] for row in (2, 3)} == {"reversal_pair"}
    assert records[5]["disposition"] == "unresolved" and "amount_sign_question" in records[5]["details"]
    assert _money_flows(client, case_id) == [(A, C, "30.00")]


# M9: blocking words match an action, not a party label, and stay in their row.

def test_m9_p19_a_party_label_does_not_block_a_salary_and_a_blocked_row_waits_alone(client, make_case):
    case_id = make_case("M9 P19")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种", "摘要"]
    view, job = _import(client, case_id, "words.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "-20.00", "CNY", "转账"],
        ["2030-06-01 10:00:00", A, B, "50.00", "CNY", "付款人：合成乙；工资"],
        ["2030-06-01 11:00:00", A, C, "15.00", "CNY", "跨行转出"]]))
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (B, A, "50.00")]
    assert _records(client, case_id, view)[4]["disposition"] == "unresolved"


# L1: a split row written as its column and flag say stands against its balances.

def test_l1_p10_a_split_row_agreeing_with_its_flag_stands_and_records_a_breakpoint(client, make_case):
    case_id = make_case("L1 P10")
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "收付标志", "交易前账面余额",
               "交易后账面余额", "交易币种"]
    view, job = _import(client, case_id, "p10.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "", "30.00", "出", "100.00", "130.00", "CNY"]]))
    assert _money_flows(client, case_id) == [(A, B, "30.00")]
    assert "balance_chain_breakpoint" in _records(client, case_id, view)[2]["details"]


# L2: the pending wording says what is pending.

def test_l2_a_status_question_is_worded_as_a_status_and_nothing_claims_a_model_ran(client, make_case):
    case_id = make_case("L2 wording")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易状态"]
    view, job = _import(client, case_id, "status.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "1.00", "出", "CNY", "处理中"],
        ["2030-06-01 10:00:00", A, B, "-2.00", "进", "CNY", "成功"]]))
    records = _records(client, case_id, view)
    assert records[2]["details"]["reason"].endswith("规则未能认定是否动账，待判定；保留原行，未计入资金统计。")
    assert "待判定" in records[3]["details"]["reason"]
    assert not any("智能判断" in item["details"].get("reason", "") for item in records.values())


# L5: the legacy v9 reader holds a refund- or reversal-worded negative.

@pytest.mark.parametrize("words", ["退款", "冲销"])
def test_l5_v9_holds_a_negative_worded_as_a_refund_or_reversal(words):
    from app import feedback_import
    from test_feedback_import_api import archive, transaction
    plan = feedback_import.parse(io.BytesIO(archive([transaction(**{"交易金额": "-10.25", "摘要说明": words})],
                                                    account=False)), profile=feedback_import.PROFILE)
    assert plan["rows"] == [] and plan["records"][0]["disposition"] == "unresolved"


# L8: re-parses of a prepared session keep its reading.

def test_l8_a_paired_direction_header_books_a_consistent_negative(client, make_case):
    """转入/转出 beside the amount is a paired direction heading: the
    independent re-read of its postings must read the sign as the session
    does, or the agreeing negative is held as an unproved direction posting."""
    case_id = make_case("L8 paired heading")
    headers = ["交易时间", "本方账号", "对方账号", "转入/转出", "金额(元)", "交易币种"]
    view, job = _import(client, case_id, "paired.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "转出", "-30.50", "CNY"],
        ["2030-06-01 10:00:00", A, B, "转入", "8.25", "CNY"]]))
    assert {item["reason_code"] for item in _records(client, case_id, view).values()} == {"transaction_valid"}
    assert _money_flows(client, case_id) == [(A, B, "30.50"), (B, A, "8.25")]


# L9: a booked amount without a booked currency is in the account's currency.

@pytest.mark.parametrize("preamble,currency", [(None, "CNY"), ("账户币种：港币", "HKD")])
def test_l9_p28_a_booked_amount_without_its_currency_column_is_never_the_transaction_currency(
        client, make_case, preamble, currency):
    case_id = make_case(f"L9 P28 {currency}")
    rows = [["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号", "入账金额"],
            ["2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "10.00", "USD", "SYN-X", "71.20"]]
    if preamble:
        rows.insert(0, [preamble] + [""] * 7)
    view, job = _import(client, case_id, "p28.csv", _csv(rows[0], rows[1:]))
    assert _money_flows(client, case_id) == [("SYN-SRC", "000123", "71.20")]
    assert _totals(_stats(client, case_id)) == {currency: "71.20"}


# Provenance: the reading that produced a source outlives its session.

def test_the_committed_source_records_its_reading(client, database, make_case):
    """The unified readings field: the receipt, the records page and
    import_sources.readings_json carry {"amount_sign": "amount-sign-v1"}, a
    name and version registered in importer.SOURCE_READINGS. (The case
    package carries readings_json in the readings layer T1 introduces.)"""
    from app import importer
    case_id = make_case("Reading provenance")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种"]
    view, job = _import(client, case_id, "reading.csv", _csv(headers, [["2030-06-01 09:00:00", A, B, "-1.00", "CNY"]]))
    expected = {"amount_sign": "amount-sign-v1"}
    assert importer.valid_readings(expected)
    assert job["result"]["readings"] == expected
    page = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()
    assert page["readings"] == expected
    [stored] = database.q_raw("select readings_json from import_sources where case_id=?", [int(case_id)])
    assert json.loads(stored["readings_json"]) == expected
