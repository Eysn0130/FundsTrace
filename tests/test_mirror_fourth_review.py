"""Counterexamples of the external review's fourth pass of 2026-12-10 (on 11b0b52), synthetic, kept as the
reviewer wrote them (tests/fixtures/mirror_fourth_review.json: one case per entry, its files imported in
order; M8's two files as one folder). The original W2 controls keep their counts when backed by a scoped
clearing reference. The original excerpts are checked separately: a local serial alone cannot prove a pair.
In M7-outside, edge-121 and edge-clock-reversal the ledgers do not close. The records wait with a dot."""
import hashlib
import json
from pathlib import Path

import pytest

from mirror_order_evidence import clearing_register
from test_cross_source_support import register
from test_folder_evidence import accepted
from test_mirror_second_review import flows, state, trace_step

DATA = json.loads((Path(__file__).parent / "fixtures" / "mirror_fourth_review.json").read_text(encoding="utf-8"))


def load(client, make_case, case, *, scoped=False):
    cid = make_case(f"SYN fourth {case}" + (" clearing" if scoped else ""))
    members = []
    for name, digest in DATA["cases"][case].items():
        header, body = DATA["files"][digest]
        raw = (DATA["headers"][header] + "\n" + body).encode("utf-8")
        assert hashlib.sha256(raw).hexdigest()[:16] == digest
        members.append((name, raw))
    if scoped:
        # Keep the USD files intact. Put only the CNY entries in one
        # clearing register so that unscoped identities from separate
        # files never supply or invalidate its account coordinates.
        references = [1, None] if case.startswith("S1-") else [1, 2]
        register_rows = [(member, references) for member in members if not member[0].endswith("-usd.csv")]
        members = [member for member in members if member[0].endswith("-usd.csv")]
        members.append(clearing_register(*register_rows))
    if case.startswith("M8"):
        accepted(client, cid, members, scope_bank=None)
    else:
        for member in members:
            register(client, cid, member)
    return cid


SAME_PAIR = {
    # M1: two instructions, one row of each ledger: no number pairs them, no balance closes around them.
    "M1-cut": (2, "200.00", 1), "M1-full": (2, "200.00", 0),
    # M2: other-currency records give no coverage of the CNY ledger.
    # The two USD records of each day write one bank number at one second: they are asked about besides.
    "M2-boundary": (2, "200.00", 1), "M2-usd": (6, "200.00", 2), "M2-full": (6, "200.00", 1),
    # M3: batch, channel and template words name no transfer.
    "M3-batch": (2, "200.00", 1), "M3-batch-full": (2, "200.00", 0), "M3-batch-text": (2, "200.00", 1),
    "M3-generic": (2, "200.00", 1), "M3-cross-generic": (6, "204.00", 1), "M3-cross-channel": (6, "204.00", 1),
    "M3-cross-control": (6, "204.00", 1), "M3-cross-full": (8, "404.00", 0),
    # M4: a summary naming another payment's serial says nothing against the pair the serial column chose (v34):
    # M4-cross folds the pair of one serial, the 15th, though the payment's note names the receipt of the 20th.
    "M4-window": (4, "80.00", 1), "M4-window-control": (4, "80.00", 1),
    "M4-cross": (6, "204.00", 0), "M4-cross-control": (6, "204.00", 0),
    # M5: a number is counted on the whole relation, records other rules settled included.
    "M5-repeat": (7, "304.00", 1), "M5-full": (9, "504.00", 0), "M5-control": (7, "304.00", 1),
    # M6: nor does a coded summary the other ledger writes on another record (v34).
    "M6-wait": (6, "204.00", 0), "M6-control": (6, "204.00", 0),
    # M7: a minute as written is the whole minute; fractions of a second count.
    "M7-minute": (3, "300.00", 1), "M7-inside": (3, "300.00", 1), "M7-outside": (3, "300.00", 1),
    "M7-120p8": (2, "200.00", 1), "M7-121": (2, "200.00", 1),
    "M7-cross-ms": (4, "400.00", 1), "M7-cross-control": (4, "400.00", 1),
    # M8: a record whose event facts conflict still competes.
    "M8-conflict": (4, "401.00", 1), "M8-control": (4, "401.00", 1),
    "M8-balanced": (4, "401.00", 1), "M8-balanced-control": (4, "401.00", 1),
    # M9: accented Latin letters are code.
    "M9-latin": (2, "200.00", 1), "M9-ascii": (2, "200.00", 1),
    # S1: a far record of the other basis widens nothing near.
    "S1-offset": (3, "300.00", 0), "S1-control": (3, "300.00", 0),
    # The balance falls from 701 to 601 with the row that says 冲正: it takes back the receipt before it, and
    # neither counts (maintainer, 2026-12-24).
    "edge-east-120": (1, "100.00", 0), "edge-east-121": (1, "100.00", 0), "edge-west-120": (3, "300.00", 1),
    "edge-west-121": (3, "300.00", 1), "edge-date-reversal": (3, "300.00", 1), "edge-clock-reversal": (3, "300.00", 1),
}


EXCERPTS = {
    "M1-full": (4, "400.00", 1), "M2-full": (8, "400.00", 2), "M3-batch-full": (4, "400.00", 1),
    "S1-offset": (4, "400.00", 1), "S1-control": (4, "400.00", 1),
}


@pytest.mark.parametrize("case", sorted(SAME_PAIR))
def test_same_pair_counts(client, make_case, case):
    cid = load(client, make_case, case)
    if case in EXCERPTS:
        assert state(client, cid) == EXCERPTS[case]
        original = flows(client, cid)
        assert len(original) == EXCERPTS[case][0]
        assert all(item["mirror_peer_id"] is None for item in original)
        cid = load(client, make_case, case, scoped=True)
    assert state(client, cid) == SAME_PAIR[case]


@pytest.mark.parametrize("case", ["edge-east-120", "edge-east-121"])
def test_a_reversal_whose_original_is_not_in_the_table_waits_with_both(client, make_case, case):
    """The same files, but the balance rises to 801: the row took back another payment, not the receipt."""
    cid = make_case(f"SYN fourth orphan {case}")
    for name, digest in DATA["cases"][case].items():
        header, body = DATA["files"][digest]
        register(client, cid, (name, (DATA["headers"][header] + "\n" + body.replace(",601,CNY,REV-", ",801,CNY,REV-")).encode()))
    assert state(client, cid) == (3, "300.00", 1)


@pytest.mark.parametrize("case,serial", [("M4-window", "SYN-P001"), ("M7-cross-ms", "SYN-LOCAL1")])
def test_two_records_of_two_transfers_are_two_on_the_canvas(client, make_case, case, serial):
    """The reviewer's selections: the two rows are two transfers, drawn as two."""
    cid = load(client, make_case, case)
    ids = sorted(int(item["id"]) for item in flows(client, cid) if item["trade_no"] == serial)
    client.post("/api/track", json={"case_id": cid, "flow_ids": ids})
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert sum(edge["cnt"] for edge in graph["edges"]) == 2


# (case, anchor, direction) -> (status, score, certain)
TRACE = {
    ("T1-target-near", "SYN-ANCHOR1", "target"): ("pending", None, None),
    ("T1-source-near", "SYN-ANCHOR1", "source"): ("pending", None, None),
    # The account's own ledger holds no record of the anchor, only another's does: not three minutes, nor any time
    # between the two, tell when its money came or went (trace-window-v22).
    ("T1-target-far", "SYN-ANCHOR1", "target"): ("pending", None, None),
    ("T1-source-far", "SYN-ANCHOR1", "source"): ("pending", None, None),
    **{(case, anchor, direction): expected
       for case, expected in (("T2-minute", ("pending", None, None)), ("T2-inside", ("pending", None, None)),
                              ("T2-precise", ("proven", 100, "100.00")), ("T3-empty", ("pending", None, None)),
                              ("T3-dated", ("pending", None, None)), ("T3-elsewhere", ("proven", 100, "100.00")),
                              ("T4-bilateral", ("pending", None, None)), ("T4-identified", ("pending", None, None)),
                              ("T4-outside", ("proven", 100, "100.00")))
       for anchor, direction in (("SYN-IN1", "target"), ("SYN-OUT1", "source"))},
}


@pytest.mark.parametrize("case,anchor,direction", sorted(TRACE))
def test_trace_scores(client, make_case, case, anchor, direction):
    found = trace_step(client, load(client, make_case, case), anchor, direction)
    proof = found.get("proof") or {}
    assert (found["status"], proof.get("score"), proof.get("certain")) == TRACE[case, anchor, direction]
