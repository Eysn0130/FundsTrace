"""A record with no known time of day is not ordered against its day's records by the clock.

B's own ledger: EARLY 2026-01-01 10:00:00 W pays B 50.00, IN 2026-01-02 00:00:00
X pays B 100.00 and OUT 2026-01-02 09:00:00 B pays Z 100.00. IN's midnight
without an offset may be a dropped time of day, so IN may come before or after
OUT that day. Neither the detail window nor bulk tracking may then call IN an
earlier credit of OUT, or drop OUT as later than IN; only a posting order the
ledger states decides, as the principal analysis reads the same day. EARLY is a
day earlier and stays an earlier credit. Expected values are written by hand
from these rows.
"""
import pytest

from test_principal_book_model import import_books
from test_event_import import transaction


def row(payer, payee, amount, balance, stamp, ref, order=""):
    return transaction("B", **{
        "付款账号": payer, "收款账号": payee, "交易金额": amount, "本笔交易后账面余额": balance,
        "交易时间": stamp, "记账顺序号": order, "交易流水号": f"SYN-B-{ref}", "跨账簿事件参考号": ref})


def ledger(client, make_case, orders=("", "", "")):
    cid = make_case("Synthetic midnight navigation")
    imported = import_books(client, cid, [
        row("W", "B", "50.00", "50.00", "2026-01-01 10:00:00", "EARLY", orders[0]),
        row("X", "B", "100.00", "150.00", "2026-01-02 00:00:00", "IN", orders[1]),
        row("B", "Z", "100.00", "50.00", "2026-01-02 09:00:00", "OUT", orders[2])])
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": imported["SYN-B-IN"]["self_account"]}).status_code == 200
    return cid, {name: imported[f"SYN-B-{name}"]["id"] for name in ("EARLY", "IN", "OUT")} | {
        "account": imported["SYN-B-IN"]["self_account"]}


def bulk(client, cid, anchor, direction):
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor)], "direction": direction, "x": 5})
    assert response.status_code == 200, response.text
    [detail] = response.json()["detail"]
    return sorted(detail["picked_ids"], key=int), detail["ordering"]


def context(client, cid, anchor, side):
    response = client.get(f"/api/context/{anchor}", params={"case_id": cid, "side": side, "x": 5})
    assert response.status_code == 200, response.text
    body = response.json()
    return {str(item["id"]): item["context_relation"] for item in body["rows"]}, body["ordering"], body["pos"]


UNKNOWN = {"status": "partial", "reasons": ["posting_order_unknown"]}


def test_the_midnight_credit_is_not_an_earlier_source_of_the_day_s_debit(client, make_case):
    cid, ids = ledger(client, make_case)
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


def test_the_day_s_debit_is_not_dropped_as_later_than_the_midnight_credit(client, make_case):
    cid, ids = ledger(client, make_case)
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
