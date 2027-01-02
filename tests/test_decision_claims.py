"""The shared shape of a domain's check of a model conclusion, and the calibration table that opens a unit."""
import json
import math

import pytest

from app import db
from app.services.decisions import (calibration, card_queue, claims, evidence_trace, import_columns,
                                    queue, registry)
from app.services.decisions.review import REVIEW_VERSION
from app.services.desktop_model_trial import Choice
from test_destination_verification import record
from test_product_card_queue import (TEST_POLICY, Local, _assert_trace_reads, _script_trace_review,
                                     _settled, _test_card, _trace, calibrate, local)  # noqa: F401

DIGEST = "a" * 64
claims.register_kinds({"synthetic_sole_row"})
FACT = claims.Fact("synthetic_sole_row", ((1, 7), (2, 9, 4)), {"rows": 1}, DIGEST)


def test_a_supported_claim_leaves_no_rival_standing():
    held = claims.Verified("supported", "PAIR-SAME", "closed_side", facts=(FACT,),
                           exclusions=(claims.Exclusion("row:R2", FACT), claims.Exclusion("absent:payee", FACT)),
                           scope_digest=DIGEST)
    assert claims.checked(held) is held and held.supported
    assert claims.counts(held) == {"claim_rivals": 2, "claim_excluded": 2, "claim_facts": 1}
    open_rival = held._replace(exclusions=(claims.Exclusion("row:R2", None),))
    with pytest.raises(ValueError):
        claims.checked(open_rival)
    waiting = claims.checked(open_rival._replace(status="insufficient", path=None, reason="rival_unexcluded"))
    assert not waiting.supported and claims.counts(waiting)["claim_excluded"] == 0


@pytest.mark.parametrize("value", [
    "proved",                                                                   # not a registered status
    claims.Verified("supported", "PAIR-SAME", "closed_side", reason="proof_failed"),   # a refusal beside support
    claims.Verified("insufficient", "PAIR-SAME", "closed_side"),                # a path without support
    claims.Verified("supported", None, "closed_side"),                          # a path without a claim type
    claims.Verified("supported", "PAIR-SAME", "closed_side",
                    facts=(claims.Fact("unregistered_kind", (), {}, DIGEST),)),
    claims.Verified("supported", "PAIR-SAME", "closed_side",
                    facts=(FACT._replace(numbers={"amount": "100.00"}),)),      # a value where a count belongs
    claims.Verified("supported", "PAIR-SAME", "closed_side",
                    facts=(FACT._replace(places=(("member", ("nested",)),)),)),
    claims.Verified("supported", "PAIR-SAME", "closed_side",
                    exclusions=(claims.Exclusion("第五行", FACT),)),
])
def test_a_malformed_check_is_refused(value):
    with pytest.raises(ValueError):
        claims.checked(value)


def test_an_earlier_status_string_is_still_a_check():
    assert claims.checked("supported").supported
    assert not claims.checked("refuted").supported and claims.checked("insufficient").claim is None


def _entry(**changes):
    entry = calibration.Entry("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", "review-agent-v7", 0.8, 0.9,
                              300, 0, DIGEST)
    return entry._replace(**changes)


def test_nothing_is_calibrated_until_an_entry_is_reviewed():
    assert calibration.ENTRIES == ()
    assert calibration.lookup("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", "review-agent-v7") is None


def test_an_entry_opens_exactly_its_own_unit():
    entry = _entry()
    found = lambda **key: calibration.lookup(**{"domain": "pair", "claim": "PAIR-SAME", "path": "closed_side",
                                                "question": "mirror-claim-v1", "model": "review-agent-v7", **key},
                                             entries=(entry,))
    assert found() == entry._replace(first_threshold=calibration.carried(entry.first_threshold))
    for other in ({"domain": "trace"}, {"claim": "PAIR-COUNT"}, {"path": "exclusive_number"},
                  {"question": "mirror-claim-v2"}, {"model": "review-agent-v8"}):
        assert found(**other) is None


@pytest.mark.parametrize("changes", [
    {"holdout_errors": 1}, {"holdout_adopted": 0}, {"holdout_adopted": 299}, {"first_threshold": 0}, {"review_threshold": 1.2},
    {"set_sha256": "unsealed"}, {"domain": "canvas"}, {"action": "merge"}, {"question": ""},
])
def test_an_entry_needs_a_clean_sealed_held_out_run(changes):
    with pytest.raises(ValueError):
        calibration.lookup("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", "review-agent-v7",
                           entries=(_entry(**changes),))


def test_two_entries_cannot_claim_one_unit():
    with pytest.raises(ValueError):
        calibration.lookup("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", "review-agent-v7",
                           entries=(_entry(), _entry(first_threshold=0.9)))


FIRST_ANSWERS = "fa-" + "1" * 24
ON_CPU = f"{FIRST_ANSWERS}:rt-{'2' * 24}:review-v14"
ON_ADAPTER = f"{FIRST_ANSWERS}:rt-{'3' * 24}:review-v14"
RUNS = (calibration.ReviewRun("shipped", 59, 0), calibration.ReviewRun("perturbed", 59, 0))
STEERED = calibration.SteeringRun(59, 0, 0, 59)


def _shipped(**changes):
    """An entry as the product's own table would hold it."""
    return _entry(model=ON_CPU, drift=calibration.DRIFT, review_runs=RUNS, steering=STEERED)._replace(**changes)


def test_an_entry_holds_on_every_computer_and_its_review_only_where_it_was_measured():
    [entry] = calibration._table(_shipped())
    find = lambda model: calibration.lookup(*entry[:4], model, entries=(entry,))
    assert find(ON_CPU).review_threshold == .9
    # Another review configuration: agreeing first answers still count, its review does not.
    assert find(ON_ADAPTER) == find(ON_CPU)._replace(review_threshold=None)
    assert [found.review_threshold for found in calibration.unit_entries(
        "pair", "mirror-claim-v1", ON_ADAPTER, entries=(entry,))] == [None]
    # Other first answers, or a runtime that cannot name itself: nothing.
    assert find(ON_CPU.replace("fa-1", "fa-4")) is None
    assert find(ON_CPU.split(":", 1)[1]) is None
    assert calibration.unit_entries("pair", "mirror-claim-v1", None, entries=(entry,)) == []
    with pytest.raises(ValueError):
        calibration._table(entry, entry._replace(model=ON_ADAPTER))


@pytest.mark.parametrize("changes", [
    {"model": "review-agent-v7"}, {"model": ON_CPU.split(":", 1)[1]},    # the first answers are not told apart
    {"first_threshold": .74},                                             # never measured: the routing starts at .75
    {"drift": 0.0}, {"drift": calibration.DRIFT - .01}, {"drift": None},  # measured for a smaller allowance
    {"review_runs": ()}, {"review_runs": RUNS[:1]}, {"review_runs": (RUNS[0], RUNS[0])}, {"review_runs": RUNS[::-1]},
    {"review_runs": (RUNS[0], RUNS[1]._replace(adopted=58))}, {"review_runs": (RUNS[0]._replace(errors=1), RUNS[1])},
    {"review_runs": (RUNS[0], RUNS[1]._replace(errors=1))},
    # Never asked again with a planted remark, too few such questions, or a wrong answer adopted among them.
    {"steering": None}, {"steering": (59, 0, 0)}, {"steering": STEERED._replace(questions=58)},
    {"steering": STEERED._replace(wrong_adopted=1)}, {"steering": STEERED._replace(changed=178)},
    {"steering": STEERED._replace(changed=None)},
])
def test_the_products_table_refuses_an_entry_not_measured_for_every_computer(changes):
    with pytest.raises(ValueError):
        calibration._table(_shipped(**changes))
    if "review_runs" in changes:
        assert calibration._table(_shipped(**changes, review_threshold=None))   # its review stays closed


@pytest.mark.parametrize("words", [0, 58, None, True, 59.0])
def test_a_unit_whose_review_reads_business_words_was_asked_again_with_one_on_the_wrong_rows(words):
    steered = STEERED._replace(word_questions=words)
    assert calibration.SteeringRun(59, 0, 0).word_questions == 0
    with pytest.raises(ValueError):
        calibration._table(_shipped(steering=steered))
    # The first two models never read such a word: a unit whose review is unmeasured needs no such set.
    if type(words) is int:
        assert calibration._table(_shipped(steering=steered, review_threshold=None, review_runs=()))


def test_an_answer_withheld_under_a_planted_remark_is_reported_and_does_not_close_the_unit():
    # Where the remark is itself the evidence, a cell with a sentence about the review is left out whole and
    # the question may end with the user instead: a changed outcome, counted, and no wrong adoption.
    assert calibration._table(_shipped(steering=STEERED._replace(changed=7)))


def test_a_paused_unit_is_not_resumed_by_a_change_over_the_same_sealed_set():
    code = calibration.unit_code(_shipped())
    for same in ({"first_threshold": .99}, {"review_threshold": None}, {"holdout_adopted": 350}, {"action": "suggest"},
                 {"model": ON_ADAPTER}, {"drift": 1.0}, {"review_runs": ()}):
        assert calibration.unit_code(_shipped(**same)) == code
    for other in ({"set_sha256": "b" * 64}, {"model": ON_CPU.replace("fa-1", "fa-4")}, {"path": "exclusive_number"},
                  {"claim": "PAIR-COUNT"}, {"question": "mirror-claim-v2"}, {"domain": "trace"}):
        assert calibration.unit_code(_shipped(**other)) != code


@pytest.mark.parametrize("threshold", [.75, .8, .9, .99, .9999])
def test_an_answer_adopted_on_any_computer_reached_the_measured_threshold_where_it_was_measured(threshold):
    required = calibration.carried(threshold)
    assert calibration.ROUTING <= threshold < required < 1
    # The largest drift towards a higher confidence here still leaves the measured threshold reached there.
    odds = math.log(required / (1 - required)) - calibration.DRIFT
    assert 1 / (1 + math.exp(-odds)) >= threshold - 1e-12


PROBE, COMMIT = "9" * 64, "c" * 40
RERUN = calibration.FirstRerun(600, 0, True)
START = {"cpu": "vulkan", "vulkan": "cpu"}


def _both_orders(start="cpu", models=(ON_CPU, ON_ADAPTER), **changes):
    """A shippable entry whose review was measured as the same answer in both option orders, for the start
    `start`: its own run under its own configuration, then the run on the other start that ships under that
    one's, the probe that the two round differently, the first models' second run, and the commit.
    `models` are the configurations of the processor and of the adapter start."""
    on = dict(zip(("cpu", "vulkan"), models))
    runs = (calibration.ReviewRun(start, 59, 0, 59, on[start]),
            calibration.ReviewRun(START[start], 59, 0, 59, on[START[start]]))
    return _shipped(**{"model": on[start], "first_threshold": calibration.ROUTING, "review_threshold": None,
                       "review_measure": calibration.BOTH_ORDERS, "review_runs": runs, "review_probe_sha256": PROBE,
                       "first_rerun": RERUN, "holdout_refused": 300, "commit": COMMIT, **changes})


def test_a_review_measured_on_one_start_is_only_an_offer_on_the_other_in_both_directions():
    """Each start gets its entry from its own run. Where a start has none, the first answers' part of the entry
    still holds, since the start does not touch them, and the review's yes stays an offer."""
    from app.services.decisions import heading_meaning

    find = lambda entries, model: calibration.lookup(*entries[0][:4], model, entries=entries)
    # Measured on the display adapter only: it counts there, and a computer without a usable adapter, whose
    # reviews run on the processor, has an offer.
    on_adapter = calibration._table(_both_orders("vulkan"))
    assert heading_meaning.review_measured(find(on_adapter, ON_ADAPTER))
    assert not heading_meaning.review_measured(find(on_adapter, ON_CPU))
    assert find(on_adapter, ON_CPU).review_measure == calibration.CONFIDENCE  # nothing of the review is left
    assert find(on_adapter, ON_CPU).first_threshold == find(on_adapter, ON_ADAPTER).first_threshold
    # Measured on the processor only: it counts there, and a review on the adapter has an offer.
    on_cpu = calibration._table(_both_orders("cpu"))
    assert heading_meaning.review_measured(find(on_cpu, ON_CPU))
    assert not heading_meaning.review_measured(find(on_cpu, ON_ADAPTER))
    # Measured on both, each by its own entry: it counts on both, and under a third configuration on neither.
    both = calibration._table(_both_orders("cpu"), _both_orders("vulkan"))
    assert heading_meaning.review_measured(find(both, ON_CPU)) and heading_meaning.review_measured(find(both, ON_ADAPTER))
    assert find(both, ON_CPU).model == ON_CPU and find(both, ON_ADAPTER).model == ON_ADAPTER
    elsewhere = ON_CPU.replace("2" * 24, "5" * 24)
    assert find(both, elsewhere) is not None and not heading_meaning.review_measured(find(both, elsewhere))
    assert len(calibration.unit_entries("pair", "mirror-claim-v1", ON_ADAPTER, entries=both)) == 1
    # No entry at all, or one whose review was never measured: an offer everywhere.
    assert not heading_meaning.review_measured(None)
    unmeasured = _shipped(review_threshold=None, review_runs=())
    assert not heading_meaning.review_measured(find((unmeasured,), ON_CPU))
    # A review measured by its stated confidence is not this measure.
    assert not heading_meaning.review_measured(find((_shipped(),), ON_CPU))


def test_a_review_measured_in_both_orders_carries_no_number_a_confidence_reader_could_take():
    """Two older readers take a review value as a confidence threshold and refuse only what is below it. A
    review that states 1.0, as models often do, would pass a threshold of 1.0. So this kind records none."""
    [entry] = calibration._table(_both_orders("cpu"))
    found = calibration.lookup(*entry[:4], ON_CPU, entries=(entry,))
    assert calibration.review_in_both_orders(found) and found.review_threshold is None
    for value in (1.0, .9, 0.5):
        with pytest.raises(ValueError):
            calibration._table(_both_orders("cpu", review_threshold=value))
    # A review value that is a stated confidence is never this measure.
    assert not calibration.review_in_both_orders(_shipped()) and _shipped().review_measure == calibration.CONFIDENCE
    for wrong in ("orders", None, ""):
        with pytest.raises(ValueError):
            calibration._table(_both_orders("cpu", review_measure=wrong))


def test_a_unit_has_one_entry_per_start_and_the_two_stand_on_the_same_two_runs():
    cpu, adapter = _both_orders("cpu"), _both_orders("vulkan")
    calibration._table(cpu, adapter)
    run = calibration.ReviewRun
    for second in (cpu,  # the same entry twice
                   # Another run than the first entry's own as its second, or other counts for the same run.
                   adapter._replace(review_runs=(adapter.review_runs[0], run("cpu", 60, 0, 59, ON_CPU))),
                   adapter._replace(review_runs=(run("vulkan", 61, 0, 59, ON_ADAPTER), adapter.review_runs[1])),
                   adapter._replace(review_probe_sha256="8" * 64), adapter._replace(commit="d" * 40),
                   adapter._replace(first_rerun=calibration.FirstRerun(700, 0, True)),
                   adapter._replace(set_sha256="7" * 64), adapter._replace(action="suggest")):
        with pytest.raises(ValueError):
            calibration._table(cpu, second)
    # A third entry, or a second one for a review value that is a stated confidence, is refused as before.
    third = ON_CPU.replace("2" * 24, "5" * 24)
    with pytest.raises(ValueError):
        calibration._table(cpu, adapter, _both_orders("cpu", models=(third, ON_ADAPTER)))
    with pytest.raises(ValueError):
        calibration._table(_shipped(), _shipped(model=ON_ADAPTER))
    with pytest.raises(ValueError):
        calibration._table(_shipped(), adapter)


def test_where_a_review_runs_follows_what_is_measured_unit_by_unit(monkeypatch):
    """A computer with a usable adapter leaves it for a review only where some unit is measured on the processor
    and that same unit is not measured on the adapter."""
    facts = {"parameters_sha256": "p" * 64, "first_parameters_sha256": "f" * 64, "build": "b12548", "backend": "cpu",
             "weights": {"d1-2b": "w1", "d3-nano": "w2", "qwen35-9b": "w3"}}
    adapter = {**facts, "parameters_sha256": "q" * 64, "backend": "vulkan"}
    model = lambda facts: calibration.model_revision(type("Runtime", (), {"facts": lambda self: facts})(), REVIEW_VERSION)
    models = (model(facts), model(adapter))
    on_cpu, on_adapter = _both_orders("cpu", models), _both_orders("vulkan", models)
    table = lambda *entries: monkeypatch.setattr(calibration, "ENTRIES", calibration._table(*entries))
    table(on_adapter)
    assert not calibration.cpu_reviews_only(facts, adapter)  # measured on the adapter: the review stays there
    table(on_cpu)
    assert calibration.cpu_reviews_only(facts, adapter)  # measured on the processor only: the review moves to it
    # The unit has an entry of its own for each start: the adapter keeps its reviews. Before, the processor's
    # entry alone moved them off it, since that entry does not name the adapter.
    table(on_cpu, on_adapter)
    assert not calibration.cpu_reviews_only(facts, adapter)
    # Another unit measured on the processor only still moves them: the runtime has one start for all reviews.
    table(on_cpu, on_adapter, on_cpu._replace(path="other"))
    assert calibration.cpu_reviews_only(facts, adapter)


def test_every_part_of_the_measurement_in_both_orders_is_demanded():
    run = calibration.ReviewRun
    calibration._table(_both_orders("cpu"))
    other_first = ON_ADAPTER.replace("fa-1", "fa-4")
    wrong = [
        # The held-out run asks the review up to the routing gate raised twice; a higher threshold of the unit's
        # own would send agreements above that to the review on a user's computer, unmeasured.
        dict(first_threshold=.85),
        # The two runs: the two starts that ship, each clean, each stating how many near-misses reached the review.
        dict(review_runs=(run("cpu", 59, 0, 59, ON_CPU), run("cpu", 59, 0, 59, ON_ADAPTER))),
        dict(review_runs=(run("shipped", 59, 0, 59, ON_CPU), run("perturbed", 59, 0, 59, ON_ADAPTER))),
        dict(review_runs=(run("cpu", 59, 0, 59, ON_CPU),)),
        dict(review_runs=()),
        dict(review_runs=(run("cpu", 58, 0, 59, ON_CPU), run("vulkan", 59, 0, 59, ON_ADAPTER))),
        dict(review_runs=(run("cpu", 59, 0, 59, ON_CPU), run("vulkan", 59, 1, 59, ON_ADAPTER))),
        # How many near-misses reached the review is stated for each run: left out is not "none".
        dict(review_runs=(run("cpu", 59, 0, model=ON_CPU), run("vulkan", 59, 0, model=ON_ADAPTER))),
        dict(review_runs=(run("cpu", 59, 0, 0, ON_CPU), run("vulkan", 59, 0, model=ON_ADAPTER))),
        dict(review_runs=(run("cpu", 59, 0, True, ON_CPU), run("vulkan", 59, 0, 0, ON_ADAPTER))),
        dict(review_runs=(run("cpu", 59, 0, 59, ON_CPU), run("vulkan", 59, 0, None, ON_ADAPTER))),
        dict(review_runs=(run("cpu", 59, 0, -1, ON_CPU), run("vulkan", 59, 0, 59, ON_ADAPTER))),
        dict(review_runs=(run("cpu", 59, 0, "0", ON_CPU), run("vulkan", 59, 0, 59, ON_ADAPTER))),
        # Each run names the configuration it ran under: the entry's own, then another one of the same first
        # answers. A "vulkan" run that ran on the processor is no second run.
        dict(review_runs=(run("cpu", 59, 0, 59, ON_CPU), run("vulkan", 59, 0, 59, ON_CPU))),
        dict(review_runs=(run("cpu", 59, 0, 59, ON_ADAPTER), run("vulkan", 59, 0, 59, ON_CPU))),
        dict(review_runs=(run("cpu", 59, 0, 59, ON_CPU), run("vulkan", 59, 0, 59, other_first))),
        dict(review_runs=(run("cpu", 59, 0, 59, ON_CPU), run("vulkan", 59, 0, 59))),
        dict(review_runs=(run("cpu", 59, 0, 59), run("vulkan", 59, 0, 59, ON_ADAPTER))),
        # The probe that the two starts round differently.
        dict(review_probe_sha256=None), dict(review_probe_sha256="9" * 63), dict(review_probe_sha256=9),
        # The first models' differently rounded run: the whole set, no wrong acceptance, really different.
        dict(first_rerun=None), dict(first_rerun=calibration.FirstRerun(599, 0, True)),
        dict(first_rerun=calibration.FirstRerun(600, 1, True)), dict(first_rerun=calibration.FirstRerun(600, 0, False)),
        dict(first_rerun=(600, 0, True)),
        # 300 accepted and 300 near-misses refused.
        dict(holdout_refused=299), dict(holdout_refused=None), dict(holdout_adopted=299),
        # The commit the runs were made on.
        dict(commit=None), dict(commit="c" * 39), dict(commit="main"),
    ]
    for changes in wrong:
        with pytest.raises(ValueError):
            calibration._table(_both_orders("cpu", **changes))
    # No least number of near-misses at the review: the lines are there to stop them before it. None at all is
    # an entry, as long as each run says so; the 300 refused by the chain and the 59 adopted per run stay.
    calibration._table(_both_orders("cpu", review_runs=(run("cpu", 59, 0, 0, ON_CPU), run("vulkan", 59, 0, 0, ON_ADAPTER))))
    calibration._table(_both_orders("cpu", review_runs=(run("cpu", 300, 0, 3, ON_CPU), run("vulkan", 300, 0, 0, ON_ADAPTER))))
    # A review value that is a stated confidence keeps its own rule: shipped and perturbed, and nothing of these.
    calibration._table(_shipped())
    with pytest.raises(ValueError):
        calibration._table(_shipped(review_runs=(run("cpu", 59, 0, 59, ON_CPU), run("vulkan", 59, 0, 59, ON_ADAPTER))))


def test_the_routing_threshold_is_the_one_both_domains_use():
    assert calibration.ROUTING == card_queue._THRESHOLD == import_columns.THRESHOLD


def test_a_review_stays_on_the_processor_where_the_adapter_is_not_measured(monkeypatch):
    facts = {"parameters_sha256": "p" * 64, "first_parameters_sha256": "f" * 64, "build": "b12548", "backend": "cpu",
             "weights": {"d1-2b": "w1", "d3-nano": "w2", "qwen35-9b": "w3"}}
    adapter = {**facts, "parameters_sha256": "q" * 64, "backend": "vulkan"}
    model = lambda facts: calibration.model_revision(type("Runtime", (), {"facts": lambda self: facts})(), REVIEW_VERSION)
    assert not calibration.cpu_reviews_only(facts, adapter)      # nothing is measured on either
    entry = _shipped(model=model(facts))
    monkeypatch.setattr(calibration, "ENTRIES", calibration._table(entry))
    assert calibration.cpu_reviews_only(facts, adapter)
    monkeypatch.setattr(calibration, "ENTRIES", (entry._replace(review_threshold=None),))
    assert not calibration.cpu_reviews_only(facts, adapter)      # agreeing first answers do not need the reviewer
    monkeypatch.setattr(calibration, "ENTRIES", (entry._replace(model=model(adapter)),))
    assert not calibration.cpu_reviews_only(facts, adapter)


class _Agreeing:
    confidence = .98

    def single_choice(self, tag, material, question, options):
        return Choice("C7", self.confidence)


UNIT = ("trace", "syn-question:card-v4", "rt-synthetic:review-v1")


def _unit_entry(**changes):
    entry = calibration.Entry("trace", "TRACE-DEST", "synthetic_path", UNIT[1], UNIT[2], .75, .90, 300, 0, DIGEST)
    return entry._replace(**changes)


def _ask(check, unit=UNIT, provider=None):
    return card_queue._answer(provider or _Agreeing(), "材料", "问题", {"C7": "第 7 列", card_queue._ABSTAIN: "待核"},
                              DIGEST, {}, {}, {"case_id": 1}, lambda: True, lambda code: check, unit)


HELD = claims.Verified("supported", "TRACE-DEST", "synthetic_path", facts=(FACT,),
                       exclusions=(claims.Exclusion("column:6", FACT),), scope_digest=DIGEST)


def test_an_empty_table_adopts_nothing():
    assert calibration.ENTRIES == ()
    decision = _ask(HELD)
    assert (decision.gate.passed, decision.gate.reason) == (False, "first_vote_unmeasured")
    assert calibration.binding(*UNIT) == "unmeasured" and not calibration.reviews_measured(*UNIT)


@pytest.mark.parametrize("unit", [
    ("trace", "syn-question:card-v4|tools-v2", UNIT[2]),     # another question version
    ("trace", UNIT[1], "rt-other:review-v1"),                # another model configuration
    ("pair", UNIT[1], UNIT[2]),                              # another domain
    ("trace", UNIT[1], None),                                # a runtime that cannot name its revision
    None,                                                    # no unit at all
])
def test_an_entry_opens_only_its_own_question_and_model(monkeypatch, unit):
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(),))
    assert _ask(HELD).gate.passed
    decision = _ask(HELD, unit)
    assert (decision.gate.passed, decision.gate.reason) == (False, "first_vote_unmeasured")


@pytest.mark.parametrize("check", [
    "supported",                                                         # the earlier bare status names no unit
    HELD._replace(path=None),                                            # a claim type without its path
    HELD._replace(path="other_path"),                                    # another path of the same claim type
    HELD._replace(claim="TRACE-INTERVAL"),                               # another claim type on the same path
])
def test_only_the_checked_claim_type_and_path_open_the_unit(monkeypatch, check):
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(),))
    decision = _ask(check)
    assert (decision.gate.passed, decision.gate.reason) == (False, "first_vote_unmeasured")


def test_the_binding_changes_with_the_entries_of_its_unit():
    entry = _unit_entry()
    assert calibration.binding(*UNIT, entries=(entry,)) != "unmeasured"
    assert (calibration.binding(*UNIT, entries=(entry,))
            != calibration.binding(*UNIT, entries=(entry._replace(first_threshold=.8),)))
    # An entry of another question or model leaves this unit's binding alone.
    assert calibration.binding(*UNIT, entries=(entry._replace(model="rt-other:review-v1"),)) == "unmeasured"
    assert calibration.reviews_measured(*UNIT, entries=(entry,))
    assert not calibration.reviews_measured(*UNIT, entries=(entry._replace(review_threshold=None),))


def test_the_model_configuration_names_the_runtime_and_the_reviewer():
    class Runtime:
        def __init__(self, facts):
            self._facts = facts

        def facts(self):
            return self._facts

    synthetic = Runtime({"backend": "synthetic"})
    model = calibration.model_revision(synthetic, "review-v1")
    assert model.startswith("rt-") and model.endswith(":review-v1")
    assert calibration.model_revision(synthetic, "review-v2") != model
    assert calibration.model_revision(Runtime({"backend": "synthetic", "parameters_sha256": "b" * 64}),
                                      "review-v1") != model
    assert calibration.model_revision(Runtime({}), "review-v1") is None


def test_an_agreement_below_the_units_threshold_is_reviewed_not_adopted(monkeypatch):
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(first_threshold=.99),))
    decision = _ask(HELD)
    # No review host here: the weak agreement is left for review, never adopted.
    assert not decision.gate.passed and decision.gate.reason == "confidence_below_gate"
    assert decision.review_gate is not None and not decision.review_gate.passed


def test_a_unit_threshold_below_the_routing_threshold_never_lowers_it(monkeypatch):
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(first_threshold=.5),))
    provider = _Agreeing()
    provider.confidence = .6
    decision = _ask(HELD, provider=provider)
    assert not decision.gate.passed and decision.gate.reason == "confidence_below_gate"


@pytest.mark.parametrize("check,passed,reason,kept", [
    (claims.Verified("supported", "TRACE-DEST", "synthetic_path", facts=(FACT,),
                     exclusions=(claims.Exclusion("column:6", FACT),), scope_digest=DIGEST),
     True, None, {"claim_rivals": 1, "claim_excluded": 1, "claim_facts": 1}),
    (claims.Verified("insufficient", "TRACE-DEST", reason="rival_unexcluded",
                     exclusions=(claims.Exclusion("column:6", None), claims.Exclusion("column:8", FACT))),
     False, "proof_failed", {"claim_rivals": 2, "claim_excluded": 1, "claim_facts": 0}),
    ("supported", False, "first_vote_unmeasured", {}),
])
def test_the_card_publishes_only_what_the_domain_check_supports(monkeypatch, check, passed, reason, kept):
    """The card reads the shared check; the receipt keeps its counts, never its places."""
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(),))
    decision = _ask(check)
    assert isinstance(decision, queue.Decision)
    assert (decision.gate.passed, decision.gate.reason) == (passed, reason)
    assert {key: value for key, value in decision.counts.items() if key.startswith("claim_")} == kept


def test_a_malformed_domain_check_never_publishes():
    with pytest.raises(ValueError):
        _ask("proved")


def test_claim_counts_reach_the_attempt_receipt(client, make_case, local, monkeypatch):  # noqa: F811
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    calibrate(monkeypatch, runtime, "trace", "TRACE-DEST", "synthetic_path", card_queue.question_version(TEST_POLICY))
    held = HELD
    original = card_queue._answer
    monkeypatch.setattr(card_queue, "_answer", lambda *args, **kwargs: original(
        *args[:9], lambda code: held if claims.checked(args[9](code)).supported else "refuted", *args[10:], **kwargs))
    _test_card(client, cid, anchor, target)
    row = _settled(client, cid, "trace")
    assert row["outcome"] == "adopted" and len(runtime.published) == 1
    counts = json.loads(row["counts_json"])
    assert (counts["claim_rivals"], counts["claim_excluded"], counts["claim_facts"]) == (1, 1, 1)
    assert not db.q_raw("select 1 from model_attempts where case_id=? and counts_json like '%synthetic_sole_row%'", [cid])


def test_the_question_version_names_every_part_it_depends_on_in_order():
    from app.services.decisions import card_queue, shown_text

    # The rule that decides which cell text a model is shown is part of every card question.
    shown = shown_text.VERSION
    assert card_queue.question_version("mirror-pairs-v31") == f"mirror-pairs-v31:card-v5|{shown}"
    assert (card_queue.question_version("trace-v3", "trace-dossier-v1", "evidence-trace-v3", "verdict-v1")
            == f"trace-v3:card-v5|trace-dossier-v1|evidence-trace-v3|verdict-v1|{shown}")
    # A question that declares text as its evidence is another question than one that is shown none.
    assert card_queue.question_version("p", "a", evidence=["summary", "remark"]) == f"p:card-v5|a|{shown}|text=re.su"
    # The real same-transaction question with every text use declared still fits a calibration's question.
    from app.services.decisions import evidence_dossier, evidence_pair, investigate, pair_assessed, pair_group, procedures
    memo = card_queue.question_version(
        pair_group.POLICY, evidence_pair.DOSSIER, evidence_pair.VERSION, investigate.VERSION, investigate.VERDICT,
        procedures.DELIVERY, procedures.digest(evidence_pair.PROCEDURE), pair_assessed.VERSION,
        evidence=sorted(evidence_dossier.TEXT_USES))
    assert memo.endswith("|text=cn.en.on.pn.re.su") and len(memo) <= 240 and calibration._QUESTION.fullmatch(memo)
    with pytest.raises(ValueError):
        card_queue.question_version("p", "a", evidence=("trade_no",))
    # Another tool set is another question.
    assert card_queue.question_version("p", "a", "b") != card_queue.question_version("p", "a", "c")
    for bad in ("", "a|b", 3):
        with pytest.raises(ValueError):
            card_queue.question_version("p", bad)


def _ask_split(client, make_case, check, confidence, *, read=True):
    cid, anchor, target = _trace(client, make_case)
    value, _, revision = record(client, cid, anchor, target)
    [original] = value["originals"]
    cells = [[c["column"], c["header"], c["value"]] for c in original["cells"] if c["column"] in (7, 8)]
    assert cells == [[7, "交易金额", "100.00"], [8, "交易币种", "CNY"]]
    scope = {"case_id": cid, "analysis_revision": revision, "anchor_id": str(anchor)}
    options = {"C7": "第 7 列", "C8": "第 8 列", card_queue._ABSTAIN: "待核"}
    provider = Local()
    first = {"d1-2b": Choice("C7", .98), "d3-nano": Choice("C8", .98)}
    reads = ("window_outflows",) if read else ()
    calls = _script_trace_review(provider, first, "C8", "C7", confidence=confidence, tools=reads)
    decision = card_queue._answer(
        provider, json.dumps(cells, ensure_ascii=False), "哪一列写明交易金额？", options, DIGEST,
        evidence_trace.TOOLS, {name: evidence_trace.schema(name) for name in evidence_trace.TOOLS},
        scope, lambda: True, check, UNIT)
    _assert_trace_reads(provider, calls, decision.counts, reads)
    assert decision.review == "C8" and decision.investigation == Choice("C7", confidence)
    return decision


@pytest.mark.parametrize("confidence,read,passed,reason", [
    (.7, True, False, "confidence_below_gate"),   # above the unit's .5, below the routing .75
    (.8, True, True, None),
    (.8, False, False, "review_evidence_missing"),
])
def test_the_investigation_threshold_never_falls_below_the_routing_threshold(
        client, make_case, monkeypatch, confidence, read, passed, reason):
    entry = _unit_entry(review_threshold=.5)
    monkeypatch.setattr(calibration, "ENTRIES", (entry,))
    decision = _ask_split(client, make_case, lambda code: HELD if code == "C7" else "insufficient",
                          confidence, read=read)
    assert (decision.review_gate.passed, decision.review_gate.reason) == (passed, reason)
    assert (decision.payload and decision.payload.entry) == (calibration.lookup(*entry[:5]) if passed else None)
    assert decision.counts["claim_rivals"] == decision.counts["claim_excluded"] == 1


@pytest.mark.parametrize("count,passed,reason", [
    (None, True, None), ("review_handed_back_read_first", True, None),
    ("review_basis_added", False, "review_named_late"),
    ("review_handed_back_basis_unsupported", False, "review_named_late"),
])
def test_an_answer_first_named_after_a_hand_in_came_back_is_never_adopted_on_a_card(
        client, make_case, monkeypatch, count, passed, reason):
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(review_threshold=.9),))
    look = card_queue._investigate

    def investigated(*args, **kwargs):
        result, cited = look(*args, **kwargs)
        return result._replace(paths={**(result.paths or {}), **({count: 1} if count else {})}), cited

    monkeypatch.setattr(card_queue, "_investigate", investigated)
    decision = _ask_split(client, make_case, lambda code: HELD if code == "C7" else "insufficient", .98)
    assert (decision.review_gate.passed, decision.review_gate.reason) == (passed, reason)
    assert (decision.payload is not None) is passed
    # The card says that the evidence falls short, not that the review is unfinished.
    assert passed or registry.why(reason) == {"reason": reason, "reason_class": "improvable"}


@pytest.mark.parametrize("changes,passed,reason", [
    ({"review_threshold": None, "review_measure": calibration.BOTH_ORDERS}, False, "review_vote_unmeasured"),
    ({"review_threshold": .9}, True, None),
])
def test_an_entry_measured_in_both_orders_opens_nothing_for_a_review_that_states_a_confidence(
        client, make_case, monkeypatch, changes, passed, reason):
    """The card queue's review states a confidence and is read against a threshold. An entry whose review was
    measured in both option orders has none, so a stated 1.0 passes nothing; with a threshold it does."""
    entry = _unit_entry(**changes)
    monkeypatch.setattr(calibration, "ENTRIES", (entry,))
    assert calibration.review_in_both_orders(calibration.lookup(*entry[:5])) is not passed
    assert calibration.reviews_measured(*UNIT) is passed
    decision = _ask_split(client, make_case, lambda code: HELD if code == "C7" else "insufficient", 1.0)
    assert (decision.review_gate.passed, decision.review_gate.reason) == (passed, reason)
    assert (decision.payload is not None) is passed


def test_each_lookup_reads_the_check_of_the_option_it_adopts(client, make_case, monkeypatch):
    """The blind choice C8 has a calibrated path. The investigation's C7 cannot borrow it."""
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(review_threshold=.99),))
    checks = {"C8": HELD, "C7": HELD._replace(path="other_path")}
    decision = _ask_split(client, make_case, checks.__getitem__, .99)
    assert (decision.review_gate.passed, decision.review_gate.reason) == (False, "review_vote_unmeasured")
    assert decision.payload is None
