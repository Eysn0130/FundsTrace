"""A record with no known time of day is not ordered against its day's records by the clock.

B's own ledger: EARLY 2026-01-01 10:00:00 W pays B 50.00, IN 2026-01-02 00:00:00
X pays B 100.00 and OUT 2026-01-02 09:00:00 B pays Z 100.00. IN's midnight
without an offset may be a dropped time of day, so IN may come before or after
OUT that day. Neither the detail window nor bulk tracking may then call IN an
earlier credit of OUT, or drop OUT as later than IN; only a posting order the
ledger states decides, as the principal analysis reads the same day. EARLY is a
day earlier and stays an earlier credit. Expected values are written by hand
from these rows.

The balance chain (D4) is such a stated order: 50.00 → 150.00 → 50.00 closes,
so within that one closed segment IN posted before OUT, as a stated order 1, 2,
3 says. The unknown cases leave IN's balance blank, which no chain can use.
"""
import pytest

from test_principal_book_model import import_books
from test_event_import import transaction, event_number


def row(payer, payee, amount, balance, stamp, ref, order=""):
    return transaction("B", **{
        "付款账号": payer, "收款账号": payee, "交易金额": amount, "本笔交易后账面余额": balance,
        "交易时间": stamp, "记账顺序号": order, "交易流水号": f"SYN-B1-{ref}", "跨账簿事件参考号": event_number(ref)})


def ledger(client, make_case, orders=("", "", ""), chained=False):
    cid = make_case("Synthetic midnight navigation")
    imported = import_books(client, cid, [
        row("W", "B", "50.00", "50.00", "2026-01-01 10:00:00", "EARLY", orders[0]),
        row("X", "B", "100.00", "150.00" if chained or any(orders) else "", "2026-01-02 00:00:00", "IN", orders[1]),
        row("B", "Z", "100.00", "50.00", "2026-01-02 09:00:00", "OUT", orders[2])])
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": imported["SYN-B1-IN"]["self_account"]}).status_code == 200
    return cid, {name: imported[f"SYN-B1-{name}"]["id"] for name in ("EARLY", "IN", "OUT")} | {
        "account": imported["SYN-B1-IN"]["self_account"]}


def bulk(client, cid, anchor, direction):
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor)], "direction": direction, "x": 5})
    assert response.status_code == 200, response.text
    [detail] = response.json()["detail"]
    # The ledger's nearest candidates, drawn or not (F31 draws only proven ones).
    return sorted(detail["candidate_ids"], key=int), detail["ordering"]


def context(client, cid, anchor, side):
    response = client.get(f"/api/context/{anchor}", params={"case_id": cid, "side": side, "x": 5})
    assert response.status_code == 200, response.text
    body = response.json()
    return {str(item["id"]): item["context_relation"] for item in body["rows"]}, body["ordering"], body["pos"]


UNKNOWN = {"status": "partial", "reasons": ["posting_order_unknown"]}
OK = {"status": "ok", "reasons": []}


@pytest.mark.parametrize("chained", [False, True])
def test_the_midnight_credit_is_not_an_earlier_source_of_the_day_s_debit(client, make_case, chained):
    cid, ids = ledger(client, make_case, chained=chained)
    if chained:
        assert bulk(client, cid, ids["OUT"], "source") == (sorted([ids["EARLY"], ids["IN"]], key=int), OK)
        relations, ordering, position = context(client, cid, ids["OUT"], "payer")
        assert relations == {ids["EARLY"]: "before", ids["IN"]: "before", ids["OUT"]: "anchor"}
        assert (ordering, position) == (OK, 3)
    else:
        assert bulk(client, cid, ids["OUT"], "source") == ([ids["EARLY"]], UNKNOWN)
        relations, ordering, position = context(client, cid, ids["OUT"], "payer")
        assert relations == {ids["EARLY"]: "before", ids["IN"]: "same_time", ids["OUT"]: "anchor"}
        assert (ordering, position) == (UNKNOWN, None)
    # The principal analysis of the same day reads the same unknown order.
    principal = client.post("/api/analysis/principal", json={
        "case_id": str(cid), "currency": "CNY", "start": "2026-01-02T08:00:00", "end": "2026-01-02T10:00:00",
        "source_flow_id": ids["IN"], "target_flow_ids": [ids["OUT"]], "account": ids["account"]})
    assert principal.status_code == 200, principal.text
    assert (principal.json()["status"], principal.json()["reasons"]) == ("unknown", ["boundary_date_precision_unknown"])


@pytest.mark.parametrize("chained", [False, True])
def test_the_day_s_debit_is_not_dropped_as_later_than_the_midnight_credit(client, make_case, chained):
    cid, ids = ledger(client, make_case, chained=chained)
    if chained:
        assert bulk(client, cid, ids["IN"], "target") == ([ids["OUT"]], OK)
        relations, ordering, position = context(client, cid, ids["IN"], "payee")
        assert relations == {ids["EARLY"]: "before", ids["IN"]: "anchor", ids["OUT"]: "after"}
        assert (ordering, position) == (OK, 2)
        return
    assert bulk(client, cid, ids["IN"], "target") == ([], UNKNOWN)
    relations, ordering, position = context(client, cid, ids["IN"], "payee")
    assert relations == {ids["EARLY"]: "before", ids["IN"]: "anchor", ids["OUT"]: "same_time"}
    assert (ordering, position) == (UNKNOWN, None)


@pytest.mark.parametrize("orders,before", [(("1", "2", "3"), True), (("1", "3", "2"), False)])
def test_a_stated_posting_order_still_places_the_midnight_credit(client, make_case, orders, before):
    cid, ids = ledger(client, make_case, orders)
    ok = {"status": "ok", "reasons": []}
    assert bulk(client, cid, ids["OUT"], "source") == (sorted([ids["EARLY"], *([ids["IN"]] if before else [])], key=int), ok)
    assert bulk(client, cid, ids["IN"], "target") == ([ids["OUT"]] if before else [], ok)
    relations, ordering, position = context(client, cid, ids["OUT"], "payer")
    assert relations[ids["IN"]] == ("before" if before else "after")
    assert (ordering, position) == (ok, 3 if before else 2)


def crowded(client, make_case, outs, chained=False):
    """B's ledger: IN 2026-01-02 00:00:00 X pays B 1000.00, then ``outs`` debits of 10.00 that day
    from 08:00 hourly, and NEXT 2026-01-03 10:00:00 B pays Z 50.00. IN's balance is blank
    unless ``chained``; then 1000.00, 990.00, ... close and post IN before the day's debits."""
    cid = make_case("Synthetic crowded midnight day")
    balance = 1000
    rows = [row("X", "B", "1000.00", "1000.00" if chained else "", "2026-01-02 00:00:00", "IN")]
    for hour in range(8, 8 + outs):
        balance -= 10
        rows.append(row("B", f"D{hour}", "10.00", f"{balance}.00", f"2026-01-02 {hour:02d}:00:00", f"OUT{hour}"))
    rows.append(row("B", "Z", "50.00", f"{balance - 50}.00", "2026-01-03 10:00:00", "NEXT"))
    imported = import_books(client, cid, rows)
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": imported["SYN-B1-IN"]["self_account"]}).status_code == 200
    return cid, imported


@pytest.mark.parametrize("chained", [False, True])
@pytest.mark.parametrize("outs", [1, 6])
def test_the_midnight_anchor_s_day_does_not_take_the_ranks_of_the_next_day(client, make_case, outs, chained):
    """However many debits share the midnight credit's day, the next day's debit is a proved later spend."""
    cid, imported = crowded(client, make_case, outs, chained)
    anchor, following = imported["SYN-B1-IN"]["id"], imported["SYN-B1-NEXT"]["id"]
    debits = [imported[f"SYN-B1-OUT{hour}"]["id"] for hour in range(8, 8 + outs)]
    relations, ordering, _ = context(client, cid, anchor, "payee")
    if chained:
        # The closed chain posts IN first; the five nearest later debits follow in order.
        nearest = [*debits, following][:5]
        assert bulk(client, cid, anchor, "target") == (sorted(nearest, key=int), OK)
        assert [relations[key] for key in nearest] == ["after"] * len(nearest)
        # The detail window still treats a cut inside a day that holds a
        # date-only record (the anchor itself) as unproved.
        assert ordering == (OK if outs == 1 else {"status": "partial", "reasons": ["neighbor_boundary_order_unknown"]})
        return
    assert relations[following] == "after"
    assert bulk(client, cid, anchor, "target") == ([following], UNKNOWN)
    assert [relations[key] for key in debits] == ["same_time"] * outs
    assert ordering["reasons"] == ["posting_order_unknown"]


def test_a_cut_inside_a_day_with_a_midnight_names_its_boundary(client, make_case):
    """Anchor NEXT 2026-01-03 10:00 debit; earlier credits: 01-01 09:00 and, on 01-02, a midnight and 10:00 and 11:00.

    Two nearest credits are asked for: 01-02's 11:00 and 10:00 by their clocks, but the midnight credit of that
    day may lie after either, so the cut inside 01-02 is not proved."""
    cid = make_case("Synthetic boundary midnight")
    imported = import_books(client, cid, [
        row("W", "B", "10.00", "10.00", "2026-01-01 09:00:00", "OLD"),
        row("X", "B", "20.00", "30.00", "2026-01-02 00:00:00", "MID"),
        row("V", "B", "30.00", "60.00", "2026-01-02 10:00:00", "TEN"),
        row("U", "B", "40.00", "100.00", "2026-01-02 11:00:00", "ELEVEN"),
        row("B", "Z", "50.00", "50.00", "2026-01-03 10:00:00", "NEXT")])
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": imported["SYN-B1-NEXT"]["self_account"]}).status_code == 200
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(imported["SYN-B1-NEXT"]["id"])],
                                                    "direction": "source", "x": 2})
    [detail] = response.json()["detail"]
    assert sorted(detail["candidate_ids"], key=int) == sorted([imported["SYN-B1-TEN"]["id"], imported["SYN-B1-ELEVEN"]["id"]], key=int)
    assert detail["ordering"] == {"status": "partial", "reasons": ["neighbor_boundary_order_unknown"]}
    # Three credits leave no cut inside 01-02.
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(imported["SYN-B1-NEXT"]["id"])],
                                                    "direction": "source", "x": 3})
    [detail] = response.json()["detail"]
    assert detail["ordering"] == {"status": "ok", "reasons": []}
    body = client.get(f"/api/context/{imported['SYN-B1-NEXT']['id']}", params={"case_id": cid, "side": "payer", "x": 2}).json()
    assert "neighbor_boundary_order_unknown" in body["ordering"]["reasons"]


def test_an_anchor_day_beyond_the_reading_bound_is_reported_not_cut(client, make_case, monkeypatch):
    from app import ledger_navigation
    cid, imported = crowded(client, make_case, 6)
    monkeypatch.setattr(ledger_navigation, "MAX_NEIGHBORS", 4)
    limited = {"status": "limited", "reasons": ["neighbor_interval_resource_limit"]}
    # One nearest record keeps the ranked read within the bound; the anchor's day of seven records is not.
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(imported["SYN-B1-IN"]["id"])],
                                                    "direction": "target", "x": 1})
    [detail] = response.json()["detail"]
    assert (detail["candidate_ids"], detail["ordering"]) == ([], limited)
    body = client.get(f"/api/context/{imported['SYN-B1-IN']['id']}", params={"case_id": cid, "side": "payee", "x": 1}).json()
    assert (body["ordering"], [str(item["id"]) for item in body["rows"]]) == (limited, [imported["SYN-B1-IN"]["id"]])


def test_a_cut_after_the_anchor_names_its_boundary_in_the_window_as_in_tracking(client, make_case):
    """Anchor IN 2026-01-02 15:00 credit; later debits 01-03 at 00:00:00, 10:00 and 11:00. One destination is asked for:
    01-03's midnight by its clock, but either timed debit of that day may come first."""
    cid = make_case("Synthetic later boundary midnight")
    imported = import_books(client, cid, [
        row("X", "B", "100.00", "100.00", "2026-01-02 15:00:00", "IN"),
        row("B", "Z", "10.00", "90.00", "2026-01-03 00:00:00", "MID"),
        row("B", "Y", "20.00", "70.00", "2026-01-03 10:00:00", "TEN"),
        row("B", "W", "30.00", "40.00", "2026-01-03 11:00:00", "ELEVEN")])
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": imported["SYN-B1-IN"]["self_account"]}).status_code == 200
    anchor, midnight = imported["SYN-B1-IN"]["id"], imported["SYN-B1-MID"]["id"]
    boundary = {"status": "partial", "reasons": ["neighbor_boundary_order_unknown"]}
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor)], "direction": "target", "x": 1})
    [detail] = response.json()["detail"]
    assert (detail["candidate_ids"], detail["ordering"]) == ([midnight], boundary)
    body = client.get(f"/api/context/{anchor}", params={"case_id": cid, "side": "payee", "x": 1}).json()
    relations = {str(item["id"]): item["context_relation"] for item in body["rows"]}
    assert (relations, body["ordering"]) == ({anchor: "anchor", midnight: "after"}, boundary)
