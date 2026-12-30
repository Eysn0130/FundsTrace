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
        time.sleep(.05)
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
    """Code 2 is proved outgoing; the reversal-worded -30 with code 2 is held,
    never read by the code. Its balance returns to 100 right after the 30.00
    payment took it to 70: F69 pairs the two (its original found by the
    balance going and coming back), so neither counts."""
    case_id = make_case("B2 held")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "借贷标志", "余额", "交易币种", "摘要"]
    view, job = _import(client, case_id, "codes.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "1", "100.00", "CNY", "转账"],
        ["2030-06-01 10:00:00", A, B, "30.00", "2", "70.00", "CNY", "转账"],
        ["2030-06-01 11:00:00", A, B, "-30.00", "2", "100.00", "CNY", "冲正"]]))
    records = _records(client, case_id, view)
    assert records[4]["details"].get("direction_basis") != "source_code_balance_chain"
    assert {row: records[row]["reason_code"] for row in (3, 4)} == {3: "reversal_pair", 4: "reversal_pair"}
    assert {row: records[row]["details"]["reversal_role"] for row in (3, 4)} == {3: "reversed", 4: "reversal"}
    assert not any(flow[2] == "30.00" for flow in _money_flows(client, case_id))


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
    original, so the strict pairing finds no original; that proves nothing
    against a pair (review 乙). Its balance returns 90 -> 100 right after the
    10.00 took it from 100: F69 pairs the two, and only the 1.00 counts."""
    from test_table_cancellations import source, transaction
    rows = [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00",
                           "交易流水号": "SYN-PAIR1"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "摘要说明": "冲正",
                           "交易余额": "100.00", "交易流水号": "SYN-OTHER1"})]
    case_id = make_case("B3 strict unpaired")
    view, job = _import(client, case_id, "synthetic.zip", source(rows, path="table.csv")[1])
    records = _records(client, case_id, view)
    assert {records[row]["reason_code"] for row in (3, 4)} == {"reversal_pair"}
    assert _money_flows(client, case_id) == [("SYN-OWN", "SYN-COUNTER", "1.00")]
    from test_mirror_pending_groups import export_import
    _, restored = export_import(client, case_id)
    assert _money_flows(client, restored) == _money_flows(client, case_id)


def test_b3_a_written_reversal_the_strict_pairing_cannot_order_is_paired_all_the_same(client, make_case):
    """The original and its reversal share one clock, so the strict pairing cannot prove their order. The row says
    冲正, so it is one (user, 2026-12-24): it takes back the 10.00 beside it, and only the 1.00 counts, whether the
    complete 32-column CSV comes alone or inside an archive (review H1)."""
    from test_table_cancellations import transaction
    rows = [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00",
                           "交易流水号": "SYN-PAIR1"}),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "-10.00", "摘要说明": "冲正",
                           "交易余额": "100.00", "交易流水号": "SYN-PAIR1"})]
    for carrier, case_id, view in _strict_carriers(client, make_case, "B3 refused pair", rows):
        records = _records(client, case_id, view)
        assert {row: (records[row]["reason_code"], records[row]["details"]["reversal_role"]) for row in (3, 4)} == {
            3: ("reversal_pair", "reversed"), 4: ("reversal_pair", "reversal")}, carrier
        assert _raw_flows(client, case_id) == [("SYN-OWN", "SYN-COUNTER", "1.00")], carrier


def _strict_import(client, case_id, carrier, body, package):
    """One carrier of the same 32-column bytes: (view, job)."""
    if carrier == "directory":
        return _directory(client, case_id, [("synthetic/table.csv", body)])
    if carrier == "zip":
        return _import(client, case_id, "synthetic.zip", package)
    return _import(client, case_id, "synthetic.csv", body)


def _strict_carriers(client, make_case, label, rows):
    """The same 32-column bytes as a standalone CSV, a ZIP member and a
    directory upload (review H1, 甲): (carrier, case, view) each."""
    from test_table_cancellations import source
    body, package = source(rows, path="table.csv")
    results = []
    for carrier in ("csv", "zip", "directory"):
        case_id = make_case(f"{label} {carrier}")
        view, _ = _strict_import(client, case_id, carrier, body, package)
        results.append((carrier, case_id, view))
    return results


def test_h1_n2_twins_that_only_share_a_number_count_in_every_carrier(client, make_case):
    """乙: +6.00 进 and -6.00 出 (no reversal words) share SYN-T7. The number
    alone says nothing was taken back (2026-12-23), so both count in every
    carrier: received, then paid. The reversal-worded -4.00 has no original;
    its balance rose 100 -> 104, so the chain reads 4.00 received. Expected:
    1.00 + 6.00 out and 6.00 + 4.00 in = 17.00."""
    from test_table_cancellations import transaction
    rows = [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "6.00", "收付标志": "进",
                           "交易余额": "106.00", "交易流水号": "SYN-T7"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-6.00", "交易余额": "100.00",
                           "交易流水号": "SYN-T7"}),
            transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "-4.00", "摘要说明": "冲正",
                           "交易余额": "104.00", "交易流水号": "SYN-T9"})]
    seen = []
    for carrier, case_id, view in _strict_carriers(client, make_case, "H1 N2", rows):
        flows = _raw_flows(client, case_id)
        assert flows == [("SYN-COUNTER", "SYN-OWN", "4.00"), ("SYN-COUNTER", "SYN-OWN", "6.00"),
                         ("SYN-OWN", "SYN-COUNTER", "1.00"), ("SYN-OWN", "SYN-COUNTER", "6.00")], carrier
        assert _totals(_stats(client, case_id)) == {"CNY": "17.00"}, carrier
        seen.append(flows)
    assert all(item == seen[0] for item in seen)


def _no_original_rows():
    """10.00 taken back in words (99 -> 109) after a 9.00 paid: no row of its amount stands before it."""
    from test_table_cancellations import transaction
    return [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "9.00", "交易余额": "91.00", "交易流水号": "SYN-P1"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "摘要说明": "冲正", "交易余额": "101.00",
                           "交易流水号": "SYN-P2"})]


def test_h1_n3_a_reversal_without_its_original_is_counted_and_marked_in_every_carrier(client, make_case):
    """It counts as its balance moved, 10.00 received, and says that its original is not determined:
    1 + 9 + 10 = 20.00 in every carrier. With a 10.00 before it the two are a pair, though that row's own
    balance fell by 11 (user, 2026-12-24: the word is the evidence, a balance only denies)."""
    seen = []
    for carrier, case_id, view in _strict_carriers(client, make_case, "H1 N3", _no_original_rows()):
        flows = _raw_flows(client, case_id)
        assert flows == [("SYN-COUNTER", "SYN-OWN", "10.00"), ("SYN-OWN", "SYN-COUNTER", "1.00"),
                         ("SYN-OWN", "SYN-COUNTER", "9.00")], carrier
        assert _totals(_stats(client, case_id)) == {"CNY": "20.00"}, carrier
        details = _records(client, case_id, view)[4]["details"]
        assert (details["reversal_role"], details["possible_reversal_pair"]) == ("reversal", ""), carrier
        assert details["possible_reversal_reason"].startswith("可能为冲正，未能证明"), carrier
        seen.append(flows)
    assert all(item == seen[0] for item in seen)
    from test_table_cancellations import transaction
    rows = _no_original_rows()
    rows[1] = transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "89.00", "交易流水号": "SYN-P1"})
    rows[2] = transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "摘要说明": "冲正", "交易余额": "99.00",
                             "交易流水号": "SYN-P1"})
    for carrier, case_id, view in _strict_carriers(client, make_case, "H1 N3 pair", rows):
        assert _raw_flows(client, case_id) == [("SYN-OWN", "SYN-COUNTER", "1.00")], carrier


def test_h1_a_reversal_without_its_original_is_not_silent_on_the_canvas_or_in_exports(client, make_case):
    """Its money edge carries the yellow-dot mark, the record note says why, and exports count it."""
    from test_export_pending_note import descriptions
    from test_table_cancellations import source
    case_id = make_case("H1 refused pair marks")
    _import(client, case_id, "synthetic.csv", source(_no_original_rows(), path="table.csv")[0])
    ids = [int(row["id"]) for row in _observations(client, case_id)]
    assert client.post("/api/track", json={"case_id": case_id, "flow_ids": ids}).status_code == 200
    edges = client.get("/api/graph", params={"case_id": case_id}).json()["edges"]
    marked = [edge["possible_reversal"] for edge in edges if edge.get("possible_reversal")]
    assert [mark["count"] for mark in marked] == [1]
    from app import source_ledger
    note = source_ledger.reversal_suspect_note(int(case_id), marked[0]["ids"][0])
    assert "可能为冲正" in note and "未能证明" in note
    png, pdf = descriptions(client, case_id, [str(value) for value in ids])
    assert "本案 1 条记录可能为冲正（含未配对的冲正行）、未能证明" in png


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
    _forget_readings(stored, (table_amount_sign.RECEIPT_KEY,))
    database.x("update import_sessions set request_json=? where import_id=?",
               [json.dumps(stored, ensure_ascii=False), view["import_id"]])
    job = _commit(client, case_id, view)
    assert job["stage"] == "error" and "amount_sign_repreview" in json.dumps(job, ensure_ascii=False)
    assert _money_flows(client, case_id) == []
    again, job = _import(client, case_id, "p12.csv", blob)
    assert _money_flows(client, case_id) == [(B, A, "20.00")]


# M5: D6 pairs by the directions read.

@pytest.mark.parametrize("expense", ["-100.00", "100.00"])
def test_m5_an_income_and_an_expense_with_one_number_count_however_the_expense_is_written(client, make_case, expense):
    case_id = make_case(f"M5 {expense}")
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "交易币种", "交易流水号"]
    view, job = _import(client, case_id, "pair.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "", "CNY", "SYN-N1"],
        ["2030-06-01 10:00:00", A, B, "", expense, "CNY", "SYN-N1"],
        ["2030-06-01 11:00:00", A, C, "30.00", "", "CNY", "SYN-N2"]]))
    # Received, then paid: a minus in 支出金额 is how the column writes, and one number is no reversal.
    assert _money_flows(client, case_id) == [(A, B, "100.00"), (B, A, "100.00"), (C, A, "30.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "230.00"}


def test_m5_a_row_against_the_sign_of_its_column_moves_the_other_way(client, make_case):
    """-100.00 in a 收入金额 column of positives is money out. It shares the number of the 100.00 before it and says
    nothing of a reversal, so both count (user, 2026-12-24: not written, not one)."""
    case_id = make_case("M5 taken back")
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "交易币种", "交易流水号"]
    view, job = _import(client, case_id, "pair.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "", "CNY", "SYN-N1"],
        ["2030-06-01 10:00:00", A, B, "-100.00", "", "CNY", "SYN-N1"],
        ["2030-06-01 11:00:00", A, C, "30.00", "", "CNY", "SYN-N2"]]))
    records = _records(client, case_id, view)
    assert {records[row]["reason_code"] for row in (2, 3)} == {"transaction_valid"}
    assert _money_flows(client, case_id) == sorted([(A, B, "100.00"), (B, A, "100.00"), (C, A, "30.00")])


# M6: a blank currency counts as CNY for the chain and never unlocates a region.

def test_m6_p21_a_held_row_with_a_blank_currency_does_not_unlocate_its_region(client, make_case):
    """All positive, no flag: the chain reads row 3 (100 -> 70, out) and row 4
    (70 -> 90, in); the reversal-worded -5.00 with a blank currency does not
    take the region's chain away. It has no original and no balance, so it
    counts by its sign with a question (2026-12-24)."""
    case_id = make_case("M6 P21")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种", "摘要"]
    view, job = _import(client, case_id, "blank.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "100.00", "CNY", "转账"],
        ["2030-06-01 10:00:00", A, B, "30.00", "70.00", "CNY", "转账"],
        ["2030-06-01 11:00:00", A, B, "20.00", "90.00", "CNY", "转账"],
        ["2030-06-01 12:00:00", A, C, "-5.00", "", "", "冲正"]]))
    assert _money_flows(client, case_id) == [(A, B, "30.00"), (A, C, "5.00"), (B, A, "20.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "55.00"}
    assert _records(client, case_id, view)[5]["details"]["possible_reversal_reason"]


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
            ["交易时间", "本方账号", "对方账号", "交易金额", "金额符号约定", "摘要"],
            ["2030-06-01 09:00:00", A, B, "12.34", statement, "消费"],
            ["2030-06-01 10:00:00", A, B, "-5.00", statement, "还款"]]
    view, job = _import(client, case_id, "card.csv", _csv(rows[0], rows[1:]))
    assert _money_flows(client, case_id) == [(A, B, "5.00"), (B, A, "12.34")]


# M8: 是否冲正=是 in split columns looks for its original by D6.

def test_m8_p26_a_marked_split_row_pairs_with_its_original_or_counts(client, make_case):
    case_id = make_case("M8 P26")
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "交易币种", "交易流水号", "是否冲正"]
    view, job = _import(client, case_id, "marked.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "", "CNY", "SYN-N1", "否"],
        ["2030-06-01 10:00:00", A, B, "", "100.00", "CNY", "SYN-N1", "是"],
        ["2030-06-01 11:00:00", A, C, "", "30.00", "CNY", "SYN-N2", "否"],
        ["2030-06-01 12:00:00", A, D, "40.00", "", "CNY", "SYN-N3", "是"]]))
    records = _records(client, case_id, view)
    assert {records[row]["reason_code"] for row in (2, 3)} == {"reversal_pair"}
    # Its original is unknown: it counts under its column and says so (2026-12-24).
    assert records[5]["disposition"] == "imported" and records[5]["details"]["reversal_note"]
    assert sorted(_money_flows(client, case_id)) == sorted([(A, C, "30.00"), (D, A, "40.00")])


# M9: what a summary names, an action or a party, stops no row from counting by its sign (2026-12-24).

def test_m9_p19_words_of_a_summary_do_not_hold_a_signed_row(client, make_case):
    case_id = make_case("M9 P19")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种", "摘要"]
    view, job = _import(client, case_id, "words.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "-20.00", "CNY", "转账"],
        ["2030-06-01 10:00:00", A, B, "50.00", "CNY", "付款人：合成乙；工资"],
        ["2030-06-01 11:00:00", A, C, "15.00", "CNY", "跨行转出"]]))
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (B, A, "50.00"), (C, A, "15.00")]


# Review M1: in one amount column a flagged row pairs by its flag.

def test_m1_two_flagged_rows_with_one_number_count(client, make_case):
    """100.00 进 N1 and 100.00 出 N1: one number says neither takes the other back (2026-12-23)."""
    case_id = make_case("M1 flagged")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号"]
    view, job = _import(client, case_id, "flagged.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "进", "CNY", "SYN-N1"],
        ["2030-06-01 10:00:00", A, B, "100.00", "出", "CNY", "SYN-N1"],
        ["2030-06-01 11:00:00", A, C, "30.00", "出", "CNY", "SYN-N2"]]))
    assert _money_flows(client, case_id) == [(A, B, "100.00"), (A, C, "30.00"), (B, A, "100.00")]


def test_m1_a_minus_beside_out_with_no_balance_is_no_reversal_of_money_received(client, make_case):
    """100.00 进 N1 and -100.00 出 N1, no balance: the minus agrees with 出 (2026-12-04), a payment. Money
    received and paid on counts both ways (until 2026-12-23 the number alone took both out)."""
    case_id = make_case("M1 minus")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号"]
    view, job = _import(client, case_id, "flagged.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "进", "CNY", "SYN-N1"],
        ["2030-06-01 10:00:00", A, B, "-100.00", "出", "CNY", "SYN-N1"],
        ["2030-06-01 11:00:00", A, C, "30.00", "出", "CNY", "SYN-N2"]]))
    assert _money_flows(client, case_id) == [(A, B, "100.00"), (A, C, "30.00"), (B, A, "100.00")]


@pytest.mark.parametrize("wording", ["冲正", "撤销"])
def test_m1_a_flagged_row_pairs_by_its_flag_beside_reversal_wording(client, make_case, wording):
    case_id = make_case(f"M1 {wording}")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号", "摘要"]
    view, job = _import(client, case_id, "flagged.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "100.00", "出", "CNY", "SYN-N1", "转账"],
        ["2030-06-01 10:00:00", A, B, "100.00", "进", "CNY", "SYN-N1", wording],
        ["2030-06-01 11:00:00", A, C, "30.00", "出", "CNY", "SYN-N2", "转账"]]))
    records = _records(client, case_id, view)
    assert {records[row]["reason_code"] for row in (2, 3)} == {"reversal_pair"}
    assert _money_flows(client, case_id) == [(A, C, "30.00")]


def test_m1_rows_with_other_counterparties_never_pair_on_a_shared_number(client, make_case):
    """A placeholder number (0000) on 20.00 出 to B and 20.00 进 from C: two
    movements with different parties, no reversal pair; both count."""
    case_id = make_case("M1 counterparty guard")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号"]
    view, job = _import(client, case_id, "placeholder.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "20.00", "出", "CNY", "0000"],
        ["2030-06-01 10:00:00", A, C, "20.00", "进", "CNY", "0000"]]))
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (C, A, "20.00")]


@pytest.mark.parametrize("number", ["0000", "----", "无", " "])
def test_m1_a_placeholder_number_is_no_evidence_for_d6(client, make_case, number):
    """20.00 出 and 20.00 进 with the same counterparty share only a
    placeholder number: it is read as no number, so nothing pairs them and
    both count (a real shared number pairs them, as M1 requires)."""
    case_id = make_case(f"M1 placeholder {number!r}")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号"]
    view, job = _import(client, case_id, "placeholder.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "20.00", "出", "CNY", number],
        ["2030-06-01 10:00:00", A, B, "20.00", "进", "CNY", number]]))
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (B, A, "20.00")]


# Review M2, since the user ruling of 2026-12-24: the column says the direction.

def test_m2_l1c_a_split_row_follows_its_column_and_asks_about_its_balances(client, make_case):
    """收入 35.00, balance 135.00 before and 100.00 after: the balance moved by
    the same amount the other way. The heading 收入 still says money came in;
    the row counts so and asks a question instead of turning around."""
    case_id = make_case("M2 L1C")
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "交易前账面余额", "交易后账面余额", "交易币种"]
    view, job = _import(client, case_id, "l1c.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "35.00", "", "135.00", "100.00", "CNY"]]))
    assert _money_flows(client, case_id) == [(B, A, "35.00")]
    [record] = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert record["reason_code"] == "transaction_valid"
    assert json.loads(record["details"]["amount_sign_question"])["field"] == "direction"


# Review Low 1: the 409 signature compares currencies too (GC).

def test_low1_gc_a_booked_currency_change_asks_for_a_new_preview(client, database, make_case):
    """100.00 USD with 入账金额 100.00 and 入账币种 CNY: the former reading
    books 100.00 USD, the amount-sign reading 100.00 CNY."""
    from app import table_amount_sign
    case_id = make_case("Low1 GC")
    headers = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号", "入账金额", "入账币种"]
    blob = _csv(headers, [["2030-06-01 09:00:00", A, B, "出", "100.00", "USD", "SYN-GC", "100.00", "CNY"]])
    view = client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": ("gc.csv", blob)}).json()
    stored = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                       [view["import_id"]])[0]["request_json"])
    _forget_readings(stored, (table_amount_sign.RECEIPT_KEY,))
    database.x("update import_sessions set request_json=? where import_id=?",
               [json.dumps(stored, ensure_ascii=False), view["import_id"]])
    job = _commit(client, case_id, view)
    assert job["stage"] == "error" and "amount_sign_repreview" in json.dumps(job, ensure_ascii=False)
    assert _money_flows(client, case_id) == []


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
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易状态"]
    view, job = _import(client, case_id, "status.csv", _csv(headers, [
        ["2030-06-01 08:00:00", A, B, "100.00", "进", "100.00", "CNY", "成功"],
        ["2030-06-01 09:00:00", A, B, "1.00", "出", "100.00", "CNY", "处理中"],
        ["2030-06-01 09:30:00", A, B, "30.00", "出", "70.00", "CNY", "成功"],
        ["2030-06-01 10:00:00", A, B, "-2.00", "进", "", "CNY", "成功"]]))
    records = _records(client, case_id, view)
    # The balance before and after 处理中 is the same: only then does the status wait.
    assert records[3]["details"]["reason"].endswith("规则未能认定是否动账，待判定；保留原行，未计入资金统计。")
    assert "待判定" in records[5]["details"]["reason"]
    assert not any("智能判断" in item["details"].get("reason", "") for item in records.values())


# L5: the legacy reader holds a reversal-worded negative for its pairing; a refund is a payment (2026-12-24).

@pytest.mark.parametrize("words,booked", [("退款", ["10.25"]), ("冲销", [])])
def test_l5_the_legacy_reader_holds_a_reversal_and_counts_a_refund(words, booked):
    from app import feedback_import
    from test_feedback_import_api import archive, transaction
    plan = feedback_import.parse(io.BytesIO(archive([transaction(**{"交易金额": "-10.25", "摘要说明": words})],
                                                    account=False)), profile=feedback_import.PROFILE)
    assert [str(row["amount"]) for row in plan["rows"]] == booked
    assert plan["records"][0]["disposition"] == ("accepted" if booked else "unresolved")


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
    import_sources.readings_json carry {"amount_sign": "amount-sign-reading-v30"}, a
    name and version registered in importer.SOURCE_READINGS. (The case
    package carries readings_json in the readings layer T1 introduces.)"""
    from app import importer
    case_id = make_case("Reading provenance")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种"]
    view, job = _import(client, case_id, "reading.csv", _csv(headers, [["2030-06-01 09:00:00", A, B, "-1.00", "CNY"]]))
    expected = job["result"]["readings"]
    assert expected["amount_sign"] == "amount-sign-reading-v30" and importer.valid_readings(expected)
    page = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()
    assert page["readings"] == expected
    [stored] = database.q_raw("select readings_json from import_sources where case_id=?", [int(case_id)])
    assert json.loads(stored["readings_json"]) == expected
    # The case package carries readings in the readings layer (format 10).
    from app import case_packages
    if "readings" in getattr(case_packages, "PACKAGE_LAYERS", {}):
        from test_mirror_pending_groups import export_import
        _, restored = export_import(client, case_id)
        [copied] = database.q_raw("select source_id, readings_json from import_sources where case_id=?", [int(restored)])
        assert json.loads(copied["readings_json"]) == expected
        restored_page = client.get(f"/api/v1/cases/{restored}/imports/{copied['source_id']}/records").json()
        assert restored_page["readings"] == expected


# Third review (2026-12-04) -------------------------------------------------

def _strict_pair_rows(**reversal):
    """The 1.00 witness, 10.00 paid (100 -> 90) and its -10.00 冲正 (back to
    100) sharing SYN-PAIR1."""
    from test_table_cancellations import transaction
    return [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00",
                           "交易流水号": "SYN-PAIR1"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "摘要说明": "冲正",
                           "交易余额": "100.00", "交易流水号": "SYN-PAIR1", **reversal})]


def test_high_nofall_a_strict_pair_reads_alike_in_every_carrier_when_the_reading_decides_nothing(client, make_case):
    """NOFALL: the 冲正 row names no counterparty, and another account's
    untimed row leaves the amount-sign reading nothing to decide. The
    complete 32-column header meets the strict pairing in every carrier:
    rows 3 and 4 pair and only the 1.00 witness counts (CNY 1.00). Withdrawing
    and adding the same bytes again, and a case package, change nothing."""
    from test_mirror_pending_groups import export_import
    from test_table_cancellations import source, transaction
    rows = _strict_pair_rows(**{"交易对手账卡号": "", "对手身份证号": ""}) + [
        transaction(**{"交易账号": "SYN-OTHER", "交易时间": "", "交易流水号": "SYN-ELSE1"})]
    body, package = source(rows, path="table.csv")
    expected = ([("SYN-OWN", "SYN-COUNTER", "1.00")], {"CNY": "1.00"})
    for carrier in ("csv", "zip", "directory"):
        case_id = make_case(f"NOFALL {carrier}")
        view, job = _strict_import(client, case_id, carrier, body, package)
        assert (_raw_flows(client, case_id), _totals(_stats(client, case_id))) == expected, carrier
        codes = {row: item["reason_code"] for row, item in _records(client, case_id, view).items() if row in (3, 4)}
        pair = "reversal_pair" if carrier == "csv" else "matched_cancellation"
        assert codes == {3: pair, 4: pair}, carrier
        withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                                  params={"expected_batch_id": job["result"]["batch_id"]})
        assert withdrawn.status_code == 200, withdrawn.text
        _strict_import(client, case_id, carrier, body, package)
        assert (_raw_flows(client, case_id), _totals(_stats(client, case_id))) == expected, carrier
        _, restored = export_import(client, case_id)
        assert (_raw_flows(client, restored), _totals(_stats(client, restored))) == expected, carrier


def test_high_d6_a_blank_counterparty_does_not_differ(client, make_case):
    """D6 reads one counterparty as the strict pairing does: 20.00 出 to B
    and its 20.00 进 冲正 naming no counterparty share SYN-D6 and pair; nothing
    counts. Two written, different counterparties never pair (M1)."""
    case_id = make_case("D6 blank counterparty")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号", "摘要"]
    view, job = _import(client, case_id, "blank.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "20.00", "出", "CNY", "SYN-D6", "转账"],
        ["2030-06-01 10:00:00", A, "", "20.00", "进", "CNY", "SYN-D6", "冲正"],
        ["2030-06-01 11:00:00", A, C, "30.00", "出", "CNY", "SYN-D7", "转账"]]))
    records = _records(client, case_id, view)
    assert {records[row]["reason_code"] for row in (2, 3)} == {"reversal_pair"}
    assert _money_flows(client, case_id) == [(A, C, "30.00")]


def test_mid1_an_untimed_row_elsewhere_denies_no_written_reversal(client, make_case):
    """The same account's untimed row stops the strict pairing (cancellation_unlocated_record); it says nothing of
    the 10.00 and its 冲正, which pair as in any table (user, 2026-12-24): 1.00 in every carrier."""
    from test_table_cancellations import transaction
    rows = _strict_pair_rows() + [transaction(**{"交易时间": "", "交易流水号": "SYN-ELSE1"})]
    for carrier, case_id, view in _strict_carriers(client, make_case, "KEPT", rows):
        assert _raw_flows(client, case_id) == [("SYN-OWN", "SYN-COUNTER", "1.00")], carrier
        assert _totals(_stats(client, case_id)) == {"CNY": "1.00"}, carrier
        records = _records(client, case_id, view)
        assert {records[row]["reason_code"] for row in (3, 4)} == {"reversal_pair"}, carrier


@pytest.mark.parametrize("number", ["8888", "1", "AAAA", ""])
def test_mid2_a_written_reversal_needs_no_number(client, make_case, number):
    """20.00 出 and 20.00 进 冲正 with B, no balances: the word is the evidence (user, 2026-12-24), whatever a
    counter of a few digits is worth."""
    case_id = make_case(f"Mid2 {number}")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号", "摘要"]
    view, job = _import(client, case_id, "short.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "20.00", "出", "CNY", number, "转账"],
        ["2030-06-01 10:00:00", A, B, "20.00", "进", "CNY", number, "冲正"]]))
    records = _records(client, case_id, view)
    assert {records[row]["reason_code"] for row in (2, 3)} == {"reversal_pair"}
    assert _money_flows(client, case_id) == []


def _forget_readings(stored, names):
    """A session saved before the named readings: neither its readings
    dictionary nor a former session key carries them."""
    from app import table_amount_sign, table_structure_reading
    legacy = {table_structure_reading.RECEIPT_KEY: table_structure_reading.SESSION_KEY,
              table_amount_sign.RECEIPT_KEY: table_amount_sign.SESSION_KEY}
    for name in names:
        (stored.get("_readings") or {}).pop(name, None)
        stored.pop(legacy[name], None)


def _predating_ready(client, database, case_id, filename, blob, keys):
    """A ready preview whose saved session predates the named readings."""
    response = client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": (filename, blob)})
    assert response.status_code == 200, response.text
    view = response.json()
    stored = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                       [view["import_id"]])[0]["request_json"])
    _forget_readings(stored, keys)
    database.x("update import_sessions set request_json=? where import_id=?",
               [json.dumps(stored, ensure_ascii=False), view["import_id"]])
    return view


def _reading_keys():
    from app import table_amount_sign, table_structure_reading
    return table_structure_reading.RECEIPT_KEY, table_amount_sign.RECEIPT_KEY


def test_low_a_ready_predating_both_readings_records_the_readings_that_read_it(client, database, make_case):
    """A ready saved before both readings, read alike by them, is committed
    by them: its receipt, records page and source say so, as a fresh one's do."""
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号"]
    blob = _csv(headers, [["2030-06-01 09:00:00", A, B, "20.00", "出", "CNY", "SYN-L1"],
                          ["2030-06-01 10:00:00", A, C, "35.00", "进", "CNY", "SYN-L2"]])
    _, fresh = _import(client, make_case("Low fresh"), "low.csv", blob)
    expected = fresh["result"]["readings"]
    assert expected["amount_sign"] == "amount-sign-reading-v30"
    case_id = make_case("Low predating")
    view = _predating_ready(client, database, case_id, "low.csv", blob, _reading_keys())
    job = _commit(client, case_id, view)
    assert job["stage"] == "done" and job["result"]["readings"] == expected, job
    page = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()
    assert page["readings"] == expected
    [stored] = database.q_raw("select readings_json from import_sources where case_id=?", [int(case_id)])
    assert json.loads(stored["readings_json"]) == expected


def test_gate_both_readings_changed_ask_once_naming_both(client, database, make_case):
    """记账日期 is read as the time only by the structure reading, and the
    unflagged -40.00 is paid out only by the amount-sign reading: a ready
    predating both is refused once, with reading_repreview naming both."""
    headers = ["记账日期", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "摘要",
               "对方开户行", "交易流水号"]
    blob = _csv(headers, [
        ["2024-01-05 09:00:00", "SYN-0001", "张三", "SYN-0002", "李四", "收", "100.00", "CNY", "货款", "合成银行甲", "SYN-T1"],
        ["2024-01-06 09:00:00", "SYN-0001", "张三", "SYN-0003", "王五", "", "-40.00", "CNY", "房租", "合成银行乙", "SYN-T2"]])
    case_id = make_case("Both readings")
    job = _commit(client, case_id, _predating_ready(client, database, case_id, "both.csv", blob, _reading_keys()))
    assert (job["stage"], job["error_code"]) == ("error", "reading_repreview"), job
    assert "表格结构读法" in job["message"] and "金额正负号的收付读法" in job["message"], job
    assert _money_flows(client, case_id) == []


@pytest.mark.parametrize("changed", ["amount_sign", "table_structure"])
def test_gate_one_reading_changed_keeps_its_own_code_when_both_predate(client, database, make_case, changed):
    """Both keys missing, one reading changes the rows: that reading's code."""
    from app import table_amount_sign, table_structure_reading
    if changed == "amount_sign":
        headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种", "交易流水号"]
        rows = [["2030-06-01 09:00:00", A, B, "-20.00", "CNY", "SYN-G1"]]
        code = table_amount_sign.REPREVIEW
    else:
        headers = ["记账日期", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号"]
        rows = [["2030-06-01 09:00:00", A, B, "出", "20.00", "CNY", "SYN-G2"]]
        code = table_structure_reading.REPREVIEW
    case_id = make_case(f"One reading {changed}")
    job = _commit(client, case_id, _predating_ready(client, database, case_id, "one.csv", _csv(headers, rows),
                                                    _reading_keys()))
    assert (job["stage"], job["error_code"]) == ("error", code), job
    assert _money_flows(client, case_id) == []


# F69: one reversal recognition and pairing, written on the records -----------

F69_HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
F69_WITNESS = ["2030-07-01 09:00:00", A, B, "1.00", "出", "100.00", "CNY", "SYN-W", "转账"]


def _f69_rows(writing):
    """1.00 paid (balance 100), 10.00 paid (row 3, balance 90) and the row 4
    a writing makes of its reversal (balance back to 100)."""
    original = ["2030-07-01 10:00:00", A, B, "10.00", "出", "90.00", "CNY", "SYN-F1", "转账"]
    reversal = ["2030-07-01 11:00:00", A, B, "-10.00", "出", "100.00", "CNY", "SYN-F1", "冲正"]
    headers = list(F69_HEADERS)
    if writing == "same_number_named":
        reversal[8] = "冲正 原流水号SYN-F1"
    elif writing == "named_original":
        # Its own number and no balance: only the number its text names finds the original.
        reversal[5], reversal[7], reversal[8] = "", "SYN-F2", "冲正 原交易流水号：SYN-F1"
    elif writing == "blank_numbers":
        original[7] = reversal[7] = ""
    elif writing in ("冲销", "抹账", "退汇", "沖正"):
        reversal[8] = writing
    elif writing == "mark_column":
        headers.append("是否冲正")
        original[7] = reversal[7] = ""
        reversal[8] = "转账"
        return headers, [F69_WITNESS + ["否"], original + ["否"], reversal + ["是"]]
    elif writing == "positive":
        original[7] = reversal[7] = ""
        reversal[3], reversal[4] = "10.00", "进"
    elif writing == "negated":
        reversal[5], reversal[7], reversal[8] = "80.00", "SYN-F2", "未冲正"
    return headers, [F69_WITNESS, original, reversal]


@pytest.mark.parametrize("writing", ["same_number", "same_number_named", "named_original", "blank_numbers", "冲销",
                                     "抹账", "退汇", "沖正", "mark_column", "positive", "negated"])
def test_f69_every_reversal_writing_pairs_alike_in_every_carrier_and_is_marked(client, make_case, writing):
    """Each writing of the 10.00 payment's reversal is recognised and pairs
    with it: neither counts, CNY 1.00 in every carrier, and both records
    carry the reversal marks. 未冲正 names no reversal: the -10.00 出 is a
    payment (90 -> 80), CNY 21.00. Nor does 退汇 (user, 2026-12-24): the
    remittance went out and its money came back (90 -> 100), CNY 21.00."""
    from app import table_amount_sign
    headers, rows = _f69_rows(writing)
    seen = []
    for carrier, case_id, view in _carriers(client, make_case, f"F69 {writing}", headers, rows):
        flows = _raw_flows(client, case_id)
        records = _records(client, case_id, view)
        marks = {row: table_amount_sign.reversal_marks(records[row]["details"]) for row in (3, 4)}
        if writing in ("negated", "退汇"):
            assert flows == [(A, B, "1.00"), (A, B, "10.00"), (A, B, "10.00") if writing == "negated" else (B, A, "10.00")], carrier
            assert _totals(_stats(client, case_id)) == {"CNY": "21.00"}, carrier
            assert marks == {3: (None, None, False), 4: (None, None, False)}, carrier
            assert not any("reversal_role" in records[row]["details"] for row in (2, 3, 4)), carrier
        else:
            assert flows == [(A, B, "1.00")], carrier
            assert _totals(_stats(client, case_id)) == {"CNY": "1.00"}, carrier
            assert {records[row]["reason_code"] for row in (3, 4)} == {"reversal_pair"}, carrier
            assert {row: (records[row]["details"]["reversal_role"], records[row]["details"]["reversal_pair_row"])
                    for row in (3, 4)} == {3: ("reversed", "4"), 4: ("reversal", "3")}, carrier
            assert marks == {3: ("reversed", 4, True), 4: ("reversal", 3, True)}, carrier
            assert "reversal_role" not in records[2]["details"], carrier
        seen.append(flows)
    assert all(item == seen[0] for item in seen)


def test_f69_a_reversal_without_its_original_marks_itself_and_the_row_beside_it(client, make_case):
    """The -10.00 冲正 names B, and the 10.00 before it C: no original is
    found. It is a reversal whose original is not determined and counts as
    what its flag names taken back, 10.00 received; the row beside it, with no
    direction, is possibly reversed by it. The keys survive a case package."""
    from app import table_amount_sign
    from test_mirror_pending_groups import export_import
    rows = [F69_WITNESS,
            ["2030-07-01 10:00:00", A, C, "10.00", "", "", "CNY", "", "转账"],
            ["2030-07-01 11:00:00", A, B, "-10.00", "出", "", "CNY", "", "冲正"]]
    for carrier, case_id, view in _carriers(client, make_case, "F69 unmatched", F69_HEADERS, rows):
        assert _raw_flows(client, case_id) == [(A, B, "1.00"), (B, A, "10.00")], carrier
        details = {row: item["details"] for row, item in _records(client, case_id, view).items()}
        assert {row: (details[row].get("reversal_role"), details[row].get("possible_reversal_pair"),
                      details[row].get("reversal_pair_row")) for row in (2, 3, 4)} == {
            2: (None, None, None), 3: ("possibly_reversed", "4", None), 4: ("reversal", "3", None)}, carrier
        assert details[4]["reversal_note"] == table_amount_sign.UNMATCHED_NOTE
        assert {row: table_amount_sign.reversal_marks(details[row]) for row in (3, 4)} == {
            3: ("possibly_reversed", 4, False), 4: ("reversal", 3, False)}, carrier
        if carrier == "csv":
            _, restored = export_import(client, case_id)
            from app import db
            [copied] = db.q_raw("select source_id from import_sources where case_id=?", [int(restored)])
            restored_details = {row: item["details"] for row, item in
                                _records(client, restored, {"import_id": copied["source_id"]}).items()}
            assert {row: {key: restored_details[row].get(key) for key in (
                "reversal_role", "reversal_note", "possible_reversal_pair")} for row in (3, 4)} == {
                row: {key: details[row].get(key) for key in ("reversal_role", "reversal_note", "possible_reversal_pair")}
                for row in (3, 4)}


def test_f69_a_strict_pair_carries_the_same_marks_in_every_carrier(client, make_case):
    """The 32-column pair (10.00 paid, its 冲正 back to 100): matched in an
    archive, a D6 pair alone; either way the records say reversal/reversed
    with the partner row, as reversal_marks reads them."""
    from app import table_amount_sign
    for carrier, case_id, view in _strict_carriers(client, make_case, "F69 strict", _strict_pair_rows()):
        records = _records(client, case_id, view)
        assert {row: table_amount_sign.reversal_marks(records[row]["details"]) for row in (3, 4)} == {
            3: ("reversed", 4, True), 4: ("reversal", 3, True)}, carrier


def test_f69_strict_grammar_unclaimed_reversal_words_pair_by_d6_in_every_carrier(client, make_case):
    """冲销 is no word of the strict pairing's closed grammar: the 32-column
    pair sharing SYN-PAIR1 pairs by D6 in every carrier, as in any table
    (CNY 1.00), instead of being refused and counted."""
    for carrier, case_id, view in _strict_carriers(client, make_case, "F69 冲销", _strict_pair_rows(**{"摘要说明": "冲销"})):
        assert _totals(_stats(client, case_id)) == {"CNY": "1.00"}, carrier
        records = _records(client, case_id, view)
        assert {records[row]["reason_code"] for row in (3, 4)} == {"reversal_pair"}, carrier


# Review of 48ca917 ---------------------------------------------------------

def _own_number_reversal(**changes):
    """The 1.00 witness, 7.00 paid (100 -> 93, SYN-P3) and its -7.00 冲正 back
    to 100 under its own number SYN-P4: the strict pairing finds no original."""
    from test_table_cancellations import transaction
    original = {"交易时间": "2026-01-01 10:01:00", "交易金额": "7.00", "交易余额": "93.00", "交易流水号": "SYN-P3"}
    reversal = {"交易时间": "2026-01-01 10:02:00", "交易金额": "-7.00", "摘要说明": "冲正", "交易余额": "100.00",
                "交易流水号": "SYN-P4"}
    original.update(changes.get("original", {}))
    reversal.update(changes.get("reversal", {}))
    return [transaction(), transaction(**original), transaction(**reversal)]


@pytest.mark.parametrize("variant", ["balance", "named"])
def test_review_high_a_strict_row_without_its_original_pairs_by_f69_in_every_carrier(client, make_case, variant):
    """乙: the strict pairing refuses the -7.00 for its number (not shared by
    two rows), which proves nothing against a pair. F69 then pairs it with
    the 7.00 by the balance going 100 -> 93 -> 100, or by the number its
    type cell names when no balance is written: CNY 1.00 in every carrier,
    as the same rows in an ordinary table."""
    changes = {} if variant == "balance" else {"reversal": {"交易余额": "", "交易类型": "原交易流水号SYN-P3"}}
    for carrier, case_id, view in _strict_carriers(client, make_case, f"High {variant}", _own_number_reversal(**changes)):
        assert _raw_flows(client, case_id) == [("SYN-OWN", "SYN-COUNTER", "1.00")], carrier
        assert _totals(_stats(client, case_id)) == {"CNY": "1.00"}, carrier
        records = _records(client, case_id, view)
        assert {row: (records[row]["reason_code"], records[row]["details"].get("reversal_role")) for row in (3, 4)} == {
            3: ("reversal_pair", "reversed"), 4: ("reversal_pair", "reversal")}, carrier
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    rows = [["2026-01-01 10:00:00", A, B, "1.00", "出", "100.00", "CNY", "SYN-WITNESS1", "转账"],
            ["2026-01-01 10:01:00", A, B, "7.00", "出", "93.00", "CNY", "SYN-P3", "转账"],
            ["2026-01-01 10:02:00", A, B, "-7.00", "出", "100.00" if variant == "balance" else "", "CNY", "SYN-P4",
             "冲正" if variant == "balance" else "冲正 原交易流水号SYN-P3"]]
    for carrier, case_id, view in _carriers(client, make_case, f"High ordinary {variant}", headers, rows):
        assert _raw_flows(client, case_id) == [(A, B, "1.00")], carrier


def test_review_high_a_strict_row_f69_cannot_pair_is_marked_and_counted_in_exports(client, make_case):
    """The 7.00 before the 冲正 row names another counterparty, and no balance
    is written: neither pairing finds the original. The 冲正 row says so and
    counts as what its flag names taken back; the 7.00 beside it, with no
    direction, may be reversed by it and waits. Both are dotted, and exports
    count them: 1 + 7 = CNY 8.00 in every carrier."""
    from app import table_amount_sign
    from test_export_pending_note import descriptions
    rows = _own_number_reversal(original={"收付标志": "", "交易余额": "", "交易对手账卡号": "SYN-ELSEWHERE",
                                          "对手身份证号": "SYN-ELSEWHERE-ID"}, reversal={"交易余额": ""})
    for carrier, case_id, view in _strict_carriers(client, make_case, "High unmatched", rows):
        assert _totals(_stats(client, case_id)) == {"CNY": "8.00"}, carrier
        details = {row: item["details"] for row, item in _records(client, case_id, view).items()}
        assert {row: table_amount_sign.reversal_marks(details[row]) for row in (3, 4)} == {
            3: ("possibly_reversed", 4, False), 4: ("reversal", 3, False)}, carrier
        assert details[4]["reversal_note"] == table_amount_sign.UNMATCHED_NOTE, carrier
        if carrier == "csv":
            ids = [str(row["id"]) for row in _observations(client, case_id)]
            assert client.post("/api/track", json={"case_id": case_id, "flow_ids": list(map(int, ids))}).status_code == 200
            png, _ = descriptions(client, case_id, ids)
            assert "本案 2 条记录可能为冲正（含未配对的冲正行）、未能证明" in png


@pytest.mark.parametrize("words", ["撤销冻结", "撤销预约", "预授权撤销"])
def test_review_m1_a_business_revocation_is_no_reversal(client, make_case, words):
    """撤销 beside no transaction word, or in a hold action, names no
    reversal: the -20.00 出 is read by its sign and flag (100 -> 80, then
    20.00 进 back to 100 is an ordinary receipt); nothing pairs or is marked."""
    case_id = make_case(f"M1 {words}")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    view, job = _import(client, case_id, "revoke.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "1.00", "出", "100.00", "CNY", "SYN-R0", "转账"],
        ["2030-06-01 10:00:00", A, B, "20.00", "进", "120.00", "CNY", "SYN-R1", "转账"],
        ["2030-06-01 11:00:00", A, B, "-20.00", "出", "100.00", "CNY", "SYN-R2", words]]))
    records = _records(client, case_id, view)
    assert not any("reversal_role" in item["details"] for item in records.values())
    assert {row: records[row]["reason_code"] for row in (3, 4)} != {3: "reversal_pair", 4: "reversal_pair"}


def test_review_m2_marks_alone_ask_a_ready_predating_the_reading_for_a_new_preview(client, database, make_case):
    """10.00 进 冲正 alone is booked alike either way; the reading only marks
    it a reversal whose original is not determined. The preview showed no
    mark, so the commit asks for a new preview."""
    from app import table_amount_sign
    case_id = make_case("M2 marks")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号", "摘要"]
    blob = _csv(headers, [["2030-06-01 09:00:00", A, B, "10.00", "进", "CNY", "SYN-M2", "冲正"]])
    view = _predating_ready(client, database, case_id, "marks.csv", blob, (table_amount_sign.RECEIPT_KEY,))
    job = _commit(client, case_id, view)
    assert (job["stage"], job["error_code"]) == ("error", table_amount_sign.REPREVIEW), job


def test_review_low2_marks_read_a_v1_pair_by_its_sign():
    from app import table_amount_sign
    assert table_amount_sign.reversal_marks({"reversal_pair_row": "3", "source_signed_amount": "-7.00"}) == (
        "reversal", 3, True)
    assert table_amount_sign.reversal_marks({"reversal_pair_row": "4"}, amount="7.00") == ("reversed", 4, True)
    assert table_amount_sign.reversal_marks({"reversal_pair_row": "4"}) == (None, 4, True)
    assert table_amount_sign.reversal_marks({}) == (None, None, False)


# Review of be8b34c ---------------------------------------------------------

@pytest.mark.parametrize("words", ["已撤销", "交易已撤销", "撤销-转账", "撤销：转账", "转账（撤销）", "POS撤销", "取现撤销",
                                   "代付撤销", "退货撤销", "预授权完成撤销"])
def test_review2_blocker_revocation_writings_are_reversals(words):
    from app import table_amount_sign
    assert table_amount_sign.reversal(words) and not table_amount_sign.refund(words)


@pytest.mark.parametrize("words", ["撤销冻结", "撤销预约", "预授权撤销", "撤销挂失", "未撤销", "不可撤销"])
def test_review2_blocker_non_transaction_revocations_stay_no_reversal(words):
    from app import table_amount_sign
    assert not table_amount_sign.reversal(words)


@pytest.mark.parametrize("words", ["已撤销", "交易已撤销", "撤销-转账", "撤销：转账", "转账（撤销）", "POS撤销", "取现撤销",
                                   "代付撤销", "退货撤销", "预授权完成撤销"])
def test_review2_blocker_a_revoked_purchase_pairs_in_every_carrier(client, make_case, words):
    """1.00 借 (balance 1000), 100.00 借 POS消费 (900) and -100.00 借 with the
    revocation (back to 1000): the third row reverses the second, so only
    the 1.00 counts in every carrier."""
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    rows = [["2030-07-02 09:00:00", A, B, "1.00", "出", "1000.00", "CNY", "SYN-V0", "转账"],
            ["2030-07-02 10:00:00", A, B, "100.00", "出", "900.00", "CNY", "SYN-V1", "POS消费"],
            ["2030-07-02 11:00:00", A, B, "-100.00", "出", "1000.00", "CNY", "SYN-V2", words]]
    for carrier, case_id, view in _carriers(client, make_case, f"Revoked {words}", headers, rows):
        assert _raw_flows(client, case_id) == [(A, B, "1.00")], carrier
        records = _records(client, case_id, view)
        assert {row: records[row]["details"].get("reversal_role") for row in (3, 4)} == {3: "reversed", 4: "reversal"}


def _dotted(client, case_id):
    ids = [int(row["id"]) for row in _observations(client, case_id) if row.get("source_ledger") is None]
    assert client.post("/api/track", json={"case_id": case_id, "flow_ids": ids}).status_code == 200
    edges = client.get("/api/graph", params={"case_id": case_id}).json()["edges"]
    return sum(edge["possible_reversal"]["count"] for edge in edges if edge.get("possible_reversal")), ids


def test_review2_m1_a_counted_unmatched_reversal_is_dotted_in_every_carrier(client, make_case):
    """10 出 to B (100 -> 90), 10 出 to C (80) and -9 出 冲正 to D (89): no row
    before it has that amount, so no original is found. The 冲正 is counted by
    its balance (9.00 in): 1 + 10 + 10 + 9 = 30.00, and it is dotted and
    counted in exports. (With -10 back to 90 it takes the 10 to C back,
    whatever party it names: ruling of 2026-12-27, test_reversal_other_party.)"""
    from app import table_amount_sign
    from test_export_pending_note import descriptions
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    rows = [["2030-07-03 09:00:00", A, B, "1.00", "出", "100.00", "CNY", "SYN-U0", "转账"],
            ["2030-07-03 10:00:00", A, B, "10.00", "出", "90.00", "CNY", "SYN-U1", "转账"],
            ["2030-07-03 11:00:00", A, C, "10.00", "出", "80.00", "CNY", "SYN-U2", "转账"],
            ["2030-07-03 12:00:00", A, D, "-9.00", "出", "89.00", "CNY", "SYN-U3", "冲正"]]
    for carrier, case_id, view in _carriers(client, make_case, "Unmatched counted", headers, rows):
        assert _totals(_stats(client, case_id)) == {"CNY": "30.00"}, carrier
        details = _records(client, case_id, view)[5]["details"]
        assert table_amount_sign.reversal_marks(details) == ("reversal", None, False), carrier
        dots, ids = _dotted(client, case_id)
        assert dots == 1, carrier
        if carrier == "csv":
            png, _ = descriptions(client, case_id, [str(value) for value in ids])
            assert "本案 1 条记录可能为冲正（含未配对的冲正行）、未能证明" in png


@pytest.mark.parametrize("variant,total", [("counterparty", "1.00"), ("amount", "14.00")])
def test_review2_m1_a_strict_reversal_without_its_original_is_dotted(client, make_case, variant, total):
    """32 columns: the 冲正 returns 6.00 of 7.00 (1 + 7 + 6): no original,
    counted by its balance, dotted in every carrier. One that names another
    counterparty and returns the balance exactly takes the 7.00 back: 1.00,
    no dot (ruling of 2026-12-27). Its file names the row, the case settles it."""
    from app import table_amount_sign
    reversal = ({"交易对手账卡号": "SYN-ELSEWHERE", "对手身份证号": "SYN-ELSEWHERE-ID"} if variant == "counterparty"
                else {"交易金额": "-6.00", "交易余额": "99.00"})
    for carrier, case_id, view in _strict_carriers(client, make_case, f"Strict {variant}", _own_number_reversal(reversal=reversal)):
        assert _totals(_stats(client, case_id)) == {"CNY": total}, carrier
        details = _records(client, case_id, view)[4]["details"]
        assert table_amount_sign.reversal_marks(details) == ("reversal", 3 if variant == "counterparty" else None, False), carrier
        assert _dotted(client, case_id)[0] == (variant == "amount"), carrier


def test_review2_m2_a_balance_that_does_not_close_denies_no_written_reversal(client, make_case):
    """The 冲正 shares SYN-PAIR1 but its balance does not close (90 -> 95), so
    the strict pairing refuses it. The balances do not say that the 10.00 moved
    another way, and the row says 冲正: the two pair in every carrier."""
    for carrier, case_id, view in _strict_carriers(client, make_case, "Balance mismatch",
                                                   _strict_pair_rows(**{"交易余额": "95.00"})):
        records = _records(client, case_id, view)
        assert {records[row]["reason_code"] for row in (3, 4)} == {"reversal_pair"}, carrier
        assert _totals(_stats(client, case_id)) == {"CNY": "1.00"}, carrier


# Review of adec9e0 ---------------------------------------------------------

def test_review3_a_weak_revocation_never_pairs_two_real_movements(client, make_case):
    """1.00 借 (1000), 100.00 贷 工资 (1100) and 100.00 借 撤销授信费 (back to
    1000): 撤销授信 revokes a credit line, no posting, so the row says nothing
    of a reversal. Both movements count (201.00) and nothing is dotted."""
    from app import table_amount_sign
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    rows = [["2030-07-04 09:00:00", A, B, "1.00", "出", "1000.00", "CNY", "SYN-W0", "转账"],
            ["2030-07-04 10:00:00", A, B, "100.00", "进", "1100.00", "CNY", "SYN-W1", "工资"],
            ["2030-07-04 11:00:00", A, B, "100.00", "出", "1000.00", "CNY", "SYN-W2", "撤销授信费"]]
    for carrier, case_id, view in _carriers(client, make_case, "Weak revocation", headers, rows):
        assert _totals(_stats(client, case_id)) == {"CNY": "201.00"}, carrier
        records = _records(client, case_id, view)
        assert records[3]["reason_code"] != "reversal_pair", carrier
        assert table_amount_sign.reversal_marks(records[4]["details"]) == (None, None, False), carrier
        assert _dotted(client, case_id)[0] == 0, carrier


# Merge of #162: re-reading a source recorded with the amount-sign reading --

def test_a_source_read_by_the_amount_sign_reading_and_its_export_imported_again(client, database, make_case):
    """A table with a 冲正 pair and two payments is committed (its source
    records amount_sign); the same export under another name is imported
    again. Its shared rows are duplicates, its pair is a pair again and
    nothing counts twice: CNY 31.00 before and after."""
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    blob = _csv(headers, [["2030-07-05 09:00:00", A, B, "1.00", "出", "100.00", "CNY", "SYN-E0", "转账"],
                          ["2030-07-05 10:00:00", A, B, "10.00", "出", "90.00", "CNY", "SYN-E1", "转账"],
                          ["2030-07-05 11:00:00", A, B, "-10.00", "出", "100.00", "CNY", "SYN-E1", "冲正"],
                          ["2030-07-05 12:00:00", A, C, "30.00", "出", "70.00", "CNY", "SYN-E2", "转账"]])
    case_id = make_case("Export imported again")
    view, job = _import(client, case_id, "export.csv", blob)
    assert job["result"]["readings"]["amount_sign"] == "amount-sign-reading-v30"
    before = (_money_flows(client, case_id), _totals(_stats(client, case_id)))
    assert before == ([(A, B, "1.00"), (A, C, "30.00")], {"CNY": "31.00"})
    again, repeated = _import(client, case_id, "export-copy.csv", blob)
    assert (repeated["result"]["ok"], repeated["result"]["rows_dup"]) == (0, 2)
    records = _records(client, case_id, again)
    assert {row: records[row]["reason_code"] for row in (3, 4)} == {3: "reversal_pair", 4: "reversal_pair"}
    assert (_money_flows(client, case_id), _totals(_stats(client, case_id))) == before


# Final review of cff7524 ---------------------------------------------------

@pytest.mark.parametrize("words", ["冲正手续费", "冲正费", "手续费冲正", "撤销汇款手续费", "撤销转账手续费", "POS撤销手续费",
                                   "抹账手续费", "退汇手续费"])
def test_final_a_reversal_naming_a_charge_takes_back_the_row_before_it_or_asks(client, make_case, words):
    """1.00 借 (1000), 5.00 贷 (1005) and 5.00 借 with a reversal word beside a
    charge (back to 1000): the row says it is a reversal, and the one row of
    its amount before it is its original: 1.00 (user, 2026-12-24). 冲正手续费
    may as well be what the bank charges for a reversal: both count, and it
    asks (ruling of 2026-12-29). 退汇手续费 says no reversal: both count,
    1 + 5 + 5 = 11.00, and nothing is dotted."""
    from app import table_amount_sign
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    rows = [["2030-07-06 09:00:00", A, B, "1.00", "出", "1000.00", "CNY", "SYN-F0", "转账"],
            ["2030-07-06 10:00:00", A, B, "5.00", "进", "1005.00", "CNY", "SYN-F1", "手续费"],
            ["2030-07-06 11:00:00", A, B, "5.00", "出", "1000.00", "CNY", "SYN-F2", words]]
    for carrier, case_id, view in _carriers(client, make_case, f"Charge {words}", headers, rows):
        said, asks = words in ("冲正费", "手续费冲正"), words != "退汇手续费"
        assert _totals(_stats(client, case_id)) == {"CNY": "1.00" if said else "11.00"}, carrier
        records = _records(client, case_id, view)
        assert (records[3]["reason_code"] == "reversal_pair") is said, carrier
        if said or not asks:
            assert table_amount_sign.reversal_marks(records[4]["details"]) == (("reversal", 3, True) if said else (None, None, False)), carrier
        assert _dotted(client, case_id)[0] == (0 if said or not asks else 1), carrier
