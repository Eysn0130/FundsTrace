"""Account for unique physical records and overlapping assessments separately."""
import pytest

from app import import_coverage as coverage, native
from test_import_coverage import assessment, expected


def _compare(database, case, monkeypatch, wanted, *, simple):
    route = []
    direct = coverage._simple_coverage

    def observed(*args):
        result = direct(*args)
        route.append(result is not None)
        return result

    with database.read_snapshot():
        reference = coverage.import_coverage(case)
        if wanted is not None:
            assert reference == wanted
        with monkeypatch.context() as current:
            current.setattr(coverage, "_simple_coverage", observed)
            current.setattr(coverage, "_LARGE_CASE", 1)
            assert coverage.import_coverage(case) == reference
    assert route == ([simple] if native.core is not None else [])


def test_distinct_file_members_and_unsupported_rules(database, make_case, monkeypatch):
    case = int(make_case("SYN direct assessments"))
    foreign = int(make_case("SYN separate assessment"))
    assessment(database, foreign, "review")
    files = [(1, "imported"), (1, "review"), (1, "duplicate"), (1, "removed"), (1, "non_monetary"),
             (99, "non_monetary"), (99, "removed"), (99, "review"), (99, "imported")]
    for number, (version, verdict) in enumerate(files):
        assessment(database, case, verdict, version=version, member_hash=f"{number:064x}")
    _compare(database, case, monkeypatch, expected(5, 1), simple=True)


@pytest.mark.parametrize("failure", ["other", "old", "invalid", "repeated", "withdrawn", "cancelled", "same"])
def test_full_coverage_still_owns_competing_and_ambiguous_positions(database, make_case, monkeypatch, failure):
    case = int(make_case("SYN ambiguous coverage"))
    first = assessment(database, case, "imported")
    if failure == "same":
        # Two ordinal records, one physical row in the same member.
        database.x("""insert into import_records
            select case_id,source_id,2,member_path,source_row,'SYN-repeat','review','synthetic','{}'
            from import_records where case_id=? and source_id=?""", [case, first])
    elif failure == "withdrawn":
        assessment(database, case, "removed", day=3)
    elif failure == "repeated":
        assessment(database, case, "review", version=99)
    else:
        disposition, reason = {"other": ("imported", "own_identity_conflict"),
            "old": ("imported", "cancellation_historical_conflict"),
            "invalid": ("unresolved", "unknown_unit"), "cancelled": ("cancelled", "matched_cancellation")}[failure]
        assessment(database, case, disposition, reason=reason, row=9, member="SYN-second")
    _compare(database, case, monkeypatch, None, simple=False)


@pytest.mark.parametrize("api", ["legacy", "v1"])
def test_coverage_of_real_stats_views_agrees_before_and_after_ledger_selection(
        client, database, make_case, monkeypatch, api):
    from test_funds_projection import flow, event
    case = int(make_case("SYN ordinary and visible"))
    flow(database, case, 1, "4.25")
    flow(database, case, 2, "4.25")
    flow(database, case, 3, "-4.25")
    event(database, case, "SYN-PAIR", [1, 2], "4.25")
    assessment(database, case, "non_monetary")
    assessment(database, case, "removed", version=99, member="SYN-other")
    path = f"/api/stats?case_id={case}" if api == "legacy" else f"/api/v1/cases/{case}/stats"
    before = client.get(path).raise_for_status().json()
    attempts = []
    direct = coverage._simple_coverage

    def check(*args):
        result = direct(*args)
        attempts.append(result is not None)
        return result

    monkeypatch.setattr(coverage, "_simple_coverage", check)
    monkeypatch.setattr(coverage, "_LARGE_CASE", 1)
    after = client.get(path).raise_for_status().json()
    assert after == before
    assert attempts == ([True] if native.core is not None else [])
    counters = after["import_coverage"]
    assert counters["unresolved_records"] == counters["non_monetary_records"] == 1
    assert not counters["financial_interpretation_complete"]
