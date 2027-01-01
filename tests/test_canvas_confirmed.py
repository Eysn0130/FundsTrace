"""An answer of the canvas states of a sum what is certain and what is open, the same as every screen.

A payment two books write in unlike amounts counts by its receipts; what they leave stays beside a sum of what one
party was paid. All synthetic."""
from decimal import Decimal
import re

import pytest

from app import account_identity, analysis_snapshot, confirmed_totals, mirror_pairs
from app.services import canvas_flows, case_database
from test_agent_file_rows import export
from test_canvas_query import binding, desktop, register as grant, send  # noqa: F401
from test_cross_source_support import cold_reopen, register
from test_confirmed_totals import HOLDER, PAYER as A, asked  # noqa: F401
from test_mirror_unequal import ASKED, NAMES, PAYEE, PAYER, questions
from test_mirror_unequal_answers import answer


def ask(case, **target):
    snap = case_database.snapshot(int(case))
    try:
        return canvas_flows.Flows(canvas_flows.Facts(), print).read(snap, target)
    finally:
        case_database.release(int(case))


def first(text):
    return text.split("\n\n")[1]


def office(client, desktop, case, **target):
    scope = {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}
    key = grant(desktop, binding(client, scope))
    try:
        return export(desktop, key, conditions=target)
    finally:
        send(desktop, {"method": "revoke", "grant": key})


def reopen(database, case):
    assert account_identity.wait_idle(120)
    case_database.release(case)
    cold_reopen(database)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(case) is None


def test_an_answer_states_what_is_certain_and_what_is_open_as_the_screens_do(client, asked):  # noqa: F811
    said = ask(asked, payer=A)
    split = client.get("/api/account-registry/profile", params={"case_id": asked, "account": A}).json()["out_certainty"]
    assert [(one["cnt"], one["amount_totals"][0]["amount"]) for one in (split["confirmed"], split["open"])] == [(4, "4600.00"), (4, "4600.00")]
    assert first(said).endswith("共 8 笔，合计 CNY 9,200.00。其中 4 组待核，暂按原样分别计。已确认 4 笔 CNY 4,600.00，待认定 4 笔 CNY 4,600.00。")
    # What came in and what went out are not one sum: only the open part of the whole is told.
    whole = client.get(f"/api/v1/cases/{asked}/stats").json()["certainty"]["open"]
    assert (whole["cnt"], whole["amount_totals"][0]["amount"]) == (6, "20600.00")
    assert first(ask(asked)).endswith("待认定 6 笔 CNY 20,600.00，其余已确认。")
    # Its possible second record stands under another account: of this sum nothing can fall away.
    assert "待认定" not in ask(asked, payee=HOLDER) and "待核" not in ask(asked, payee=HOLDER)


@pytest.mark.parametrize("state", ["pending", "failed"])
def test_nothing_is_called_certain_before_the_books_are_compared(asked, monkeypatch, state):  # noqa: F811
    monkeypatch.setattr(confirmed_totals, "state", lambda case: state)
    said = ask(asked, payer=A)
    assert "各份流水的比对未完成，这里的笔数和合计尚未确认。" in said and "已确认" not in said and "共 8 笔" in said


LEFT = "在收款方账上没有对应的收款"
CARD = "6222000191000017"


def receipt_books(client, make_case, form, delivery):
    books = ASKED[form][1]
    if delivery == "archive":
        case, [question] = questions(client, make_case, *books)
        return case, question, (PAYEE, NAMES[PAYEE])
    # The payer gives the card. The receiving ledger names both its own account and the card.
    case = make_case("Synthetic card and account")
    (_, debit), (_, credit) = books
    debit = debit.replace(f",{PAYEE},", f",{CARD},")
    credit = credit.replace("本方账号,", "本方账号,本方卡号,").replace(f",{PAYEE},", f",{PAYEE},{CARD},")
    files = [("payer.csv", debit.encode()), ("receipt.csv", credit.encode())]
    if delivery == "receipt first":
        files.reverse()
    sources = [register(client, case, file) for file in files]
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(case) is None
    ids = [row["flow_id"] for source in sources for row in source["rows"].values() if row["flow_id"]]
    [group] = mirror_pairs.groups_for_rows(case, ids)
    assert (int(group["payer_ids"][0]) < int(group["payee_ids"][0])) == (delivery == "payer first")
    return case, {"key": group["group_key"], "ids": group["member_ids"]}, (PAYEE, NAMES[PAYEE], CARD)


@pytest.mark.parametrize("delivery", ["archive", "payer first", "receipt first"])
@pytest.mark.parametrize("form, gross, receipt, debit, left", [
    ("fee in its own column", "2,005.00", "1,000.00", "1,005.00", "CNY 5.00，"),
    ("one part of two is held", "2,884.30", "721.07", "2,163.23", "CNY 1,442.16（1 笔），")], ids=["fee", "partial"])
def test_a_sum_paid_to_someone_holds_what_reached_them(client, make_case, desktop, database, form, gross, receipt, debit, left, delivery):
    case, question, recipients = receipt_books(client, make_case, form, delivery)
    both = {"payer": PAYER, "payee": PAYEE}
    payer_only = {"payer": PAYER, "at_least": "700"}  # Leaves the two disputed records, no recipient filter.

    def read(**target):
        return canvas_flows.Flows(canvas_flows.Facts(), lambda _: None).read(case_database.snapshot(case), target)

    def check_open():
        split = f"其中 1 组待核，暂按原样分别计。已确认 1 笔 CNY {receipt}，待认定 1 笔 CNY {debit}。"
        for recipient in recipients:
            target = {"payer": PAYER, "payee": recipient}
            said = first(read(**target))
            result = office(client, desktop, case, **target)
            assert said.endswith(f"共 2 笔，合计 CNY {gross}。{split}") and split in result["notes"], (said, result)
            assert [row[-3:] for row in result["sums"]] == [["CNY", "2", gross.replace(",", "")]]
            assert sorted(row[6] for row in result["rows"]) == sorted(x.replace(",", "") for x in (receipt, debit))
        # The payer and recipient have different guaranteed amounts.
        assert first(read(**payer_only)).endswith(f"已确认 1 笔 CNY {debit}，待认定 1 笔 CNY {receipt}。")
        for recipient in (PAYEE, NAMES[PAYEE]):
            received = first(read(party=recipient, at_least="700"))
            assert f"收进中 CNY 已确认 1 笔 {receipt}，待认定 1 笔 {debit}" in received, received

    check_open()
    assert answer(client, case, question, "same").status_code == 200
    reopen(database, case)
    omitted = f"付款方账上多记的 {left}{LEFT}（手续费等差额，或另一部分款），没有计入。"
    for recipient in recipients:
        target = {"payer": PAYER, "payee": recipient}
        said = read(**target)
        assert first(said).endswith(f"共 1 笔，合计 CNY {receipt}。") and omitted in said and "待认定" not in said, said
        result = office(client, desktop, case, **target)
        assert [row[-3:] for row in result["sums"]] == [["CNY", "1", receipt.replace(",", "")]]
        assert omitted in result["notes"] and "冲突或待核" not in "".join(result["notes"]), result["notes"]
        assert any("明细逐笔相加与分组合计不同" in note and "合计按画布口径计" in note for note in result["notes"])
    for target in ({"payee": PAYEE}, {"party": PAYEE}):
        said = read(**target)
        assert omitted in said and "待认定" not in said, (target, said)
    # What was called certain before is what is counted now.
    assert first(ask(case, **both)).endswith(f"共 1 笔，合计 CNY {receipt}。")
    received = client.get("/api/account-registry/profile", params={"case_id": case, "account": PAYEE}).json()["in_amt"]
    assert f"，合计 CNY {Decimal(received):,.2f}，" in first(ask(case, payee=PAYEE))
    # The payer did pay it: it stands in what went out, beside no one more.
    out = client.get("/api/account-registry/profile", params={"case_id": case, "account": PAYER}).json()
    for target in ({"payer": PAYER}, {"party": PAYER}, {}):
        said = ask(case, **target)
        assert f"付款方账上多记的 {left}{LEFT}（手续费等差额，或另一部分款），计在付款方的付出里。" in said, (target, said)
        assert "| 7 个对方 |" in said or "| 14 个对方 |" in said, (target, said)
    said = ask(case, payer=PAYER, by="对方")
    paid = [Decimal(amount.replace(",", "")) for amount in re.findall(r"\| ([\d,.]+) \|$", said, re.M)]
    assert "| 收款方账上没有对应的部分 |" in said and len(paid) == 9 and "未写对方" not in said
    assert sum(paid) == Decimal(out["out_amt"]) and f"合计 CNY {sum(paid):,.2f}" in said, (out, said)
    out_count = 1 if form == "fee in its own column" else 2
    assert first(ask(case, **payer_only)) == (
        f"合成甲木 付出共 {out_count} 笔，合计 CNY {debit}，其中 1 笔 CNY {receipt} 是本方账户之间互转。")
    assert answer(client, case, question, "open").status_code == 200
    reopen(database, case)
    check_open()
    case_database.release(case)


def test_a_payment_written_in_two_currencies_is_one_in_each(client, make_case):
    case, [question] = questions(client, make_case, *ASKED["exchange, dollars to yuan"][1])
    both = {"payer": PAYER, "payee": PAYEE}
    sums = "合计 CNY 25,276.78（1 笔）、USD 3,499.00（1 笔）。"
    assert first(ask(case, **both)).endswith("共 2 笔，" + sums + "其中 1 组待核，暂按原样分别计。有 1 笔可能与另一币种的一笔是同一笔：这不影响各币种的金额，总笔数中 1 笔待认定。")
    assert answer(client, case, question, "same").status_code == 200
    said = ask(case, **both)
    assert first(said).endswith("共 1 笔，" + sums) and "其中 1 笔两边的账各写一种币种，是同一笔：每种币种各列一次，总笔数只计一次。" in said
    assert re.findall(r"\| (CNY|USD) \| (\d+) \| ([\d,.]+) \|$", said, re.M) == [("CNY", "1", "25,276.78"), ("USD", "1", "3,499.00")]
    for currency, amount in (("CNY", "25,276.78"), ("USD", "3,499.00")):
        alone = ask(case, **both, currency=currency)
        assert first(alone).endswith(f"共 1 笔，合计 {currency} {amount}。") and "是同一笔" not in alone


HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,交易状态\n"


def book(*rows):
    """One statement of 合成甲: (who, way, amount, status) on the days from 1 March 2026."""
    number = {"合成乙": "6222000000000026", "合成丙": "6222000000000034", "合成丁": "6222000000000042"}
    return (HEAD + "".join(f"2026-03-0{day} 10:00:00,6222000000000018,合成甲,{number[who]},{who},{way},{amount},CNY,{status}\n"
                           for day, (who, way, amount, status) in enumerate(rows, 1))).encode()


def opened(client, make_case, payload):
    case = make_case("Synthetic open questions")
    register(client, case, ("a.csv", payload))
    return case


def most(case):
    snap, facts = case_database.snapshot(int(case)), canvas_flows.Facts(question="谁收到的钱最多？")
    try:
        text = canvas_flows.Flows(facts, print).read(snap, {"by": "对方"})
        return text, "".join(facts.most.values())
    finally:
        case_database.release(int(case))


@pytest.mark.parametrize("rows, named", [
    # Of 160.00 only 60.00 is certain, and another got 90.00.
    ([("合成乙", "出", "100.00", "9"), ("合成乙", "出", "60.00", "成功"), ("合成丙", "出", "90.00", "成功")], None),
    # 5.00 changes nothing, and 100.00 in question of a third neither.
    ([("合成乙", "出", "5.00", "9"), ("合成乙", "出", "160.00", "成功"), ("合成丙", "出", "90.00", "成功"), ("合成丁", "出", "100.00", "9")], "合成乙，CNY 165.00"),
    # What waits for its direction may have gone to anybody.
    ([("合成乙", "", "1000.00", "成功"), ("合成乙", "出", "60.00", "成功"), ("合成丙", "出", "90.00", "成功")], None),
    ([("合成乙", "", "10.00", "成功"), ("合成乙", "出", "60.00", "成功"), ("合成丙", "出", "90.00", "成功")], "合成丙，CNY 90.00")])
def test_whoever_received_the_most_is_named_only_where_no_open_question_changes_it(client, make_case, monkeypatch, rows, named):
    case = opened(client, make_case, book(*rows))
    text, told = most(case)
    assert (f"收本方钱最多的：{named}" in text and f"最多的是 **{named}**" in told) if named else (
        "收本方钱最多的还不能确定（CNY）" in text and "不能确定谁收到最多" in told and "最多的是" not in told), (text, told)
    if not named and rows[0][3] == "9":  # Both figures, and what is certain of them.
        assert "收本方钱最多的还不能确定（CNY）：合成乙 合计 160.00（已确认 60.00），合成丙 合计 90.00" in text, text
        assert "合成乙 合计 CNY 160.00（已确认 60.00），合成丙 合计 CNY 90.00。" in told and "| 100.00 | （待认定） |" in ask(case, order="金额从大到小", limit=1)
    monkeypatch.setattr(confirmed_totals, "state", lambda case: "pending")
    text, told = most(case)
    assert "收本方钱最多的" not in text and "最多的是" not in told and "各份流水的比对未完成，不能确定谁收到最多" in told


def test_a_direction_in_question_is_open_in_the_sum_of_each_way(client, make_case):
    rows = [("进", "1000.00", "1000.00"), ("出", "100.00", "900.00"), ("出", "50.00", "950.00"), ("出", "30.00", "920.00"), ("出", "20.00", "900.00")]
    case = opened(client, make_case, ("交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,余额\n" + "".join(
        f"2026-03-0{day} 10:00:00,6222000000000018,6222000000000026,合成乙,{way},{amount},{balance}\n"
        for day, (way, amount, balance) in enumerate(rows, 1))).encode())
    out = client.get("/api/account-registry/profile", params={"case_id": case, "account": "6222000000000018"}).json()["out_certainty"]
    assert (out["confirmed"]["amount_totals"][0]["amount"], out["open"]["amount_totals"][0]["amount"]) == ("150.00", "50.00")
    for given in ({}, {"by": "月份"}):
        said = ask(case, **given)
        assert "付出合计 CNY 200.00（4 笔，已确认 3 笔 150.00，待认定 1 笔 50.00）；收入合计 CNY 1,000.00（1 笔）。" in said, said


def test_a_payment_that_waits_for_its_direction_stands_beside_every_sum_it_may_belong_to(client, make_case):
    case = opened(client, make_case, book(("合成乙", "", "1000.00", "成功"), ("合成乙", "出", "60.00", "成功"), ("合成丙", "出", "90.00", "成功")))
    assert client.get(f"/api/v1/cases/{case}/stats").json()["undecided_rows"] == [{"currency": "CNY", "count": 1, "amount": "1000.00"}]
    beside = "另有 1 笔 CNY 1,000.00 收付方向待定，没有计入"
    for given in ({}, {"payer": "本方"}, {"when": "3月1日到3月2日"}, {"at_least": "500"}, {"currency": "人民币"}):
        assert beside + "。" in ask(case, **given), given
    assert beside + "，也没有核对是否符合“收款方：合成乙”。" in ask(case, payee="合成乙")
    for given in ({"when": "3月2日到3月3日"}, {"at_most": "500"}, {"currency": "美元"}):
        assert "收付方向待定" not in ask(case, **given), given


def test_office_payment_count_stays_independent_of_pages_and_currencies(client, make_case, desktop, database, monkeypatch):
    from app.services import canvas_query
    from test_agent_file_rows import export as page
    cid, group, _ = receipt_books(client, make_case, "exchange, dollars to yuan", "archive")
    both = {"payer": PAYER, "payee": PAYEE}

    def check(expected):
        whole = office(client, desktop, cid, **both)
        assert whole["count"] == len(whole["rows"]) == 2
        assert whole["payment_count"] == expected
        assert sorted((row[5], row[6]) for row in whole["rows"]) == [("CNY", "25276.78"), ("USD", "3499.00")]
        assert all(row[9] for row in whole["rows"])

    try:
        check(2)
        assert answer(client, cid, group, "same").status_code == 200
        reopen(database, cid)
        check(1)
        for code in ("CNY", "USD"):
            one = office(client, desktop, cid, **both, currency=code)
            assert one["count"] == len(one["rows"]) == one["payment_count"] == 1
        with monkeypatch.context() as part:
            part.setattr(canvas_query, "EXPORT_BYTES", 1)
            scope = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}
            key = grant(desktop, binding(client, scope))
            try:
                first_page = page(desktop, key, conditions=both)
                assert first_page["more"] and len(first_page["rows"]) == 1
                assert first_page["count"] == 2 and first_page["payment_count"] == 1
                rest = page(desktop, key, next=True)
                assert not rest["more"] and len(rest["rows"]) == 1
                assert first_page["rows"][0][5] != rest["rows"][0][5]
            finally:
                send(desktop, {"method": "revoke", "grant": key})
        assert answer(client, cid, group, "open").status_code == 200
        reopen(database, cid)
        check(2)
    finally:
        case_database.release(cid)
