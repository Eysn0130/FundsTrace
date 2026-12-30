"""Selected-source support must survive a displayed residual or a completely absorbed debit."""
from decimal import Decimal as D
import pytest
from app import db, confirmed_totals
from test_cross_source_support import cold_reopen
from test_mirror_unequal import ASKED, PAYEE, PAYER, questions
from test_mirror_unequal_answers import answer
from test_reread_money_effects import _review


def split_for(node, way):
    amounts = node[way + "_totals"]
    assert len(amounts) == 1 and amounts[0]["currency"] == "CNY"
    total = D(amounts[0]["amount"])
    stated = node.get(way + "_certainty")
    if not stated:
        return node[way + "_cnt"], total, D(0)
    settled = stated["confirmed"]
    pending = stated["open"]
    assert settled["cnt"] + pending["cnt"] == node[way + "_cnt"]
    kept = sum((D(x["amount"]) for x in settled["amount_totals"]), D(0))
    lost = sum((D(x["amount"]) for x in pending["amount_totals"]), D(0))
    assert kept + lost == total
    return settled["cnt"], kept, lost


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("picked", ["both", "receipt", "payer"])
def test_named_income_keeps_exactly_its_selected_sources(client, make_case, database, picked, reverse):
    books = ASKED["fee in its own column"][1]
    cid, [item] = questions(client, make_case, *(books[::-1] if reverse else books))
    assert answer(client, cid, item, "same").status_code == 200
    r, p = sorted(item["ids"], key=lambda i: db.q_raw("select amount from flows where case_id=? and id=?", [cid, i])[0]["amount"])
    ids = {"both": [p, r], "payer": [p], "receipt": [r]}[picked]
    db.x("insert into tracked_flows(case_id,flow_id,canvas_id) select ?,unnest(?::bigint[]),0", [int(cid), ids])
    source = "select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))"
    window = {"case_id": int(cid), "canvas_id": 0, "start": "2025-03-01 00:00:00",
              "end": "2025-03-31 23:59:59", "until": "2025-03-31 23:59:59"}
    # The fee never reaches the recipient when the receipt is selected. The entire outlay
    # stays with the payer. A one-row selection has only that row's own support.
    for held in ({r}, {p}, {p, r}, set()):
        _review(cid, held)
        if held == {p}:
            cold_reopen(database)
        survive = set(ids) - held
        incoming = D(1000 if r in ids else 1005)
        outgoing = D(1005 if p in ids else 1000)
        receive_floor = incoming if survive else D(0)
        pay_floor = D(1005 if p in survive else 1000 if r in survive else 0)
        expect_in = (int(bool(survive)), receive_floor, incoming - receive_floor)
        expect_out = (int(bool(survive)), pay_floor, outgoing - pay_floor)
        pictures = [client.get("/api/graph",params={"case_id": cid, "canvas_id": 0}).raise_for_status().json(),
                    client.post("/api/canvas/investigation/frame", json=window).raise_for_status().json()]
        for result in pictures:
            nodes = {n["account"]:n for n in result["nodes"]}
            assert split_for(nodes[PAYEE], "in") == expect_in, (picked, held, nodes[PAYEE])
            assert split_for(nodes[PAYER], "out") == expect_out, (picked, held, nodes[PAYER])
        current = confirmed_totals.open_by_drawn_account(cid,source, [cid, ids])
        inc = current.get(PAYEE, ({}, {}))[0].get("CNY",(0, D(0)))
        out = current.get(PAYER, ({}, {}))[1].get("CNY",(0, D(0)))
        assert inc == (1 - expect_in[0], expect_in[2])
        assert out == (1 - expect_out[0], expect_out[2])

@pytest.mark.parametrize("reverse", [False, True])
def test_absorbed_payers_support_only_the_amount_actually_selected(client, make_case, reverse):
    books = ASKED["paid in parts, received as one"][1]
    cid, [item] = questions(client, make_case, *(books[::-1] if reverse else books))
    assert answer(client, cid, item, "same").status_code == 200
    legs = db.q_raw("select id,amount from flows where case_id=? and id in (select unnest(?::bigint[])) order by amount,id", [cid, item["ids"]])
    assert [row["amount"] for row in legs] == [D("721.07"), D("1442.16"), D("2163.23")]
    small, large, receipt = [row["id"] for row in legs]
    _review(cid, {receipt})
    source = "select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))"
    for ids, open_count, open_amount in (([receipt], 1, "2163.23"), ([receipt, small], 0, "1442.16"),
                                         ([receipt, large], 0, "721.07"), ([receipt, small, large], 0, "0.00")):
        split = confirmed_totals.open_by_drawn_account(cid, source, [cid, ids])
        for account, side in ((PAYER, 1), (PAYEE, 0)):
            assert split[account][side].get("CNY", (0, D(0))) == (open_count, D(open_amount)), (ids, account, split)


def test_unrelated_payroll_recipient_cannot_support_the_held_receipt(client, make_case):
    from test_mirror_unequal import FOURTH, THIRD
    cid, [item] = questions(client, make_case, *ASKED["payroll, every receipt held"][1])
    assert answer(client, cid, item, "same").status_code == 200
    rows = db.q_raw("select id,amount from flows where case_id=? and id in (select unnest(?::bigint[])) order by amount,id", [cid, item["ids"]])
    assert len(rows) == 4 and rows[0]["amount"] == D("5000.05")
    _review(cid, {rows[0]["id"]})
    source = "select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))"
    split = confirmed_totals.open_by_drawn_account(cid,source, [cid, item["ids"]])
    assert split[PAYEE][0] == {"CNY": (1, D("5000.05"))}
    for other in (THIRD, FOURTH):
        assert not split.get(other, ({}, {}))[0]

@pytest.mark.parametrize("reverse", [False, True])
def test_payroll_debit_can_support_outgoing_without_certifying_any_recipient(client, make_case, database, reverse):
    from test_mirror_unequal import FOURTH, THIRD
    books = ASKED["payroll, every receipt held"][1]
    cid, [item] = questions(client, make_case, *(books[::-1] if reverse else books))
    assert answer(client, cid, item, "same").status_code == 200
    rows = db.q_raw("""select id,amount,payer_account,payee_account from effective_flows where case_id=?
                       and id in (select unnest(?::bigint[])) order by amount,id""", [cid, item["ids"]])
    assert [r["amount"] for r in rows] == [D("5000.05"), D("6000"), D("6882"), D("17882.05")]
    assert {r["payer_account"] for r in rows} == {PAYER}
    assert {r["payee_account"] for r in rows[:-1]} == {PAYEE, THIRD, FOURTH}
    a, b, c, debit = [r["id"] for r in rows]
    assert rows[0]["payee_account"] == PAYEE
    source = "select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))"
    _review(cid, {a})
    # With the covering debit selected a missing credit turns into a residual, preserving the whole
    # outgoing amount. The aggregate alone never proves an employee was paid.
    for ids, expected in (([a, b, c], (1, D("5000.05"))), ([a, b, c, debit], (0, D(0))), ([a, b, debit], (1, D(0)))):
        status = confirmed_totals.open_by_drawn_account(cid, source, [cid, ids])
        assert status[PAYEE][0] == {"CNY": (1, D("5000.05"))}
        assert status[PAYER][1].get("CNY", (0, D(0))) == expected, status
        for other in (THIRD, FOURTH):
            assert not status.get(other, ({}, {}))[0]
    db.x("insert into tracked_flows(case_id,flow_id,canvas_id) select ?,unnest(?::bigint[]),0", [cid, item["ids"]])
    window = {"case_id": int(cid), "canvas_id": 0, "start": "2025-03-01 00:00:00",
              "end": "2025-03-31 23:59:59", "until": "2025-03-31 23:59:59"}
    cold_reopen(database)
    for picture in (client.get("/api/graph", params={"case_id": cid, "canvas_id": 0}).raise_for_status().json(),
                    client.post("/api/canvas/investigation/frame", json=window).raise_for_status().json()):
        nodes = {n["account"]: n for n in picture["nodes"]}
        assert split_for(nodes[PAYER], "out") == (3, D("17882.05"), D(0))
        assert split_for(nodes[PAYEE], "in") == (0, D(0), D("5000.05"))
    from test_confirmed_totals import workbook
    exported = workbook(client, cid)
    heading, *data = exported["资金统计"]
    cny, = [dict(zip(heading, row)) for row in data if "CNY" in row]
    assert D(cny["已确认金额"]) == D("17882.05") and D(cny["待认定金额"]) == D(0)
    assert int(cny["已确认笔数"]) == 3 and int(cny["待认定笔数"]) == 0
    _review(cid, set())
    assert not confirmed_totals.open_by_drawn_account(cid, source, [cid, item["ids"]]).get(PAYEE, ({}, {}))[0]
    [batch] = client.get("/api/batches", params={"case_id": cid}).raise_for_status().json()
    client.delete(f"/api/batches/{batch['id']}", params={"case_id": cid}).raise_for_status()
    cold_reopen(database)
    assert not db.q_raw("select 1 from covered_payments where case_id=?", [cid])
    assert not confirmed_totals.open_by_drawn_account(cid, source, [cid, item["ids"]])
