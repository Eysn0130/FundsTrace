"""Synthetic model answers exercise the product write transaction, not model accuracy."""
from contextlib import contextmanager
from decimal import Decimal
import json

from app import db
from app.services.decisions import calibration, pair_group
from benchmarks.large_ledger import controls
from test_cross_source_support import cold_reopen
from test_mirror_pending_groups import decide
from test_mirror_second_review import A, B
from test_pair_assessed import _books, _decisions, _runtime
from test_product_card_queue import _settled, local
from test_registered_question_scale import _extend, _timing
from test_trace_review import review


def _check(client, case, n, folded):
    # Three one-yuan bookends and two observations of a 43-yuan transfer.
    expected = controls(n)
    expected["CNY"] = format(Decimal(expected["CNY"]) + (46 if folded else 89), ".2f")
    data = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert data["funds"]["observation_count"] == n + 5
    assert data["funds"]["count"]["upper"] == n + (4 if folded else 5)
    assert data["flows"] == n + (4 if folded else 5)
    assert {item["currency"]: item["amount"] for item in data["amount_totals"]} == expected


def test_registered_decision_receipt_reopens_and_a_person_can_overturn_it(
        client, database, make_case, local, monkeypatch):
    case, payer, payee = _books(client, make_case)
    n = _extend(case)
    _check(client, case, n, False)
    assert not _decisions(case)

    # The same opt-in synthetic unit as the small pair test. All checks of
    # competition, revision, authorization and adoption are the product's.
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)
    runtime, entry = _runtime(local, monkeypatch)
    room = db.case_headroom
    writes = []

    @contextmanager
    def measured(reason, case_id, **kwargs):
        if reason == "decision_adopt" and case_id == case:
            with _timing("recheck_and_commit"), room(reason, case_id, **kwargs):
                yield
            writes.append(reason)
        else:
            with room(reason, case_id, **kwargs):
                yield

    monkeypatch.setattr(db, "case_headroom", measured)
    with _timing("card_to_receipt"):
        with _timing("open_card"):
            review(client, case, payer)
        result = _settled(client, case, "pair")
    assert result["outcome"] == "adopted", result
    assert writes == ["decision_adopt"]
    assert [tag for tag, *_ in runtime.seen] == ["d1-2b", "d3-nano"]
    [record] = _decisions(case)
    proof = json.loads(record["basis_json"])["model_proof"]
    assert (record["actor"], record["verdict"], proof["level"]) == ("model", "same", "assessed")
    assert (proof["claim"], proof["path"], proof["unit"]) == (entry.claim, entry.path, calibration.unit_code(entry))
    assert proof["scope_digest"] and proof["witnesses"]
    assert not any(value in record["basis_json"] for value in (A, B, "SN-P008", "SN-R009"))
    _check(client, case, n, True)

    cold_reopen(database)
    with _timing("adoption_reopened"):
        _check(client, case, n, True)
        assert _decisions(case) == [record] and not calibration.paused(entry)
        [group] = review(client, case, payee)["mirror_groups"]
        assert group["verdict"] == "same"
    with _timing("overturn"):
        assert decide(client, case, group, "separate").status_code == 200
    cold_reopen(database)
    with _timing("overturn_reopened"):
        _check(client, case, n, False)
        original, user = _decisions(case)
        assert original == record and (user["actor"], user["verdict"]) == ("user", "separate")
        assert calibration.paused(entry)
