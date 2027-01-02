"""What is certain of a sum stands apart from what an open question may take away: one calculation, every screen."""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
import io
from itertools import combinations
import json
import random
import re

import openpyxl
import pytest

from app import account_identity, confirmed_totals, db, source_ledger, table_amount_sign
from test_near_times import account, brought

DAY = datetime(2025, 3, 3, 9, 17, 8)
PAYER, HOLDER, RECEIVER = (account(number) for number in (1, 4, 5))
SHOP, COMPANY, THIRD = "6000990000000400", "6000990000000500", "6000990000000600"
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额\n"


def statement(own, name, payments, late=0):
    return HEAD + "".join(f"{at + timedelta(seconds=late)},{own},{name},{peer},{peer_name},{side},{amount}.00\n"
                          for at, peer, peer_name, side, amount in payments)


@pytest.fixture
def asked(client, make_case):
    """Three accounts whose second statement prints some payments a minute later, so that both prints count and are asked:
    four payments of the first account, one payment of the second (its receipt is printed once), and one receipt of the
    third (its payment is printed once)."""
    case = make_case("confirmed")
    paid = [(DAY + timedelta(days=day), SHOP, "虚构商店", "借", 1000 + 100 * day) for day in range(4)]
    held = [(DAY + timedelta(days=9), COMPANY, "虚构公司", "贷", 9000), (DAY + timedelta(days=9, hours=1), THIRD, "虚构丙", "借", 9000)]
    came = [(DAY + timedelta(days=9), COMPANY, "虚构公司", "贷", 7000), (DAY + timedelta(days=9, hours=1), THIRD, "虚构丙", "借", 7000)]
    brought(client, case, {PAYER: statement(PAYER, "合成甲", paid), HOLDER: statement(HOLDER, "合成丁", held), RECEIVER: statement(RECEIVER, "合成戊", came)},
            {PAYER: statement(PAYER, "合成甲", paid, 60), HOLDER: statement(HOLDER, "合成丁", held[1:], 60), RECEIVER: statement(RECEIVER, "合成戊", came[:1], 60)})
    assert account_identity.unread(int(case)) is None
    return case


def cny(amount, count=None):
    return [{"currency": "CNY", "amount": amount, **({} if count is None else {"count": count})}]


def shown(split):
    """(confirmed payments, their sum, open payments, their sum) of a split in one currency; None while none is stated."""
    if split["confirmed"] is None:
        assert split["open"] is None and split["state"] != "settled"
        return None
    assert split["state"] == "settled"
    (sure,), waiting = split["confirmed"]["amount_totals"], split["open"]["amount_totals"] or [{"count": 0, "amount": "0.00"}]
    assert waiting[0]["count"] == split["open"]["cnt"] and len(waiting) == 1
    return split["confirmed"]["cnt"], sure["amount"], split["open"]["cnt"], waiting[0]["amount"]


def read(client, path, **params):
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_every_screen_states_what_is_certain_beside_what_is_open(client, asked):
    # The overview, and the list of cases.
    stats = read(client, f"/api/v1/cases/{asked}/stats")
    assert (stats["flows"], stats["amount_totals"]) == (14, cny("57200.00"))  # what is counted stays as it was
    assert shown(stats["certainty"]) == (8, "36600.00", 6, "20600.00")
    assert stats["certainty"]["confirmed"]["amount_totals"] == cny("36600.00", 8)
    [listed] = [item for item in read(client, "/api/v1/cases", with_counts=True)["items"] if item["id"] == str(asked)]
    assert listed["flow_count"] == 14 and shown(listed["certainty"]) == shown(stats["certainty"])

    # The accounts: all, received, paid; and the page of each says the same.
    accounts = {item["account"]: item for item in read(client, "/api/account-registry", case_id=asked, with_activity=True, page_size=100)["items"]}
    expected = {PAYER: ((4, "4600.00", 4, "4600.00"), None, (4, "4600.00", 4, "4600.00")),
                HOLDER: ((2, "18000.00", 1, "9000.00"), (1, "9000.00", 0, "0.00"), (1, "9000.00", 1, "9000.00")),
                RECEIVER: ((2, "14000.00", 1, "7000.00"), (1, "7000.00", 1, "7000.00"), (1, "7000.00", 0, "0.00")),
                COMPANY: ((2, "16000.00", 1, "7000.00"), None, (2, "16000.00", 1, "7000.00")),
                THIRD: ((2, "16000.00", 1, "9000.00"), (2, "16000.00", 1, "9000.00"), None)}
    for number, parts in expected.items():
        pages = [accounts[number], read(client, "/api/account-registry/profile", case_id=asked, account=number),
                 read(client, f"/api/accounts/{number}/profile", case_id=asked)]
        for page in pages:
            assert page["questions_elsewhere"] == 0
            for key, counted, part in zip(("certainty", "in_certainty", "out_certainty"), ("cnt", "in_cnt", "out_cnt"), parts):
                if part is None:
                    assert page[counted] == 0 and page[key]["confirmed"] == {"cnt": 0, "amount_totals": []}
                else:
                    assert shown(page[key]) == part and page[counted] == part[0] + part[2]

    # What an account and one counterparty paid each other, on both pages.
    for path, given in (("/api/account-registry/profile", {"account": COMPANY}), (f"/api/accounts/{COMPANY}/profile", {})):
        peers = {peer["acct"]: peer for peer in read(client, path, case_id=asked, **given)["top_counterparties"]}
        assert shown(peers[RECEIVER]["out_certainty"]) == (1, "7000.00", 1, "7000.00") and peers[RECEIVER]["out_cnt"] == 2
        assert "out_certainty" not in peers[HOLDER] and "in_certainty" not in peers[RECEIVER]

    # The transactions: the sum of what is listed, and the rows in question.
    page = read(client, f"/api/v1/cases/{asked}/flows")
    assert shown(page["certainty"]) == (8, "36600.00", 6, "20600.00") and page["cnt"] == 14
    assert sorted(item["amount"] for item in page["items"] if not item.get("undecided")) == ["7000.00", "9000.00"]
    assert sum(bool(item.get("undecided")) for item in page["items"]) == 12
    assert shown(read(client, f"/api/v1/cases/{asked}/flows", account=RECEIVER)["certainty"]) == (2, "14000.00", 1, "7000.00")
    assert shown(read(client, f"/api/v1/cases/{asked}/flows", max_amount="1100")["certainty"]) == (2, "2100.00", 2, "2100.00")
    assert sum(bool(row.get("undecided")) for row in read(client, "/api/flows", case_id=asked)["rows"]) == 12

    # The analysis and its report.
    found = client.post("/api/analysis/run", json={"case_id": int(asked), "params": {}}).json()["source_snapshot"]
    assert shown(found["certainty"]) == (8, "36600.00", 6, "20600.00")
    report = client.post("/api/analysis/report", json={"case_id": int(asked), "params": {}}).text
    assert "已确认 8 笔　CNY 36,600.00　另待认定 6 笔　CNY 20,600.00" in report

    # The workbook of a canvas that holds them all.
    db.x("insert into tracked_flows(case_id,flow_id,canvas_id) select ?,id,0 from effective_flows where case_id=?", [int(asked)] * 2)
    book = workbook(client, asked)
    head, line = book["资金统计"]
    line = dict(zip(head, line))
    assert [line[key] for key in ("已确认笔数", "已确认金额", "待认定笔数", "待认定金额", "交易笔数", "交易金额")] == [
        8, "36600.00", 6, "20600.00", 14, "57200.00"]
    # Its accounts to request: those without a statement of their own.
    head, *lines = book["待调取账号"]
    asked_for = {line["账号"]: line for line in (dict(zip(head, line)) for line in lines)}
    keys = "已确认总额", "待认定转出笔数", "待认定转出金额", "待认定转入笔数", "待认定转入金额"
    assert [asked_for[COMPANY][key] for key in keys] == ["16000.00", "1", "7000.00", "0", "0.00"]
    assert [asked_for[THIRD][key] for key in keys] == ["16000.00", "0", "0.00", "1", "9000.00"]

    # The canvas: each account's panel, by the same figures as the account's page.
    drawn = read(client, "/api/graph", case_id=asked, canvas_id=0)
    window = {"case_id": int(asked), "canvas_id": 0, "start": "2025-03-01 00:00:00", "end": "2025-03-31 23:59:59", "until": "2025-03-31 23:59:59"}
    frame = client.post("/api/canvas/investigation/frame", json=window).json()
    for picture in (drawn, frame):
        nodes = {node["account"]: node for node in picture["nodes"]}
        for number, (_, received, paid) in expected.items():
            for way, part in (("in", received), ("out", paid)):
                split = nodes[number].get(f"{way}_certainty")
                assert (shown(split) if split else (part or (0, 0, 0))[2]) == (part if split else 0), (number, way)

    # The report of one file alone holds no pair; that of one file with both statements does.
    [source, *_] = db.q_raw("select source_id,member_path from import_members where case_id=? order by source_id,member_path", [int(asked)])
    found = read(client, f"/api/v1/cases/{asked}/imports/{source['source_id']}/report", member_path=source["member_path"])
    assert found["summary"]["in_certainty"]["open"]["cnt"] == found["summary"]["out_certainty"]["open"]["cnt"] == 0
    head, *rows = book["追踪流水"]
    assert [row[head.index("同笔认定")] for row in rows].count("待认定") == 12


def test_a_file_that_holds_both_records_states_its_own_open_part(client, make_case):
    """The report of one file states the open part of its own sums, on the page's data, in its sentence and in the saved report."""
    case = make_case("one file")
    paid = [(DAY + timedelta(days=day), SHOP, "虚构商店", "借", 1000 + 100 * day) for day in range(4)]
    received = [(DAY + timedelta(days=8), COMPANY, "虚构公司", "贷", 9000)]
    brought(client, case, {PAYER: statement(PAYER, "合成甲", paid + received) + statement(account(9), "合成甲", paid).split("\n", 1)[1]})
    assert account_identity.unread(int(case)) is None
    whole = shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"])
    [source] = db.q_raw("select source_id,member_path from import_members where case_id=?", [int(case)])
    path = f"/api/v1/cases/{case}/imports/{source['source_id']}/report"
    found = read(client, path, member_path=source["member_path"])["summary"]
    assert whole[2] and shown(found["out_certainty"]) == (whole[0] - 1, "4600.00", 4, "4600.00")
    assert shown(found["in_certainty"]) == (1, "9000.00", 0, "0.00")



def workbook(client, case):
    response = client.get("/api/export/tracked.xlsx", params={"case_id": case, "canvas_id": 0})
    assert response.status_code == 200, response.text
    book = openpyxl.load_workbook(io.BytesIO(response.content), read_only=True)
    return {name: [list(row) for row in book[name].iter_rows(values_only=True)] for name in book.sheetnames}


def test_accounts_are_ordered_by_what_is_certain(client, asked):
    def order(**given):
        return [item["account"] for item in read(client, "/api/account-registry", case_id=asked, with_activity=True, page_size=100, **given)["items"]]
    # Counted: the payer and the shop 8, the others 3 each. Certain: 4 and 2.
    assert set(order(sort="count")[:2]) == {PAYER, SHOP}
    # Counted, the holder paid 18,000 and the company 23,000; certain are 9,000 and 16,000, then the receiver's 7,000.
    assert order(sort="out_amount")[:4] == [COMPANY, HOLDER, RECEIVER, PAYER]
    # Counted, the receiver got 14,000 and the holder 9,000. Certain are 7,000 and 9,000.
    assert [number for number in order(sort="in_amount") if number in (HOLDER, RECEIVER)] == [HOLDER, RECEIVER]


@pytest.mark.parametrize("why, state", [("pending", "pending"), ("failed", "failed"), ("memory", "failed")])
def test_nothing_is_confirmed_while_the_comparison_runs_or_has_failed(client, asked, why, state, monkeypatch):
    db.x("insert into tracked_flows(case_id,flow_id,canvas_id) select ?,id,0 from effective_flows where case_id=?", [int(asked)] * 2)
    with monkeypatch.context() as patch:
        patch.setattr(account_identity, "unread", lambda case_id: why)
        stats = read(client, f"/api/v1/cases/{asked}/stats")
        assert stats["flows"] == 14 and stats["certainty"] == {"state": state, "confirmed": None, "open": None}
        [listed] = [item for item in read(client, "/api/v1/cases", with_counts=True)["items"] if item["id"] == str(asked)]
        assert shown(listed["certainty"]) is None and listed["flow_count"] == 14
        assert shown(read(client, f"/api/v1/cases/{asked}/flows")["certainty"]) is None
        assert shown(read(client, f"/api/v1/cases/{asked}/flows", account=PAYER)["certainty"]) is None
        for page in (read(client, "/api/account-registry", case_id=asked, with_activity=True, page_size=100)["items"][0],
                     read(client, "/api/account-registry/profile", case_id=asked, account=PAYER),
                     read(client, f"/api/accounts/{PAYER}/profile", case_id=asked)):
            assert {shown(page[key]) for key in ("certainty", "in_certainty", "out_certainty")} == {None}
        report = client.post("/api/analysis/report", json={"case_id": int(asked), "params": {}}).text
        assert "14 笔　CNY 57,200.00（各份流水的比对没有完成，笔数和金额尚未确认）" in report and "已确认 8 笔" not in report
        head, line = workbook(client, asked)["资金统计"]
        line = dict(zip(head, line))
        assert (line["已确认金额"], line["待认定金额"], line["交易笔数"]) == ("比对未完成", "比对未完成", 14)
        head, line, *_ = workbook(client, asked)["待调取账号"]
        assert dict(zip(head, line))["已确认总额"] == "比对未完成"
        assert read(client, "/api/graph", case_id=asked, canvas_id=0)["ledgers_unread"] == why
        source = db.q_raw("select source_id,member_path from import_members where case_id=? limit 1", [int(asked)])[0]
        path = f"/api/v1/cases/{asked}/imports/{source['source_id']}/report"
        found = read(client, path, member_path=source["member_path"])
        assert shown(found["summary"]["out_certainty"]) is None
        assert "笔数和金额尚未确认" in found["method_paragraphs"][0]["text"]
    assert shown(read(client, f"/api/v1/cases/{asked}/stats")["certainty"]) == (8, "36600.00", 6, "20600.00")


def test_a_circle_through_a_payment_in_question_says_so(client, make_case):
    """One table lists a payment out and a receipt under two numbers: the same circle shows once for each number, and neither
    holds both records of a question. Each says how many of its payments are in question, on the page and in the report."""
    case = make_case("circle")
    own = [(DAY, SHOP, "虚构商店", "借", 5000), (DAY + timedelta(days=2), COMPANY, "虚构公司", "贷", 4900)]
    shop = [(DAY + timedelta(days=1), COMPANY, "虚构公司", "借", 4950)]
    brought(client, case, {PAYER: statement(PAYER, "合成甲", own) + statement(account(9), "合成甲", own).split("\n", 1)[1],
                           SHOP: statement(SHOP, "虚构商店", shop)})
    assert account_identity.unread(int(case)) is None
    body = {"case_id": int(case), "params": {"algorithms": ["cycles"]}}
    circles = client.post("/api/analysis/run", json=body).json()["cycles"]["cycles"]
    assert [(circle["len"], circle["undecided_groups"], circle["undecided_payments"]) for circle in circles] == [(3, 0, 2)] * 2
    assert client.post("/api/analysis/report", json=body).text.count("small'>待认定 2 笔") == 2


# --- The calculation alone, on questions put together by hand.

def questions(money, pairs=(), blocks=(), asked=()):
    """``Questions`` without a case: ``money`` {payment: (currency, amount)}, ``pairs``, ``blocks`` of two sides, ``asked``."""
    found = object.__new__(confirmed_totals.Questions)
    found.money = {fact: (currency, None if amount is None else Decimal(amount)) for fact, (currency, amount) in money.items()}
    found.fact_of, found.asked, found.ends = {fact: fact for fact in money}, dict(asked), {}
    found.beside, found.within = {}, {}
    for one, other in pairs:
        found.beside.setdefault(one, set()).add(other)
        found.beside.setdefault(other, set()).add(one)
    found.blocks = [tuple(map(frozenset, sides)) for sides in blocks]
    for number, sides in enumerate(found.blocks):
        for side, facts in enumerate(sides):
            for fact in facts:
                found.within.setdefault(fact, []).append((number, side))
    found.open_facts = {*found.beside, *found.within, *found.asked}
    return found


def equal(count, amount=100):
    return {number: ("CNY", amount) for number in range(count)}


@pytest.mark.parametrize("pairs, blocks, count, falls", [
    ([(0, 1)], [], 2, 1),
    ([(0, 1), (1, 2), (0, 2)], [], 3, 2),  # three prints, each asked with each
    ([(0, 1), (1, 2)], [], 3, 1),  # the first and the last are known to be two
    ([(0, 2), (0, 3), (1, 2), (1, 3)], [], 4, 2),  # two payments, each in two books
    ([(0, 1), (0, 1), (1, 0)], [], 2, 1),  # one pair in several groups
    ([], [((0, 1, 2, 3), (0, 1, 2, 3))], 4, 3),  # too many to list: any two of them
    ([], [((0, 1), (2, 3, 4))], 5, 2),  # any payer with any payee: at least three
    ([(3, 4)], [((0, 1, 2, 3), (0, 1, 2, 3))], 5, 3)])
def test_the_least_number_of_payments_stays(pairs, blocks, count, falls):
    found = questions(equal(count), pairs, blocks)
    assert found.open_part(set(range(count))) == {"CNY": (falls, Decimal(100 * falls))}


def test_a_selection_with_one_side_of_a_question_keeps_its_sum():
    found = questions(equal(4), [(0, 1), (2, 3)], [((0, 1, 2), (0, 1, 2))])
    assert found.open_part({0}) == {} and found.elsewhere({0}) == 1
    assert found.open_part({0, 3}) == {} and found.elsewhere({0, 3}) == 2
    assert found.elsewhere({0, 1, 2, 3}) == 0
    # A star's middle is outside: what is left of the block still holds pairs.
    assert found.open_part({1, 2}) == {"CNY": (1, Decimal(100))}


def test_a_question_across_directions_or_currencies_leaves_neither_certain():
    found = questions(equal(3), [(0, 1)])
    assert found.open_part({0}, among={0, 1, 2}) == {"CNY": (1, Decimal(100))} == found.open_part({1, 2}, among={0, 1, 2})
    found = questions({0: ("CNY", 5), 1: ("", 5), 2: ("CNY", 5)}, [(0, 1)])
    assert found.open_part({0, 1, 2}) == {"": (1, Decimal(5)), "CNY": (1, Decimal(5))}


def test_a_rows_own_question_is_open_where_its_answer_changes_the_sum():
    found = questions(equal(3), asked={0: True, 1: False})  # whether money moved; which way it moved
    assert found.open_part({0, 1, 2}) == {"CNY": (1, Decimal(100))}
    assert found.open_part({0, 1, 2}, account=True) == {"CNY": (2, Decimal(200))}


def test_rows_that_follow_the_question_of_another_row_are_open_in_an_accounts_sums(client, make_case):
    """A table asks once whether its flags are right: every row that names the asking row turns with the answer, and is open until
    then. A row its own balances prove names none and stays certain (gap found on 2026-12-29)."""
    case = make_case("one question for a table")
    brought(client, case, {HOLDER: statement(HOLDER, "合成丁", [(DAY + timedelta(days=day), THIRD, "虚构丙", "借", 100 * day) for day in range(1, 5)])})
    rows = db.q_raw("select f.id,l.source_id,l.source_row from flows f join flow_sources l on l.case_id=f.case_id and l.flow_id=f.id where f.case_id=? order by f.amount", [case])

    def note(row, **details):
        db.x("update import_records set details_json=json_merge_patch(details_json,?) where case_id=? and source_id=? and record_no=?",
             [json.dumps(details), case, row["source_id"], row["source_row"]])
    asking = db.q_raw("select source_row from import_records where case_id=? and source_id=? and record_no=?", [case, rows[0]["source_id"], rows[0]["source_row"]])[0]
    for row in rows[1:3]:
        note(row, **{table_amount_sign.DIRECTION_ASKED_BY: str(asking["source_row"])})

    def open_part(account):
        found = confirmed_totals.Questions(int(case))
        return found.open_part(set(found.money), account=account)
    assert open_part(True) == {}  # The row they name asks nothing any more.
    note(rows[0], **{table_amount_sign.QUESTION: json.dumps({"policy": table_amount_sign.QUESTION_POLICY, "field": "direction", "candidates": ["in", "out"],
                                                             "cells": [], "reason": table_amount_sign.UNREACHED_REASON})})
    assert open_part(True) == {"CNY": (3, Decimal(600))} and open_part(False) == {}

    def answered(**how):
        note(rows[0], **{table_amount_sign.QUESTION: None, table_amount_sign.ANSWER: table_amount_sign.answer("in", []), "sign_convention": None, **how})
        source_ledger._ROW_DIRECTIONS.clear()  # The rows are written past the revision here.
        return open_part(True)
    # An answer that leaves the asking row as it was read settles them all; one that turns it speaks against the others.
    assert answered() == {}
    assert answered(sign_convention=table_amount_sign.TURNED_ANSWER_CONVENTION) == {"CNY": (2, Decimal(500))}


def test_what_may_be_one_with_a_payment_taken_back_is_open(client, make_case):
    """One table prints a payment under two own numbers, a second file its reversal: the print that is left may be gone as well."""
    case, twin = make_case("one print left"), account(77)
    head = HEAD.rstrip("\n") + ",摘要,交易流水号,余额\n"

    def told(*rows):
        return head + "".join(f"{DAY + timedelta(days=day)},{own},合成丁,{SHOP},虚构商店,{side},{amount}.00,{word},{number},{balance}.00\n"
                              for day, own, side, amount, word, number, balance in rows)
    paid = "借", 300, "转账", "7743901826450137", 18200
    brought(client, case, {HOLDER: told((1, HOLDER, "借", 500, "转账", "5920417736250918", 18500), (3, HOLDER, *paid), (3, twin, *paid))},
            {HOLDER: told((4, HOLDER, "贷", 300, "冲正", "3168825094471206", 18500), (6, HOLDER, "贷", 33, "转账", "9402651738820453", 18533))})
    assert shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"]) == (2, "533.00", 1, "300.00")


def test_an_answer_looks_the_questions_up_once(client, asked, monkeypatch):
    """However many rows and accounts a page or the workbook states (review of #909)."""
    looked = Counter()
    for name in ("questions", "state"):
        kept = getattr(confirmed_totals, name)
        monkeypatch.setattr(confirmed_totals, name, lambda case_id, name=name, kept=kept: looked.update([name]) or kept(case_id))
    rows = [int(row["id"]) for row in read(client, f"/api/v1/cases/{asked}/flows")["items"]]
    assert client.post("/api/track", json={"case_id": asked, "flow_ids": rows}).status_code == 200
    for path, params in ((f"/api/v1/cases/{asked}/flows", {}), ("/api/flows", {"case_id": asked}), ("/api/account-registry", {"case_id": asked, "with_activity": True}),
                         ("/api/export/tracked.xlsx", {"case_id": asked, "canvas_id": 0}), ("/api/graph", {"case_id": asked, "canvas_id": 0})):
        looked.clear()
        assert client.get(path, params=params).status_code == 200, path
        assert looked and max(looked.values()) <= 3, (path, looked)


def test_an_unknown_amount_leaves_the_sum_unknown_and_the_count_known():
    part = questions({0: ("CNY", None), 1: ("CNY", 7)}, [(0, 1)]).open_part({0, 1})
    assert part == {"CNY": (1, Decimal(7))}
    split = confirmed_totals.split("settled", {"cnt": 3, "amount_totals": [{"currency": "CNY", "amount": None}]}, part)
    assert split["confirmed"] == {"cnt": 2, "amount_totals": [{"currency": "CNY", "amount": None}]}


def test_what_is_called_certain_is_never_more_than_the_truth():
    """Any way of answering: payments that are one are all joined by open pairs, and the certain part never exceeds it."""
    dice = random.Random(904)
    for _ in range(400):
        count = dice.randint(2, 7)
        truth = [dice.randrange(count) for _ in range(count)]
        amounts = {one: dice.choice((100, 100, 250)) for one in set(truth)}
        money = {number: ("CNY", amounts[one]) for number, one in enumerate(truth)}
        pairs = [(one, other) for one, other in combinations(range(count), 2)
                 if truth[one] == truth[other] or money[one] == money[other] and dice.random() < 0.4]
        blocks = [(range(count), range(count))] if dice.random() < 0.15 and len(set(amounts.values())) == 1 else []
        found = questions(money, pairs, blocks)
        for size in range(1, count + 1):
            chosen = set(dice.sample(range(count), size))
            payments = {truth[number] for number in chosen}
            falls, amount = found.open_part(chosen).get("CNY", (0, Decimal(0)))
            assert size - falls <= len(payments), (truth, pairs, chosen)
            assert sum(money[number][1] for number in chosen) - amount <= sum(amounts[one] for one in payments)
            assert size - falls >= 1

@pytest.mark.parametrize("reverse", [False, True])
def test_many_mirrors_sharing_one_set_of_copies_stay_one_block(reverse):
    size = 2000
    facts = {i: i for i in range(2 * size)}
    copies = range(size, 2 * size)
    links = [((i,), (i + size,)) for i in range(size)]
    if reverse:
        links = [(right, left) for left, right in links]
    [block] = confirmed_totals._copy_mirrors(facts, equal(2 * size), facts, [(copies, copies)], links, [])
    assert set(block) == {frozenset(copies), frozenset(range(size))}


def test_mirror_copies_respect_ledger_sides_and_separate_answers():
    ids = {i: i for i in range(4)}
    sides = [((0,), (1,)), ((2,), (3,))]
    assert list(confirmed_totals._copy_mirrors(ids, equal(4), ids, sides, [((0,), (2,))], [])) == [
        (frozenset((0, 1)), frozenset((2, 3)))]
    # An accepted cross-ledger match maps its ends to the same fact. Its other
    # two prints can still overlap even in a selection that omits the match.
    contracted = {**ids, 2: 0}
    [block] = confirmed_totals._copy_mirrors(contracted, equal(4), ids, sides, [((0,), (2,))], [])
    assert block == (frozenset((0, 1)), frozenset((0, 3)))
    fixed = list(confirmed_totals._copy_mirrors(ids, equal(4), ids, sides, [((0,), (2,))], [(1, 3)]))
    assert {(a, b) for left, right in fixed for a in left for b in right} == {(0, 2), (0, 3), (1, 2)}
    fx = {**equal(4), 2: ("USD", 100), 3: ("USD", 100)}
    assert not list(confirmed_totals._copy_mirrors(ids, fx, ids, sides, [((0,), (2,))], []))
