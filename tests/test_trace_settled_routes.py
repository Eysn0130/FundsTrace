"""Destinations the balance settles by itself: a debit that spends the account to zero, and one whose
original names no payee. Every expected share is worked by hand from the synthetic ledger."""
from datetime import datetime
import json

import pytest

from app import db, principal_ledger
from app.services.decisions import queue, registry
from test_product_card_queue import local  # noqa: F401
from test_proven_destinations import A, B, C, D, E, NAMES, graph, imported, judge, rows_by, statement, trace
from test_trace_proof_grades import ledger
from test_trace_refresh import restored_from
from test_trace_retained_balance import _waiting
from test_trace_review import review
from test_trace_route import _own_only_book, _register_payee, _reopen, model_path  # noqa: F401

OUT = ("2026-05-01 10:00:00", "2026-05-01 11:00:00")


@pytest.fixture(autouse=True)
def as_shipped(monkeypatch, model_path):  # noqa: F811
    from app.services.decisions import trace_route
    monkeypatch.setattr(trace_route, "MODEL_PATH", False)


def _case(client, make_case, raw, name="book.csv"):
    cid = make_case("SYN settled route")
    job = imported(client, cid, raw, name)
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    return cid, rows_by(client, cid), job["result"]


def _step(client, cid, anchor):
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    return step


def _withdraw(client, cid, result):
    client.delete(f"/api/v1/cases/{cid}/sources/{result['source_id']}/operation",
                  params={"expected_batch_id": result["batch_id"]}).raise_for_status()


def _drawn(client, cid):
    return set(graph(client, cid)["tracked_ids"])


def _attempt(client, cid, anchor):
    assert queue.for_app(client.app).wait_idle(120)
    return db.q_raw("select outcome,reason,counts_json from model_attempts where case_id=? and domain='trace' and position=?",
                    [cid, registry.trace_position(0, anchor, "target")])


# ---------------- one debit spends the earlier balance and this credit ----------------

def _gathered(paid, *, opening=2900):
    """30.00 before the credit of 100.00 (2900 cents and the 1.00 every book opens with)."""
    outs = [(clock, C, "出", amount) for clock, amount in zip(OUT, paid)]
    return ledger(opening, ("2026-05-01 09:00:00", B, "进", "100.00"), *outs)


def test_a_debit_that_empties_the_account_carries_the_whole_credit(client, make_case):
    cid, ids, job = _case(client, make_case, _gathered(["130.00"]))
    anchor, out = ids[B, A, "100.00"], ids[A, C, "130.00"]
    detail = trace(client, cid, anchor)
    assert detail["decision"] == {"status": "proven", "rule": "verified_balance_route"} and detail["picked_ids"] == [out]
    for cold in (False, True):
        if cold:
            _reopen()
        step = _step(client, cid, anchor)
        proof = step["proof"]
        assert (step["status"], step["route_result"], proof["grade"], proof["score"], proof["basis"]) == (
            "proven", "destination", "balance_proven", 100, "balance_cleared")
        # The debit is 130.00, of which exactly 100.00 is this credit's.
        assert (proof["lower"], proof["upper"], proof["certain"], proof["total"]) == ("100.00", "100.00", "100.00", "130.00")
        assert proof["sentence"] == "原有 30.00 加本笔 100.00，由这笔支出全部付出，余额归零。"
        value = graph(client, cid)
        assert not value["trace_pending"] and set(value["tracked_ids"]) == {int(anchor), int(out)}
        assert [edge["total"] for edge in value["edges"] if (edge["source"], edge["target"]) == (A, C)] == ["130.00"]
    _withdraw(client, cid, job)
    assert not graph(client, cid)["tracked_ids"]


@pytest.mark.parametrize("paid,lower,upper", [
    (["129.99"], "99.99", "100.00"),  # one cent stays
    (["100.01"], "70.01", "100.00"),
    (["50.00", "80.00"], "100.00", "100.00"),  # empty again, but neither debit has a single share
])
def test_anything_short_of_one_emptying_debit_stays_a_range(client, make_case, paid, lower, upper):
    cid, ids, _ = _case(client, make_case, _gathered(paid))
    anchor = ids[B, A, "100.00"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    step = _step(client, cid, anchor)
    assert (step["status"], step["route_result"]) == ("pending", "range")
    assert (step["proof"]["lower"], step["proof"]["upper"]) == (lower, upper)
    assert step["proof"]["grade"] == "balance_partial" and step["proof"]["basis"] == "balance_range"
    # The bounds are the answer: nothing is drawn for them, and there is nothing to ask.
    assert _drawn(client, cid) == {int(anchor)} and not graph(client, cid)["trace_pending"]


def test_another_book_of_the_account_retracts_the_emptying_debit(client, make_case):
    cid, ids, _ = _case(client, make_case, _gathered(["130.00"]))
    anchor, out = ids[B, A, "100.00"], ids[A, C, "130.00"]
    assert trace(client, cid, anchor)["picked_ids"] == [out]
    other = imported(client, cid, statement(D, ("2026-05-01 09:30:00", A, "进", "1.00")), "other.csv")["result"]
    assert _drawn(client, cid) == {int(anchor)} and _step(client, cid, anchor)["status"] == "pending"
    _withdraw(client, cid, other)
    assert _drawn(client, cid) == {int(anchor), int(out)} and _step(client, cid, anchor)["status"] == "proven"


# ---------------- the original names no payee ----------------

def _unnamed(value="", *, name="", extra=None, memo="转账", missing=C, opening=-100):
    """100.03 in, then 20.01 to nobody named (or what ``value`` and ``name`` write) and 30.02 to D."""
    raw = ledger(opening, ("2026-05-01 09:00:00", B, "进", "100.03"), (OUT[0], C, "出", "20.01"), (OUT[1], D, "出", "30.02"))
    lines = [line.split(",") for line in raw.decode().splitlines()]
    for number, line in enumerate(lines):
        hit = number and line[3] == missing
        if hit:
            line[3], line[4], line[-1] = value, name, memo
        if extra:
            line.append(extra[0] if not number else extra[1] if hit else "")
    return "".join(",".join(line) + "\n" for line in lines).encode()


def _ends(ids, anchor):
    """The two debits, whatever the first one writes as its payee."""
    found = [next(key for (_, _, amount), key in ids.items() if amount == paid) for paid in ("20.01", "30.02")]
    return found, {int(anchor), *map(int, found)}


@pytest.mark.parametrize("value,memo", [("", "转账"), ("-", "转账"), ("无", "转账"), ("/", "转账"), ("", "转账给 " + C)])
def test_a_blank_payee_with_a_proved_share_is_drawn_without_a_name(client, make_case, local, value, memo):
    cid, ids, job = _case(client, make_case, _unnamed(value, memo=memo))
    runtime = local()
    anchor = ids[B, A, "100.03"]
    out, drawn = _ends(ids, anchor)
    detail = trace(client, cid, anchor, x=1)
    assert detail["decision"] == {"status": "proven", "rule": "verified_balance_route"} and detail["picked_ids"] == out
    for cold in (False, True):
        if cold:
            _reopen()
        step = _step(client, cid, anchor)
        assert (step["status"], step["route_actor"], step["proof"]["score"]) == ("proven", "rule", 100)
        assert step["proof"]["lower"] == step["proof"]["upper"] == "50.03"
        assert step["proof"]["sentence"].endswith("原件未写对方账号。")
        assert _drawn(client, cid) == drawn and not graph(client, cid)["trace_pending"]
    # Neither the memo nor the route gives the payee an identity.
    assert not db.q_raw("select 1 from effective_flows where case_id=? and payee_account=?", [cid, C])
    assert not runtime.seen and _attempt(client, cid, anchor) == []
    _withdraw(client, cid, job)
    assert not graph(client, cid)["tracked_ids"]


@pytest.mark.parametrize("which", ["payer", "emptied", "no_columns"])
def test_other_rows_and_books_which_name_no_one(client, make_case, which):
    raw = (_unnamed(missing=B) if which == "payer" else _own_only_book() if which == "no_columns"
           else _gathered(["130.00"]).replace(b"," + C.encode() + b",", b",,"))
    cid, ids, _ = _case(client, make_case, raw)
    amount = "100.00" if which == "emptied" else "100.03"
    anchor = next(key for (_, _, paid), key in ids.items() if paid == amount)
    detail = trace(client, cid, anchor)
    assert detail["decision"] == {"status": "proven", "rule": "verified_balance_route"}
    assert len(detail["picked_ids"]) == (1 if which == "emptied" else 2)
    proof = _step(client, cid, anchor)["proof"]
    assert proof["sentence"].endswith("原件未写对方账号。") and len(proof["sentence"]) <= 60
    assert proof["score"] == 100 and (proof["lower"] == proof["upper"] == ("100.00" if which == "emptied" else "50.03"))
    assert not graph(client, cid)["trace_pending"]


@pytest.mark.parametrize("written,reason", [
    ({}, "peer_unverified"),  # a registered payee which its blank cell does not write
    ({"name": C}, "peer_unverified"),
    ({"name": "丙(6222*0003)"}, "peer_unverified"),
    ({"extra": ("对方开户行", "工行 " + C)}, "peer_unverified"),
    ({"extra": ("交易对象", "丙")}, "peer_in_unread_column"),
    ({"extra": ("他行账号", "6222****0003")}, "peer_in_unread_column"),
    ({"extra": ("对方标识", C)}, "peer_in_unread_column"),
    ({"extra": ("对方户名/备注", "丙" + C)}, "peer_in_unread_column"),
    ({"extra": ("交易伙伴户口号", C)}, "peer_in_unread_column"),
    ({"extra": ("手续费账号", C)}, "peer_in_unread_column"),
])
def test_a_party_written_anywhere_else_stays_open(client, make_case, local, written, reason):
    cid, ids, _ = _case(client, make_case, _unnamed(**written))
    runtime = local()
    anchor = ids[B, A, "100.03"]
    if not written:
        _register_payee(cid, ids[A, "", "20.01"], C)
    assert trace(client, cid, anchor, x=1)["picked_ids"] == []
    step = _step(client, cid, anchor)
    assert step["status"] == "pending" and step["conditional_range"]
    assert step["proof"]["lower"] == step["proof"]["upper"] == "50.03" and step["proof"]["score"] == 0
    assert _drawn(client, cid) == {int(anchor)} and graph(client, cid)["trace_pending"]
    # The dot keeps its reason, and nothing was asked.
    assert not runtime.seen
    [attempt] = _attempt(client, cid, anchor)
    assert (attempt["outcome"], attempt["reason"]) == ("undecided", reason)
    assert json.loads(attempt["counts_json"]) == {"no_model_path": 1}
    assert registry.reason_class(reason) == "improvable"


@pytest.mark.parametrize("written", [
    {"name": "丙"},  # a name alone leaves the account unwritten
    {"extra": ("柜员终端流水", "202605010000123456")},
    {"extra": ("支付方式", "转账")},
    {"extra": ("收款备注", "转账给 " + C)},
    {"extra": ("账号标识", A)},
    {"extra": ("证件号码(查询条件)", "110101199001010011")},
    {"extra": ("交易伙伴户口号", "")},
], ids=["name", "serial", "method", "memo", "own", "asked", "blank"])
def test_other_columns_that_name_no_account_leave_it_unnamed(client, make_case, written):
    cid, ids, _ = _case(client, make_case, _unnamed(**written))
    anchor = ids[B, A, "100.03"]
    assert len(trace(client, cid, anchor)["picked_ids"]) == 2


def _reads(value, *, fields=(), heading=""):
    from app.services.decisions import trace_route
    cell = {"present": True, "kind": "text", "value": value, "fields": list(fields)}
    return trace_route._open_peer({}, [{"value": heading}], [cell], lambda: {A}, incoming=False)


@pytest.mark.parametrize("written", [
    C, "6222 0000 3000 0003", "6222,0000,3000,0003", "6222****0003", "6222*0003", "6222...0003", "6222…0003", "6222⋯0003",
    "6222##0003", "6222——0003", "6222●●0003", "6222-****-0003", "6222(***)0003", "*" + C, "6222xxxx0003", "6222…", "6222*",
    "…0003", "*0003", "尾号0003", "尾数0003", "末四位0003", "(0003)尾号", "NO" + C, "NRA" + C, C + ".00", "6.222E+15"])
def test_a_number_written_in_a_column_of_the_party_is_the_party(written):
    """Whole, masked, or its last digits only; the import read the column as a name, a bank or nothing."""
    assert _reads("丙" + written, fields=["counter_name"]) == "peer_unverified"
    assert _reads("工行" + written, fields=["counter_bank"]) == "peer_unverified"
    for heading in ("对方标识", "账号标识", "账号", "往来户", "交易对手信息"):
        assert _reads(written, heading=heading) == "peer_in_unread_column", heading


@pytest.mark.parametrize("heading", ["证件号码(查询条件)", "对方账号（查询条件）", "查询对象名称", "本方账户标识", "Account Balance", "账户余额 Account Balance", "己方账号", "账户有效期", "Pay Order No", "transfer_order_no", "借方（单位：元）", "收付标志",
    "查询卡号", "查询账号", "查询帐号", "查询账户", "待核列", "", "交易类型", "渠道标识", "证件号码", "客户信息", "交易地点"])
def test_a_heading_that_names_no_party_means_none_whatever_the_cells_look_like(heading):
    for value in (C, "转账至" + C, "110101199001010011", "6222****0003"):
        assert _reads(value, heading=heading) is None and _reads(value, fields=["channel"], heading=heading) is None


@pytest.mark.parametrize("heading", [
    "对方户名/备注", "对方户名 备注", "对方户名-备注", "对方户名\n备注", "对方户名_备注", "对方户名+备注", "备注【对方账号】", "备注[对方账号]",
    "摘要及对方账号", "用途:收款人", "对方账户标识", "对方户名备注", "对方账号备注", "对方姓名备注", "对方信息备注", "收款人全称备注",
    "大额对方账号", "交易流水对方户名", "汇款凭证收款人", "收款卡流水", "对方账号\\摘要"])
def test_each_part_of_a_joint_heading_is_read(heading):
    assert _reads("丙" + C, heading=heading) == "peer_in_unread_column"


def test_a_heading_that_may_mean_the_party_keeps_it_open_and_no_rule_takes_it():
    """The number the data were asked by is the holder's own. These may be the party's or lead to it: the step waits, and
    neither the import nor tracing reads them as its account."""
    from app import table_import
    from app.services.decisions import party_text
    for heading in ("商户号", "对手身份证号", "对方原账号", "对方行号", "乙方账号", "代理账号", "查询对方账号", "对方查询账号",
                    "查询账号关联账号", "查询账号去向账户", "查询账户资金去向账号", "查询账号来源账户", "查询账号上级账户", "查询账户转账账号",
                    "查询账号（另一方）", "他人查询账号", "第三方查询账号", "代理查询账号", "反查账号", "被查询账号", "查询卡号/账号"):
        assert _reads(C, heading=heading) == "peer_in_unread_column", heading
        assert not table_import.party_account_heading(heading), heading
        assert party_text.read(heading, C, "out") is party_text.read(heading, C, "in") is None, heading


@pytest.mark.parametrize("heading", [
    "户口号", "户口号码", "户头号", "户头", "交易伙伴户口号", "彼方户头号", "保证人户号", "过渡户号", "ACNO", "A/C No.", "OPP_ACNO",
    "XPTY_ACC_NUM", "FAR_SIDE_AC_NUMBER", "手续费账号", "手续费账户", "手续费户口号", "Fee Account", "A/C", "Opp A/C", "A/C#", "A/C Number", "客户A/C", "Opp_A/C",
    "对方手续费账号", "收付户号", "收付单位户号", "收付人户号"])
def test_an_account_heading_in_other_words_keeps_the_step_open_and_no_rule_takes_it(monkeypatch, heading):
    from app import table_import
    from app.services.decisions import trace_route
    monkeypatch.setattr(trace_route, "_may_be_party", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(trace_route.tracing, "text_refused", lambda *_args: False)

    def named(heading, value, incoming):
        cell = {"present": True, "kind": "text", "value": value, "fields": []}
        return trace_route._written_party(1, {"id": 1}, [{"value": heading}], [cell], lambda: {A}, source_row=2, incoming=incoming)

    for value in (C, "6222 0000 3000 0003", "6222****0003"):
        assert _reads(value, heading=heading) == "peer_in_unread_column", value
        assert named(heading, value, True) is named(heading, value, False) is None
    assert named("对方账号", C, False)[0][0] == C  # What a rule does read.
    cell = {"present": True, "kind": "text", "value": "货款，收款账号：" + C, "fields": []}
    for incoming in (True, False):  # Nor is a question asked about it.
        assert trace_route._named_party(1, {"id": 1}, [{"value": heading}], [cell], lambda: {A}, source_row=2, incoming=incoming) is None
    for value in ("", "转账", "无", A):  # Nothing, words, or our own number.
        assert _reads(value, heading=heading) is None, value
    assert not table_import.party_account_heading(heading)


@pytest.mark.parametrize("heading", ["Payee A/C Balance", "Payee A/C No Currency", "Payer A/C Date", "Counterparty A/C Amount"])
def test_the_spelling_of_an_account_hides_no_party(heading):
    from app.services.decisions import trace_route
    assert _reads(C, heading=heading) == "peer_in_unread_column"
    assert trace_route._party_digits(heading) == trace_route._party_digits(heading, others=False) == 0


@pytest.mark.parametrize("heading", ["手续费", "手续费金额", "Fee", "客户号", "用户号", "户口所在地", "户口簿号", "户头余额", "户头支出", "户头开户行行号",
                                     "手续费账户支出", "FAC_NO", "LAC", "本方户口号", "本方手续费账号", "Own A/C",
                                     "我行户头", "户口号（查询条件）", "MAC No", "Transaction No"])
def test_a_heading_near_an_account_in_other_words_still_names_none(heading):
    assert _reads(C, heading=heading) is None


def test_every_heading_the_import_knows_the_other_end_by_is_read_in_a_second_column_too():
    from app import table_import
    from app.services.decisions import counterparty_numbers, trace_route
    for field in counterparty_numbers.OTHER_END:
        for heading in table_import._ALIASES.get(field, ()):
            assert trace_route._party_digits(heading) == 0, heading


@pytest.mark.parametrize("heading", [
    "Beneficiary Account", "Counterparty Card", "Payee Full Name", "Counterparty Name / Remark", "收（付）款人名称", "對方賬號", "對方帳號",
    "对 方 账 号", "收 款 人 名 称", "对方\n账号", "入账方名称", "收票人", "转账对象", "汇入行", "贷方账号", "交易对象",
    "受款人戶名", "轉出戶名", "借方单位名称", "贷方开户行", "借方客户名称", "相对户名", "来款单位", "对应户名", "来往户名", "转账户名", "对 方 户 名/备 注", "对 方 账 号/日 期",
    "Payor Name", "Receiver Name", "Opponent Name", "Other Party Name", "Transferee Name", "Creditor Name"])
def test_the_party_is_known_by_name_however_the_heading_spells_it(heading):
    assert _reads("丙", heading=heading) == "peer_in_unread_column"


@pytest.mark.parametrize("heading", ["账（卡）号", "账卡号", "Account Number", "转账卡号", "付款渠道", "付款结果", "Merchant City", "转入转出", "收款/付款方式"])
def test_a_heading_of_an_account_or_a_kind_takes_a_number(heading):
    assert _reads(C, heading=heading) == "peer_in_unread_column" and _reads("转账", heading=heading) is None


def test_a_free_text_column_asks_for_the_party_only_by_its_heading():
    assert _reads(C, fields=["remarks"], heading="备注【对方账号】") == "peer_in_unread_column"
    assert _reads("付丙 " + C, fields=["remarks"], heading="备注") is None


@pytest.mark.parametrize("value,where", [
    ("丙", {"fields": ["counter_name"]}), ("甲" + A, {"fields": ["counter_name"]}),
    ("中国工商银行北京分行", {"fields": ["counter_bank"]}), ("102100099996", {"fields": ["counter_bank"]}),
    ("转账 " + C, {"fields": ["summary"]}), ("付丙 " + C, {"heading": "收款备注"}), ("付丙 " + C, {"heading": "摘要/用途"}),
    ("个人", {"heading": "对方类型"}), ("转账", {"heading": "付款方式"}), ("贷", {"heading": "交易方向"}),
    ("转账", {"heading": "收款/付款方式"}), ("转出", {"heading": "转入/转出标志"}), ("20.01", {"heading": "收款/付款金额"}),
    ("2026-05-01 10:00:00", {"heading": "收款时间"}), ("2026-05-01 10:00:00", {"heading": "入账日"}), ("20260501", {"heading": "起息日"}),
    ("12,345,678.90", {"heading": "税费"}), ("10.0.10.12", {"heading": "登录地"}), ("00-1B-44-11-3A-07", {"heading": "网卡"}),
    ("202605010000123456", {"heading": "凭证号"}), ("8800123456", {"heading": "客户号"}), ("0001", {"heading": "子账户序号"}),
    ("202605010000123456", {"heading": "参考号"}), ("202605010000123456", {"heading": "商户订单号"}),
    ("202605010000123456", {"heading": "汇款流水号"}), ("20260501 10:00:00", {"heading": "交易时点"}),
    ("2026-05-01", {"heading": "付款日"}), ("1000000000", {"heading": "可用额度"}), ("20.01", {"heading": "转出额"}),
    ("网银", {"heading": "交易渠道", "fields": ["channel"]}), ("转账0102", {"heading": "交易类型", "fields": ["channel"]}),
    ("1001", {"heading": "账户类型"}), ("TX1002", {"heading": "交易代码"}), ("102100099996", {"heading": "开户行号"}),
    (A, {"heading": "收款账号"}), (A, {"heading": "待核列"}), ("无", {"heading": "对方账号"})])
def test_what_names_no_account_is_no_party(value, where):
    assert _reads(value, **where) is None


@pytest.mark.parametrize("day,payer,name,open_", [
    ("2026-05-03", "", "", True), ("2026-04-29", "", "", True), ("2026-05-05", "", "", False),
    # Another number is somebody else's only beside another holder: it may be A's own card.
    ("2026-05-03", C, "丙", False), ("2026-05-03", C, "甲", True), ("2026-05-03", C, "", True)])
def test_a_same_amount_receipt_elsewhere_may_be_the_other_side(client, make_case, local, day, payer, name, open_):
    cid, ids, _ = _case(client, make_case, _unnamed())
    anchor = ids[B, A, "100.03"]
    _, drawn = _ends(ids, anchor)
    trace(client, cid, anchor)
    assert _drawn(client, cid) == drawn
    local()
    raw = statement(E, (day + " 10:00:00", "PAYER", "进", "20.01"), (day + " 11:00:00", B, "进", "7.00"))
    other = imported(client, cid, raw.replace(b",PAYER,,", f",{payer},{name},".encode()), "other.csv")["result"]
    # The canvas and the card answer alike as soon as the ledger comes, and again once it goes.
    step = _step(client, cid, anchor)
    assert step["status"] == ("pending" if open_ else "proven")
    assert _drawn(client, cid) == ({int(anchor)} if open_ else drawn) and bool(graph(client, cid)["trace_pending"]) == open_
    if open_:
        assert "另一账本" in step["proof"]["sentence"]
        assert trace(client, cid, anchor)["picked_ids"] == []
        assert [row["reason"] for row in _attempt(client, cid, anchor)] == ["peer_record_elsewhere"]
    _withdraw(client, cid, other)
    assert _drawn(client, cid) == drawn and _step(client, cid, anchor)["status"] == "proven"


@pytest.mark.parametrize("name,holder,before,after", [("丙", "甲", "proven", "pending"), ("", "丙", "pending", "proven")])
@pytest.mark.parametrize("card", [None, "6222000055550003"], ids=["account", "card"])
def test_the_holder_told_by_the_numbers_own_ledger_decides_the_step_again(client, make_case, card, name, holder, before, after):
    cid, ids, _ = _case(client, make_case, _unnamed())
    anchor = ids[B, A, "100.03"]
    _, drawn = _ends(ids, anchor)
    trace(client, cid, anchor)
    canvas = {"proven": drawn, "pending": {int(anchor)}}
    raw = statement(E, ("2026-05-03 10:00:00", "PAYER", "进", "20.01"), ("2026-05-03 11:00:00", B, "进", "7.00"))
    imported(client, cid, raw.replace(b",PAYER,,", f",{card or C},{name},".encode()), "other.csv")
    assert _step(client, cid, anchor)["status"] == before and _drawn(client, cid) == canvas[before]
    # Neither its amounts nor its days are near the step's.
    raw = statement(C, ("2026-01-05 10:00:00", B, "进", "55.00"), ("2026-01-06 11:00:00", B, "进", "56.00"))
    lines = raw.decode().replace("丙", holder).splitlines()
    raw = "\n".join([lines[0] + ",本方卡号", *(f"{line},{card or ''}" for line in lines[1:])]) + "\n"
    last = imported(client, cid, raw.encode(), "holder.csv")["result"]
    assert _step(client, cid, anchor)["status"] == after and _drawn(client, cid) == canvas[after]
    _withdraw(client, cid, last)
    assert _step(client, cid, anchor)["status"] == before and _drawn(client, cid) == canvas[before]


def test_the_holder_told_by_a_move_inside_the_number_decides_the_step_again(client, make_case):
    """The row says who holds C and no more: neither end nor way of it is another account's."""
    cid, ids, _ = _case(client, make_case, _unnamed())
    anchor = ids[B, A, "100.03"]
    _, drawn = _ends(ids, anchor)
    trace(client, cid, anchor)
    raw = statement(E, ("2026-05-03 10:00:00", "PAYER", "进", "20.01"), ("2026-05-03 11:00:00", B, "进", "7.00"))
    imported(client, cid, raw.replace(b",PAYER,,", f",{C},丙,".encode()), "other.csv")
    assert _step(client, cid, anchor)["status"] == "proven" and _drawn(client, cid) == drawn
    last = imported(client, cid, ("交易时间,付款账号,付款户名,收款账号,收款户名,交易金额,币种\n"
                                  f"2026-01-05 10:00:00,{C},甲,{C},甲,55.00,CNY\n").encode(), "holder.csv")["result"]
    assert _step(client, cid, anchor)["status"] == "pending" and _drawn(client, cid) == {int(anchor)}
    _withdraw(client, cid, last)
    assert _step(client, cid, anchor)["status"] == "proven" and _drawn(client, cid) == drawn


def test_a_copy_that_writes_the_party_opens_the_step(client, make_case):
    cid, ids, _ = _case(client, make_case, _unnamed())
    anchor = ids[B, A, "100.03"]
    _, drawn = _ends(ids, anchor)
    trace(client, cid, anchor)
    copy = imported(client, cid, _unnamed(extra=("交易对象", "丙")), "copy.csv")["result"]
    assert _step(client, cid, anchor)["status"] == "pending" and _drawn(client, cid) == {int(anchor)}
    _withdraw(client, cid, copy)
    assert _step(client, cid, anchor)["status"] == "proven" and _drawn(client, cid) == drawn


def test_an_unrelated_ledger_decides_no_unnamed_step_again(client, make_case, monkeypatch):
    from app.services import tracing
    cid, ids, _ = _case(client, make_case, _unnamed())
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    decided, decide = [], tracing.decide
    monkeypatch.setattr(tracing, "decide", lambda *a, **k: decided.append(a) or decide(*a, **k))
    imported(client, cid, statement(E, ("2026-05-01 10:00:00", D, "进", "9.00")), "other.csv")
    assert not decided and _step(client, cid, anchor)["status"] == "proven"


def test_a_receipt_paired_with_another_payment_is_not_the_other_side(client, make_case):
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"), (OUT[0], C, "出", "20.01"), (OUT[1], D, "出", "30.02"),
                 ("2026-05-02 09:00:00", B, "进", "5.00"), ("2026-05-02 10:00:00", E, "出", "20.01"))
    cid, ids, _ = _case(client, make_case, raw.replace(b"," + C.encode() + b",", b",,"))
    imported(client, cid, statement(E, ("2026-05-02 10:00:01", A, "进", "20.01")), "other.csv")
    anchor, out = ids[B, A, "100.03"], [ids[A, "", "20.01"], ids[A, D, "30.02"]]
    # Until the two books' records are read as one payment, the receipt could belong to the unnamed debit.
    assert trace(client, cid, anchor)["picked_ids"] == []
    pair = [row["id"] for row in db.q_raw(
        "select id from effective_flows where case_id=? and payer_account=? and payee_account=?", [cid, A, E])]
    client.post("/api/track", json={"case_id": cid, "flow_ids": pair}).raise_for_status()
    value = graph(client, cid)
    [group] = value["mirror_pending"]
    client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": "same",
        "analysis_revision": value["analysis_revision"]}).raise_for_status()
    assert trace(client, cid, anchor)["picked_ids"] == out


# ---------------- mixed money: the bounds are the answer ----------------

@pytest.mark.parametrize("written,open_", [({}, None), ({"name": "丙"}, None), ({"extra": ("交易对象", "丙")}, "peer_in_unread_column")])
def test_bounded_shares_leave_a_dot_only_while_a_party_is_open(client, make_case, local, written, open_):
    """10.00 before the credit: what is certain of 100.03 is 40.03 of the 50.03 paid out."""
    cid, ids, _ = _case(client, make_case, _unnamed(opening=900, **written))
    anchor = ids[B, A, "100.03"]
    runtime = local()
    assert trace(client, cid, anchor, x=1)["picked_ids"] == []
    step = _step(client, cid, anchor)
    assert step["status"] == "pending" and (step["proof"]["lower"], step["proof"]["upper"]) == ("40.03", "50.03")
    assert _drawn(client, cid) == {int(anchor)} and bool(graph(client, cid)["trace_pending"]) == bool(open_)
    assert (step.get("route_result"), bool(step.get("conditional_range"))) == ((None, True) if open_ else ("range", False))
    assert ("尚待识别" in step["proof"]["sentence"]) == bool(open_) != ("原件未写对方账号" in step["proof"]["sentence"])
    assert [row["reason"] for row in _attempt(client, cid, anchor)] == ([open_] if open_ else []) and not runtime.seen


def test_a_possible_other_side_puts_the_dot_back_on_a_bounded_step(client, make_case):
    cid, ids, _ = _case(client, make_case, _unnamed(opening=900))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    assert not graph(client, cid)["trace_pending"]
    raw = statement(E, ("2026-05-03 10:00:00", "PAYER", "进", "20.01"), ("2026-05-03 11:00:00", B, "进", "7.00"))
    other = imported(client, cid, raw.replace(b",PAYER,,", b",,,"), "other.csv")["result"]
    assert graph(client, cid)["trace_pending"] and "另一账本" in _step(client, cid, anchor)["proof"]["sentence"]
    _withdraw(client, cid, other)
    assert not graph(client, cid)["trace_pending"] and _step(client, cid, anchor)["route_result"] == "range"


def _unnamed_like_receipt(client, cid):
    raw = statement(E, ("2026-05-03 10:00:00", "PAYER", "进", "20.01"), ("2026-05-03 11:00:00", B, "进", "7.00"))
    return imported(client, cid, raw.replace(b",PAYER,,", b",,,"), "other.csv")["result"]


@pytest.mark.parametrize("back", ["track", "undo"])
def test_a_bounded_step_opened_while_off_the_canvas_comes_back_with_its_dot(client, make_case, back):
    cid, ids, _ = _case(client, make_case, _unnamed(opening=900))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)

    def put(before, after):
        client.put("/api/track/state", json={"case_id": cid, "canvas_id": 0, "expected_ids": before, "desired_ids": after}).raise_for_status()

    put([int(anchor)], [])
    other = _unnamed_like_receipt(client, cid)
    if back == "undo":
        put([], [int(anchor)])
    else:
        client.post("/api/track", json={"case_id": cid, "flow_ids": [anchor]}).raise_for_status()
    for cold in (False, True):
        if cold:
            _reopen()
        assert "另一账本" in _step(client, cid, anchor)["proof"]["sentence"] and graph(client, cid)["trace_pending"]
    _withdraw(client, cid, other)
    assert not graph(client, cid)["trace_pending"] and _step(client, cid, anchor)["route_result"] == "range"


@pytest.mark.parametrize("opening", [900, -100], ids=["bounded", "settled"])
@pytest.mark.parametrize("payer", [A, "6222000000000088"], ids=["own ledger", "ledgers of others"])
def test_records_judged_one_or_apart_decide_the_step_again(client, make_case, monkeypatch, payer, opening):
    """The receipt of 20.01 may be who the unnamed debit paid, until it is judged one with a payment of its own."""
    from app.services import tracing
    monkeypatch.setitem(NAMES, payer, NAMES[A])     # another account of the same holder may be this one's card
    rows = [("2026-05-01 09:00:00", B, "进", "100.03"), (OUT[0], C, "出", "20.01"), (OUT[1], D, "出", "30.02"),
            ("2026-05-02 09:00:00", B, "进", "5.00")]
    payment = [("2026-05-02 10:00:00", E, "出", "20.01")]
    raw = ledger(opening, *rows, *(payment if payer == A else ()))
    cid, ids, _ = _case(client, make_case, raw.replace(b"," + C.encode() + b",", b",,"))
    if payer != A:
        imported(client, cid, statement(payer, *payment), "payer.csv")
    imported(client, cid, statement(E, ("2026-05-02 10:00:01", payer, "进", "20.01")), "other.csv")
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    pair = [row["id"] for row in db.q_raw(
        "select id from effective_flows where case_id=? and payer_account=? and payee_account=?", [cid, payer, E])]
    client.post("/api/track", json={"case_id": cid, "flow_ids": pair}).raise_for_status()
    [group] = graph(client, cid)["mirror_pending"]

    def state():
        dots = [dot["reason"] for dot in graph(client, cid)["trace_pending"] if dot["anchor_id"] == str(anchor)]
        return dots, _step(client, cid, anchor).get("route_result"), db.q_raw(
            "select drawn_ids from trace_requests where case_id=? and anchor_id=?", [cid, int(anchor)])

    former = state()
    assert former[0] and former[1] is None
    for verdict, open_ in (("same", False), ("separate", True)):
        value = graph(client, cid)
        client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
            "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": verdict,
            "analysis_revision": value["analysis_revision"]}).raise_for_status()
        found = state()
        assert not graph(client, cid)["trace_stale"]
        assert found == former if open_ else (found[:2] == ([], "range" if opening > 0 else "destination"))
        tracing.mark_stale(cid)
        assert tracing.refresh(cid) and state() == found


def test_a_debit_taken_off_the_canvas_does_not_bear_on_the_bounds(client, make_case):
    cid, ids, _ = _case(client, make_case, _unnamed(opening=900))
    anchor, paid = ids[B, A, "100.03"], ids[A, D, "30.02"]
    client.post("/api/track", json={"case_id": cid, "flow_ids": [paid]}).raise_for_status()
    client.put("/api/track/state", json={"case_id": cid, "canvas_id": 0, "expected_ids": [int(paid)], "desired_ids": []}).raise_for_status()
    detail = trace(client, cid, anchor)
    assert (detail["reason"], detail["picked_ids"], "dot" in detail) == ("range", [], False)
    assert not graph(client, cid)["trace_pending"] and _drawn(client, cid) == {int(anchor)}


def _kept(client, cid, anchor):
    """What the canvas keeps of the step: its dot, and what stands beside the anchor."""
    return [dot["reason"] for dot in graph(client, cid)["trace_pending"]], _drawn(client, cid) - {int(anchor)}


@pytest.mark.parametrize("opening,change,back", [
    (900, "other", "mark"), (-100, "other", "mark"), (900, "own", "mark"), (-100, "other", "import"), (900, "refreshed", "mark")])
def test_an_account_main_again_catches_up_with_what_came_meanwhile(client, make_case, opening, change, back):
    from app.services import tracing
    cid, ids, _ = _case(client, make_case, _unnamed(opening=opening))
    anchor = ids[B, A, "100.03"]
    if change == "refreshed":
        _unnamed_like_receipt(client, cid)
    trace(client, cid, anchor)
    assert _kept(client, cid, anchor)[0] == (["no_exact_amount"] if change == "refreshed" else [])
    client.request("DELETE", "/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    if change == "other":
        _unnamed_like_receipt(client, cid)
    elif change == "own":
        imported(client, cid, statement(A, ("2026-05-01 10:30:00", E, "出", "2.00")), "more.csv")
    else:
        tracing.mark_stale(cid)
        assert tracing.refresh(cid)
    if back == "mark":
        client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    else:
        imported(client, cid, statement(A, ("2026-09-01 10:30:00", E, "进", "2.00")), "later.csv", mark_own=True)
    found = _kept(client, cid, anchor)
    assert found == (["no_exact_amount"], set()) and not graph(client, cid)["trace_stale"]
    tracing.mark_stale(cid)
    assert tracing.refresh(cid) and _kept(client, cid, anchor) == found


def _sealed(opening):
    """``_unnamed`` with a payment before it, and a receipt and a payment after: no window of the step has an open end."""
    head, first, *step = _unnamed(opening=opening).decode().splitlines(keepends=True)
    before, *after = [line for line in ledger(opening, ("2026-04-30 10:00:00", E, "出", "1.00"), ("2026-05-03 09:00:00", B, "进", "5.00"),
                                              ("2026-05-03 10:00:00", D, "出", "1.50")).decode().splitlines(keepends=True)[2:]]
    lines, balance = [head, first, before, *step, *after], opening
    for number, line in enumerate(lines[1:], 1):
        cells = line.split(",")
        balance += (1 if cells[5] == "进" else -1) * int(cells[6].replace(".", ""))
        lines[number] = ",".join([*cells[:8], f"{balance // 100}.{balance % 100:02d}", cells[9]])
    return "".join(lines).encode()


FAR = ("2026-09-01 10:30:00", E, "进", "2.00")


@pytest.mark.parametrize("opening,limit", [(1000, 10), (0, 10), (1000, 0)], ids=["bounded", "drawn", "past the limit"])
def test_a_record_of_the_account_far_from_the_step_decides_it_again(client, make_case, monkeypatch, opening, limit):
    """The shares rest on the account's whole ledger. A record months later in a file that states a time zone nobody
    reads leaves no order of its files known: the step says so at once, or once the refresh it is left to is done."""
    from app.services import tracing
    cid, ids, _ = _case(client, make_case, _sealed(opening))
    anchor = ids[B, A, "100.03"]
    paid = set(map(int, trace(client, cid, anchor)["picked_ids"]))
    before = _kept(client, cid, anchor)
    assert before == ([], paid) and len(paid) == (0 if opening else 2)
    monkeypatch.setattr(tracing, "BATCH_STEP_LIMIT", limit)
    with monkeypatch.context() as patched:
        if not limit:
            patched.setattr(tracing, "refresh_later", lambda case_id: None)
        far = "".join(f"{line},{zone}\n" for line, zone in zip(statement(A, FAR).decode().splitlines(), ("时区", "+08:00"), strict=True))
        later = imported(client, cid, far.encode(), "later.csv")["result"]
        assert graph(client, cid)["trace_stale"] == (not limit)
        assert _kept(client, cid, anchor) == (before if not limit else (["order_unknown"], set()))
    assert tracing.refresh(cid) and _kept(client, cid, anchor) == (["order_unknown"], set())
    _withdraw(client, cid, later)
    assert tracing.refresh(cid) and _kept(client, cid, anchor) == before


def _by_card(client, cid, *, back=False):
    """A payment that names its card alone may be of any account. ``back``: the card receives it again a minute later."""
    from test_folder_evidence import accepted, table, transaction
    rows = [{"交易时间": "2026-05-01 10:30:30", "交易余额": "7.00", "交易流水号": "SYN-CARD1"},
            {"交易时间": "2026-05-01 10:31:30", "交易余额": "57.00", "交易流水号": "SYN-CARD2", "收付标志": "进"}][:1 + back]
    accepted(client, cid, [("flows.csv", table("transaction", [
        transaction(**{"交易账号": "", "交易金额": "50.00", **row}) for row in rows]))])
    assert [row["state"] for row in db.q_raw("select state from resolved_endpoints where case_id=? and role='self' and state<>'resolved'",
                                             [cid])] == ["card_only"] * len(rows)


def _undone(client, cid):
    """Of another account, months later: a payment and the row that states its reversal, neither entered."""
    lines = statement(D, ("2026-04-01 09:00:00", E, "进", "9.00"), ("2026-09-01 10:00:00", E, "出", "20.01"),
                      ("2026-09-01 10:30:00", E, "出", "-20.01")).decode().splitlines()
    lines[-1] = lines[-1].replace("转账", "冲正")
    imported(client, cid, "".join(f"{line},{value}\n" for line, value in zip(lines, ("余额", "109.00", "88.99", "109.00"))).encode(), "undone.csv")
    assert db.q_raw("select count(*) n from import_records where case_id=? and reason_code='reversal_pair'", [cid])[0]["n"] == 2


_LATER = {"the account's": lambda client, cid: imported(client, cid, statement(A, FAR), "later.csv"), "a card's": _by_card,
          "not entered": lambda client, cid: imported(client, cid, _waiting((FAR[0], "2.00", "CNY")), "waiting.csv"),
          "the account's, not entered, of no time": lambda client, cid: imported(client, cid, statement(
              A, FAR, ("", E, "出", "7.00")), "untimed.csv"), "undone": _undone}


@pytest.mark.parametrize("limit", [10, 0], ids=["at once", "past the limit"])
@pytest.mark.parametrize("later", _LATER.values(), ids=_LATER)
def test_a_far_record_leaves_what_a_package_brought_as_the_refresh_does(client, make_case, monkeypatch, limit, later):
    from app.services import tracing
    cid, ids, _ = _case(client, make_case, _sealed(0))
    trace(client, cid, ids[B, A, "100.03"])
    other = restored_from(client, cid)
    anchor = rows_by(client, other)[B, A, "100.03"]
    brought = _kept(client, other, anchor)
    assert brought[0] == ["no_exact_amount"] and len(brought[1]) == 2
    monkeypatch.setattr(tracing, "BATCH_STEP_LIMIT", limit)
    later(client, other)
    assert _kept(client, other, anchor) == brought
    tracing.mark_stale(other)
    assert tracing.refresh(other) and _kept(client, other, anchor) == brought
    [batch] = db.q_raw("select max(batch_id) id from import_source_operations where case_id=?", [other])
    client.delete(f"/api/batches/{batch['id']}", params={"case_id": other}).raise_for_status()
    assert _kept(client, other, anchor) == brought


def _missing(raw, units):
    """``_sealed`` without a payment of so much between its two payments: from the second on each balance is lower."""
    lines = raw.decode().splitlines(keepends=True)
    for number, line in enumerate(lines[5:], 5):
        cells = line.split(",")
        cells[8] = f"{float(cells[8]) - units:.2f}"
        lines[number] = ",".join(cells)
    return "".join(lines).encode()


@pytest.mark.parametrize("opening", [1000, 0], ids=["bounded", "drawn"])
def test_a_record_of_no_settled_account_leaves_a_step_whose_balances_close(client, make_case, opening):
    """A holds 90.02 (80.02) before the 50.00 paid by an unknown card at 10:30:30 and, after its own 30.02 at 11:00:00,
    60.00 (50.00): nothing else left it between. Of the 50.03 A paid, at most the 10.00 (0.00) held before the credit of
    100.03 can come from elsewhere. So 40.03 to 50.03 (all of it) is of the credit, with that payment as without it."""
    from app.services import tracing
    cid, ids, _ = _case(client, make_case, _sealed(opening))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    before = _kept(client, cid, anchor)
    _by_card(client, cid)
    assert _kept(client, cid, anchor) == before and before[0] == [] and not graph(client, cid)["trace_stale"]
    proof = _step(client, cid, anchor)["proof"]
    assert (proof["lower"], proof["upper"]) == (("40.03", "50.03") if opening else ("50.03", "50.03"))
    tracing.mark_stale(cid)
    assert tracing.refresh(cid) and _kept(client, cid, anchor) == before


def test_a_payment_the_balances_miss_leaves_no_bounds_with_or_without_a_record_that_may_be_it(client, make_case):
    """A's balances fall by 50.00 more than its payments between 10:00 and 11:00, and an unknown card paid just that."""
    cid, ids, _ = _case(client, make_case, _missing(_sealed(1000), 50))
    trace(client, cid, ids[B, A, "100.03"])
    day = cid, A, "CNY", datetime(2026, 5, 1), datetime(2026, 5, 1, 23)
    assert _kept(client, cid, ids[B, A, "100.03"]) == (["no_exact_amount"], set()) and principal_ledger.read(*day)["reasons"] == []
    _by_card(client, cid)
    assert _kept(client, cid, ids[B, A, "100.03"]) == (["no_exact_amount"], set())
    assert principal_ledger.read(*day)["reasons"] == ["account_ledger_identity_unknown"]


@pytest.mark.parametrize("opening", [1000, 0], ids=["bounded", "drawn"])
def test_a_record_of_no_settled_account_decides_the_step_again(client, make_case, opening):
    """The card pays 50.00 and receives it a minute later: had A made both, its balances would not show it, and the
    50.00 that came back could pay all of the 30.02."""
    from app.services import tracing
    cid, ids, _ = _case(client, make_case, _sealed(opening))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor)
    before = _kept(client, cid, anchor)
    assert before[0] == [] and len(before[1]) == (0 if opening else 2)
    _by_card(client, cid, back=True)
    found = _kept(client, cid, anchor)
    assert found == (["no_exact_amount"], set()) and not graph(client, cid)["trace_stale"]
    tracing.mark_stale(cid)
    assert tracing.refresh(cid) and _kept(client, cid, anchor) == found
    [batch] = db.q_raw("select batch_id from flows where case_id=? and trade_no='SYN-CARD1'", [cid])
    client.delete(f"/api/batches/{batch['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _kept(client, cid, anchor) == before


def test_the_user_may_still_answer_a_bounded_step(client, make_case):
    cid, ids, _ = _case(client, make_case, _unnamed(opening=900))
    anchor, paid = ids[B, A, "100.03"], ids[A, D, "30.02"]
    trace(client, cid, anchor)
    judge(client, cid, anchor, paid)
    assert _step(client, cid, anchor)["status"] == "judged" and _kept(client, cid, anchor) == ([], {int(paid)})
    _unnamed_like_receipt(client, cid)
    assert _step(client, cid, anchor)["status"] == "judged" and _kept(client, cid, anchor) == ([], {int(paid)})


def test_a_package_brings_the_question_of_a_bounded_step(client, make_case):
    """It holds no originals to read the bounds from again."""
    from app.services import tracing
    cid, ids, _ = _case(client, make_case, _unnamed(opening=900))
    trace(client, cid, ids[B, A, "100.03"])
    assert not graph(client, cid)["trace_pending"]
    other = restored_from(client, cid)
    anchor = rows_by(client, other)[B, A, "100.03"]
    for again in (False, True):
        if again:
            tracing.mark_stale(other)
            assert tracing.refresh(other)
        assert _kept(client, other, anchor) == (["no_exact_amount"], set())
