"""Findings state one amount as currently decided, the same one the case page and the canvas show.

A possible same payment nobody has decided stays counted as recorded, and the
finding names how many such groups its amount holds; an answer removes it.
"""
import re

from test_analysis_money import insert_flow, run
from test_cross_source_support import register
from test_ledger_mirror_pairs import ledger, stats, track_all
from test_mirror_pending_groups import LATER, decide, payee, payer


def _cells(html):
    return re.sub(r"<[^>]+>", " ", html)


def _pending_pair(client, database, make_case, name):
    """100.00 from A to B in both ledgers five days apart, among six small accounts."""
    cid = make_case(name)
    register(client, cid, payer("2026-01-02 10:00:00"))
    register(client, cid, payee(LATER))
    # Smaller accounts, so that A and B stand out by total rather than by count or mean.
    for index, amount in enumerate(("50.00", "1.00", "1.00", "1.00", "1.00")):
        insert_flow(database, cid, f"SYN-X{index % 3}", f"SYN-Y{index % 3}", amount, minute=index)
    return cid


def _outlier(client, cid):
    found = run(client, cid, algorithms=["outliers"], out_sigma=1.2)["outliers"]["outliers"]
    return {row["account"]: row for row in found}["SYN-A-0001"]


def _hop(client, cid):
    response = client.post("/api/canvas/investigation/paths", json={
        "case_id": cid, "start_account": "SYN-A-0001", "end_account": "SYN-B-0002"})
    assert response.status_code == 200, response.text
    [path] = response.json()["paths"]
    return path["steps"][0]


def test_a_finding_counts_an_undecided_pair_as_recorded_until_it_is_answered(client, database, make_case):
    cid = _pending_pair(client, database, make_case, "Synthetic undecided finding")
    track_all(client, cid)

    def shown():
        graph = client.get("/api/graph", params={"case_id": cid}).json()
        edge = next(edge for edge in graph["edges"] if edge["source"] == "SYN-A-0001")
        row, hop = _outlier(client, cid), _hop(client, cid)
        # One range, one figure: the finding, the canvas edge and the path hop.
        total = row["transactions"]["amount_totals"][0]["amount"]
        assert total == edge["total"] == hop["amount"]
        assert row["dim"] != "total" or row["value"] == total
        assert row["transactions"]["cnt"] == edge["cnt"] == hop["count"]
        assert row["undecided_groups"] == hop["undecided_groups"]
        return total, row["transactions"]["cnt"], row["undecided_groups"]

    assert _outlier(client, cid)["dim"] == "total"
    assert shown() == ("200.00", 2, 1)
    params = {"algorithms": ["outliers"], "out_sigma": 1.2}
    report = client.post("/api/analysis/report", json={"case_id": cid, "params": params}).text
    assert "200.00" in _cells(report) and re.search(r"待认定 1\s*组", _cells(report))
    assert "（待核）" not in report and "0.00–" not in report

    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    assert shown() == ("200.00", 2, 0)
    [group] = [item for item in client.get("/api/graph", params={"case_id": cid}).json().get("mirror_decided", [])] or [group]
    assert decide(client, cid, group, "same").status_code == 200
    assert shown() == ("100.00", 1, 0)


def test_the_overview_and_the_case_page_state_one_count_and_amount(client, database, make_case):
    cid = _pending_pair(client, database, make_case, "Synthetic one overview")
    result = run(client, cid, algorithms=["outliers"], out_sigma=1.5)
    _, totals, _ = stats(client, cid)
    snapshot = result["source_snapshot"]
    assert snapshot["amount_totals"] == totals == result["outliers"]["transactions"]["amount_totals"]
    assert (snapshot["flows"], snapshot["amount_total"]) == (7, "254.00")
    assert snapshot["undecided_groups"] == [{"currency": "CNY", "count": 1}]
    assert snapshot["statistics_policy"] == "selected-transactions-v1"


def test_a_fast_flow_names_the_group_among_its_outgoing_records(client, make_case):
    cid = make_case("Synthetic undecided fast flow")
    # Two payments leave the hub, the payee's book holds one of them: which one is open.
    register(client, cid, ledger("hub.csv", [
        "2026-01-02 10:00:00,SYN-B-0002,SYN-Z-0009,贷,300.00,1300.00",
        "2026-01-02 10:05:00,SYN-B-0002,SYN-C-0003,借,100.00,1200.00",
        "2026-01-02 10:05:30,SYN-B-0002,SYN-C-0003,借,100.00,1100.00"]))
    register(client, cid, ledger("payee.csv", ["2026-01-02 10:05:10,SYN-C-0003,SYN-B-0002,贷,100.00,900.00"]))
    [pair] = run(client, cid, algorithms=["fast_flows"], ff_min_amount="300.00", ff_tolerance=0)["fast_flows"]["pairs"]
    assert pair["in_flow"]["amount"] == "300.00"
    assert pair["out_total"] == pair["out_transactions"]["amount_totals"][0]["amount"]
    assert (len(pair["out_flows"]), pair["out_total"], pair["diff"]) == (3, "300.00", "0.00")
    assert pair["undecided_groups"] == 1


def test_a_group_with_one_record_outside_the_finding_is_not_counted(client, make_case):
    from app import funds_projection

    cid = make_case("Synthetic half shown group")
    register(client, cid, payer("2026-01-02 10:00:00"))
    register(client, cid, payee(LATER))
    ids = [int(row["id"]) for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]]
    left, right = ids
    assert funds_projection.undecided_among(cid, [[[left]], [[left], [right]], [[left, right]], []]) == [0, 1, 0, 0]


def test_every_currency_is_in_the_algorithm_totals(client, database, make_case):
    cid = _pending_pair(client, database, make_case, "Synthetic two currencies")
    insert_flow(database, cid, "SYN-X0", "SYN-Y0", "7.00", currency="USD", minute=9)
    result = run(client, cid, algorithms=["cycles", "fast_flows", "outliers"])
    totals = [{"currency": "CNY", "amount": "254.00"}, {"currency": "USD", "amount": "7.00"}]
    assert result["source_snapshot"]["amount_totals"] == totals
    for name in ("cycles", "fast_flows", "outliers"):
        assert (result[name]["transactions"]["cnt"], result[name]["transactions"]["amount_totals"]) == (8, totals), name


def test_a_mean_over_an_unknown_amount_is_not_stated(client, database, make_case):
    cid = make_case("Synthetic unknown amount mean")
    insert_flow(database, cid, "SRC", "SYN-H", "1000.00")
    for index in range(6):
        for minute in range(2):
            insert_flow(database, cid, "SRC", f"SYN-{index}", "1.00", minute=10 + index * 2 + minute)

    def mean():
        found = run(client, cid, algorithms=["outliers"], out_sigma=1.5)["outliers"]["outliers"]
        [row] = [row for row in found if row["account"] == "SYN-H"]
        assert row["dim"] == "avg_amount"
        return row["value"]

    assert mean() == "1000.00"
    insert_flow(database, cid, "SRC", "SYN-H", None, minute=1)
    assert mean() is None
    report = client.post("/api/analysis/report", json={
        "case_id": cid, "params": {"algorithms": ["outliers"], "out_sigma": 1.5}}).text
    assert "CNY 金额待定" in _cells(report) and "1,000.00" not in _cells(report.split("<script")[0])


def test_a_group_past_the_pair_limit_is_read_within_each_finding(client, make_case, monkeypatch):
    from app import funds_projection, mirror_pairs

    cid = make_case("Synthetic crowded group")
    register(client, cid, payer("2026-01-02 10:00:00", "2026-01-02 10:00:20", "2026-01-02 10:00:40"))
    register(client, cid, payee("2026-01-02 10:00:10", "2026-01-02 10:00:30"))
    rows = {row["trade_time"][-2:]: int(row["id"]) for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]}
    left, right, every = [rows["00"]], [rows["10"]], [[value] for value in rows.values()]
    expected = funds_projection.undecided_among(cid, [every, [left, right]])
    assert expected == [1, 1]
    monkeypatch.setattr(mirror_pairs, "OPEN_PAIR_LIMIT", 2)
    assert funds_projection.undecided_among(cid, [every, [left, right]]) == expected
    # Told apart, the two are no open pair, however many the whole group still has.
    monkeypatch.setattr(mirror_pairs, "_standing_facts", lambda case_id: (
        {frozenset((left[0], right[0])): ("separate", None)}, None))
    assert funds_projection.undecided_among(cid, [every, [left, right]]) == [1, 0]


def test_two_records_on_one_side_are_a_group_too(client, database, make_case, monkeypatch):
    from app import funds_projection, same_side_pairs

    cid = make_case("Synthetic same side group")
    for minute in range(3):
        insert_flow(database, cid, "A", "B", "5.00", minute=minute)
    first, second, third = [row["id"] for row in database.q("select id from flows where case_id=? order by id", [cid])]
    group = {"member_ids": [str(first), str(second), str(third)], "open_pairs": [[str(first), str(second)]]}
    monkeypatch.setattr(same_side_pairs, "undecided_groups", lambda case_id, ids: [group])
    selections = [[[first], [second]], [[first], [third]], [[first, second], [third]]]
    assert funds_projection.undecided_among(cid, selections) == [1, 0, 0]
    group["open_pairs"] = None
    assert funds_projection.undecided_among(cid, selections) == [1, 1, 1]
