"""A user's same-pair verdict outlives later rule opportunities; extreme dates import.

Expected counts are worked by hand from the synthetic ledgers below.
"""
import pytest

from app import db
from test_cross_source_support import register, withdraw
from test_ledger_mirror_pairs import ledger, listing, stats
from test_mirror_pending_groups import decide

A, B = "SYN-A-0001", "SYN-B-0002"


def out(name, *rows):
    return ledger(name, [f"{stamp},{A},{B},借,{amount},{balance}" for stamp, amount, balance in rows])


def into(name, *rows):
    return ledger(name, [f"{stamp},{B},{A},贷,{amount},{balance}" for stamp, amount, balance in rows])


def canvas(client, cid):
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [edge] = graph["edges"]
    return edge["cnt"], edge["total"], len(graph["mirror_pending"])


def decisions(cid):
    return [(row["verdict"], row["actor"]) for row in db.q_raw(
        "select verdict,actor from mirror_decisions where case_id=? order by seq", [cid])]


def test_untracked_later_imports_do_not_overturn_a_separate_verdict(client, make_case):
    cid = make_case("Synthetic separate verdict durability")
    # 3 January is the last covered day of both ledgers, so the date-only
    # outgoing 100 and the 15:00 incoming 100 are left for the user.
    register(client, cid, out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00")))
    register(client, cid, into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"), ("2026-01-03 15:00:00", "100.00", "602.00")))
    first_four = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert len(first_four) == 4
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": first_four}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [group] = graph["mirror_pending"]
    assert canvas(client, cid) == (4, "203.00", 1)
    assert decide(client, cid, group, "separate").status_code == 200
    assert canvas(client, cid) == (4, "203.00", 0)

    # Later days for both ledgers, never put on the canvas: 3 January is now
    # inside both coverages and the date rule could fold the judged records.
    register(client, cid, out("payer-later.csv", ("2026-01-04 10:00:00", "3.00", "896.00")))
    last = register(client, cid, into("payee-later.csv", ("2026-01-04 11:00:00", "4.00", "606.00")))
    assert canvas(client, cid) == (4, "203.00", 0)
    hundred = [item for item in listing(client, cid)["items"] if item["amount"] == "100.00"]
    assert [item["mirror_role"] for item in hundred] == [None, None]
    # Case statistics: 1 + 2 + 100 + 100 + 3 + 4.
    count, totals, folded = stats(client, cid)
    assert (count["upper"], totals, folded) == (6, [{"currency": "CNY", "amount": "210.00"}], 0)

    assert withdraw(client, cid, last) == 200
    assert canvas(client, cid) == (4, "203.00", 0)
    assert decisions(cid) == [("separate", "user")]
    assert len(client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]) == 5


def test_a_same_verdict_still_counts_once_after_later_imports(client, make_case):
    cid = make_case("Synthetic same verdict durability")
    register(client, cid, out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00")))
    register(client, cid, into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"), ("2026-01-03 15:00:00", "100.00", "602.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert canvas(client, cid) == (3, "103.00", 0)
    register(client, cid, out("payer-later.csv", ("2026-01-04 10:00:00", "3.00", "896.00")))
    register(client, cid, into("payee-later.csv", ("2026-01-04 11:00:00", "4.00", "606.00")))
    assert canvas(client, cid) == (3, "103.00", 0)


def test_a_new_neighbour_returns_the_judged_records_to_the_rules(client, make_case):
    cid = make_case("Synthetic verdict superseded by a new member")
    register(client, cid, out("payer.csv", ("2026-01-02 10:00:00", "100.00", "900.00")))
    register(client, cid, into("payee.csv", ("2026-01-02 10:10:00", "100.00", "600.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    # A second incoming record 30 seconds after the outgoing one: the judged
    # member set no longer describes the neighbourhood, so the verdict lapses
    # and the 120-second rule pairs 10:00:00 with 10:00:30.
    register(client, cid, into("payee-more.csv", ("2026-01-02 10:00:30", "100.00", "700.00")))
    count, totals, folded = stats(client, cid)
    assert (count["upper"], totals, folded) == (2, [{"currency": "CNY", "amount": "200.00"}], 1)


@pytest.mark.parametrize("extreme", ["9999-12-31 10:00:00", "0001-01-01 10:00:00"])
@pytest.mark.parametrize("extreme_first", [True, False])
def test_an_extreme_accepted_date_does_not_block_the_other_ledger(client, make_case, extreme, extreme_first):
    cid = make_case("Synthetic extreme date")
    carriers = [out("payer.csv", (extreme, "100.00", "900.00")),
                into("payee.csv", ("2026-11-01 16:20:10", "100.00", "600.00"))]
    for carrier in (carriers if extreme_first else carriers[::-1]):
        register(client, cid, carrier)
    items = listing(client, cid)["items"]
    assert sorted(item["trade_time"] for item in items) == sorted([extreme, "2026-11-01 16:20:10"])
    count, totals, folded = stats(client, cid)
    assert (count["upper"], totals, folded) == (2, [{"currency": "CNY", "amount": "200.00"}], 0)
    assert client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"] == []


@pytest.mark.parametrize("extreme,near", [("9999-12-31 10:00:00", "9999-12-31 08:00:00"), ("9999-12-31", "9999-12-30 08:00:00"),
                                          ("0001-01-01 10:00:00", "0001-01-01 12:00:00"), ("0001-01-01", "0001-01-02 12:00:00")])
def test_records_next_to_an_extreme_date_still_register_for_judgment(client, make_case, extreme, near):
    cid = make_case("Synthetic extreme neighbours")
    register(client, cid, out("payer.csv", (extreme, "100.00", "900.00")))
    register(client, cid, into("payee.csv", (near, "100.00", "600.00")))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    assert canvas(client, cid) == (2, "200.00", 1)
