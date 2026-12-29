"""One payment two books write in unlike amounts, answered "one payment": what it then counts, everywhere the same.

The receipts count as they stand, the payment's own row only what no receipt in the selection covers, and that stays
with the payer. In two currencies both amounts stay and the number falls by one. All synthetic.
"""
from decimal import Decimal as D
import io
import re

from openpyxl import load_workbook
import pytest

from app import analytics, canvas_totals, confirmed_totals, db, funds_projection
from test_mirror_unequal import ASKED, DAY, FEE, FOURTH, MINUTE, PAYEE, PAYER, THIRD, book, got, paid, questions

ALL = "select * from effective_flows where case_id=?"


def answer(client, case, question, verdict, ids=None, scope="group"):
    revision = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["analysis_revision"]
    return client.post(f"/api/v1/cases/{case}/mirror-decisions", json={
        "group_key": question["key"], "member_ids": [str(value) for value in ids or question["ids"]], "verdict": verdict,
        "analysis_revision": revision, "scope": scope})


def counted(case, ids):
    """(number, {currency: amount}) of these records, the same from the database, from loaded rows and by relation."""
    source, params = ALL + " and id in (select unnest(?::bigint[]))", [case, sorted(ids)]
    funds, fields, _ = funds_projection.summaries(source, params, unique=True)
    rows, loaded = funds_projection.from_rows(case, db.q_raw(source, params))
    assert loaded == funds and funds_projection.transaction_fields(rows) == fields
    assert db.q_raw(funds_projection.cte(source) + "select * from selected_facts order by id", params) == rows
    assert funds_projection.summary(source, params) == funds and funds_projection.summary(source, params, selected=True) == fields
    graph, ledger = funds_projection.graph_summaries(source, params)
    assert graph[3, None, None] == funds and ledger[3, None, None] == fields
    relations = canvas_totals.all_relation_totals(case, flow_ids=ids)
    assert sum(row["cnt"] for row in relations) == fields["cnt"]
    assert canvas_totals._together(relations)["amount_totals"] == fields["amount_totals"]
    return fields["cnt"], {item["currency"]: item["amount"] for item in fields["amount_totals"]}


def relations(case, ids):
    return {(row["payer"], row["payee"]): (row["cnt"], row["amount_totals"][0]["amount"]) for row in canvas_totals.all_relation_totals(case, flow_ids=ids)}


def profile(client, case, own):
    return client.get("/api/account-registry/profile", params={"case_id": case, "account": own}).raise_for_status().json()


@pytest.mark.parametrize("form, before, after, payer_alone", [
    ("fee in its own column", (2, "2005.00"), (1, "1005.00"), "1005.00"),
    ("short, three hours later", (2, "12858.66"), (1, "6431.83"), "6431.83"),
    ("parts that add up", (3, "4326.46"), (2, "2163.23"), "2163.23"),
    ("one part of two is held", (2, "2884.30"), (2, "2163.23"), "2163.23"),
    ("paid in parts, received as one", (3, "4326.46"), (1, "2163.23"), "2163.23"),
    ("payroll, every receipt held", (4, "35764.10"), (3, "17882.05"), "17882.05"),
    ("payroll, one receipt of three", (2, "22882.10"), (2, "17882.05"), "17882.05"),
])
def test_one_payment_counts_by_its_receipts_and_what_they_leave(client, make_case, form, before, after, payer_alone):
    case, [question] = questions(client, make_case, *ASKED[form][1])
    ids = question["ids"]
    own = {row["id"]: row["amount"] for row in db.q_raw("select id,amount from flows where case_id=? and self_account=?", [case, PAYER])}
    whole = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    before_in, before_out = profile(client, case, PAYEE), profile(client, case, PAYER)
    assert counted(case, ids) == (before[0], {"CNY": before[1]})
    done = answer(client, case, question, "same")
    assert done.status_code == 200, done.text
    assert counted(case, ids) == (after[0], {"CNY": after[1]})
    # The payment's own row alone, and the receipts alone, count as their books write them.
    payers = [flow_id for flow_id in ids if flow_id in own]
    assert counted(case, payers) == (len(payers), {"CNY": payer_alone})
    receipts = sorted(set(ids) - set(payers))
    assert counted(case, receipts)[1] == {"CNY": format(sum(D(value) for value in question["payee"]), ".2f")}
    # The case, and both accounts.
    now = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    fell = D(before[1]) - D(after[1])
    assert whole["flows"] - now["flows"] == before[0] - after[0]
    assert D(whole["amount_totals"][0]["amount"]) - D(now["amount_totals"][0]["amount"]) == fell
    assert now["certainty"]["open"]["cnt"] == 0
    received = sum(D(row["amount"]) for row in db.q_raw("select amount from flows where case_id=? and self_account=? and payee_account=?", [case, PAYEE, PAYEE]))
    assert D(profile(client, case, PAYEE)["in_amt"]) == received <= D(before_in["in_amt"])
    made = sum(D(row["amount"]) for row in db.q_raw("select amount from flows where case_id=? and self_account=? and payer_account=?", [case, PAYER, PAYER]))
    after_out = profile(client, case, PAYER)
    assert D(after_out["out_amt"]) == made <= D(before_out["out_amt"])
    assert after_out["cnt"] == before_out["cnt"] - (before[0] - after[0])
    snapshot = analytics.run_all(case, {})["source_snapshot"]
    assert (snapshot["flows"], snapshot["amount_totals"]) == (now["flows"], now["amount_totals"])
    assert snapshot["certainty"]["open"]["cnt"] == 0 and snapshot["certainty"]["confirmed"]["cnt"] == now["flows"]
    rows = analytics.load_flows(case)
    assert funds_projection.transaction_fields(rows) == {
        "cnt": now["flows"], "total": now["amount_totals"][0]["amount"], "amount_totals": now["amount_totals"]}
    assert sum(row["amount"] for row in rows if row["payer_account"] == PAYER) == made
    assert sum(row["amount"] for row in rows if row["payee_account"] == PAYEE) == received
    listing = client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()
    assert listing["amount_totals"] == now["amount_totals"]


def test_a_fee_stays_with_the_payer_and_never_reaches_the_other(client, make_case):
    case, [question] = questions(client, make_case, *ASKED["fee in its own column"][1])
    assert answer(client, case, question, "same").status_code == 200
    assert relations(case, question["ids"]) == {(PAYER, PAYEE): (1, "1000.00"), (PAYER, None): (0, "5.00")}
    assert canvas_totals.relation_totals(case, PAYER, PAYEE, "out", flow_ids=question["ids"])["total"] == "1000.00"


def test_two_currencies_keep_both_amounts_and_count_one_payment(client, make_case):
    case, [question] = questions(client, make_case, *ASKED["exchange, dollars to yuan"][1])
    assert counted(case, question["ids"]) == (2, {"CNY": "25276.78", "USD": "3499.00"})
    assert answer(client, case, question, "same").status_code == 200
    assert counted(case, question["ids"]) == (1, {"CNY": "25276.78", "USD": "3499.00"})
    [relation] = canvas_totals.all_relation_totals(case, flow_ids=question["ids"])
    assert (relation["payer"], relation["payee"], relation["cnt"]) == (PAYER, PAYEE, 1)
    for currency in ("CNY", "USD"):
        [alone] = canvas_totals.all_relation_totals(case, flow_ids=question["ids"], currency=currency)
        assert alone["cnt"] == 1


@pytest.mark.parametrize("form", ["fee in its own column", "exchange, dollars to yuan", "payroll, every receipt held"])
def test_the_answer_can_be_taken_back_and_changed(client, make_case, form):
    case, [question] = questions(client, make_case, *ASKED[form][1])
    before = counted(case, question["ids"])
    assert answer(client, case, question, "same").status_code == 200
    [group] = db.q_raw("select group_key,verdict from mirror_groups where case_id=?", [case])
    assert group == {"group_key": question["key"], "verdict": "same"}
    assert counted(case, question["ids"]) != before
    assert answer(client, case, question, "open").status_code == 200
    assert db.q_raw("select group_key,verdict from mirror_groups where case_id=?", [case]) == [{"group_key": question["key"], "verdict": None}]
    assert counted(case, question["ids"]) == before and all(confirmed_totals.is_open(case, flow_id) for flow_id in question["ids"])
    assert answer(client, case, question, "same").status_code == 200 and answer(client, case, question, "separate").status_code == 200
    assert db.q_raw("select verdict from mirror_groups where case_id=?", [case]) == [{"verdict": "separate"}]
    assert counted(case, question["ids"]) == before and not db.q_raw("select 1 from covered_payments where case_id=?", [case])


def test_two_fee_payments_and_one_receipt_are_answered_pair_by_pair(client, make_case):
    case, [question] = questions(client, make_case, book(PAYER, paid("1005.00", **{FEE: "5.00"}), paid("1005.00", DAY - 9 * MINUTE, **{FEE: "5.00"}), extra=(FEE,)),
                                 book(PAYEE, got("1000.00")))
    refused = answer(client, case, question, "same")
    assert refused.status_code == 409 and "mirror_pair_scope_required" in refused.text, refused.text
    first, second, receipt = question["ids"]
    done = answer(client, case, question, "same", [second, receipt], "pair")
    assert done.status_code == 200, done.text
    assert counted(case, question["ids"]) == (2, {"CNY": "2010.00"})
    assert db.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [case]) == [{"n": 0}]


def test_one_receipt_of_several_is_not_answered_alone(client, make_case):
    case, [question] = questions(client, make_case, *ASKED["payroll, every receipt held"][1])
    refused = answer(client, case, question, "same", question["ids"][:2], "pair")
    assert refused.status_code == 409 and "mirror_unequal_whole" in refused.text, refused.text


def test_the_answer_travels_in_a_package(client, make_case):
    from test_mirror_pending_groups import export_import
    case, [question] = questions(client, make_case, *ASKED["payroll, every receipt held"][1])
    assert answer(client, case, question, "same").status_code == 200
    held = [db.q_raw("select unit,side,single from covered_payments where case_id=? order by side,unit,flow_id", [case])]
    figures = [client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["amount_totals"]]
    _, restored = export_import(client, case)
    held.append(db.q_raw("select unit,side,single from covered_payments where case_id=? order by side,unit,flow_id", [restored]))
    figures.append(client.get(f"/api/v1/cases/{restored}/stats").raise_for_status().json()["amount_totals"])
    assert [(row["side"], row["single"]) for row in held[0]] == [(row["side"], row["single"]) for row in held[1]] != []
    assert figures[0] == figures[1]


@pytest.mark.parametrize("form", ["fee in its own column", "short, three hours later", "payroll, one receipt of three", "payroll, every receipt held"])
def test_the_canvas_draws_the_rest_on_the_payer(client, make_case, form):
    case, [question] = questions(client, make_case, *ASKED[form][1])
    assert answer(client, case, question, "same").status_code == 200
    client.post("/api/track", json={"case_id": case, "canvas_id": 0, "flow_ids": question["ids"], "tracked": True}).raise_for_status()
    graph = client.get("/api/graph", params={"case_id": case, "canvas_id": 0}).raise_for_status().json()
    edges = {edge["target"]: edge for edge in graph["edges"]}
    nodes = {node["account"]: node for node in graph["nodes"]}
    paid_out = D(question["payer"][0])
    if form == "payroll, every receipt held":
        # The payment's own row stands on another relation, which names where it is counted.
        [other] = [edge for target, edge in edges.items() if target not in (PAYEE, THIRD, FOURTH)]
        assert (other["cnt"], other["total"], other["counted_elsewhere"]) == (0, "0.00", 1)
        assert sum(D(edge["total"]) for edge in graph["edges"]) == paid_out == D(nodes[PAYER]["out_amt"])
        return
    receipt, edge = D(question["payee"][0]), edges.pop(PAYEE)
    assert (edge["cnt"], D(edge["total"])) == (1, receipt)
    assert (D(nodes[PAYEE]["in_amt"]), D(nodes[PAYER]["out_amt"])) == (receipt, paid_out)
    # A fee is a line on the payer's own account; the rest of a payroll still goes where its row says.
    [rest] = [*edges.values()] or nodes[PAYER]["terminal_subtotals"]
    assert D(rest["total"]) == paid_out - receipt
    # What no row calls a fee is not named one.
    assert rest.get("label") == {"fee in its own column": "费用", "short, three hours later": "无对手方支出"}.get(form)
    assert edge["cnt"] + rest["cnt"] == graph["transaction_count"] == nodes[PAYER]["out_cnt"]
    frame = client.post("/api/graph/view", json={"case_id": case, "canvas_id": 0, "start": None, "end": None}).raise_for_status().json()
    assert frame["funds"] == graph["funds"]


@pytest.mark.parametrize("form, whole, made, received", [
    ("fee in its own column", ("9256.40", "8256.40"), ("3771.80", "2771.80"), ("3837.40", "2832.40")),
    ("payroll, one receipt of three", ("30133.50", "25133.45"), ("24648.90", "19648.85"), None),
])
def test_every_place_shows_the_same_sum_before_and_after(client, make_case, form, whole, made, received):
    """The figures are written out: the case, what the payer paid and what the receiver got, each before and after."""
    case, [question] = questions(client, make_case, *ASKED[form][1])
    every = [row["id"] for row in db.q_raw("select id from flows where case_id=? order by id", [case])]
    client.post("/api/track", json={"case_id": case, "canvas_id": 0, "flow_ids": every, "tracked": True}).raise_for_status()

    def amounts(text):
        return {found.replace(",", "") for found in re.findall(r"(?<![\d.])\d[\d,]*\.\d\d(?!\d)", text)}

    def places():
        body, graph = {"case_id": case, "canvas_id": 0}, client.get("/api/graph", params={"case_id": case, "canvas_id": 0}).raise_for_status().json()
        book = load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case}).raise_for_status().content))
        sheet = "|".join(str(cell) for row in book["资金统计"].iter_rows(values_only=True) for cell in row)
        of_case = {"case": client.get(f"/api/v1/cases/{case}/stats"), "old case": client.get("/api/stats", params={"case_id": case}),
                   "listing": client.get(f"/api/v1/cases/{case}/flows"), "analysis": client.post("/api/analysis/run", json=body),
                   "report": client.post("/api/analysis/report", json=body), "canvas": client.post("/api/graph/view", json={**body, "start": None, "end": None})}
        exported = client.post("/api/export/graph.html", json={**body, "nodes": graph["nodes"], "edges": graph["edges"], "w": 900, "h": 600})
        of_account = {"ranking": client.get("/api/account-registry", params={"case_id": case, "sort": "out_amount", "order": "desc", "with_activity": True}),
                      "canvas": of_case["canvas"], "exported canvas": exported,
                      **{f"card {own}": client.get(f"/api/accounts/{own}/profile", params={"case_id": case}) for own in (PAYER, PAYEE)}}
        return ({"sheet": amounts(sheet), **{name: amounts(answer.raise_for_status().text) for name, answer in of_case.items()}},
                {name: amounts(answer.raise_for_status().text) for name, answer in of_account.items()})

    for turn in (0, 1):
        of_case, of_account = places()
        # The report and the sheet say the confirmed part, which the answer does not change.
        assert {name for name, found in of_case.items() if whole[1] not in found and whole[turn] not in found} == set(), turn
        assert turn or {name for name, found in of_case.items() if whole[0] not in found} <= {"report"}
        assert {name for name, found in of_account.items() if name != f"card {PAYEE}" and made[turn] not in found} == set(), turn
        assert received is None or {name for name, found in of_account.items() if name != f"card {PAYER}" and received[turn] not in found} == set(), turn
        if turn:
            assert not [name for name, found in {**of_case, **of_account}.items() if found & {whole[0], made[0], *(received or ())[:1]}]
        else:
            assert answer(client, case, question, "same").status_code == 200
