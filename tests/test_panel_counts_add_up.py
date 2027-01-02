"""The case panel's counts lead from the payments counted to the rows listed, and every other place gives the same ones."""
import io

import openpyxl
import pytest

from app import db
from test_amount_direction_rules import A, B, C, _csv, _import

HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "摘要", "交易流水号",
        "参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号"]


def row(time, way, amount, balance, other, summary, number, own=A, reference=""):
    names = {A: "甲", B: "乙", C: "丙"}
    declared = ["SYN-BANK", "SYN-CLEAR", "SYN-PAY", reference] if reference else [""] * 4
    return [f"2026-{time}", own, names[own], other, names[other], way, amount, balance, "CNY", summary, number, *declared]


# One transfer that both accounts' books in the file state, and a payment.
FIRST = [row("01-05 10:00:00", "进", "9000.00", "19000.00", C, "转账", "N1"),
         row("01-06 10:00:00", "出", "500.00", "18500.00", B, "转账", "T2", reference="SYN-ORDER-2"),
         row("01-06 10:00:20", "进", "500.00", "700.00", A, "转账", "T2", own=B, reference="SYN-ORDER-2")]
PAID = row("01-10 10:00:00", "出", "300.00", "18200.00", B, "转账", "N3")
BACK = row("01-10 10:06:00", "进", "300.00", "18500.00", B, "冲正", "N4")
AFTER = [row("01-15 10:00:00", "进", "33.00", "18533.00", C, "转账", "N5")]


def read(client, path, **params):
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("reversed_across", [True, False])
def test_the_counts_add_up_to_the_list_and_are_the_same_everywhere(client, make_case, reversed_across):
    cid = make_case("Synthetic counts")
    # A pair within one file is settled as it is read and never listed; one of two files is listed as taken out.
    files = {"a": [*FIRST, PAID], "b": [BACK, *AFTER]} if reversed_across else {"a": [*FIRST, PAID, BACK, *AFTER]}
    for name, rows in files.items():
        _import(client, cid, f"{name}.csv", _csv(HEAD, rows))
    taken_out = 2 if reversed_across else 0
    aside = {"count": taken_out, "unknown_effect_count": 0, "zero_count": 0, "paired_count": taken_out}

    stats = read(client, f"/api/v1/cases/{cid}/stats")
    funds = stats["funds"]
    assert (stats["flows"], funds["observation_count"], funds["folded_observation_count"], stats["source_ledger"]) == (3, 4, 1, aside)

    listed = read(client, f"/api/v1/cases/{cid}/flows", page_size=100)
    older = read(client, "/api/flows", case_id=cid, size=100)
    assert (listed["total"], listed["cnt"], older["total"]) == (3 + 1 + taken_out, 3, 3 + 1 + taken_out)
    # Each row that is not counted on its own says so, and there are as many as the small print names.
    for items in (listed["items"], older["rows"]):
        assert [item.get("mirror_role") for item in items].count("folded") == 1
        assert [(item.get("source_ledger") or {}).get("economic_effect") for item in items].count("paired_cancellation") == taken_out

    # The account's page names them too: both stand in its own book.
    account = read(client, f"/api/accounts/{A}/profile", case_id=cid)["source_ledger"]
    assert {key: account[key] for key in aside} == aside
    assert [record["source_ledger"]["economic_effect"] for record in account["records"]] == ["paired_cancellation"] * taken_out

    members = db.q_raw("select distinct source_id,member_path from import_records where case_id=?", [int(cid)])
    quality = [read(client, f"/api/v1/cases/{cid}/imports/{item['source_id']}/report", member_path=item["member_path"])["quality"] for item in members]
    assert sum(item["selected_transactions"] for item in quality) == 3 and sum(item["linked_observations"] for item in quality) == 4

    ids = [item["id"] for item in read(client, f"/api/v1/cases/{cid}/flows", granularity="observations", page_size=100)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": cid}).content))
    heading, line = book["资金统计"].iter_rows(values_only=True)
    totals = dict(zip(heading, line))
    assert (totals["交易笔数"], totals["交易金额"], totals["所选原分录数"]) == (3, "9533.00", 4)
    assert book["追踪流水"].max_row - 1 == 3 and book["原始账簿观察"].max_row - 1 == 4
