"""「资金统计」 states the canvas's own count and money, before and after a user's same-transfer decision."""
import io

import pytest
from openpyxl import load_workbook

from test_mirror_pending_groups import confirm_local_pair
from test_raw_source_display import add_source, encoded, entries, targets, tracked_graph


def _sheet(client, cid):
    response = client.get("/api/export/tracked.xlsx", params={"case_id": cid})
    assert response.status_code == 200, response.text
    book = load_workbook(io.BytesIO(response.content), data_only=True)
    head, *rows = book["资金统计"].values
    return [dict(zip(head, row)) for row in rows], len(list(book["追踪流水"].values)) - 1


def _canvas(client, cid):
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    totals = {}
    for edge in graph["edges"]:
        for item in edge["amount_totals"]:
            totals.setdefault(item["currency"], []).append(item["amount"])
    pending = len(graph["mirror_pending"]) + len(graph["same_side_pending"])
    return graph["transaction_count"], totals, pending


def test_the_sheet_follows_the_canvas_through_a_decision(client, make_case):
    cid = make_case("SYN funds sheet")
    rows = entries()
    rows[0]["交易余额"] = "1000.01"
    rows[3]["交易流水号"] = "SYN-PAIR2"  # each bank numbers the transfer its own way: a question
    add_source(client, cid, encoded(rows))
    observed = targets(client, cid)
    tracked_graph(client, cid, observed)

    (line,), listed = _sheet(client, cid)
    count, totals, pending = _canvas(client, cid)
    assert (count, totals) == (2, {"CNY": ["74.82"]}) and pending == 1
    assert "已确认下界" not in line
    assert (line["交易笔数"], line["交易金额"], line["所选原分录数"], line["待认定组数"]) == (2, "74.82", 2, pending)
    assert listed == line["交易笔数"]

    confirm_local_pair(client, cid, [row["id"] for row in observed])
    (line,), listed = _sheet(client, cid)
    count, totals, pending = _canvas(client, cid)
    assert (count, totals, pending) == (1, {"CNY": ["37.41"]}, 0)
    assert (line["交易笔数"], line["交易金额"], line["所选原分录数"], line["待认定组数"]) == (1, "37.41", 2, 0)
    assert listed == 1


@pytest.mark.parametrize("amounts, expected", [
    ((("CNY", "1.10"), ("USD", "2.20"), ("CNY", "3.30")), [("CNY", 2, "4.40", 3), ("USD", 1, "2.20", 1)]),
    ((("", "5.00"), ("CNY", None)), [("", 1, "5.00", 1), ("CNY", 1, None, 2)]),
])
def test_each_currency_has_its_own_line(amounts, expected):
    from app.funds_projection import currency_transactions
    seen, rows = set(), []
    for currency, amount in amounts:
        # The first CNY record stands for two originals.
        rows.append({"currency": currency, "amount": amount,
                     "observation_count": 2 if currency == "CNY" and "CNY" not in seen else 1})
        seen.add(currency)
    assert [(line["currency"], line["count"], line["amount"], line["observations"])
            for line in currency_transactions(rows)] == expected


def test_only_the_currency_of_an_undecided_group_says_so(client, make_case):
    cid = make_case("SYN funds sheet currencies")
    rows = entries()
    rows[0]["交易余额"] = "1000.01"
    rows[3]["交易流水号"] = "SYN-PAIR2"  # each bank numbers the transfer its own way: a question
    foreign = {**rows[0], "交易币种": "USD", "交易流水号": "SYN-USD-1", "交易金额": "7.00"}
    add_source(client, cid, encoded([*rows, foreign]))
    tracked = client.get("/api/flows", params={"case_id": cid}).json()["rows"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in tracked]}).status_code == 200
    lines, listed = _sheet(client, cid)
    count, totals, pending = _canvas(client, cid)
    assert {line["币种"]: (line["交易笔数"], line["待认定组数"]) for line in lines} == {
        "CNY": (count - 1, pending), "USD": (1, 0)}
    # The transfer, and the two postings of 1.00 in the second before it (PR 973).
    assert pending == 2 and listed == count == sum(line["交易笔数"] for line in lines)
