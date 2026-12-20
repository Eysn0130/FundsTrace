"""Orders can veto a closed-side fold. They cannot select a pairing. Synthetic books only."""
import pytest

from test_cross_source_support import withdraw
from test_mirror_closed_side import GAP_BEFORE, _cell
from test_mirror_closed_side_rule import _load, _reopen
from test_mirror_pending_groups import confirm_local_pair
from test_mirror_second_review import flows, peers, state


@pytest.mark.parametrize("writer", ["payer", "payee"])
def test_summary_points_to_a_different_posting_on_the_opposite_book(client, database, make_case, writer):
    # One side shows a single posting. Only the near booking is within three days,
    # but the other book can contradict it anywhere in the ten-day competition.
    order = "本次订单 PAY-4100/01"
    # writer, near counterpart, other counterpart, days from writer, fold near pair
    examples = [
        (order, "", order, 10, False),
        (order, "", "平台订单号：ｐａｙ－４１００／０１", -10, False),
        ("汇款 É", "转账", "汇款 É", 7, False),
        (order, "", "本次订单 PAY-4100/02", 10, True),
        (order + " 第一期", "", order + " 第二期", -10, True),
        ("货款", "转账", "货款", 7, True),
        (order, order, order, 7, True),
        (order, "", order, 11, True),
    ]
    cells, expected, waiting = [], {}, set()
    for n, (note, near, rival, days, fold) in enumerate(examples, 90):
        when = days * 86400 + (0 if writer == "payer" else 3)
        cell = _cell(n, [(0, 3), (when, when)], hide={(writer, 1)}, days=16)
        for row in cell.rows:
            if row.transfer == 0:
                row.summary = note if row.side == writer else near
            elif row.transfer == 1:
                row.summary = rival
                if not row.hidden:
                    expected[row.serial] = None
        paid, received = f"SYN-{n:05d}-P0", f"SYN-{n:05d}-R0"
        expected[paid], expected[received] = (received, paid) if fold else (None, None)
        if not fold:
            waiting.add(frozenset(r.serial for r in cell.rows if r.transfer is not None and not r.hidden))
        cells.append(cell)

    cid = make_case()
    _load(client, cid, *cells)
    _reopen(database)
    actual = peers(client, cid)
    assert {key: actual[key] for key in expected} == expected
    # Eight sets of eight 1-yuan bookends. Three waiting triples and five pairs plus
    # five unmatched postings count as 19 movements of 300.
    assert state(client, cid) == (83, "5764.00", 3)
    serials = {r["id"]: r["trade_no"] for r in flows(client, cid)}
    groups = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()["mirror_pending"]
    assert {frozenset(serials[key] for key in g["member_ids"]) for g in groups} == waiting


def test_order_conflicts_do_not_make_an_ambiguous_assignment_unique(client, database, make_case):
    # Either receipt can follow either payment. Deleting the two edges with
    # different orders would make the diagonal look uniquely proved.
    cell = _cell(98, [(0, 3), (1, 4)], extra=GAP_BEFORE)
    for row in cell.rows:
        if row.transfer is not None:
            row.summary = f"本次订单 PAY-4100/{row.transfer + 1:02}"
    cid = make_case()
    _, receipts = _load(client, cid, cell)
    assert state(client, cid) == (12, "1208.00", 1)
    ids = {r["trade_no"]: r["id"] for r in flows(client, cid)}
    paid, received = "SYN-00098-P0", "SYN-00098-R0"
    confirm_local_pair(client, cid, [ids[paid], ids[received]])
    _reopen(database)
    # The user's pair stands and is still in the scan for the remaining two rows.
    actual = peers(client, cid)
    assert (actual[paid], actual[received]) == (received, paid)
    assert actual["SYN-00098-P1"] is None and actual["SYN-00098-R1"] is None
    assert state(client, cid) == (11, "908.00", 1)
    assert withdraw(client, cid, receipts) == 200
    _reopen(database)
    assert state(client, cid) == (6, "604.00", 0)
