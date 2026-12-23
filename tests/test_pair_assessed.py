"""One payment and one receipt, one closed ledger: from the question to the receipt, readback and withdrawal."""
import json

import pytest

from app import db
from app.services.decisions import calibration, card_queue, pair_assessed, pair_group, queue, registry
from test_cross_source_support import cold_reopen, register
from test_mirror_pending_groups import decide
from test_mirror_second_review import A, B, Z, book, row, state
from test_pair_group import _question
from test_product_card_queue import calibrate, local, _settled
from test_trace_review import review

C = "SYN-C-0003"


@pytest.fixture(autouse=True)
def model_path(monkeypatch):
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)


def _books(client, make_case, paid=(), received=(), summary=("", ""), clocks=("10:00:00", "10:00:05"),
           name="Synthetic one closed ledger"):
    """The payer's ledger closes around its 43; the payee's extract stops at the receipt."""
    cid = make_case(name)
    left = [row("09:00:00", A, Z, "借", 1, 1000), row(clocks[0], A, B, "借", 43, 957, "SN-P008", summary[0]), *paid,
            row("11:00:00", A, Z, "贷", 1, 958)]
    right = [*received, row(clocks[1], B, A, "贷", 43, 543, "SN-R009", summary[1])]
    ours, theirs = register(client, cid, book("debit.csv", left)), register(client, cid, book("credit.csv", right))
    return cid, int(ours["rows"][3]["flow_id"]), int(theirs["rows"][max(theirs["rows"])]["flow_id"])


def _runtime(local, monkeypatch, path=pair_assessed.NEAR_PATH, choice="R2"):
    runtime = local()
    entry = calibrate(monkeypatch, runtime, "pair", pair_assessed.CLAIM, path, _question())
    runtime.response = choice
    return runtime, entry


def _decisions(cid):
    return db.q_raw("select actor,verdict,basis_json from mirror_decisions where case_id=? order by seq", [cid])


def test_an_assessed_pair_is_written_read_back_cold_and_overturned(client, database, make_case, local, monkeypatch):
    cid, anchor, peer = _books(client, make_case)
    before = state(client, cid)
    assert before[2] == 1
    runtime, entry = _runtime(local, monkeypatch)
    card = review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted" and len(runtime.seen) == 2
    [written] = _decisions(cid)
    proof = json.loads(written["basis_json"])["model_proof"]
    assert (written["actor"], written["verdict"], proof["level"]) == ("model", "same", "assessed")
    assert (proof["claim"], proof["path"], proof["unit"]) == (entry.claim, entry.path, calibration.unit_code(entry))
    assert not any(text in written["basis_json"] for text in (A, B, "SN-P008", "SN-R009"))
    folded = state(client, cid)
    assert folded[0] == before[0] - 1 and folded[2] == 0
    cold_reopen(database)
    assert state(client, cid) == folded
    [group] = review(client, cid, peer)["mirror_groups"]
    assert group["verdict"] == "same" and not calibration.paused(entry)
    assert decide(client, cid, group, "separate").status_code == 200
    assert state(client, cid) == (*before[:2], 0) and calibration.paused(entry)
    # The unit writes nothing more, in any case of this computer.
    other, second, _ = _books(client, make_case, name="Synthetic second case")
    review(client, other, second)
    assert _settled(client, other, "pair")["reason"] == "assessed_paused" and not _decisions(other)
    assert registry.reason_class("assessed_paused") == "improvable"


def test_without_a_calibrated_unit_nothing_is_written(client, make_case, local, monkeypatch):
    cid, anchor, _ = _books(client, make_case)
    _runtime(local, monkeypatch, path=pair_assessed.REACH_PATH)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == "first_vote_unmeasured" and not _decisions(cid)


@pytest.mark.parametrize("change,reason", [
    ({"summary": ("", "代付货款")}, "pair_text_objects"),
    ({"summary": ("退回", "")}, "pair_text_objects"),
    ({"summary": ("第 1 期 AB01", "第 2 期 AB02")}, "pair_text_objects"),
    ({"clocks": ("10:01:00", "10:00:05")}, "pair_order_unproved"),
    # A receipt of the amount that writes no payer may be the payment's own.
    ({"received": [["2041-03-02 08:00:00", B, "合成乙", "", "", "贷", "43.00", "500", "CNY", "SN-R001", "转账", ""]]},
     "pair_rival_open"),
])
def test_what_the_originals_leave_open_asks_no_model_and_keeps_its_own_reason(
        client, make_case, local, monkeypatch, change, reason):
    cid, anchor, _ = _books(client, make_case, **change)
    before = state(client, cid)
    assert before[2] == 1
    runtime, _ = _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == reason
    assert not runtime.seen and not _decisions(cid) and state(client, cid) == before


def test_a_posting_naming_somebody_else_is_no_rival(client, make_case, local, monkeypatch):
    cid, anchor, _ = _books(client, make_case, received=[row("08:00:00", B, C, "贷", 43, 500, "SN-R001")])
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"


def test_a_competition_that_changes_before_the_write_is_refused(client, make_case, local, monkeypatch):
    cid, anchor, _ = _books(client, make_case)
    _runtime(local, monkeypatch)
    real, calls = pair_assessed.verify, []

    def verify(*args):
        held = real(*args)
        calls.append(held)
        # The third check is the one inside the final transaction: precheck, answer, authorization.
        return held._replace(scope_digest="0" * 64) if len(calls) == 3 else held

    monkeypatch.setattr(pair_assessed, "verify", verify)
    review(client, cid, anchor)
    _settled(client, cid, "pair")
    assert len(calls) == 3 and not _decisions(cid)


def test_competition_lists_every_posting_an_independent_search_finds(client, make_case):
    extra = [row("08:00:00", B, A, "贷", 43, 457, "SN-R001"), row("08:10:00", B, C, "贷", 43, 500, "SN-R002"),
             row("08:20:00", B, A, "贷", 7, 507, "SN-R003"), row("08:30:00", B, A, "借", 7, 500, "SN-R004")]
    cid, anchor, peer = _books(client, make_case, received=extra)
    rows = {r["id"]: r for r in db.q_raw("select * from effective_flows where case_id=?", [cid])}
    pair = rows[anchor], rows[peer]
    found = {rival.flow_id: rival.why for rival in pair_assessed.competition(cid, pair)}
    expected = {key: "names_another" if C in (r["payer_account"], r["payee_account"]) else None
                for key, r in rows.items() if key not in (anchor, peer) and r["amount"] == 43
                and any(r["self_account"] == own["self_account"]
                        and (r["payer_account"] == own["self_account"]) == (own["payer_account"] == own["self_account"])
                        for own in pair)}
    assert len(expected) == 2 and found == expected


def test_neither_ledger_closed_needs_one_serial_no_other_posting_writes(client, make_case, local, monkeypatch):
    """The two extracts of the acceptance samples: the pair opens one book, and the serial is written alike."""
    from app import mirror_pairs

    def books(name, extra=()):
        cid = make_case(name)
        ours = register(client, cid, book("debit.csv", [row("09:10:00", A, B, "借", 43, 957, "SYNA001", "往来"),
                                                        row("10:00:00", A, Z, "借", 1, 956, "SYNA002")]))
        theirs = register(client, cid, book("credit.csv", [row("09:10:01", B, A, "贷", 43, 543, "SYNA001", "往来"),
                                                           row("14:00:00", B, Z, "借", 1, 542, "SYNB002"), *extra]))
        return cid, int(ours["rows"][2]["flow_id"]), int(theirs["rows"][2]["flow_id"])

    cid, anchor, _ = books("Synthetic shared serial")
    assert "ledger_unclosed" in mirror_pairs.unproven_reasons(cid)
    _runtime(local, monkeypatch, path=pair_assessed.SERIAL_PATH)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    # The same number on one more posting proves nothing.
    again, second, _ = books("Synthetic reused serial", [row("15:00:00", B, C, "借", 2, 540, "SYNA001")])
    review(client, again, second)
    assert _settled(client, again, "pair")["reason"] == "pair_ledger_open" and not _decisions(again)


def test_the_background_asks_without_a_card_and_an_opened_card_reuses_the_answer(
        client, make_case, local, monkeypatch):
    cid, anchor, peer = _books(client, make_case)
    runtime, _ = _runtime(local, monkeypatch, choice=card_queue._ABSTAIN)
    [position] = pair_group.feed(cid)
    assert pair_group.ask(client.app, cid, position)["state"] == "pending"
    assert _settled(client, cid, "pair")["outcome"] == "undecided" and len(runtime.seen) == 2
    for opened in (anchor, peer):
        assert review(client, cid, opened)["review"]["model_check"]["state"] == "unresolved"
    assert len(runtime.seen) == 2
    assert pair_group.ask(client.app, cid, "group:" + "0" * 64) is None


def test_the_background_writes_what_the_card_would(client, make_case, local, monkeypatch):
    cid, _, _ = _books(client, make_case)
    before = state(client, cid)
    _runtime(local, monkeypatch)
    [position] = pair_group.feed(cid)
    pair_group.ask(client.app, cid, position)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert state(client, cid)[0] == before[0] - 1 and pair_group.feed(cid) == []


def test_a_model_never_takes_a_record_the_user_paired(client, make_case, local, monkeypatch):
    """The user's own "same" waits while its evidence is withdrawn; its record is still the user's."""
    from fastapi import HTTPException
    from app import mirror_pairs
    from app.services.cases import ServiceError

    cid, anchor, peer = _books(client, make_case)
    [group] = mirror_pairs.groups_for_rows(cid, [anchor])
    monkeypatch.setattr(mirror_pairs, "_user_paired", lambda case_id, named: named == {anchor, peer})
    with pytest.raises((HTTPException, ServiceError)):
        mirror_pairs.decide(cid, group["group_key"], [anchor, peer], "same",
                            review(client, cid, anchor)["analysis_revision"], scope="pair", actor="model",
                            model_proof={"revision": mirror_pairs._model_revision(cid)})
    assert not _decisions(cid)
