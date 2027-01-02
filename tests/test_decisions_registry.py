"""G1: 2+1 attempt receipts hold codes, booleans, counts and digests only. Synthetic only."""
import pytest

from app import db
from app.services.decisions import registry


BINDING = "a" * 64
OTHER = "b" * 64


def test_one_terminal_outcome_per_binding_and_a_new_binding_asks_again(make_case):
    case = make_case("Synthetic attempts")
    assert registry.terminal(case, "import", "m1:h2:c5", BINDING) is None
    registry.record(case, "import", "m1:h2:c5", binding_sha256=BINDING, outcome="undecided",
                    reason="first_disagree", gate_passed=False, counts={"sent_columns": 12, "truncated": 0},
                    material_sha256="c" * 64, runtime_revision="rt-1")
    assert registry.terminal(case, "import", "m1:h2:c5", BINDING) == {
        "outcome": "undecided", "reason": "first_disagree", "gate_passed": False,
        "counts": {"sent_columns": 12, "truncated": 0}, "material_sha256": "c" * 64, "runtime_revision": "rt-1"}
    # The same binding is replaced, never duplicated.
    registry.record(case, "import", "m1:h2:c5", binding_sha256=BINDING, outcome="adopted", gate_passed=True)
    assert registry.terminal(case, "import", "m1:h2:c5", BINDING)["outcome"] == "adopted"
    assert registry.terminal(case, "import", "m1:h2:c5", OTHER) is None
    assert registry.terminal(case, "pair", "m1:h2:c5", BINDING) is None
    assert registry.outcomes(case, "import") == {"adopted": 1}


def test_a_cannot_tell_with_an_unread_locating_tool_is_asked_again_only_so_often(make_case):
    case = make_case("Synthetic unread library")
    unread = {"review_stage_locating_tool_unread": 1, "review_library_unread": 1}

    def end():
        registry.record(case, "pair", "g7", binding_sha256=BINDING, outcome="undecided",
                        reason="investigation_tool_failed", gate_passed=False, counts=dict(unread))
        return registry.terminal(case, "pair", "g7", BINDING)

    # Asked, then asked again twice. Unfinished after the first two; ending the same way the third time it
    # is left with the user as undecided and is settled, so nothing asks it for ever.
    seen = [end() for _ in range(registry.UNREAD_ASKS + 1)]
    assert [row["outcome"] for row in seen] == ["failed"] * registry.UNREAD_ASKS + ["undecided"]
    assert [row["counts"]["review_locating_unread_asked"] for row in seen] == [1, 2, 3]
    assert seen[-1]["outcome"] in registry.SETTLED and seen[-1]["reason"] == "investigation_tool_failed"
    # Another failure of a tool is no such end and stays unfinished, but the count stays with the binding: one
    # more unread end after it is settled at once. A new binding starts afresh.
    registry.record(case, "pair", "g7", binding_sha256=BINDING, outcome="undecided",
                    reason="investigation_tool_failed", gate_passed=False, counts={"review_tool_calls": 1})
    between = registry.terminal(case, "pair", "g7", BINDING)
    assert between["outcome"] == "failed" and between["counts"]["review_locating_unread_asked"] == 3
    again = end()
    assert again["outcome"] == "undecided" and again["counts"]["review_locating_unread_asked"] == 4
    registry.record(case, "pair", "g7", binding_sha256=OTHER, outcome="undecided",
                    reason="investigation_tool_failed", gate_passed=False, counts=dict(unread))
    assert registry.terminal(case, "pair", "g7", OTHER)["counts"]["review_locating_unread_asked"] == 1


def test_attempts_stay_in_their_case_and_leave_with_it(make_case):
    first, second = make_case("Synthetic attempts A"), make_case("Synthetic attempts B")
    for case in (first, second):
        registry.record(case, "pair", "g7", binding_sha256=BINDING, outcome="failed", reason="runtime_failed")
    with db.transaction() as con:
        registry.delete_case(con, first)
    assert registry.terminal(first, "pair", "g7", BINDING) is None
    assert registry.terminal(second, "pair", "g7", BINDING)["reason"] == "runtime_failed"


@pytest.mark.parametrize("change", [
    {"domain": "ledger"},
    {"position": "第3列"},
    {"position": "C5 本方账号"},
    {"binding_sha256": "A" * 64},
    {"outcome": "maybe"},
    {"outcome": "adopted", "reason": "first_disagree"},
    {"outcome": "undecided", "reason": None},
    {"reason": "两首不一致"},
    {"reason": "synthetic_unregistered_code"},
    {"gate_passed": 1},
    {"counts": {"rows": -1}},
    {"counts": {"rows": 1.5}},
    {"counts": {"rows": True}},
    {"counts": {"样值": 1}},
    {"counts": ["rows"]},
    {"material_sha256": "SYN-ACCOUNT-0001"},
    {"runtime_revision": "rev with space"},
])
def test_only_codes_booleans_counts_and_digests_are_recorded(make_case, change):
    case = make_case("Synthetic attempt shapes")
    values = {"domain": "import", "position": "m1:h2:c5", "binding_sha256": BINDING, "outcome": "undecided",
              "reason": "first_disagree", "gate_passed": False, "counts": {"rows": 3},
              "material_sha256": "c" * 64, "runtime_revision": "rt-1", **change}
    domain, position = values.pop("domain"), values.pop("position")
    with pytest.raises(ValueError):
        registry.record(case, domain, position, **values)
    assert db.q_raw("select count(*) as n from model_attempts")[0]["n"] == 0


def test_deleting_a_case_through_the_product_removes_its_attempts(make_case):
    from app import case_packages
    first, second = make_case("Synthetic attempts deleted"), make_case("Synthetic attempts kept")
    for case in (first, second):
        registry.record(case, "import", "m1:h2:c5", binding_sha256=BINDING, outcome="undecided", reason="first_disagree")
    case_packages.delete_package_case(first)
    assert db.q_raw("select count(*) as n from model_attempts where case_id=?", [first])[0]["n"] == 0
    assert registry.terminal(second, "import", "m1:h2:c5", BINDING)["reason"] == "first_disagree"


def test_a_domain_registers_its_own_pending_reasons(make_case, monkeypatch):
    monkeypatch.setattr(registry, "_REASONS", set(registry._REASONS))
    case = make_case("Synthetic registered reason")
    with pytest.raises(ValueError):
        registry.record(case, "import", "m1:h2:c5", binding_sha256=BINDING, outcome="undecided",
                        reason="synthetic_column_proof_failed")
    registry.register_reasons({"synthetic_column_proof_failed"})
    registry.record(case, "import", "m1:h2:c5", binding_sha256=BINDING, outcome="undecided",
                    reason="synthetic_column_proof_failed")
    assert registry.terminal(case, "import", "m1:h2:c5", BINDING)["reason"] == "synthetic_column_proof_failed"
    with pytest.raises(ValueError):
        registry.register_reasons({"Not A Code"})


def test_reasons_fall_in_three_classes_and_keep_the_one_they_were_given():
    assert registry.reason_class("first_disagree") == "unfinished"
    registry.register_reasons({"synthetic_no_unique_answer"}, kind="undecidable")
    assert registry.reason_class("synthetic_no_unique_answer") == "undecidable"
    with pytest.raises(ValueError):
        registry.register_reasons({"synthetic_no_unique_answer"}, kind="improvable")
    # A base reason keeps its class too, and a refused registration registers nothing.
    with pytest.raises(ValueError):
        registry.register_reasons({"first_disagree", "synthetic_fresh"}, kind="undecidable")
    assert registry.reason_class("first_disagree") == "unfinished"
    with pytest.raises(ValueError):
        registry.reason_class("synthetic_fresh")
    with pytest.raises(ValueError):
        registry.register_reasons({"synthetic_other"}, kind="later")
    with pytest.raises(ValueError):
        registry.reason_class("never_registered_reason")
