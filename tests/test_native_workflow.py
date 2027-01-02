"""Selection checks and the opt-in pytest guard for native.yml's paired statement runs."""
from collections import Counter
from fnmatch import fnmatchcase
import hashlib
import os
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
# The only tests that legitimately skip with FUNDS_TRACE_NATIVE=0. They must all run with 1.
NATIVE_ONLY = {
    "tests/test_statement_field_plan_112.py::test_no_reuse_after_rebinding_or_a_new_window",
    "tests/test_statement_field_plan_112.py::test_different_mappings_typed_cells_and_unavailable_accelerator_stay_in_python",
    "tests/test_statement_field_plan_112.py::test_bounds_and_plain_lexical_objects",
    "tests/test_statement_field_plan_112.py::test_an_uploaded_ordinary_ledger_keeps_the_fast_reader_for_every_row",
    "tests/test_statement_field_plan_112.py::test_a_card_side_reading_leaves_only_a_cards_rows_to_the_full_reader",
    "tests/test_statement_field_plan_112.py::test_an_accepted_binding_is_consumed_and_does_not_override_later_evidence",
    "tests/test_statement_field_plan_112.py::test_csv_projection_has_an_independent_off_switch_and_preserves_exact_cells",
    "tests/test_statement_field_plan_112.py::test_current_book_flags_require_consistent_plain_posted_balance_evidence",
    "tests/test_unit_scan_131.py::test_padded_ids_do_not_reparse_every_cell_or_disable_the_sheet_gate",
    "tests/test_unit_scan_131.py::test_missing_or_failed_spelling_reader_cannot_silence_the_only_claim",
    "tests/test_unit_scan_131.py::test_replaced_cell_does_not_borrow_a_negative_from_the_same_position",
    "tests/test_unit_scan_131.py::test_declining_a_middle_batch_keeps_the_last_claim_and_calendar",
    "tests/test_stage_batches_106.py::test_native_reader_is_used_through_its_limit_and_returns_larger_items_to_python",
    "tests/test_staged_scan_165.py::test_native_refusals_reuse_neither_a_mutable_input_nor_a_failed_decoding",
}
# These shared controls check actual projected rows and the independent amount and membership.
SHARED = {
    "tests/test_statement_report_status_238.py::test_reported_cancellation_is_not_erased_by_field_projection",
    "tests/test_reported_success_roles.py::test_a_negative_success_answer_excludes_the_exact_record",
    "tests/test_reversal_spelling_profiles.py::test_projection_retains_the_same_single_charge_warning",
}


def test_the_same_statement_files_are_selected_and_trigger_the_native_workflow():
    workflow = (ROOT / ".github/workflows/native.yml").read_text(encoding="utf-8")
    paths = workflow.split("    paths:\n", 1)[1].split("  workflow_dispatch:", 1)[0]
    patterns = [line.strip().removeprefix("- ") for line in paths.splitlines()]
    prefix, separator, block = workflow.partition("STATEMENT_TESTS: >-\n")
    assert separator and "if: matrix.os == 'ubuntu-24.04'" in prefix.split("      - name: ")[-1]
    files, run = block.split("        run: |\n", 1)
    run = run.split("\n\n", 1)[0]
    required = {f"tests/test_{name}.py" for name in (
        "statement_field_plan_112", "unit_scan_131", "stage_batches_106", "staged_scan_165",
        "statement_report_status_238", "reported_success_roles", "reversal_spellings",
        "reversal_spelling_profiles", "reversal_spelling_delivery", "reversal_consumer_scope")}
    assert required <= set(files.split()) and len(files.split()) == len(set(files.split()))
    sources = {"app/statement_field_plan.py", "app/table_movement_units.py", "app/unit_captions.py",
               "app/import_staging.py", "app/table_status.py", "app/table_amount_sign.py", "app/reversal_spelling.py"}
    for path in [*files.split(), *sources, "tests/test_native_workflow.py", "scripts/test.py"]:
        assert (ROOT / path).is_file() and any(fnmatchcase(path, pattern) for pattern in patterns), path
    assert "for mode in 1 0; do" in run
    assert 'FUNDS_TRACE_NATIVE="$mode" python scripts/test.py -p tests.test_native_workflow $STATEMENT_TESTS' in run
    assert '--ci-shards 1 --ci-shard 1 --ci-shard-report "$RUNNER_TEMP/statements-$mode"' in run
    assert 'cmp "$RUNNER_TEMP/statements-1" "$RUNNER_TEMP/statements-0"' in run
    assert "|| result=1" in run and 'exit "$result"' in run


def check_outcomes(collected, passed, skipped, enabled):
    expected = set() if enabled else NATIVE_ONLY
    if missing := (NATIVE_ONLY | SHARED).difference(node.split("[", 1)[0] for node in collected):
        raise ValueError(f"Missing native controls: {sorted(missing)}")
    if Counter(skipped) != Counter(expected):
        raise ValueError(f"Unexpected skip set: {sorted(set(skipped) ^ expected)}")
    if Counter(passed) + Counter(skipped) != Counter(collected):
        raise ValueError("Every collected statement ID must finish once")


def test_a_skipped_native_hit_or_missing_fallback_result_fails():
    common = [f"{name}[example]" for name in SHARED]
    ids = [*NATIVE_ONLY, *common]
    check_outcomes(ids, ids, [], True)
    check_outcomes(ids, common, NATIVE_ONLY, False)
    with pytest.raises(ValueError, match="skip set"):
        check_outcomes(ids, common, NATIVE_ONLY, True)
    with pytest.raises(ValueError, match="skip set"):
        check_outcomes(ids, [], ids, False)
    with pytest.raises(ValueError, match="finish once"):
        check_outcomes(ids, [], NATIVE_ONLY, False)
    with pytest.raises(ValueError, match="Missing native"):
        check_outcomes(common, common, [], True)
    with pytest.raises(ValueError, match="Missing native"):
        check_outcomes(NATIVE_ONLY, NATIVE_ONLY, [], True)


# Pytest registers these hooks only for the explicit -p invocation in native.yml.
def pytest_collection_finish(session):
    from app import code_identity, import_staging, native, statement_field_plan
    from scripts.build_native import MODULE

    mode = os.environ[native.SETTING]
    module = native.module
    if (mode not in ("1", "0") or (module is not None) != (mode == "1") or import_staging._native is not module
            or statement_field_plan.enabled() != (mode == "1") or sys.modules.get("app._native") is not module):
        raise pytest.UsageError("Statement and staging readers must use the requested mode")
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if module is not None:
        if Path(module.__file__).resolve() != MODULE or module.SOURCES != code_identity.native_sources():
            raise pytest.UsageError("Statement reader is not the module built from this checkout")
        reporter.write_line(f"{MODULE.name} sha256={hashlib.sha256(MODULE.read_bytes()).hexdigest()} sources={module.SOURCES}")
    else:
        reporter.write_line("Forced Python statement and staging readers")


def pytest_sessionfinish(session, exitstatus):
    if exitstatus:
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    passed = [report.nodeid for report in reporter.stats.get("passed", ())]
    skipped = [report.nodeid for report in reporter.stats.get("skipped", ())]
    try:
        check_outcomes([item.nodeid for item in session.items], passed, skipped, os.environ["FUNDS_TRACE_NATIVE"] == "1")
    except ValueError as error:
        reporter.write_line(str(error), red=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
