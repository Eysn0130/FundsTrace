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
        assert not split.get(other, ({},{}))[0]
