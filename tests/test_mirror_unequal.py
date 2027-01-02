"""One payment two books write differently is asked about, and what only looks like one is not.

Whole books: every account has business of its own before, between and after, with balances that run. All synthetic.
"""
import csv
from datetime import datetime, timedelta
from decimal import Decimal as D
import io
import json

import pytest

from app import confirmed_totals, db, mirror_pairs, mirror_unequal, printed_figures
from test_near_times import account, brought

DAY = datetime(2025, 3, 5, 10, 17, 8)
PAYER, PAYEE, THIRD, FOURTH = (account(number) for number in (11, 12, 13, 14))
NAMES = {PAYER: "合成甲木", PAYEE: "合成乙火", THIRD: "合成丙土", FOURTH: "合成丁金"}
HEADINGS = ("交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "借贷标志", "交易金额", "币种", "账户余额", "交易流水号", "摘要")
MINUTE, SECOND = timedelta(minutes=1), timedelta(seconds=1)


def move(at, side, amount, peer="", name=None, summary="", **more):
    return {"at": at, "side": side, "amount": D(amount), "peer": peer, "name": NAMES.get(peer, "") if name is None else name, "summary": summary, **more}


def paid(amount, at=DAY, peer=PAYEE, **more):
    return move(at, "借", amount, peer, **more)


def got(amount, at=DAY + 2 * SECOND, peer=PAYER, **more):
    return move(at, "贷", amount, peer, **more)


def book(own, *moves, currency="CNY", extra=()):
    """A statement of ``own`` with these payments among a month of its other business; ``extra``: more columns."""
    place = int(own[-4:])
    other = [move(DAY + timedelta(days=day, minutes=7 * day + place % 50), "贷" if day % 4 else "借", f"{211 + 3 * day + place % 97}.{40 + day}",
                  account(900 + place % 90 + day), "虚构往来户", "货款") for day in range(-12, 14, 2)]
    out, balance = io.StringIO(newline=""), D("500000.00")
    writer = csv.writer(out)
    writer.writerow([*HEADINGS, *extra])
    for number, row in enumerate(sorted([*other, *moves], key=lambda row: row["at"])):
        balance += row["amount"] if row["side"] == "贷" else -row["amount"]
        clock = row["at"].strftime("%Y-%m-%d" if row.get("day_only") else "%Y-%m-%d %H:%M:%S")
        writer.writerow([clock, own, NAMES[own], row["peer"], row["name"], row["side"], row["amount"], row.get("currency", currency), balance,
                         row.get("number", f"SY{place}{7301 + 13 * number}"), row["summary"], *(row.get(name, "") for name in extra)])
    return own, out.getvalue()


def beside_others(books, place):
    """The same books under numbers, names and hours of their own, so that several stand in one case and never meet."""
    texts = {own: account(100 + 10 * place + number) for number, own in enumerate(NAMES)}
    texts |= {name: name + "甲乙丙丁戊己庚辛"[place] for name in NAMES.values()}
    texts |= {ORDER[:-2]: f"D5647{place}05501"}
    result = []
    for own, text in books:
        for one, other in texts.items():
            text = text.replace(one, other)
        head, *rows = csv.reader(io.StringIO(text))
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        writer.writerow(head)
        for clock, *rest in rows:
            if " " in clock:
                clock = str(datetime.fromisoformat(clock) + timedelta(hours=place))
            writer.writerow([clock, *rest])
        result.append((texts[own], out.getvalue()))
    return result


def several(client, make_case, forms):
    """``questions`` of several sets of books in one case: ``(case, {form: its questions})``."""
    sets = {form: beside_others(books, place) for place, (form, books) in enumerate(forms.items())}
    case, found = questions(client, make_case, *(one for books in sets.values() for one in books))
    owner = {own: form for form, books in sets.items() for own, _ in books}
    result = {form: [] for form in forms}
    for item in found:
        [form] = {owner[own] for own in item["owns"]}
        result[form].append(item)
    return case, result


def batches(forms, size=8):
    names = list(forms)
    return [names[start:start + size] for start in range(0, len(names), size)]


def questions(client, make_case, *books):
    """(case, [{lead, payer rows, payee rows, verdict}]) of the case's questions between two books."""
    case = make_case("two books, one payment")
    brought(client, case, dict(books))
    found = {}
    for row in db.q_raw("""select g.group_key,g.verdict,g.facts_json,m.side,f.amount,f.id,f.self_account from mirror_groups g join mirror_group_members m
            on m.case_id=g.case_id and m.group_key=g.group_key join flows f on f.id=m.flow_id where g.case_id=? order by f.trade_time,f.id""", [case]):
        item = found.setdefault(row["group_key"], {"key": row["group_key"], "facts": json.loads(row["facts_json"]), "verdict": row["verdict"],
                                                   "payer": [], "payee": [], "ids": [], "owns": []})
        item[row["side"]].append(str(row["amount"]))
        item["ids"].append(row["id"])
        item["owns"].append(row["self_account"])
    return case, list(found.values())


def joined(case):
    return db.q_raw("select count(*) n from mirror_pairs where case_id=?", [case])[0]["n"]


FEE = "其中手续费"
ORDER = "D564700550167"
ASKED = {
    "fee in its own column": ("fee", [book(PAYER, paid("1005.00", **{FEE: "5.00"}), extra=(FEE,)), book(PAYEE, got("1000.00"))]),
    "fee in the payer's remark": ("fee", [book(PAYER, paid("1005.00", summary="转账 含手续费5.00元")), book(PAYEE, got("1000.00"))]),
    "fee the receiving bank prints": ("fee", [book(PAYER, paid("1005.00")), book(PAYEE, got("1000.00", summary="入账 已扣手续费:5.00"))]),
    "fee, received two days later": ("fee", [book(PAYER, paid("1005.00", **{FEE: "5"}), extra=(FEE,)), book(PAYEE, got("1000.00", DAY + timedelta(days=2)))]),
    "fee, days only": ("fee", [book(PAYER, paid("1005.00", day_only=True, **{FEE: "5"}), extra=(FEE,)), book(PAYEE, got("1000.00", day_only=True))]),
    "exchange, dollars to yuan": ("exchange", [book(PAYER, paid("3499.00", summary="购汇付款 汇率7.2240"), currency="USD"),
                                               book(PAYEE, got("25276.78", DAY + 4 * MINUTE))]),
    "exchange, a rate for a hundred, in its own column": ("exchange", [
        book(PAYER, paid("25276.78", 汇率="722.40"), extra=("汇率",)), book(PAYEE, got("3499.00", DAY + 4 * MINUTE), currency="USD")]),
    "parts that add up": ("parts", [book(PAYER, paid("2163.23", summary="货款 PC50502498")),
                                    book(PAYEE, got("721.07", summary="PC50502498"), got("1442.16", DAY + 9 * SECOND, summary="PC50502498"))]),
    "one part of two is held": ("parts", [book(PAYER, paid("2163.23", summary="货款 PC50502498")), book(PAYEE, got("721.07", summary="PC50502498 1/2"))]),
    "paid in parts, received as one": ("parts", [
        book(PAYER, paid("721.07", summary="PC50502498 1/2"), paid("1442.16", DAY + 9 * SECOND, summary="PC50502498 2/2")),
        book(PAYEE, got("2163.23", DAY + MINUTE, summary="货款 PC50502498"))]),
    "payroll, every receipt held": ("payroll", [
        book(PAYER, paid("17882.05", peer="", name="代发工资户", summary="代发工资 共3笔")), book(PAYEE, got("5000.05", summary="工资")),
        book(THIRD, got("6000.00", DAY + 5 * SECOND, summary="工资")), book(FOURTH, got("6882.00", DAY + 7 * SECOND, summary="工资"))]),
    "payroll, one receipt of three": ("payroll", [
        book(PAYER, paid("17882.05", peer="", name="代发工资户", summary="代发工资 3人")), book(PAYEE, got("5000.05", summary="工资"))]),
    "a payment company between": ("order", [book(PAYER, paid("1087.08", peer="", name="栖云支付", summary="订单" + ORDER)),
                                            book(PAYEE, got("1087.08", DAY + 9 * MINUTE, "", name="栖云支付", summary="商户订单号" + ORDER))]),
    "a payment company with an account of its own": ("order", [
        book(PAYER, paid("1087.08", peer=account(77), name="栖云支付", number=ORDER)),
        book(PAYEE, got("1087.08", DAY + timedelta(days=1), account(78), name="栖云支付备付金", summary="商户订单号" + ORDER))]),
    "remarks name the holders": ("remark", [book(PAYER, paid("640.00", peer="", summary="转给合成乙火")),
                                            book(PAYEE, got("640.00", peer="", summary="合成甲木转入"))]),
    "remarks give name and last digits": ("remark", [book(PAYER, paid("640.00", peer="", summary=f"转至尾号{PAYEE}")),
                                                     book(PAYEE, got("640.00", peer="", summary="收合成甲木款"))]),
    # No row says why less came in.
    "short, three hours later": ("short", [book(PAYER, paid("6431.83")), book(PAYEE, got("6426.83", DAY + timedelta(hours=3)))]),
    "short, two receipts could be it": ("short", [book(PAYER, paid("1005.00")), book(PAYEE, got("1000.00"), got("998.00", DAY + 9 * MINUTE))]),
    "short, two payments could be it": ("short", [book(PAYER, paid("1005.00"), paid("1002.00", DAY - 9 * MINUTE)), book(PAYEE, got("1000.00"))]),
    "short by a hundredth": ("short", [book(PAYER, paid("6500.00")), book(PAYEE, got("6435.00"))]),
    "short, another fee is printed": ("short", [book(PAYER, paid("1005.00", **{FEE: "4.00"}), extra=(FEE,)), book(PAYEE, got("1000.00"))]),
    "short, a fee rate is no fee": ("short", [book(PAYER, paid("1005.00", 手续费率="5.00"), extra=("手续费率",)), book(PAYEE, got("1000.00"))]),
}


@pytest.mark.parametrize("forms", batches(ASKED), ids=lambda forms: forms[0])
def test_one_payment_written_differently_is_asked_and_both_rows_count(client, make_case, forms):
    case, found = several(client, make_case, {form: ASKED[form][1] for form in forms})
    assert {form: [item["facts"]["lead"]["kind"] for item in items] for form, items in found.items()} == {form: [ASKED[form][0]] for form in forms}
    assert joined(case) == 0  # Every row still counts, and all of a question's stand open.
    for form, [question] in found.items():
        assert question["verdict"] is None
        named = [row for _, text in ASKED[form][1] for row in csv.DictReader(io.StringIO(text)) if row["对方户名"] != "虚构往来户"]
        assert sorted(question["payer"] + question["payee"]) == sorted(row["交易金额"] for row in named)
        assert all(confirmed_totals.is_open(case, flow_id) for flow_id in question["ids"])


YEAR = "20250305"
SILENT = {
    # A difference no row prints, and one of the rows doesn't write the other's account out, or the difference is not small.
    "short, the payer names only a person": [book(PAYER, paid("1005.00", peer="", name=NAMES[PAYEE])), book(PAYEE, got("1000.00"))],
    "short, an account masked": [book(PAYER, paid("1005.00", peer=PAYEE[:6] + "****" + PAYEE[-4:], name=NAMES[PAYEE])), book(PAYEE, got("1000.00"))],
    "short by more than 50": [book(PAYER, paid("1051.00")), book(PAYEE, got("1000.00"))],
    "short by more than a hundredth": [book(PAYER, paid("6500.00")), book(PAYEE, got("6434.99"))],
    "more came in than went out": [book(PAYER, paid("1000.00")), book(PAYEE, got("1005.00"))],
    "short, a day and more later": [book(PAYER, paid("1005.00")), book(PAYEE, got("1000.00", DAY + timedelta(days=1, minutes=1)))],
    "short, in another currency": [book(PAYER, paid("1005.00"), currency="USD"), book(PAYEE, got("1000.00"))],
    "fee, received before it was paid": [book(PAYER, paid("1005.00", **{FEE: "5"}), extra=(FEE,)), book(PAYEE, got("1000.00", DAY - timedelta(hours=3)))],
    "fee, a week later": [book(PAYER, paid("1005.00", **{FEE: "5"}), extra=(FEE,)), book(PAYEE, got("1000.00", DAY + timedelta(days=7)))],
    "fee, paid to somebody else": [book(PAYER, paid("1005.00", peer=THIRD, **{FEE: "5"}), extra=(FEE,)), book(PAYEE, got("1000.00")), book(THIRD)],
    "exchange without a rate": [book(PAYER, paid("3499.00", summary="购汇付款"), currency="USD"), book(PAYEE, got("25276.78", DAY + 4 * MINUTE))],
    "exchange, more than a cent off either way": [book(PAYER, paid("3499.00", summary="购汇付款 汇率7.2240"), currency="USD"), book(PAYEE, got("25276.90", DAY + 4 * MINUTE))],
    "parts that do not add up": [book(PAYER, paid("2163.23", summary="货款 PC50502498")),
                                 book(PAYEE, got("721.07", summary="PC50502498"), got("1442.10", DAY + 9 * SECOND, summary="PC50502498"))],
    "parts of another batch": [book(PAYER, paid("2163.23", summary="货款 PC50502498")),
                               book(PAYEE, got("721.07", summary="PC50502499 1/2"), got("1442.16", DAY + 9 * SECOND, summary="PC50502499 2/2"))],
    "parts with no number": [book(PAYER, paid("2163.23", summary="货款")), book(PAYEE, got("721.07", summary="1/2"), got("1442.16", DAY + 9 * SECOND, summary="2/2"))],
    "a date is no batch": [book(PAYER, paid("2163.23", summary="货款 " + YEAR)),
                           book(PAYEE, got("721.07", summary=YEAR), got("1442.16", DAY + 9 * SECOND, summary=YEAR))],
    "payroll without a count": [book(PAYER, paid("17882.05", peer="", name="代发工资户", summary="代发工资")), book(PAYEE, got("5000.05", summary="工资"))],
    "payroll, the receipts are more than it": [book(PAYER, paid("4000.00", peer="", name="代发工资户", summary="代发工资 共3笔")), book(PAYEE, got("5000.05", summary="工资"))],
    "payroll, the third of a series": [book(PAYER, paid("17882.05", peer="", name="代发工资户", summary="第3笔")), book(PAYEE, got("5000.05", summary="工资"))],
    "payroll, received the week after": [book(PAYER, paid("17882.05", peer="", name="代发工资户", summary="代发工资 共3笔")),
                                         book(PAYEE, got("5000.05", DAY + timedelta(days=7), summary="工资"))],
    "a payment company, no number": [book(PAYER, paid("1087.08", peer="", name="栖云支付", summary="消费")),
                                     book(PAYEE, got("1087.08", DAY + 9 * MINUTE, "", name="栖云支付", summary="结算"))],
    "a payment company, two orders": [book(PAYER, paid("1087.08", peer="", name="栖云支付", summary="订单" + ORDER)),
                                      book(PAYEE, got("1087.08", DAY + 9 * MINUTE, "", name="栖云支付", summary="商户订单号D564700550168"))],
    "a payment company, nine characters": [book(PAYER, paid("1087.08", peer="", name="栖云支付", summary="订单D56470055")),
                                           book(PAYEE, got("1087.08", DAY + 9 * MINUTE, "", name="栖云支付", summary="订单D56470055"))],
    "a payment company, the time of day is common": [
        book(PAYER, paid("1087.08", peer="", name="栖云支付", summary="消费20250305101500")),
        book(PAYEE, got("1087.08", DAY + 9 * MINUTE, "", name="栖云支付", summary="结算20250305101500"))],
    "a payment company, a telephone is common": [book(PAYER, paid("1087.08", peer="", name="栖云支付", summary="充值13800138000")),
                                                 book(PAYEE, got("1087.08", DAY + 9 * MINUTE, "", name="栖云支付", summary="充值13800138000"))],
    "a payment company, an account is common": [book(PAYER, paid("1087.08", peer="", name="栖云支付", summary="订单" + THIRD)),
                                                book(PAYEE, got("1087.08", DAY + 9 * MINUTE, "", name="栖云支付", summary="订单" + THIRD)), book(THIRD)],
    "a payment company, other amounts": [book(PAYER, paid("1087.08", peer="", name="栖云支付", summary="订单" + ORDER)),
                                         book(PAYEE, got("1080.00", DAY + 9 * MINUTE, "", name="栖云支付", summary="订单" + ORDER))],
    "a shop's number, beside many amounts": [
        book(PAYER, *(paid(f"{100 + step}.00", DAY + step * MINUTE, "", name="栖云支付", summary="商户" + ORDER) for step in range(5))),
        book(PAYEE, got("102.00", DAY + 40 * MINUTE, "", name="栖云支付", summary="商户" + ORDER))],
    "an order number, but the row names a third book": [
        book(PAYER, paid("1087.08", peer=THIRD, summary="订单" + ORDER)), book(THIRD, move(DAY + SECOND, "贷", "1087.08", PAYER)),
        book(PAYEE, got("1087.08", DAY + 9 * MINUTE, "", name="栖云支付", summary="订单" + ORDER))],
    "remarks agree, minutes apart": [book(PAYER, paid("640.00", peer="", summary="转给合成乙火")),
                                     book(PAYEE, got("640.00", DAY + 9 * MINUTE, "", summary="合成甲木转入"))],
    "remarks agree, amounts do not": [book(PAYER, paid("640.00", peer="", summary="转给合成乙火")), book(PAYEE, got("641.00", peer="", summary="合成甲木转入"))],
}


# Two rows of one amount close in time, neither with an account of the other end: asked as such (mirror_couples), with no lead.
NO_LEAD = {
    "only one remark names the other": [book(PAYER, paid("640.00", peer="", summary="转给合成乙火")), book(PAYEE, got("640.00", peer="", summary="现金存入"))],
    "remarks name other people": [book(PAYER, paid("640.00", peer="", summary="转给合成丙土")), book(PAYEE, got("640.00", peer="", summary="合成甲木转入")), book(THIRD)],
}


@pytest.mark.parametrize("forms", batches(SILENT), ids=lambda forms: forms[0])
def test_what_only_looks_like_one_payment_is_not_asked(client, make_case, forms):
    _, found = several(client, make_case, {form: SILENT[form] for form in forms})
    assert {form: [item["facts"].get("lead") for item in items] for form, items in found.items()} == {form: [] for form in forms}


def test_a_remark_that_names_nobody_or_somebody_else_is_no_lead(client, make_case):
    _, found = several(client, make_case, NO_LEAD)
    assert {form: [item["facts"].get("lead") for item in items] for form, items in found.items()} == {form: [None] for form in NO_LEAD}


def test_a_year_is_no_last_digits_of_a_number(client, make_case):
    _, found = questions(client, make_case, book(PAYER, paid("640.00", peer="", summary=f"{PAYEE[-4:]}年货款")),
                         book(PAYEE, got("640.00", peer="", summary="合成甲木转入")))
    assert [item["facts"].get("lead") for item in found] == [None]


def test_a_receipt_with_a_payment_of_its_own_amount_is_left_to_it(client, make_case):
    """Two payments, one of 1005.00 that holds a fee of 5.00 and one of 1000.00: the receipt of 1000.00 is the latter's."""
    case, found = questions(client, make_case, book(PAYER, paid("1005.00", DAY - 30 * MINUTE, **{FEE: "5.00"}), paid("1000.00"), extra=(FEE,)),
                            book(PAYEE, got("1000.00")))
    assert found == [] and joined(case) == 2


@pytest.mark.parametrize("series, asked", [
    # The clock says which belong together: a question for each.
    ([(DAY + hour * timedelta(hours=1), "1005.00", "1000.00") for hour in range(3)], [(1, 1)] * 3),
    ([(DAY + hour * timedelta(hours=1), f"{1005 + hour}.00", f"{1000 + hour}.00") for hour in range(3)], [(1, 1)] * 3),
    # Days alone, or a few minutes between them, do not: one question for all.
    ([(DAY + timedelta(days=day), "1005.00", "1000.00") for day in range(5)], [(5, 5)]),
    ([(DAY + step * 3 * MINUTE, "1005.00", "1000.00") for step in range(3)], [(3, 3)]),
], ids=["hours", "hours, other amounts", "days alone", "minutes"])
def test_a_fee_nobody_prints_is_asked_however_often_it_was_taken(client, make_case, series, asked):
    days = {"day_only": True} if len(series) == 5 else {}
    case, found = questions(client, make_case, book(PAYER, *(paid(amount, at, **days) for at, amount, _ in series)),
                            book(PAYEE, *(got(amount, at + 2 * SECOND, **days) for at, _, amount in series)))
    assert sorted((len(item["payer"]), len(item["payee"])) for item in found) == asked and joined(case) == 0
    state, part = confirmed_totals.open_among(case, [flow_id for item in found for flow_id in item["ids"]])
    assert part == {"CNY": (len(series), sum(D(amount) for _, _, amount in series))}


def test_two_payments_with_a_fee_and_one_receipt_make_one_question(client, make_case):
    case, found = questions(client, make_case, book(PAYER, paid("1005.00", **{FEE: "5.00"}), paid("1005.00", DAY - 9 * MINUTE, **{FEE: "5.00"}), extra=(FEE,)),
                            book(PAYEE, got("1000.00")))
    [question] = found
    assert (question["payer"], question["payee"]) == (["1005.00", "1005.00"], ["1000.00"])
    assert open_part(case, question) == {"CNY": (1, D("1000.00"))}


def open_part(case, question):
    state, part = confirmed_totals.open_among(case, question["ids"])
    assert state == "settled"
    return part


@pytest.mark.parametrize("form, part, received", [
    # Of 1005.00 and 1000.00 only the 1000.00 is said twice; what reached the account is the 1000.00 alone.
    ("fee in its own column", {"CNY": (1, D("1000.00"))}, "1005.00"),
    ("short, three hours later", {"CNY": (1, D("6426.83"))}, "6431.83"),
    ("parts that add up", {"CNY": (1, D("2163.23"))}, "2163.23"),
    ("one part of two is held", {"CNY": (1, D("721.07"))}, "2163.23"),
    ("payroll, one receipt of three", {"CNY": (1, D("5000.05"))}, None),
    ("payroll, every receipt held", {"CNY": (1, D("17882.05"))}, None),
    # In two currencies both amounts stay whatever the answer: only the number of payments is open.
    ("exchange, dollars to yuan", {None: (1, D(0))}, None),
    ("a payment company between", {"CNY": (1, D("1087.08"))}, None),
])
def test_the_open_amount_is_what_both_books_state(client, make_case, form, part, received):
    case, [question] = questions(client, make_case, *ASKED[form][1])
    assert open_part(case, question) == part
    if received is not None:
        for own, way, amount in ((PAYEE, "in", received), (PAYER, "out", format(part["CNY"][1], ".2f"))):
            found = client.get("/api/account-registry/profile", params={"case_id": case, "account": own}).raise_for_status().json()
            assert found[f"{way}_certainty"]["open"]["amount_totals"] == [{"currency": "CNY", "amount": amount, "count": 1}]
            # The same beside the other party's name.
            [peer] = [row for row in found["top_counterparties"] if row["acct"] in (PAYER, PAYEE)]
            assert peer[f"{way}_certainty"]["open"] == found[f"{way}_certainty"]["open"]


def test_what_was_paid_in_parts_may_be_one_payment_however_many_the_parts(client, make_case):
    case, [question] = questions(client, make_case, *ASKED["paid in parts, received as one"][1])
    assert open_part(case, question) == {"CNY": (2, D("2163.23"))}
    for own, way in ((PAYEE, "in"), (PAYER, "out")):
        found = client.get("/api/account-registry/profile", params={"case_id": case, "account": own}).raise_for_status().json()
        assert found[f"{way}_certainty"]["open"]["cnt"] == 2 and found["certainty"]["open"]["cnt"] == 2


def test_a_record_that_waits_behind_another_question_is_marked_and_open(client, make_case):
    """Two equal payments may be the one receipt B; the first may also be receipt C, less a fee. Both may be so at once."""
    case, found = questions(client, make_case, book(PAYER, paid("1005.00", summary="转账 含手续费5.00元"), paid("1005.00", DAY + 9 * MINUTE)),
                            book(PAYEE, got("1005.00", DAY + 4 * MINUTE), got("1000.00", DAY + 5 * MINUTE)))
    [first] = found
    assert (first["payer"], first["payee"]) == (["1005.00", "1005.00"], ["1005.00"])
    rows = {(str(row["amount"]), row["own"]): row["id"] for row in db.q_raw(
        "select id,amount,self_account own from flows where case_id=? and amount in (1000,1005) order by trade_time desc", [case])}
    fee, last = rows["1005.00", PAYER], rows["1000.00", PAYEE]
    assert db.q_raw("select payer_id,payee_id from mirror_waiting where case_id=?", [case]) == [{"payer_id": fee, "payee_id": last}]
    assert confirmed_totals.is_open(case, last)
    # Two payments at least, of the four rows; 1005.00 and 1000.00 may fall away.
    assert confirmed_totals.open_among(case, [*first["ids"], last]) == ("settled", {"CNY": (2, D("2005.00"))})
    assert confirmed_totals.open_among(case, [fee, last]) == ("settled", {"CNY": (1, D("1000.00"))})
    assert confirmed_totals.of_records(case, [last], [{"currency": "CNY", "count": 1, "amount": "1000.00"}])["confirmed"]["cnt"] == 1
    # The mark on the canvas opens the question to be answered first.
    canvas = 0
    db.x("insert into tracked_flows(case_id,canvas_id,flow_id) values (?,?,?),(?,?,?)", [case, canvas, fee, case, canvas, last])
    [pending] = mirror_pairs.pending_on_canvas(case, canvas)
    assert (pending["group_key"], pending["open_pairs"]) == (first["key"], [[str(value) for value in sorted((fee, last))]])
    assert last in mirror_pairs.waiting_members(case, canvas)
    assert [group["group_key"] for group in mirror_pairs.questions_before(case, [last])] == [first["key"]]
    # Answered "two payments", the second question is asked and nothing waits.
    revision = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["analysis_revision"]
    done = client.post(f"/api/v1/cases/{case}/mirror-decisions", json={
        "group_key": first["key"], "member_ids": [str(value) for value in first["ids"]], "verdict": "separate", "analysis_revision": revision})
    assert done.status_code == 200, done.text
    assert db.q_raw("select 1 from mirror_waiting where case_id=?", [case]) == []
    assert {row["flow_id"] for row in db.q_raw("""select m.flow_id from mirror_group_members m join mirror_groups g
        on g.case_id=m.case_id and g.group_key=m.group_key where g.case_id=? and g.verdict is null""", [case])} == {fee, last}


@pytest.mark.parametrize("form", ["fee in its own column", "exchange, dollars to yuan", "parts that add up", "payroll, every receipt held",
                                  "a payment company between", "remarks name the holders"])
def test_two_payments_closes_the_question(client, make_case, form):
    case, [question] = questions(client, make_case, *ASKED[form][1])
    revision = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["analysis_revision"]
    done = client.post(f"/api/v1/cases/{case}/mirror-decisions", json={
        "group_key": question["key"], "member_ids": [str(value) for value in question["ids"]], "verdict": "separate", "analysis_revision": revision})
    assert done.status_code == 200, done.text
    assert db.q_raw("select verdict from mirror_groups where case_id=?", [case]) == [{"verdict": "separate"}] and joined(case) == 0
    assert not any(confirmed_totals.is_open(case, flow_id) for flow_id in question["ids"])


@pytest.mark.parametrize("form", ["a payment company between", "remarks name the holders"])
def test_rows_of_one_amount_can_be_answered_as_one_payment(client, make_case, form):
    case, [question] = questions(client, make_case, *ASKED[form][1])
    revision = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["analysis_revision"]
    done = client.post(f"/api/v1/cases/{case}/mirror-decisions", json={
        "group_key": question["key"], "member_ids": [str(value) for value in question["ids"]], "verdict": "same", "analysis_revision": revision})
    assert done.status_code == 200, done.text
    assert joined(case) == 2 and db.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [case]) == [{"n": 0}]


def test_an_open_exchange_leaves_the_amounts_confirmed_and_the_number_open(client, make_case):
    case, [question] = questions(client, make_case, *ASKED["exchange, dollars to yuan"][1])
    [stats, listed] = [client.get(f"/api/v1/cases/{case}/{path}").raise_for_status().json() for path in ("stats", "flows")]
    for shown, counted in ((stats, stats["flows"]), (listed, None)):
        split = shown["certainty"]
        assert split["open"] == {"cnt": 1, "amount_totals": []}
        assert counted is None or split["confirmed"]["cnt"] == counted - 1
        assert {item["currency"]: item["amount"] for item in split["confirmed"]["amount_totals"]} == {
            item["currency"]: item["amount"] for item in shown["amount_totals"]}
    # One side alone is no fewer payments, and says that its other half stands elsewhere.
    found = confirmed_totals.questions(case)
    one = confirmed_totals.among(case, question["ids"][:1])
    assert found.open_part(one) == {} and found.elsewhere(one) == 1


def test_figures_are_read_from_headings_and_remarks():
    assert [(column, kind) for column, kind, _ in printed_figures.columns(
        ["交易金额", "手续费", "手续费币种", "手续费率", "成交汇率", "Fee", "汇率日期", "", None])] == [(1, "fee"), (4, "rate"), (5, "fee")]
    kept = printed_figures.detail([(1, "fee", "手续费", "5.00"), (2, "fee", "服务费", "0.00"), (3, "rate", "汇率", "7.1"), (4, "fee", "手续费", "无")])
    assert [(item["kind"], item["column_index"], item["raw"]) for item in printed_figures.read(kept)] == [("fee", 2, "5.00"), ("rate", 4, "7.1")]
    assert printed_figures.detail([(1, "fee", "手续费", "")]) is None
    assert all(printed_figures.read(value) is None for value in (None, "", "[]", "{}", '[{"kind":"fee"}]', kept.replace("5.00", "-5")))
    assert printed_figures.in_text("转账 含手续费５.00元", "fee") == ["5.00"] and printed_figures.in_text("手续费0.5%", "fee") == []
    assert printed_figures.in_text("汇入 USD 3499.00 汇率7.2240", "rate") == ["7.2240"]


@pytest.mark.parametrize("token, holds", [
    ("D564705550167", True), ("PC-5050249811", True), ("20250307123456789012345", True), ("202503071230", False), ("20250307", False),
    ("20250307-20250331", False), ("13812345678", False), ("8613812345678", False), ("11010519491231002X", False), ("ABCDEFGHIJ", False), ("ABCDEFG12345", False)])
def test_a_number_names_an_order_only_where_it_is_nothing_else(token, holds):
    assert mirror_unequal.names_a_payment(token, mirror_unequal.ORDER_LENGTH) is holds


def test_marks_of_parts_and_counts():
    read = mirror_unequal.part_of
    assert [read(text) for text in ("PC1 1/2", "第2笔，共3笔", "共3批 第1批", "2025/3/1", "3/2", "1/1", "1/2 2/2", "")] == [
        (1, 2), (2, 3), (1, 3), None, None, None, None, None]
    count = mirror_unequal.payments_stated
    assert [count(text) for text in ("代发工资 共3笔", "工资 ３人", "第3笔", "共1笔", "工资", None)] == [3, 3, None, None, None, None]


def test_a_rate_turns_one_amount_into_the_other_to_its_last_unit():
    def holds(one, two, rate):
        return mirror_unequal.exchanged((D(one[0]), one[1]), (D(two[0]), two[1]), D(rate))
    assert holds(("3499.00", "USD"), ("25276.78", "CNY"), "7.2240") and holds(("25276.78", "CNY"), ("3499.00", "USD"), "7.2240")
    # Whichever amount was the round one, the other is worked out from it.
    assert holds(("10000.00", "CNY"), ("1398.29", "USD"), "7.1516") and holds(("1000.00", "USD"), ("151234", "JPY"), "151.234")
    assert holds(("1000.00", "HKD"), ("912.30", "CNY"), "91.23")
    assert not holds(("3499.00", "USD"), ("25276.90", "CNY"), "7.2240") and not holds(("1000.00", "USD"), ("7200.00", "CNY"), "7.1516")
