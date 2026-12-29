from dataclasses import replace
import json

from app.services.decisions import investigate, pair_group
from . import books, cards, oracle, pairing, wire


def test_projection():
    cases = books.pairs()
    assert set(cases) == set(oracle.PAIR)
    for name, files in cases.items():
        n, pairs, totals = oracle.PAIR[name]
        result = pairing.check(files)
        assert len(result["scope"]) == n and result["pairs"] == pairs, name
        assert pairing.project(files, result["pairs"]) == totals, name
        assert pairing.check(files[::-1])["pairs"] == pairs, name
    # Swapping the beneficiary can never be detected by the total alone.
    assert pairing.project(cases["p03"], [(0, 1)]) == oracle.PAIR["p01"][2]
    assert not pairing.check(cases["p03"])["pairs"]


def test_pair_card_and_missing_rival():
    assert pair_group.MODEL_PATH is False
    packet, inquiry = cards.pair(books.pairs()["p02"])
    result = wire.probe(packet, (("R2", .93), ("R3", .88)), "DEFER")
    state = json.loads(json.loads(result["wire"])["state"])
    assert set(state["记录"]) == {"R1", "R2", "R3"}
    assert set(inquiry.dossier.rivals) == {"row:R2", "row:R3", "two:separate", "outside:rows"}
    assert state["记录"]["R3"]["按列顺序的原值"][5] == "24.68"
    reply = {"answer": "R2", "basis": ["R1", "R2"], "excluded": []}
    assert investigate.read_verdict(reply, inquiry.spec) is not None
    assert cards.structure(inquiry, reply, []) == "missing_rival"
    reply["excluded"] = [{"rival": k, "why": "reference_shared", "refs": ["R1", "R2", "R3"]}
                         for k in inquiry.spec.against["R2"]]
    assert cards.structure(inquiry, reply, []) == "missing_read"
    reads = [("compare_cells", "synthetic", [(*inquiry.dossier.refs[k], 1) for k in ("R1", "R2", "R3")])]
    assert cards.structure(inquiry, reply, reads) == "requires_program_proof"
    assert pairing.check(books.pairs()["p02"])["pairs"] == []
    assert cards.structure(inquiry, dict(answer="DEFER", basis=["R1"], excluded=[]), []) == "abstained"


def test_no_silent_clipping():
    assert cards.pair(((books.P,), (books.Q,)*24))[0] is None
    huge = replace(books.P, ref="x"*7000)
    card, inquiry = cards.pair(((huge,), (books.Q,)))
    assert not inquiry.dossier.over and "未列出的列号" in inquiry.dossier.text
    assert card is None
    assert cards.pair(((replace(books.P, memo="x"*7000),), (books.Q,)))[0] is None
