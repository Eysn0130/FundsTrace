"""A second printing can change the order proof without adding any transaction."""
import pytest

from app.services import tracing
from test_cross_source_support import register, supports, withdraw
from test_mirror_closed_side_rule import _reopen
from test_proven_destinations import A, B, C, D, E, graph, rows_by, trace
from test_trace_direction_contradicted import _book
from test_trace_stale_export import _files, _usable
from test_trace_unposted_competition import _main, _step


_ROWS = [
    ("08:00:00", E, "出", "1.00", "0.00"),
    ("09:00:00", B, "进", "100.00", "100.00"),
    ("10:00:00", C, "出", "100.00", "0.00"),
    ("11:00:00", D, "进", "10.00", "10.00"),
    ("12:00:00", E, "出", "9.00", "1.00"),
]
# The opening and closing balances coincide. Both printed orders close,
# but one puts the 100 debit before the 100 credit.
_ROTATED = _book(*_ROWS[2:], *_ROWS[:2])


def _traced(client, make_case, direction):
    cid = make_case("SYN repeating balance")
    source = register(client, cid, ("first.csv", _book(*_ROWS)))
    _main(client, cid)
    ids = rows_by(client, cid)
    anchor, peer = ids[B, A, "100.00"], ids[A, C, "100.00"]
    if direction == "source":
        anchor, peer = peer, anchor
    assert trace(client, cid, anchor, direction)["picked_ids"] == [peer]
    return cid, anchor, peer, source


def _pending(client, cid, anchor, direction):
    view = graph(client, cid)
    assert not view["trace_stale"] and view["tracked_ids"] == [int(anchor)]
    assert view["trace_pending"] == [{"anchor_id": anchor, "direction": direction, "reason": "order_unknown"}]
    step = _step(client, cid, anchor)
    assert (step["status"], step["rule"]) == ("pending", "order_unknown")
    return view


@pytest.mark.parametrize("direction", ["target", "source"])
def test_duplicate_order_withdraws_only_the_disproved_step_and_is_reversible(client, make_case, database, direction):
    cid, anchor, peer, _ = _traced(client, make_case, direction)
    prior = graph(client, cid)
    second = register(client, cid, ("another.csv", _ROTATED))
    assert [r["disposition"] for r in second["rows"].values()] == ["duplicate"] * 5
    assert supports(client, cid, anchor) == 2
    _pending(client, cid, anchor, direction)
    _reopen(database)
    fresh = _pending(client, cid, anchor, direction)
    assert all(r.status_code == 409 for r in _files(client, cid, prior, bound=True).values())
    _usable(client, cid, fresh, 1)
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    _pending(client, cid, anchor, direction)
    assert withdraw(client, cid, second) == 200
    _reopen(database)
    assert supports(client, cid, anchor) == 1
    assert _step(client, cid, anchor)["proof"]["certain"] == "100.00"
    restored = graph(client, cid)
    assert set(restored["tracked_ids"]) == {int(anchor), int(peer)}
    _usable(client, cid, restored, 2)


def test_duplicate_receipt_commits_the_refresh_obligation(client, make_case, database, monkeypatch):
    cid, anchor, _, _ = _traced(client, make_case, "target")
    with monkeypatch.context() as skipped:
        skipped.setattr(tracing, "after_import", lambda case, batch: 0)
        register(client, cid, ("reprint.csv", _ROTATED))
    _reopen(database)
    stale = graph(client, cid)
    assert stale["trace_stale"]
    for bound in (True, False):
        assert all(r.status_code == 409 for r in _files(client, cid, stale, bound=bound).values())
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    _usable(client, cid, _pending(client, cid, anchor, "target"), 1)


def test_same_order_survives_a_change_of_source_owner(client, make_case, database):
    cid, anchor, peer, first = _traced(client, make_case, "target")
    second = register(client, cid, ("same.csv", _book(*_ROWS).replace(b"\n", b"\r\n")))
    assert len(second["rows"]) == 5 and supports(client, cid, anchor) == 2
    assert _step(client, cid, anchor)["proof"]["certain"] == "100.00"
    assert withdraw(client, cid, first) == 200
    _reopen(database)
    view = graph(client, cid)
    assert not view["trace_stale"] and set(view["tracked_ids"]) == {int(anchor), int(peer)}
    assert supports(client, cid, anchor) == 1 and _step(client, cid, anchor)["proof"]["certain"] == "100.00"
