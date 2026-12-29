"""Synthetic payment statements, through both ingestion and the canvas. Values worked from the input cells."""
from decimal import Decimal
import csv
import io
import json
import zipfile

from openpyxl import Workbook
import pytest

from app import table_import, table_structure_reading, wallet_statement
from app.services import upgrade_reread
from test_automatic_table_import import preview
from test_counterparty_terminals import edge_money, flows, graph, track_all
from test_cross_source_support import cold_reopen, register, withdraw
from test_ordinary_role_headers import _commit
from test_table_structure_reading import records, basis

WX = "交易时间 交易类型 交易对方 商品 收/支 金额(元) 支付方式 当前状态 交易单号 商户单号 备注".split()
ALI = "交易时间 交易分类 交易对方 对方账号 商品说明 收/支 金额 收/付款方式 交易状态 交易订单号 商家订单号 备注".split()
CLOCK = "2042-05-06 10:02:01"
ORDER = "000000000000000123456789012345"
WX_OUT = [CLOCK, "商户消费", "合成商户", "合成商品", "支出", "¥108.03", "合成银行(7001)", "支付成功", ORDER, "00042", "/"]
ALI_OUT = [CLOCK, "餐饮", "合成商户", "13****7001", "合成商品", "支出", "108.03", "银行卡(7001)",
           "交易成功", ORDER, "00042", "合成备注"]


def csv_file(rows, encoding="utf-8-sig"):
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode(encoding)


def workbook(rows):
    stream = io.BytesIO()
    book = Workbook()
    for row in rows:
        book.active.append(row)
    book.save(stream)
    return stream.getvalue()


def raw(*rows):
    return table_import.parse(io.BytesIO(csv_file(rows)), suffix=".csv", _structure_reading=True, _amount_sign=True)


def test_wechat_xlsx_has_a_statement_not_a_nickname_account(client, database, make_case):
    cid = make_case("SYN wallet")
    name = "export.xlsx"
    payment = WX_OUT[:7] + ["已部分退款", ORDER, "00042", "/"]
    refund = ["2042-05-07 11:00:00", "商户消费-退款", "合成商户", "合成商品", "收入", "￥8.02", "零钱",
              "退款成功", ORDER + "9", "00042", "/"]
    closed = WX_OUT[:7] + ["交易关闭", "0000", "00002", "/"]
    data = workbook([["微信支付账单明细"], ["微信昵称：[演示昵称]"], [], WX, payment, refund, closed])
    view = preview(client, cid, data, name)
    assert view["mapping"]["trade_no"] == "交易单号"
    job = _commit(client, cid, view)
    assert job["stage"] == "done", job
    assert job["result"]["readings"]["table_structure"] == "table-structure-reading-v14"
    cells = records(client, cid, view)
    assert [(r["source_row"], r["reason_code"]) for r in cells if r["source_row"] >= 5] == [
        (5, "transaction_valid"), (6, "transaction_valid"), (7, "failed_transaction")]
    assert basis(cells[-3])["wallet"]["merchant_reference"] == "00042"
    assert basis(cells[-3])["wallet"]["owner_basis"] == "statement"
    cold_reopen(database)
    out, incoming = sorted(flows(client, cid), key=lambda f: f["trade_no"])
    account = out["payer_account"]
    assert account.startswith("微信支付·账单·") and "演示昵称" not in account
    assert (out["amount"], out["trade_no"], out["balance"]) == ("108.03", ORDER, None)
    assert (incoming["amount"], incoming["payee_account"]) == ("8.02", account)
    track_all(client, cid)
    canvas = graph(client, cid)
    leaf, = [item for item in canvas["nodes"] if item.get("name_leaf")]
    assert leaf["name"] == "合成商户" and leaf["name_leaf"]["own_account"] == account
    assert {(e["source"], e["target"]): edge_money(e) for e in canvas["edges"]} == {
        (account, leaf["account"]): Decimal("108.03"), (leaf["account"], account): Decimal("8.02")}
    assert withdraw(client, cid, job["result"]) == 200
    assert not flows(client, cid) and not graph(client, cid)["edges"]


def test_alipay_csv_and_a_bank_card_suffix_are_distinct(client, database, make_case):
    cid = make_case("SYN payment and statement")
    bank = register(client, cid, ("bank.csv", csv_file([
        ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "币种", "交易流水号"],
        [CLOCK, "0000000000007001", "000888", "108.03", "支", "CNY", ORDER]])))
    ali = csv_file([["支付宝交易记录明细查询"], ["支付宝账号：[synthetic@example.test]"], ALI, ALI_OUT], "gb18030")
    source = register(client, cid, ("export.csv", ali))
    cold_reopen(database)
    rows = flows(client, cid)
    assert len(rows) == 2
    posting, = [r for r in rows if "支付宝" in r["payer_account"]]
    assert posting["payer_account"].endswith("synthetic@example.test") and not posting["payee_account"]
    assert posting["payee_name"] == "合成商户"
    other = make_case("SYN separate")
    assert not flows(client, other)
    assert withdraw(client, cid, source) == 200
    remaining, = flows(client, cid)
    assert remaining["payer_account"] == "0000000000007001"
    assert withdraw(client, cid, bank) == 200


@pytest.mark.parametrize("status,way,expected", [
    ("已关闭", "支出", "non_transaction"), ("交易失败", "收入", "non_transaction"),
    ("待对方收款", "支出", "unresolved"), ("交易成功", "不计收支", "unresolved"),
    ("错误状态", "收入", "unresolved"), ("支付成功", "/", "unresolved"),
])
def test_no_unsupported_status_or_direction_creates_a_flow(status, way, expected):
    row = WX_OUT[:]
    row[4], row[7] = way, status
    plan = raw(WX, row)
    assert not plan["rows"]
    assert plan["records"][-1]["disposition"] == expected


def test_tenpay_keeps_the_payment_ids_and_ignores_the_counterpart_amount():
    head = "用户ID 交易单号 用户侧账号名称 借贷类型 交易时间 交易金额(分) 用户银行卡号 用户侧网银联单号 对手方ID 对手侧账户名称 对手方接收金额(分)".split()
    row = ["SYN001", ORDER, "合成甲", "出", CLOCK, "900719925474099113", "0000000000007001", "SYN0000001",
           "SYN002", "合成乙", "999"]
    plan = raw(head, row)
    [record] = plan["rows"]
    assert record["amount"] == Decimal("9007199254740991.13")
    assert (record["payer_account"], record["payee_account"]) == ("微信支付·用户ID·SYN001", "微信支付·用户ID·SYN002")
    assert record["trade_no"] == ORDER and record["balance"] is None
    assert "用户银行卡号" not in plan["mapping"].values()


def test_personal_files_do_not_pool_a_nickname_or_a_bank_suffix():
    book = [["微信支付账单明细"], ["微信昵称：[合成账户]"], WX]
    first = raw(*book, WX_OUT)["rows"][0]
    second = raw(*book, WX_OUT[:8] + [ORDER + "7", "00042", "/"])["rows"][0]
    assert first["self_account"] != second["self_account"]
    assert first["self_account"] == raw(*book, WX_OUT)["rows"][0]["self_account"]


def test_frozen_former_table_interpretation_does_not_learn_wallet_roles():
    data = csv_file([WX, WX_OUT])
    before = table_import.parse(io.BytesIO(data), suffix=".csv", _structure_reading=13)
    assert not before or not before["rows"]
    assert len(raw(WX, WX_OUT)["rows"]) == 1


def test_bank_correspondence_requires_evidence_and_follows_withdrawal(client, database, make_case):
    cid, other = make_case("SYN payment evidence"), make_case("SYN foreign case")
    wallet = register(client, cid, ("mobile.csv", csv_file([["微信支付账单明细"], WX, WX_OUT])))
    def bank(case, order, label, number, amount="108.03", direction="支"):
        return register(client, case, (number + ".csv", csv_file([
            ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "币种", "交易流水号", "摘要"],
            [CLOCK, number, "SYN-BANK-OTHER", amount, direction, "CNY", order, label]])))

    def payment():
        rows = client.get("/api/flows", params={"case_id": cid}).raise_for_status().json()["rows"]
        return next(row for row in rows if row["self_account"].startswith("微信支付·"))["payment"]

    bank(other, ORDER, "财付通", "0000000000027001")
    bank(cid, ORDER, "无平台信息", "0000000000007001")
    bank(cid, ORDER, "财付通", "0000000000037001", direction="收")
    bank(cid, "SYN-OTHER", "微信支付", "0000000000047001")
    bank(cid, ORDER, "微信支付", "0000000000057001", amount="108.04")
    assert payment()["bank_candidates"] == []
    linked = bank(cid, ORDER, "财付通", "0000000000017001")
    cold_reopen(database)
    lead = payment()
    assert lead["candidate_count"] == 1
    [match] = lead["bank_candidates"]
    assert match["account"] == "0000000000017001"
    assert match["basis"] == ["支付订单号", "银行记录标注支付平台"]
    assert len(flows(client, cid)) == 6
    assert withdraw(client, cid, linked) == 200
    assert not payment()["bank_candidates"]
    assert withdraw(client, cid, wallet) == 200
    assert len(flows(client, cid)) == 4


ALI_BOOK = "交易订单号/外部流水号 账户 对方帐户 交易发生日期 银行处理日期 收入金额(+)（元） 支出金额(-)（元） 余额（元） 业务类型 交易发生地 银行名称 备注 对应的协查数据".split()
ALI_ORDERS = "交易号 商户订单号 交易创建时间 付款时间 最近修改时间 交易来源地 类型 用户信息 交易对方信息 消费名称 金额（元） 收/支 交易状态 支付方式 清算流水号 备注 对应的协查数据".split()
OWNER = "2088000000000001(合成甲)"
PEER = "2088000000000002(合成乙)"
LEDGER = [
    ["20420506100000000001", OWNER, "2088000000000003(合成丙)", "20420506",
     "2042-05-06 09:01:00.001000", "100.00", "null", "100.00", "转账", "", "", "", "SYN"],
    [ORDER, OWNER, PEER, "20420506", CLOCK + ".345000", "null", "-3.57", "96.43", "即时转账", "", "", "", "SYN"]]
PAYMENT = [ORDER, "00042", "2042-05-06 10:00:00", CLOCK, "2042-05-06 10:12:00", "", "交易", OWNER, PEER,
           "合成商品", "3.57", "支出", "交易成功结束", "余额", "000111", "", "SYN"]


@pytest.mark.parametrize("orders_first", [False, True])
def test_alipay_order_and_booking_are_two_originals_with_one_payment(client, database, make_case, orders_first):
    cid = make_case("SYN Alipay two statements")
    inputs = [("ledger.csv", csv_file([ALI_BOOK, *LEDGER], "gb18030")),
              ("orders.csv", csv_file([ALI_ORDERS, PAYMENT], "gb18030"))]
    if orders_first:
        inputs.reverse()
    first, second = [register(client, cid, source) for source in inputs]
    raw_rows = flows(client, cid)
    assert len(raw_rows) == 3
    assert sorted((r["amount"], r["balance"] or "") for r in raw_rows) == [
        ("100.00", "100.00"), ("3.57", ""), ("3.57", "96.43")]
    assert {r["self_account"] for r in raw_rows} == {"支付宝·用户ID·2088000000000001"}
    cold_reopen(database)
    track_all(client, cid)
    current = graph(client, cid)
    assert current["transaction_count"] == 2
    assert sorted(edge_money(e) for e in current["edges"]) == [Decimal("3.57"), Decimal("100.00")]
    assert withdraw(client, cid, second) == 200
    assert len(flows(client, cid)) == (1 if orders_first else 2)
    assert graph(client, cid)["transaction_count"] == (1 if orders_first else 2)
    assert withdraw(client, cid, first) == 200
    assert not flows(client, cid)


@pytest.mark.parametrize("change", ["balance", "later", "explicit_millisecond", "amount", "peer", "no_reference"])
def test_wallet_reference_does_not_override_other_facts(client, make_case, change):
    cid = make_case("SYN conflicting views")
    pay = PAYMENT[:]
    ledger = [row[:] for row in LEDGER]
    if change == "balance":
        ledger[1][7] = "96.42"
    elif change == "amount":
        pay[10] = "3.58"
    elif change == "later":
        pay[3] = "2042-05-06 11:02:03"
    elif change == "explicit_millisecond":
        pay[3] = CLOCK + ".000"
    elif change == "peer":
        pay[8] = "2088000000000004(合成乙)"
    else:
        pay[0] = "204205062222222222222"
    register(client, cid, ("ledger.csv", csv_file([ALI_BOOK, *ledger])))
    register(client, cid, ("orders.csv", csv_file([ALI_ORDERS, pay])))
    track_all(client, cid)
    assert graph(client, cid)["transaction_count"] == 3


def test_csv_literal_quotes_are_scoped_to_a_single_payment_name():
    merchant = '合成"分店"'
    literal = csv_file([["微信支付账单明细"], WX, WX_OUT]).decode("utf-8-sig").replace("合成商户", merchant).encode()
    parsed = table_import.parse(io.BytesIO(literal), suffix=".csv", _structure_reading=True)
    assert parsed["rows"][0]["payee_name"] == merchant
    with pytest.raises(table_import.TableImportError):
        table_import.parse(io.BytesIO(literal), suffix=".csv", _structure_reading=13)
    with pytest.raises(table_import.TableImportError):
        table_import.parse(io.BytesIO(literal.replace(b"108.03", b'1"08".03')), suffix=".csv", _structure_reading=True)


def test_wechat_refund_is_an_entry_only_when_recorded():
    charge, refund = WX_OUT[:], WX_OUT[:]
    charge[7] = "已退款(￥8.02)"
    refund[1], refund[4], refund[5], refund[7], refund[8] = "商户消费-退款", "收入", "￥8.02", "已退款￥8.02", ORDER + "9"
    assert [r["amount"] for r in raw(WX, charge)["rows"]] == [Decimal("108.03")]
    assert [r["amount"] for r in raw(WX, charge, refund)["rows"]] == [Decimal("108.03"), Decimal("8.02")]
    refund[5] = "￥8.03"
    assert not raw(WX, refund)["rows"]


def test_both_explicit_amount_units_must_agree():
    columns = "用户ID 交易单号 借贷类型 交易业务类型 交易时间 交易金额(分) 交易金额(元) 对手方ID".split()
    row = ["SYN001", ORDER, "出", "转账", CLOCK, "3001", "30.01", "SYN002"]
    assert raw(columns, row)["rows"][0]["amount"] == Decimal("30.01")
    row[6] = "30.02"
    assert raw(columns, row)["rows"] == []


def test_orders_preserve_both_clocks_and_cannot_use_creation_as_payment_time():
    blank = PAYMENT[:]
    blank[3] = ""
    p = raw(ALI_ORDERS, blank)
    assert not p["rows"] and p["records"][0]["reason_code"] == "missing_time"
    with_time = raw(ALI_ORDERS, PAYMENT)
    assert str(with_time["rows"][0]["trade_time"]) == CLOCK
    # Another export omits the clearing reference.
    assert raw(ALI_ORDERS[:14]+ALI_ORDERS[15:], PAYMENT[:14]+PAYMENT[15:])["rows"][0]["amount"] == Decimal("3.57")


@pytest.mark.parametrize("opening", ["reported", "balance_missing", "tied", "subsecond_crossing"])
def test_an_explicit_zero_balance_line_can_witness_but_never_add_a_payment(client, database, make_case, opening):
    cid = make_case("SYN opening entry")
    before, debit = [list(row) for row in LEDGER]
    before[5:8] = ["0.00", "null", "100.00"]
    if opening == "balance_missing":
        before[7] = ""
    elif opening == "tied":
        before[4] = debit[4]
    elif opening == "subsecond_crossing":
        debit[4] = "2042-05-06 10:02:00.999000"
    ledger = register(client, cid, ("balance.csv", csv_file([ALI_BOOK, before, debit])))
    assert ledger["rows"][2]["disposition"] == "non_monetary"
    register(client, cid, ("orders.csv", csv_file([ALI_ORDERS, PAYMENT])))
    cold_reopen(database)
    assert sorted(row["amount"] for row in flows(client, cid)) == ["3.57", "3.57"]
    track_all(client, cid)
    assert graph(client, cid)["transaction_count"] == (1 if opening == "reported" else 2)


def test_wallet_top_up_checks_the_other_direction_of_the_bank_ledger(client, make_case):
    cid = make_case("SYN self transfer")
    top_up = [CLOCK, "零钱充值", "/", "/", "/", "￥108.03", "合成银行(7001)", "充值完成", ORDER, "/", "/"]
    register(client, cid, ("statement.csv", csv_file([WX, top_up])))
    register(client, cid, ("bank.csv", csv_file([
        ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "币种", "交易流水号", "摘要"],
        [CLOCK, "SYN-OUT", "SYN-OTHER", "108.03", "支", "CNY", ORDER, "财付通"],
        [CLOCK, "SYN-IN", "SYN-OTHER", "108.03", "收", "CNY", ORDER, "财付通"]])))
    shown = client.get("/api/flows", params={"case_id": cid}).raise_for_status().json()["rows"]
    payment, = [row["payment"] for row in shown if row.get("payment")]
    assert payment["internal_transfer"] == "in"
    assert [item["account"] for item in payment["bank_candidates"]] == ["SYN-OUT"]
    assert len(shown) == 3


def test_float_cell_is_never_used_as_a_wallet_uid_or_reference():
    number = table_import._WorkbookValue
    raw_number = wallet_statement._number_cell
    assert not raw_number(number(2088000000000000), table_import._text)
    assert not raw_number(number(1.25), table_import._text)
    assert not raw_number(number(123, formula=True), table_import._text)
    assert raw_number(number(120, number_format="00000"), table_import._text) == "00120"
    assert raw_number(number("2088000000000001"), table_import._text) == "2088000000000001"
    row = list(WX_OUT)
    row[8] = 12345678901234560
    parsed = table_import.parse(io.BytesIO(workbook([WX, row])), suffix=".xlsx", _structure_reading=True)
    assert not parsed["rows"]
    assert parsed["records"][-1]["reason_code"] == "unsafe_account_number"


def test_platform_columns_are_visible_and_the_merchant_needs_no_invented_number(client, make_case):
    from test_trace_review import review
    cid = make_case("SYN wallet evidence")
    receipt = preview(client, cid, csv_file([["微信支付账单明细"], WX, WX_OUT]))
    evidence = {e["column"]: e["field"] for e in receipt["table_summary"]["mapping_evidence"]}
    assert {evidence[h] for h in ("支付方式", "商户单号", "当前状态", "备注")} == {
        "wallet_instrument", "wallet_merchant", "wallet_status", "wallet_remark"}
    assert len(evidence) == len(WX)
    job = _commit(client, cid, receipt)
    assert job["stage"] == "done"
    [posted] = flows(client, cid)
    rows = review(client, cid, posted["id"])["rows"]
    assert len(rows) == 1 and not rows[0]["review_fields"]["counter_account"]
    assert rows[0]["review_fields"]["wallet_platform"] == "微信支付"
    assert rows[0]["review_fields"]["book_direction"] == "out"


def test_tenpay_excel_order_number_lost_to_rounding_cannot_link_or_erase_a_posting(client, database, make_case):
    from test_trace_review import review
    cid = make_case("SYN numeric channel reference")
    headers = "用户ID 交易单号 用户侧账号名称 借贷类型 交易时间 交易金额(分) 账户余额(分) 对手方ID 对手侧账户名称".split()
    a = ["SYN-ONE", 1234567890123456789123456789, "合成甲", "出", CLOCK, 357, 9865, "合成商户(0123456789)", "合成商户"]
    b = [*a[:4], "2042-05-06 10:02:02", 357, 9508, *a[7:]]
    before = register(client, cid, ("stored.xlsx", workbook([headers, a, b])))
    cold_reopen(database)
    rows = client.get("/api/flows", params={"case_id": cid}).raise_for_status().json()["rows"]
    assert len(rows) == 2 and all(not row["trade_no"] and row["payment"]["order_precision"] == "lost" for row in rows)
    assert {row["payee_account"] for row in rows} == {"微信支付·对手方ID·0123456789"}
    assert all(row["payer_account"] == "微信支付·用户ID·SYN-ONE" and row["amount"] == "3.57" for row in rows)
    assert {row["balance"] for row in rows} == {"98.65", "95.08"}
    assert all(not row["payment"]["bank_candidates"] for row in rows)
    assert all(item["review_fields"]["book_direction"] == "out" for item in review(client, cid, rows[0]["id"])["rows"])
    assert withdraw(client, cid, before) == 200 and not flows(client, cid)


@pytest.mark.parametrize("cell,expected", [
    ("2088000000000001（合成甲（测试））", "合成甲（测试）"),
    ("2088000000000001(合成乙)(仅供核对)", "合成乙"),
    ("2088000000000001(合成丙）", None),
    ("2088000000000001（2088000000000004）", None),
    ("2088000000000001（合成丁）额外身份", None),
])
def test_alipay_holder_boundaries(cell, expected):
    key, title = wallet_statement._alipay_party(cell)
    if expected:
        assert key == wallet_statement.ALI_UID + "2088000000000001" and title == expected
    else:
        assert key == ""


def test_wallet_original_restarts_once_and_undo_preserves_another_source(database, make_case, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from fastapi import UploadFile
    from app.services import imports
    from test_import_auto_resume import idle_thread
    from test_import_tasks import poll
    cid = make_case("SYN payment recovery")
    raw = csv_file([WX, WX_OUT])
    prior = csv_file([ALI, ALI_OUT], "gb18030")

    def begin(source, name, *, interrupted=False):
        preview = asyncio.run(imports.upload(str(cid), UploadFile(filename=name, file=io.BytesIO(source))))
        decision = SimpleNamespace(mode=preview["mode"], mapping=preview["mapping"], self_accounts=[], mark_accounts=None,
                                   ready_revision=(preview.get("layout_review") or preview.get("ready_evidence") or {}).get("revision"))
        with monkeypatch.context() as patch:
            if interrupted:
                patch.setattr(imports.threading, "Thread", idle_thread)
            assert imports.commit(str(cid), preview["import_id"], decision)["started"]
        return preview["import_id"]

    previous = begin(prior, "other.csv")
    assert poll(cid, previous)["stage"] == "done"
    iid = begin(raw, "payment.csv", interrupted=True)
    database.x("update import_sessions set owner_token='inactive-process' where import_id=?", [iid])
    cold_reopen(database)
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 1}
    job = poll(cid, iid)
    assert job["stage"] == "done" and job["resumed_after_restart"] and job["result"]["ok"] == 1
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
    with imports.get_source_file(cid, iid)[0] as f:
        assert f.read() == raw
    assert database.q_raw("select count(*) n from flows where case_id=?", [cid]) == [{"n": 2}]
    imports.withdraw_batch(str(cid), job["result"]["batch_id"])
    assert database.q_raw("select source_id from flow_sources where case_id=?", [cid]) == [{"source_id": previous}]


def test_an_old_unmapped_wallet_statement_needs_review_before_the_new_mapping(client, database, make_case, monkeypatch):
    from test_upgrade_reread import load, status
    cid = make_case("SYN prior payment statement")
    original = csv_file([["微信支付账单明细"], WX, WX_OUT])
    with monkeypatch.context() as prior:
        prior.setattr(table_structure_reading, "payment_statements", lambda: False)
        prior.setattr(table_structure_reading, "VERSION", 13)
        prior.setattr(table_structure_reading, "POLICY", "table-structure-reading-v13")
        prior.setattr(upgrade_reread, "REREAD_GENERATION", 48)
        earlier = load(client, cid, original, "original.csv")
    assert not flows(client, cid)
    assert upgrade_reread.run_pending()["reread"] == 1
    cold_reopen(database)
    assert not flows(client, cid)
    waiting = status(client, cid)["needs_review"]
    assert [(item["filename"], item["reason"]) for item in waiting] == [("original.csv", "reread_needs_review")]
    assert client.get(f"/api/v1/cases/{cid}/sources/{earlier}/file").content == original


def test_reread_a_case_with_a_payment_and_revert_its_committed_observations(
        client, database, make_case, monkeypatch, former_amount_sign_reading):
    from test_upgrade_reread import facts, load, upgrade, HEADER, ROWS, status, revert_current
    cid = make_case("SYN unchanged map and preserved wallet")
    load(client, cid, HEADER + ROWS)
    source = csv_file([WX, WX_OUT])
    old = load(client, cid, source, "payment.csv")
    before = facts(database, cid)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    cold_reopen(database)
    current = flows(client, cid)
    assert [(row["trade_no"], row["amount"]) for row in current if row["trade_no"] == ORDER] == [(ORDER, "108.03")]
    assert status(client, cid)["state"] == "current"
    assert facts(database, cid) != before
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    assert facts(database, cid) == before
    assert client.get(f"/api/v1/cases/{cid}/sources/{old}/file").content == source
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_package_replays_two_wallet_declarations_without_claiming_the_files_are_present(client, database, make_case):
    from test_mirror_pending_groups import export_import
    from app.services import wallet_links
    cid = make_case("SYN Alipay case transfer")
    for name, rows in (("balance.csv", [ALI_BOOK, *LEDGER]), ("order.csv", [ALI_ORDERS, PAYMENT])):
        register(client, cid, (name, csv_file(rows, "gb18030")))
    track_all(client, cid)
    before = graph(client, cid)
    assert before["transaction_count"] == 2
    _, restored = export_import(client, cid)
    cold_reopen(database)
    after = graph(client, restored)
    assert after["transaction_count"] == 2
    assert sorted(edge_money(edge) for edge in after["edges"]) == [Decimal("3.57"), Decimal("100.00")]
    assert {r["origin"] for r in database.q_raw("select origin from import_sources where case_id=?", [restored])} == {"package"}
    listing = client.get("/api/flows", params={"case_id": restored}).raise_for_status().json()["rows"]
    assert len(listing) == 3 and all(r["payment"].get("packaged") for r in listing)
    # The package no longer carries its original files. Moving the
    # processing clock in the derived notes alone is not evidence.
    assert len(wallet_links.ledger_pairs(restored)[0]) == 1
    with database.transaction():
        [row] = database.q_raw("""select source_id,record_no,details_json from import_records
            where case_id=? and contains(details_json,'10:02:01.345000')""", [restored])
        changed = row["details_json"].replace("10:02:01.345000", "10:02:01.122000")
        database.x("update import_records set details_json=? where case_id=? and source_id=? and record_no=?",
                   [changed, restored, row["source_id"], row["record_no"]])
        assert not wallet_links.ledger_pairs(restored)[0]
    assert graph(client, cid)["transaction_count"] == 2


def _savings_rows(platform):
    if platform == "wechat":
        return WX, [
            [CLOCK, "转入零钱通-来自零钱", "/", "/", "/", "￥51.06", "零钱", "支付成功", ORDER, "/", "/"],
            ["2042-05-07 12:00:00", "零钱通转出-到零钱", "/", "/", "/", "￥50.03", "零钱通", "支付成功",
             ORDER + "2", "/", "/"],
        ], "零钱通"
    return ALI, [
        [CLOCK, "投资理财", "余额宝", "/", "余额宝-单次转入", "不计收支", "51.06", "余额", "交易成功", ORDER, "", ""],
        ["2042-05-07 12:00:00", "投资理财", "支付宝余额", "", "余额宝-转出到余额", "不计收支", "50.03", "余额宝",
         "交易成功", ORDER + "2", "", ""],
    ], "余额宝"


@pytest.mark.parametrize("platform", ["wechat", "alipay"])
def test_explicit_transfers_between_wallet_balances_keep_each_posting_and_both_ends(
        client, database, make_case, platform):
    cid = make_case("SYN sub-balances")
    headers, entries, sub = _savings_rows(platform)
    source = register(client, cid, ("savings.csv", csv_file([headers, *entries])))
    out, incoming = sorted(flows(client, cid), key=lambda row: row["trade_no"])
    base = out["self_account"]
    assert out["payer_account"] == incoming["payee_account"] == base
    assert out["payee_account"] == incoming["payer_account"] == base + "·" + sub
    track_all(client, cid)
    cold_reopen(database)
    canvas = graph(client, cid)
    assert canvas["transaction_count"] == 2
    assert {(e["source"], e["target"]): edge_money(e) for e in canvas["edges"]} == {
        (base, base + "·" + sub): Decimal("51.06"), (base + "·" + sub, base): Decimal("50.03")}
    marker = "财付通" if platform == "wechat" else "支付宝"
    register(client, cid, ("unrelated.csv", csv_file([
        ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "币种", "交易流水号", "摘要"],
        [CLOCK, "SYN-BANK", "SYN-OTHER", "51.06", "收", "CNY", ORDER, marker]])))
    payments = [row["payment"] for row in client.get("/api/flows", params={"case_id": cid}).json()["rows"] if row.get("payment")]
    assert {(p["internal_transfer"], p["transfer_from"], p["transfer_to"]) for p in payments} == {
        ("out", "零钱" if platform == "wechat" else "余额", sub), ("in", sub, "零钱" if platform == "wechat" else "余额")}
    assert not any(p["bank_candidates"] for p in payments)
    assert withdraw(client, cid, source) == 200 and len(flows(client, cid)) == 1


@pytest.mark.parametrize("kind,method,way", [("转入零钱通-来自合成银行(1001)", "合成银行(1001)", "in"),
                                              ("零钱通转出-到合成银行(1001)", "零钱通", "out")])
def test_a_named_fund_and_a_masked_card_do_not_identify_the_bank_ledger(kind, method, way):
    row = [CLOCK, kind, "/", "/", "/", "￥2.01", method, "支付成功", ORDER, "", ""]
    item, = raw(WX, row)["rows"]
    payer, payee = ("payer", "payee") if way == "in" else ("payee", "payer")
    assert item[payee + "_account"].endswith("·零钱通")
    assert not item[payer + "_account"]
    assert item[payer + "_name"] == "合成银行(1001)"


@pytest.mark.parametrize("platform,pos,cell", [
    ("alipay", 3, "2088000000000001"), ("alipay", 7, "余额宝"), ("alipay", 7, "余额&红包"),
    ("alipay", 8, "交易关闭"), ("alipay", 4, "余额宝-单次转入失败"), ("alipay", 2, "同名商户"),
    ("wechat", 2, "同名商户"), ("wechat", 6, "零钱通"), ("wechat", 7, "未支付成功"),
    ("wechat", 1, "信用卡还款"), ("wechat", 1, "购买理财通")])
def test_a_neutral_direction_alone_proves_no_movement(platform, pos, cell):
    headers, entries, _ = _savings_rows(platform)
    entries[0][pos] = cell
    assert not raw(headers, entries[0])["rows"]


def test_all_bank_candidates_are_reachable_and_expire_with_the_canvas_or_revision(client, make_case):
    cid = make_case("SYN wallet with many banks")
    register(client, cid, ("payment.csv", csv_file([WX, WX_OUT])))
    source = register(client, cid, ("bank.csv", csv_file([
        ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "币种", "交易流水号", "摘要"],
        *[[CLOCK, f"SYN-BANK-{i:02}", "SYN-CHANNEL", "108.03", "支", "CNY", ORDER, "财付通"] for i in range(19)],
        [CLOCK, "SYN-MARKER-MISSING", "SYN-CHANNEL", "108.03", "支", "CNY", ORDER, "合成其他"]])))
    current = graph(client, cid)
    payment, = [r for r in client.get("/api/flows", params={"case_id": cid}).json()["rows"] if r.get("payment")]
    assert payment["payment"]["candidate_count"] == 19
    assert len(payment["payment"]["bank_candidates"]) == 8
    bound = {"case_id": cid, "flow_id": str(payment["id"]), "canvas_id": 0,
             "analysis_revision": current["analysis_revision"], "membership_digest": current["membership_digest"]}

    def read(page, status=200, **kw):
        answer = client.post("/api/flows/payment-candidates", json={**bound, "page": page, **kw})
        assert answer.status_code == status, answer.text
        return answer.json()

    from app import db
    # A successful payment lookup must not also build the source-only view.
    statements = []
    query = db.q_raw

    def measured(sql, params=None):
        if "flows_among(" in sql:
            statements.append(sql)
        return query(sql, params)

    with pytest.MonkeyPatch.context() as measure:
        measure.setattr(db, "q_raw", measured)
        selected = [read(page) for page in (1, 2, 3)]
    assert len(statements) == 3 and all("from effective_flows_among(" in sql for sql in statements)
    assert [len(x["candidates"]) for x in selected] == [8, 8, 3]
    assert all(x["count"] == 19 and x["flow_id"] == bound["flow_id"] for x in selected)
    assert selected[0]["candidates"] == payment["payment"]["bank_candidates"]
    expected = {f"SYN-BANK-{i:02}" for i in range(19)}
    assert {row["account"] for x in selected for row in x["candidates"]} == expected
    read(4, 404)
    read(0, 422)
    read(True, 422)
    read(2, 404, canvas_id=9999)
    read(1, 409, analysis_revision="0" * 32)
    read(1, 404, flow_id=str(2**63))
    # This is visible bank evidence, never a wallet transaction.
    read(1, 404, flow_id=selected[0]["candidates"][0]["id"])
    other = make_case("SYN other")
    foreign = graph(client, other)
    read(1, 404, case_id=other, membership_digest=foreign["membership_digest"],
         analysis_revision=foreign["analysis_revision"])
    track_all(client, cid)
    read(2, 409)
    bound["membership_digest"] = graph(client, cid)["membership_digest"]
    assert read(3)["count"] == 19
    assert withdraw(client, cid, source) == 200
    read(1, 409)
    latest = graph(client, cid)
    assert read(1, analysis_revision=latest["analysis_revision"],
                membership_digest=latest["membership_digest"])["count"] == 0


def test_wallet_balance_and_clock_proofs_do_not_depend_on_application_decimal_context(monkeypatch):
    from datetime import datetime, timedelta
    from decimal import localcontext
    from app import native
    from app.services import wallet_links

    base = datetime(2042, 1, 1)

    def movement(index, at, balance, amount="", receipt=False):
        return dict(id=index, at=base + timedelta(microseconds=at), eligible=True,
                    balance=Decimal(balance) if balance else None, amount=Decimal(amount) if amount else None,
                    self_account="SYN", payee_account="SYN" if receipt else "SYN-other")

    # Written in a different order. The duplicate clock at 4 blocks 4 and
    # 5. At the large balance only a one-cent difference is in dispute.
    rows = [movement(None, 1, "9007199254740991.13"),
            movement(2, 2, "9007199254740991.12", "0.01"),
            movement(3, 3, "0.00", "9007199254740991.13"),
            movement(4, 4, "2.00", "2.00", True), movement(40, 4, "2.00", "2.00", True),
            movement(5, 5, "3.00", "1.00", True), movement(6, 6, "10.01", "7.01", True),
            movement(7, 7, "", "1.00"), movement(8, 8, "8.01", "1.00")]
    with localcontext() as context:
        context.prec = 4
        for records in (rows, rows[::-1], rows[4:] + rows[:4]):
            with monkeypatch.context() as reference:
                reference.setattr(native, "core", None)
                assert wallet_links._witnesses({1: records}) == {2, 6}
            assert wallet_links._witnesses({1: records}) == {2, 6}


def test_wallet_display_keys_never_pose_as_original_identity_cells(client, database, make_case):
    cid = make_case("SYN original identity columns")
    receipt = register(client, cid, ("orders.csv", csv_file([ALI_ORDERS, PAYMENT])))
    cells = database.q_raw("""select c.side,c.account_column,c.account_value,c.key_from
        from import_identity_cells c join import_source_operations o using(case_id,source_id)
        where c.case_id=? and o.batch_id=? order by c.side""", [cid, receipt["batch_id"]])
    assert cells == [
        dict(side="counter", account_column=9, account_value=PEER, key_from=None),
        dict(side="self", account_column=8, account_value=OWNER, key_from=None),
    ]
    entry, = flows(client, cid)
    assert entry["payer_account"] == "支付宝·用户ID·2088000000000001"
    headers, rows, _ = _savings_rows("wechat")
    other = register(client, cid, ("neutral.csv", csv_file([headers, *rows])))
    assert not database.q_raw("""select 1 from import_identity_cells c join import_source_operations o using(case_id,source_id)
        where c.case_id=? and o.batch_id=?""", [cid, other["batch_id"]])


WEB_HEAD = ("交易号 商家订单号 交易创建时间 付款时间 最近修改时间 交易来源地 类型 交易对方 商品名称 金额（元） "
            "收/支 交易状态 服务费（元） 成功退款（元） 备注 资金状态").split()
WEB_PAID = [ORDER, "SYN-STORE-1", "2042-05-06 10:01:00", CLOCK, "2042-05-07 09:12:34", "支付宝网站",
            "即时到账交易", "合成商店", "合成消费", "57.02", "支出", "交易成功", "0.00", "0.00", "SYN", "已支出"]


def test_historical_alipay_web_export_pins_payment_and_never_uses_creation_as_the_posting(client, database, make_case):
    cid = make_case("SYN historical payment summary")
    fee = list(WEB_PAID)
    fee[0], fee[12] = ORDER + "7", "0.01"
    refunded = list(WEB_PAID)
    refunded[0], refunded[13] = ORDER + "8", "12.34"
    received = list(WEB_PAID)
    received[0], received[3], received[10], received[-1] = ORDER + "9", "2042-05-06 11:10:23", "收入", "已收入"
    body = csv_file([["支付宝交易记录明细查询"], ["支付宝账号：[syn-web@example.test]"],
                     *[item + [""] for item in (WEB_HEAD, WEB_PAID, fee, refunded, received)]], "gb18030")
    view = preview(client, cid, body, "SYN-history.csv")
    result = _commit(client, cid, view)
    assert result["stage"] == "done"
    assert view["mapping"]["trade_time"] == "付款时间"
    original = records(client, cid, view)
    assert [r["reason_code"] for r in original if r["source_row"] in (5, 6)] == ["wallet_components_pending"] * 2
    cold_reopen(database)
    a, b = sorted(flows(client, cid), key=lambda r: r["trade_no"])
    assert a["trade_no"] == ORDER and a["payer_account"].endswith("syn-web@example.test")
    assert a["amount"] == "57.02" and b["payee_account"] == a["payer_account"]
    assert a["trade_time"].replace("T", " ").startswith(CLOCK)
    assert b["trade_time"].replace("T", " ").startswith("2042-05-06 11:10:23")


@pytest.mark.parametrize("position,value", [(3, ""), (15, "已收入"), (15, "资金转移"), (12, "一元"),
                                              (13, "1.20"), (11, "未支付成功"), (11, "交易关闭")])
def test_web_export_cannot_invent_a_payment_or_a_refund_from_an_order_total(position, value):
    changed = list(WEB_PAID)
    changed[position] = value
    assert not raw(WEB_HEAD, changed)["rows"]


@pytest.mark.parametrize("status,incoming", [
    ("已收款", True), ("收款成功", True), ("已收钱", True), ("已存入零钱", True),
    ("已存入零钱通", True), ("已存入余额", True), ("充值成功", True),
    ("已转账", False), ("对方已收款", False), ("对方已收钱", False),
    ("支付成功", False), ("提现成功", False),
])
def test_directional_payment_status_is_independent_evidence(status, incoming):
    from app import native
    row = WX_OUT[:]
    row[7] = status
    good, bad = ("收入", "支出") if incoming else ("支出", "收入")
    row[4] = bad
    result = raw(WX, row)
    assert not result["rows"]
    assert result["records"][-1]["reason_code"] == "conflicting_direction"
    for way, required in ((bad, "conflicting_direction"), (good, "in" if incoming else "out")):
        assert wallet_statement._reference_state(way, status, True, wallet_statement.PERSONAL_WX) == required
        if native.core:
            assert native.core.wallet_state(way, status, True, wallet_statement.PERSONAL_WX) == required


def test_wallet_direction_conflict_stays_at_its_original_position_through_reopen(client, database, make_case):
    cid = make_case("SYN contradictory directions")
    rows = []
    for i, (way, status) in enumerate([("支出", "已收款"), ("收入", "对方已收钱"),
                                      ("支出", "已部分退款"), ("收入", "已收款")]):
        item = WX_OUT[:]
        item[4], item[7], item[8] = way, status, ORDER + str(i)
        if way == "收入":
            item[1], item[5] = "转账", "￥6.12"
        rows.append(item)
    view = preview(client, cid, csv_file([WX, *rows]), "directions.csv")
    job = _commit(client, cid, view)
    assert job["stage"] == "done"
    cold_reopen(database)
    seen = [item for item in records(client, cid, view) if item["source_row"] > 1]
    assert [(item["source_row"], item["reason_code"]) for item in seen] == [
        (2, "conflicting_direction"), (3, "conflicting_direction"),
        (4, "transaction_valid"), (5, "transaction_valid")]
    assert [item["disposition"] for item in seen[:2]] == ["unresolved", "unresolved"]
    assert not any(item["flow_id"] for item in seen[:2])
    assert {r["trade_no"] for r in flows(client, cid)} == {ORDER + "2", ORDER + "3"}
    track_all(client, cid)
    current = graph(client, cid)
    assert current["transaction_count"] == 2
    assert sorted(map(edge_money, current["edges"])) == [Decimal("6.12"), Decimal("108.03")]
    assert withdraw(client, cid, job["result"]) == 200
    assert not flows(client, cid)


@pytest.mark.parametrize("orders_first", [True, False])
@pytest.mark.parametrize("competing", ["unassigned_balance", "other_order_at_gap", "unassigned_order"])
def test_unidentified_competitor_blocks_automatic_wallet_folding(
        client, database, make_case, orders_first, competing):
    cid = make_case("SYN missing wallet holder")
    gap = list(LEDGER[1])
    gap[1], gap[4] = "未提供", "2042-05-06 09:30:00"
    ledger, orders = list(LEDGER), [PAYMENT]
    if competing == "unassigned_order":
        gap = list(PAYMENT)
        gap[1], gap[7] = "SYN-ORPHAN", "未提供"
        orders.append(gap)
    else:
        if competing == "other_order_at_gap":
            gap[0] = "20420506000123456789"
        ledger.insert(1, gap)
    cases = [("balance.csv", csv_file([ALI_BOOK, *ledger])), ("orders.csv", csv_file([ALI_ORDERS, *orders]))]
    if orders_first:
        cases.reverse()
    first, last = [register(client, cid, source) for source in cases]
    unresolved = [row for source in (first, last) for row in source["rows"].values()
                  if row["disposition"] == "unresolved"]
    assert len(unresolved) == 1 and unresolved[0]["reason_code"] == "missing_identity"
    assert not unresolved[0]["flow_id"]
    assert len(flows(client, cid)) == 3
    cold_reopen(database)
    track_all(client, cid)
    assert graph(client, cid)["transaction_count"] == 3
    assert not database.q_raw("select 1 from same_side_folds where case_id=?", [cid])
    assert withdraw(client, cid, last) == 200
    assert len(flows(client, cid)) == (1 if orders_first else 2)
    assert withdraw(client, cid, first) == 200
    assert not flows(client, cid)


@pytest.mark.parametrize("scope", ["pair", "group"])
def test_wallet_rule_respects_the_original_separation_after_the_rival_leaves(
        client, database, make_case, scope):
    from test_mirror_pending_groups import export_import
    from test_same_side_pending import _decide, _decide_group, _pages
    cid = make_case("SYN manual payment determination")
    register(client, cid, ("balance.csv", csv_file([ALI_BOOK, *LEDGER])))
    register(client, cid, ("order.csv", csv_file([ALI_ORDERS, PAYMENT])))
    rival = list(PAYMENT)
    rival[3], rival[1] = "2042-05-06 10:10:30", "SYN-SECOND"
    extra = register(client, cid, ("extra.csv", csv_file([ALI_ORDERS, rival])))
    original = [("balance.csv", 3), ("order.csv", 2)]
    track_all(client, cid)
    assert graph(client, cid)["transaction_count"] == 4

    def decide(case, verdict):
        request = (_decide_group(client, case, verdict, original[0]) if scope == "group"
                   else _decide(client, case, original, verdict))
        assert request.status_code == 200, request.text

    decide(cid, "separate")
    assert withdraw(client, cid, extra) == 200
    cold_reopen(database)
    assert graph(client, cid)["transaction_count"] == 3
    _, restored = export_import(client, cid)
    cold_reopen(database)
    for case in (cid, restored):
        assert graph(client, case)["transaction_count"] == 3
        group, total, pairs = _pages(client, case, original[0])
        assert total == 1 and pairs[0][2:] == ("separate", scope == "pair")
        assert not group["open"]
        decide(case, "open")
        assert graph(client, case)["transaction_count"] == 2


INSTITUTIONAL = ("交易时间 涉案机构 支付账号 付款方的支付账号 收款方的支付账号 支付订单号 交易流水号 "
                 "银行外部渠道交易流水号 交易主体的出入账标识 交易金额 币种").split()


@pytest.mark.parametrize("issuer,direction,own,peer,expected_own,expected_peer", [
    ("支付宝", "出账", "2088000000000001", "shop@example.invalid",
     "支付宝·用户ID·2088000000000001", "支付宝·账号·shop@example.invalid"),
    ("支付宝（中国）网络技术有限公司", "入账", "shop@example.invalid", "2088000000000001",
     "支付宝·账号·shop@example.invalid", "支付宝·用户ID·2088000000000001"),
    ("财付通", "出账", "SYN-WX01", "SYN-WX02",
     "微信支付·用户ID·SYN-WX01", "微信支付·用户ID·SYN-WX02"),
])
def test_institutional_role_and_reference_types_survive_to_the_bank_original(
        client, make_case, database, issuer, direction, own, peer, expected_own, expected_peer):
    cid = make_case("SYN two institutional roles")
    outgoing = direction == "出账"
    debit, credit = (own, peer) if outgoing else (peer, own)
    tx, channel = "SYN-TX-123456", "SYN-CHANNEL-456789"
    row = [CLOCK, issuer, own, debit, credit, ORDER, tx, channel, direction, "37.29", "CNY"]
    statement = register(client, cid, ("statement.csv", csv_file([INSTITUTIONAL, row])))
    platform = expected_own.split("·")[0]
    method = "支" if outgoing else "收"
    bank = register(client, cid, ("bank.csv", csv_file([
        "交易时间 本方账号 对方账号 交易金额 收付标志 币种 交易流水号 摘要".split(),
        *[[CLOCK, f"SYN-BANK-{n}", "SYN-CHANNEL", "37.29", method, "CNY", ref, platform]
          for n, ref in enumerate([tx, channel, ORDER])]])))
    cold_reopen(database)

    def receipt():
        items = client.get("/api/flows", params={"case_id": cid}).raise_for_status().json()["rows"]
        posting, = [r for r in items if r.get("payment")]
        assert posting["self_account"] == expected_own and posting["trade_no"] == tx
        assert posting["payee_account" if outgoing else "payer_account"] == expected_peer
        return posting

    posting = receipt()
    payment = posting["payment"]
    assert (payment["platform"], payment["order"], payment["transaction_no"], payment["bank_reference"],
            payment["merchant_reference"]) == (platform, ORDER, tx, channel, "")
    assert {r["account"]: r["basis"] for r in payment["bank_candidates"]} == {
        "SYN-BANK-1": ["渠道流水号", "银行记录标注支付平台"],
        "SYN-BANK-2": ["支付订单号", "银行记录标注支付平台"]}
    current = graph(client, cid)
    linked = client.post("/api/flows/payment-candidates", json={
        "case_id": cid, "flow_id": str(posting["id"]), "page": 1, "canvas_id": 0,
        "membership_digest": current["membership_digest"], "analysis_revision": current["analysis_revision"]})
    assert linked.status_code == 200 and linked.json()["candidates"] == payment["bank_candidates"]
    assert withdraw(client, cid, bank) == 200
    assert receipt()["payment"]["candidate_count"] == 0
    assert withdraw(client, cid, statement) == 200 and not flows(client, cid)


@pytest.mark.parametrize("variant", ["clock", "order", "issuer", "bank_card"])
@pytest.mark.parametrize("swap", [False, True])
def test_duplicate_wallet_evidence_never_selects_the_first_column(variant, swap):
    if variant in ("clock", "order"):
        header, row = list(ALI_BOOK), list(LEDGER[1])
        index, other = (4, "2042-05-06 11:09:00") if variant == "clock" else (0, "20420506000123456789")
    else:
        header = [*INSTITUTIONAL, "付款方银行卡所属银行卡号"]
        row = [CLOCK, "支付宝", "2088000000000001", "2088000000000001", "SYN-PEER",
               ORDER, "SYN-TX-0001", "SYN-CHANNEL-0001", "出账", "3.57", "CNY", "0000000000007001"]
        index, other = (1, "财付通") if variant == "issuer" else (-1, "0000000000007002")
    index %= len(header)
    header.append(header[index])
    row.append(other)
    if swap:
        row[-1], row[index] = row[index], row[-1]
    assert wallet_statement.detect(header).header_conflict
    plan = raw(header, row)
    assert not plan["rows"]
    assert plan["records"][-1]["disposition"] == "unresolved"
    assert plan["records"][-1]["reason_code"] == "conflicting_field"
