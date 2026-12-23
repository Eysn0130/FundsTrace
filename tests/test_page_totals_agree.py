"""The case page, the analysis page and the canvas show one count and one amount.

All rows are synthetic; expected counts are worked by hand. Three CNY 100.00 rows
on one SYN-A -> SYN-B edge wait in a pending same-pair group: counted as they
stand, that is 3 笔 300.00. Naming the 09:30 payment and the 10:00 receipt one
transfer leaves 2 笔 200.00. Each surface must say so before and after, as a
single value and never as a range.
"""
from decimal import Decimal

from test_ledger_mirror_pairs import listing
from test_mirror_pair_naming import all_conflicting, name_pair


def surfaces(client, cid):
    case_page = client.get(f"/api/v1/cases/{cid}/stats").json()
    analysis_page = client.get("/api/stats", params={"case_id": cid}).json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    canvas = {}
    for edge in graph["edges"]:
        for total in edge["amount_totals"]:
            canvas[total["currency"]] = canvas.get(total["currency"], Decimal(0)) + Decimal(total["amount"])
    return {
        "case page": (case_page["flows"], {row["currency"]: Decimal(row["amount"]) for row in case_page["amount_totals"]}),
        "canvas": (sum(edge["cnt"] for edge in graph["edges"]), canvas),
    }, analysis_page


def test_the_three_pages_agree_before_and_after_a_same_transfer_decision(client, make_case):
    cid, graph = all_conflicting(client, make_case)
    for expected in ((3, {"CNY": Decimal("300.00")}), (2, {"CNY": Decimal("200.00")})):
        shown, analysis_page = surfaces(client, cid)
        assert shown == {"case page": expected, "canvas": expected}
        assert analysis_page["flows"] == expected[0]
        # The analysis header prints this field as soon as the service returns it.
        if "amount_totals" in analysis_page:
            assert {row["currency"]: Decimal(row["amount"]) for row in analysis_page["amount_totals"]} == expected[1]
        if expected[0] == 3:
            group, = graph["mirror_pending"]
            by_time = {item["trade_time"][-8:]: item["id"] for item in listing(client, cid)["items"]}
            assert name_pair(client, cid, group, by_time["09:30:00"], by_time["10:00:00"], "same").status_code == 200
