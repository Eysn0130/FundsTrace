"""The sign of a transaction amount carries the own account's direction.

Maintainer rule (2026-12-04, P0): a negative transaction amount is not
problem data. On the own account's statement, "-20.00" with 借贷标识 出 to
B means the own account paid B 20.00; a bank without any debit/credit flag
states direction by the sign alone. The amount is the absolute value, a
minus sign means the own account paid out and a plus sign that it received.
A flag that agrees with the sign is processed normally. A flag that
contradicts the sign is decided by the existing rules first (here: the
same-entry book balances before and after the posting); what no rule settles
stays pending and is never guessed. Same-payment recognition across two
ledgers, tracing and statistics follow the admitted direction.

Every account is synthetic (0000-prefixed). Expected values are worked by
hand from the rows below, never from production code. The tests at the end
are guards: they pass before and after the change and keep the rule from
reading a reversal, a contradiction or a payer/payee table as money.
"""
import csv
import io
import json
import time

from openpyxl import Workbook
import pytest

from app import feedback_import, table_import


A, B, C, D, E = "0000SYNA", "0000SYNB", "0000SYNC", "0000SYND", "0000SYNE"
BASE = ["交易时间", "本方账号", "对方账号", "交易金额", "交易币种", "摘要"]


def _csv(headers, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(headers)
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def _xlsx(headers, rows, *, text=False):
    book = Workbook()
    sheet = book.active
    sheet.append(list(headers))
    for row in rows:
        sheet.append(list(row))
    if text:
        for line in sheet.iter_rows():
            for cell in line:
                cell.number_format = "@"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _named(headers, records):
    return [[record.get(name, "") for name in headers] for record in records]


def _import(client, case_id, name, blob):
    """Preview and commit through the public v1 API; returns (preview, job)."""
    response = client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": (name, blob)})
    assert response.status_code == 200, response.text
    view = response.json()
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    started = client.post(base + "/commit", json=body)
    assert started.status_code == 200, started.text
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", str(job)[:2000]
    return view, job


def _records(client, case_id, view):
    items, page = [], 1
    while True:
        response = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records",
                              params={"page": page, "page_size": 200})
        assert response.status_code == 200, response.text
        body = response.json()
        items += body["items"]
        if len(items) >= body["total"]:
            return {item["source_row"]: item for item in items}
        page += 1


def _dispositions(client, case_id, view):
    return {row: item["disposition"] for row, item in _records(client, case_id, view).items()}


def _observations(client, case_id):
    response = client.get(f"/api/v1/cases/{case_id}/flows",
                          params={"granularity": "observations", "page_size": 200})
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _money_flows(client, case_id):
    """(payer, payee, amount) of every observation that is money, not a source-only record."""
    return sorted((row["payer_account"], row["payee_account"], row["amount"])
                  for row in _observations(client, case_id) if row.get("source_ledger") is None)


def _stats(client, case_id):
    response = client.get(f"/api/v1/cases/{case_id}/stats")
    assert response.status_code == 200, response.text
    return response.json()


def _graph_edges(client, case_id):
    ids = [int(row["id"]) for row in _observations(client, case_id)]
    if ids:
        tracked = client.post("/api/track", json={"case_id": case_id, "flow_ids": ids})
        assert tracked.status_code == 200, tracked.text
    response = client.get("/api/graph", params={"case_id": case_id})
    assert response.status_code == 200, response.text
    return {(edge["source"], edge["target"]): (edge.get("cnt"), edge.get("total"))
            for edge in response.json()["edges"] if edge.get("kind") != "source_ledger"}


def _totals(stats):
    return {item["currency"]: item["amount"] for item in stats["amount_totals"]}


# (a) A signed 交易金额 and no direction column: the sign is the direction.

@pytest.mark.parametrize("carrier", ["csv", "xlsx"])
def test_a_signed_amount_without_a_flag_reads_the_sign_as_the_own_direction(client, make_case, carrier):
    case_id = make_case("Synthetic sign-only statement")
    rows = [["2030-01-02 10:00:00", A, B, "-20.00", "CNY", "转账"],
            ["2030-01-02 11:00:00", A, C, "35.00", "CNY", "转账"]]
    if carrier == "xlsx":
        blob = _xlsx(BASE, [[*row[:3], -20 if row[3].startswith("-") else 35, *row[4:]] for row in rows])
    else:
        blob = _csv(BASE, rows)
    view, job = _import(client, case_id, "sign-only." + carrier, blob)

    assert job["result"]["ok"] == 2
    assert _dispositions(client, case_id, view) == {2: "imported", 3: "imported"}
    # A paid B 20.00; C paid A 35.00. Amounts are the absolute values.
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (C, A, "35.00")]
    stats = _stats(client, case_id)
    assert (stats["flows"], _totals(stats)) == (2, {"CNY": "55.00"})
    assert stats["import_coverage"]["unresolved_records"] == 0
    assert _graph_edges(client, case_id) == {(A, B): (1, "20.00"), (C, A): (1, "35.00")}
    # The original signed value stays traceable on the admitted record.
    assert "-20" in json.dumps(_records(client, case_id, view)[2]["details"], ensure_ascii=False)


# (b) A flag that agrees with the sign is processed normally.

@pytest.mark.parametrize("heading,out_word,in_word", [
    ("借贷标识", "借", "贷"), ("收付标志", "出", "进"), ("收支标志", "支出", "收入"), ("借贷标志", "D", "C"),
])
def test_b_a_negative_amount_with_an_agreeing_flag_is_an_ordinary_payment(client, make_case, heading, out_word, in_word):
    case_id = make_case("Synthetic agreeing flag")
    headers = [*BASE[:4], heading, *BASE[4:]]
    rows = [["2030-01-02 10:00:00", A, B, "-20.00", out_word, "CNY", "转账"],
            ["2030-01-02 11:00:00", A, C, "35.00", in_word, "CNY", "转账"]]
    view, job = _import(client, case_id, "agreeing.csv", _csv(headers, rows))

    assert job["result"]["ok"] == 2
    assert _dispositions(client, case_id, view) == {2: "imported", 3: "imported"}
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (C, A, "35.00")]
    stats = _stats(client, case_id)
    assert (stats["flows"], _totals(stats)) == (2, {"CNY": "55.00"})
    # Nothing is left as a source-only record of unknown effect.
    assert stats["source_ledger"]["unknown_effect_count"] == 0
    assert _graph_edges(client, case_id) == {(A, B): (1, "20.00"), (C, A): (1, "35.00")}


# (c) Flag and sign conflict: the existing rules decide first. The same-entry
# book balances before and after the posting prove which way money moved.

@pytest.mark.parametrize("before,after,flow", [
    ("135.00", "100.00", (A, B, "35.00")),   # the balance fell: the sign is right, A paid B
    ("100.00", "135.00", (B, A, "35.00")),   # the balance rose: the flag is right, B paid A
], ids=["witness-agrees-with-sign", "witness-agrees-with-flag"])
def test_c_book_balances_of_the_same_entry_settle_a_flag_and_sign_conflict(client, make_case, before, after, flow):
    case_id = make_case("Synthetic conflict with a balance witness")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易前账面余额", "交易后账面余额", "交易币种"]
    rows = [["2030-01-02 10:00:00", A, B, "-35.00", "进", before, after, "CNY"]]
    view, job = _import(client, case_id, "witness.csv", _csv(headers, rows))

    assert job["result"]["ok"] == 1
    assert _dispositions(client, case_id, view) == {2: "imported"}
    assert _money_flows(client, case_id) == [flow]
    assert _totals(_stats(client, case_id)) == {"CNY": "35.00"}
    assert _graph_edges(client, case_id) == {flow[:2]: (1, "35.00")}


def test_c_a_witness_also_confirms_a_sign_only_row(client, make_case):
    case_id = make_case("Synthetic sign-only row with a balance witness")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "交易前账面余额", "交易后账面余额", "交易币种"]
    view, job = _import(client, case_id, "witnessed.csv",
                         _csv(headers, [["2030-01-02 10:00:00", A, B, "-35.00", "135.00", "100.00", "CNY"]]))
    assert job["result"]["ok"] == 1
    assert _money_flows(client, case_id) == [(A, B, "35.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "35.00"}


# (f) Registered bank formats read the same rule. Each statement below is the
# own account 0000100001 (or 0000810 / 0000300000003) paying 0000200002 20.00
# with an agreeing flag, and receiving 5.00.

NATIVE31 = tuple("交易卡号 交易账号 交易方户名 交易方证件号码 交易时间 交易金额 交易余额 收付标志 交易对手账卡号 现金标志 "
                 "对手户名 对手身份证号 对手开户银行 摘要说明 交易币种 交易网点名称 交易发生地 交易是否成功 传票号 IP地址 "
                 "MAC地址 对手交易余额 交易流水号 日志号 凭证种类 凭证号 交易柜员号 备注 商户名称 交易类型 查询反馈结果原因".split())
UNIFORM37 = ("IP地址 MAC地址 交易余额 交易发生地 交易对手余额 交易对方卡号 交易对方名称 交易对方证件号码 "
             "交易对方账号 交易对方账号开户行 交易摘要 交易时间 交易是否成功 交易柜员号 交易流水号 交易类型 "
             "交易网点代码 交易网点名称 交易金额 传票号 借贷标志 凭证号 凭证种类 商户号 商户名称 备注 "
             "姓名(查询条件) 币种 日志号 本方卡号 本方账号 查询卡号 查询账号 终端号 证件号码(查询条件)").split()
UNIFORM37_CSV = [*UNIFORM37[:2], "Unnamed: 35", "Unnamed: 36", *UNIFORM37[2:]]


def _native(**changes):
    row = {"交易卡号": "0000C1", "交易账号": "0000100001", "交易方户名": "Synthetic own", "交易时间": "2030-01-01 10:00:00",
           "交易金额": "-20.00", "交易余额": "80.00", "收付标志": "出", "交易对手账卡号": "0000200002",
           "对手户名": "Synthetic counterparty", "对手开户银行": "Synthetic other bank", "交易币种": "CNY",
           "交易是否成功": "1", "交易流水号": "SYN-N1"}
    row.update(changes)
    return row


def _uniform(**changes):
    row = {"交易余额": "80.00", "交易对方名称": "Synthetic counterparty", "交易对方账号": "0000200002",
           "交易时间": "2030-01-01 09:00:00", "交易是否成功": "1", "交易流水号": "SYN-U1", "交易金额": "-20.00",
           "借贷标志": "支", "币种": "CNY", "本方卡号": "0000820", "本方账号": "0000810"}
    row.update(changes)
    return row


def _bank39(**changes):
    row = {"交易卡号": "0000500000005", "交易账号": "0000300000003", "主户名": "合成户名", "交易日期": "2030-03-04",
           "交易时间": "2030-03-04 09:10:11", "交易金额": "-20.00", "交易余额": "480.00", "收付标志": "出",
           "交易对手账卡号": "0000200002", "对手户名": "合成对手", "摘要说明": "本行ATM取款 1A2 3", "交易币种": "CNY",
           "交易是否成功": "01", "交易流水号": "SYN-9A", "日志号": "SYN-L1"}
    row.update(changes)
    return row


def _registered(kind):
    if kind == "native28":
        headers = feedback_import.COLUMNS
        records = [_native(), _native(**{"交易时间": "2030-01-01 10:05:00", "交易金额": "5.00", "交易余额": "85.00",
                                         "收付标志": "进", "交易流水号": "SYN-N2"})]
        return "0000100001", "native28.csv", _csv(headers, _named(headers, records))
    if kind == "native31":
        records = [_native(), _native(**{"交易时间": "2030-01-01 10:05:00", "交易金额": "5.00", "交易余额": "85.00",
                                         "收付标志": "进", "交易流水号": "SYN-N2"})]
        return "0000100001", "native31.csv", _csv(NATIVE31, _named(NATIVE31, records))
    if kind == "uniform37":
        records = [_uniform(), _uniform(**{"交易时间": "2030-01-01 09:01:00", "交易金额": "5.00", "交易余额": "85.00",
                                           "借贷标志": "收", "交易流水号": "SYN-U2"})]
        return "0000810", "uniform37.csv", _csv(UNIFORM37_CSV, _named(UNIFORM37_CSV, records))
    headers = sorted(table_import.BANK_FEEDBACK_39_COLUMNS)
    records = [_bank39(), _bank39(**{"交易时间": "2030-03-04 09:11:11", "交易金额": "5.00", "交易余额": "485.00",
                                     "收付标志": "进", "交易流水号": "SYN-9B", "日志号": "SYN-L2"})]
    return "0000300000003", "bank39.xlsx", _xlsx(headers, _named(headers, records), text=True)


@pytest.mark.parametrize("kind", ["native28", "native31", "uniform37", "bank39"])
def test_f_registered_bank_statements_count_a_negative_payment_with_an_agreeing_flag(client, make_case, kind):
    case_id = make_case("Synthetic registered statement")
    own, name, blob = _registered(kind)
    view, job = _import(client, case_id, name, blob)

    assert job["result"]["ok"] == 2
    assert _dispositions(client, case_id, view) == {2: "imported", 3: "imported"}
    assert _money_flows(client, case_id) == sorted([(own, "0000200002", "20.00"), ("0000200002", own, "5.00")])
    stats = _stats(client, case_id)
    assert (stats["flows"], _totals(stats)) == (2, {"CNY": "25.00"})
    assert stats["source_ledger"]["unknown_effect_count"] == 0
    assert _graph_edges(client, case_id) == {(own, "0000200002"): (1, "20.00"), ("0000200002", own): (1, "5.00")}


# (g) Two ledgers of one transfer: A's statement shows -20 to B, B's shows +20
# from A, 30 seconds apart. The common local number alone leaves two
# observations. A clearing reference or the user's decision establishes
# one payment. Each file also holds an unrelated posting of the other sign.

@pytest.mark.parametrize("scoped", [False, True], ids=["local", "scoped"])
@pytest.mark.parametrize("flagged", [False, True], ids=["sign-only", "agreeing-flags"])
def test_g_two_ledgers_of_one_signed_transfer_meet_as_one_payment(client, make_case, flagged, scoped):
    case_id = make_case("Synthetic two ledgers")
    if flagged:
        headers = [*BASE[:4], "收付标志", *BASE[4:]]
        a_rows = [["2030-01-02 10:00:00", A, B, "-20.00", "出", "CNY", "转账"],
                  ["2030-01-02 11:00:00", A, D, "5.00", "进", "CNY", "转账"]]
        b_rows = [["2030-01-02 10:00:30", B, A, "20.00", "进", "CNY", "转账"],
                  ["2030-01-02 12:00:00", B, E, "-3.00", "出", "CNY", "转账"]]
    else:
        headers = BASE
        a_rows = [["2030-01-02 10:00:00", A, B, "-20.00", "CNY", "转账"],
                  ["2030-01-02 11:00:00", A, D, "5.00", "CNY", "转账"]]
        b_rows = [["2030-01-02 10:00:30", B, A, "20.00", "CNY", "转账"],
                  ["2030-01-02 12:00:00", B, E, "-3.00", "CNY", "转账"]]
    headers = [*headers, "交易流水号"]
    a_rows = [[*a_rows[0], "SYN-AB-001"], [*a_rows[1], "SYN-DA-002"]]
    b_rows = [[*b_rows[0], "SYN-AB-001"], [*b_rows[1], "SYN-BE-003"]]
    if scoped:
        headers += ["本方户名", "对方户名", "参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号"]
        for rows in (a_rows, b_rows):
            for index, row in enumerate(rows):
                row.extend([f"SYN-holder-{row[1]}", f"SYN-holder-{row[2]}"])
                row.extend(["SYN-BANK", "SYN-CLEAR", "SYN-PAY", "SYN-ORDER-859"] if index == 0 else [""] * 4)
    a_view, _ = _import(client, case_id, "A.csv", _csv(headers, a_rows))
    b_view, _ = _import(client, case_id, "B.csv", _csv(headers, b_rows))

    assert _dispositions(client, case_id, a_view) == {2: "imported", 3: "imported"}
    assert _dispositions(client, case_id, b_view) == {2: "imported", 3: "imported"}
    # Four observations: A->B on both ledgers, D->A on A's, B->E on B's.
    original = sorted([(A, B, "20.00"), (A, B, "20.00"), (D, A, "5.00"), (B, E, "3.00")])
    assert sorted((r["raw_payer_account"], r["raw_payee_account"], r["amount"])
                  for r in _observations(client, case_id)) == original
    if not scoped:
        from test_mirror_pending_groups import decide
        assert _money_flows(client, case_id) == original
        stats = _stats(client, case_id)
        assert (stats["flows"], _totals(stats)) == (4, {"CNY": "48.00"})
        assert _graph_edges(client, case_id) == {(A, B): (2, "40.00"), (D, A): (1, "5.00"), (B, E): (1, "3.00")}
        [group] = client.get("/api/graph", params={"case_id": case_id}).json()["mirror_pending"]
        assert decide(client, case_id, group, "same").status_code == 200
    events = client.get(f"/api/v1/cases/{case_id}/flows", params={"page_size": 200}).json()["items"]
    pair = sorted(item.get("mirror_role") or "" for item in events
                  if (item["raw_payer_account"], item["raw_payee_account"]) == (A, B))
    assert pair == ["folded", "kept"]
    stats = _stats(client, case_id)
    # One transfer of 20.00, plus 5.00 and 3.00: three payments, 28.00.
    assert (stats["flows"], _totals(stats)) == (3, {"CNY": "28.00"})
    edges = _graph_edges(client, case_id)
    if scoped:
        # The declared tables have source-local entity IDs. Only one of
        # the two A→B relations carries the payment.
        names = {r[side + "_account"]: r["raw_" + side + "_account"] for r in events for side in ("payer", "payee")}
        assert [(count, amount) for count, amount in edges.values() if not count] == [(0, "0.00")]
        edges = {(names[a], names[b]): value for (a, b), value in edges.items() if value[0]}
    assert edges == {(A, B): (1, "20.00"), (D, A): (1, "5.00"), (B, E): (1, "3.00")}


# Guards: the rule never reads these as money (they pass before the change).

def test_guard_a_contradicting_flag_without_a_deciding_rule_is_never_guessed(client, make_case):
    case_id = make_case("Synthetic undecided conflict")
    headers = [*BASE[:4], "收付标志", *BASE[4:]]
    rows = [["2030-01-02 10:00:00", A, B, "20.00", "出", "CNY", "转账"],
            ["2030-01-02 11:00:00", A, C, "-35.00", "进", "CNY", "转账"]]
    view, _ = _import(client, case_id, "conflict.csv", _csv(headers, rows))

    dispositions = _dispositions(client, case_id, view)
    assert dispositions[2] == "imported" and dispositions[3] == "unresolved"
    assert _money_flows(client, case_id) == [(A, B, "20.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "20.00"}
    assert set(_graph_edges(client, case_id)) == {(A, B)}


def test_d6_a_reversal_pair_counts_neither_row_and_a_refund_is_not_read_by_its_sign(client, make_case):
    """D6 (2026-12-04): an original and its reversal of one own ledger, one
    issued number and absolute amount, opposite signs, are one reversal pair:
    both rows stay retrievable and neither counts. A negative with refund
    wording is not read by its sign; without a balance it goes to the
    decision channel and adds no money."""
    case_id = make_case("Synthetic reversal pair")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "摘要", "交易流水号"]
    rows = [["2030-01-02 10:00:00", A, B, "20.00", "出", "CNY", "转账", "SYN-R1"],
            ["2030-01-02 10:05:00", A, B, "-20.00", "出", "CNY", "冲正", "SYN-R1"],
            ["2030-01-02 11:00:00", A, C, "-5.00", "出", "CNY", "退款", "SYN-R2"]]
    view, _ = _import(client, case_id, "reversal.csv", _csv(headers, rows))

    records = _records(client, case_id, view)
    assert [(records[row]["disposition"], records[row]["reason_code"]) for row in (2, 3, 4)] == [
        ("non_transaction", "reversal_pair"), ("non_transaction", "reversal_pair"), ("unresolved", "negative_amount")]
    assert records[2]["details"]["reversal_pair_row"] == "3" and records[3]["details"]["reversal_pair_row"] == "2"
    assert json.loads(records[4]["details"]["amount_sign_question"])["candidates"] == ["in", "out"]
    assert _money_flows(client, case_id) == []
    assert _totals(_stats(client, case_id)) == {}


def test_guard_a_negative_between_named_payer_and_payee_has_no_own_side(client, make_case):
    case_id = make_case("Synthetic payer and payee table")
    blob = ("交易时间,付款方账号,收款方账号,交易金额,交易币种\n"
            f"2030-03-04 09:10:11,{A},{B},-100.00,CNY\n"
            f"2030-03-04 09:11:11,{A},{B},30.00,CNY\n").encode()
    view, _ = _import(client, case_id, "parties.csv", blob)

    record = _records(client, case_id, view)[2]
    assert record["disposition"] == "unresolved"
    # The decision channel chooses the orientation; nothing is booked meanwhile.
    question = json.loads(record["details"]["amount_sign_question"])
    assert (question["field"], question["candidates"]) == ("orientation", ["as_listed", "reversed"])
    assert _money_flows(client, case_id) == [(A, B, "30.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "30.00"}


def test_guard_a_negative_zero_is_zero(client, make_case):
    case_id = make_case("Synthetic zero")
    view, _ = _import(client, case_id, "zero.csv", _csv(BASE, [["2030-01-02 10:00:00", A, B, "0.00", "CNY", "转账"],
                                                               ["2030-01-02 10:00:01", A, B, "-0.00", "CNY", "转账"]]))
    assert _dispositions(client, case_id, view) == {2: "non_monetary", 3: "non_monetary"}
    assert _money_flows(client, case_id) == []
    assert _totals(_stats(client, case_id)) == {}
