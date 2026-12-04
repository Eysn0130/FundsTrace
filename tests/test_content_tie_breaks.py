"""Records of one time are told apart by their original rows' content, never by record IDs (recheck of
99d0198, item 7 follow-ups A and B).

A: a reference-confirmed event counts once; its two members come from two evidence files imported one
after the other. B: a payer's and a payee's record of one second whose summaries name different orders
(PAY-0001, PAY-0002) wait as a pending same-pair group. In both, the record shown for the pair is the
one whose original row comes first by content (here the file digest), in either import order.
Expected values are worked from the bytes below. All rows are synthetic.
"""
import hashlib
import io

import openpyxl

from app import event_resolution
from test_cross_source_support import register
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted


def _digest(blob):
    return hashlib.sha256(blob).hexdigest()


def _observations(client, cid):
    response = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations", "page_size": 100})
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _track(client, cid):
    ids = [int(item["id"]) for item in _observations(client, cid)]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200


SIDES = {own: (f"{own.lower()}.csv", csv_rows([transaction(own, **{"交易流水号": f"SYN-E1-{own}"})]))
         for own in ("SYN-A", "SYN-B")}


def _representatives(client, cid):
    """The trade number each reader shows for the event: listing, tracked export, time window."""
    listing = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100})
    assert listing.status_code == 200, listing.text
    workbook = client.get("/api/export/tracked.xlsx", params={"case_id": cid})
    assert workbook.status_code == 200, workbook.text
    book = openpyxl.load_workbook(io.BytesIO(workbook.content))
    try:
        values = list(book["追踪流水"].values)
    finally:
        book.close()
    window = client.post("/api/canvas/investigation/time", json={"case_id": cid})
    assert window.status_code == 200, window.text
    return {"listing": [item["trade_no"] for item in listing.json()["items"]],
            "export": [dict(zip(values[0], row))["交易流水号"] for row in values[1:]],
            "window": [flow["trade_no"] for flow in window.json()["flows"]]}


def test_a_confirmed_event_is_represented_by_the_same_record_in_either_import_order(client, make_case):
    """On 99d0198 the event showed its lower ID: the side imported first."""
    first = min(SIDES, key=lambda own: _digest(SIDES[own][1]))
    for order in (("SYN-A", "SYN-B"), ("SYN-B", "SYN-A")):
        cid = make_case(f"Synthetic event representative {'-'.join(order)}")
        for own in order:
            accepted(client, cid, [SIDES[own]], scope_bank=None)
        assert event_resolution.summary(cid)["confirmed_events"] == 1, order
        _track(client, cid)
        assert _representatives(client, cid) == {key: [f"SYN-E1-{first}"] for key in ("listing", "export", "window")}, order


HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,摘要,交易流水号\n"
BOOKS = {"SYN-A-0001": ("payer.csv", (HEAD + "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,900.00,"
                                             "订单号 PAY-0001,SYN-A-LOCAL-0001\n").encode()),
         "SYN-B-0002": ("payee.csv", (HEAD + "2026-01-02 10:00:00,SYN-B-0002,SYN-A-0001,贷,100.00,600.00,"
                                             "订单号 PAY-0002,SYN-B-LOCAL-0001\n").encode())}


def test_a_pending_pair_shows_the_same_kept_record_in_either_import_order(client, make_case):
    """On 99d0198 the record shown kept was the lower ID: the ledger imported first."""
    first = min(BOOKS, key=lambda own: _digest(BOOKS[own][1]))
    for order in (("SYN-A-0001", "SYN-B-0002"), ("SYN-B-0002", "SYN-A-0001")):
        cid = make_case(f"Synthetic pending pair {'-'.join(order)}")
        for own in order:
            register(client, cid, BOOKS[own])
        _track(client, cid)
        own = {str(item["id"]): item["self_account"] for item in _observations(client, cid)}
        [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
        assert [(own[pair["kept"]], own[pair["folded"]]) for pair in group["facts"]["pairs"]] == [
            (first, next(account for account in BOOKS if account != first))], order


ROW = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
SINGLE = {"p1": ("p1.csv", (ROW + "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,900.00\n").encode()),
          "p2": ("p2.csv", (ROW + "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,700.00\n").encode()),
          "q1": ("q1.csv", (ROW + "2026-01-02 10:03:00,SYN-B-0002,SYN-A-0001,贷,100.00,600.00\n").encode()),
          "q2": ("q2.csv", (ROW + "2026-01-02 10:03:00,SYN-B-0002,SYN-A-0001,贷,100.00,800.00\n").encode())}


def _suggested(client, cid):
    from test_identity_dedup_p0 import _sources
    name = {str(item["id"]): _sources(client, cid, item["id"])[0]["filename"] for item in _observations(client, cid)}
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    return sorted((name[pair["kept"]], name[pair["folded"]]) for pair in group["facts"]["pairs"])


def test_the_suggested_pairs_of_a_pending_group_follow_the_rows_not_the_import_order(client, make_case):
    """Two payments at 10:00:00 and two receipts at 10:03:00 (past 120 seconds): either pairing is as good, and
    the one suggested is the same in every import order. On e1ad329 the matching broke the tie by record ID:
    p1,q2,p2,q1 suggested p1-q2 and p2-q1, p1,p2,q1,q2 suggested p1-q1 and p2-q2."""
    found = []
    for order in (("p1", "q2", "p2", "q1"), ("p1", "p2", "q1", "q2"), ("q2", "q1", "p2", "p1")):
        cid = make_case(f"Synthetic suggestion order {'-'.join(order)}")
        for name in order:
            register(client, cid, SINGLE[name])
        _track(client, cid)
        found.append(_suggested(client, cid))
    assert found[0] == found[1] == found[2] and len(found[0]) == 2, found


def test_the_pair_list_of_a_pending_group_follows_the_rows_not_the_import_order(client, make_case):
    """The same four records: the modal's candidate list (suggested pairs first, then the rest by time) lists
    them in one order whatever the import order. On 61ccd01 records of one time were listed by record ID."""
    from test_identity_dedup_p0 import _sources
    found = []
    for order in (("p1", "q2", "p2", "q1"), ("p1", "p2", "q1", "q2"), ("q2", "q1", "p2", "p1")):
        cid = make_case(f"Synthetic pair list order {'-'.join(order)}")
        for name in order:
            register(client, cid, SINGLE[name])
        _track(client, cid)
        name = {str(item["id"]): _sources(client, cid, item["id"])[0]["filename"] for item in _observations(client, cid)}
        [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
        response = client.get(f"/api/v1/cases/{cid}/mirror-groups/{group['group_key']}/pairs", params={"limit": 20})
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["total"] == 4, page
        found.append([(name[item["payer"]["id"]], name[item["payee"]["id"]], item["suggested"]) for item in page["items"]])
    assert found[0] == found[1] == found[2], found
