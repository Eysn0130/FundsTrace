"""A small marked subset never stands for every record of a large case."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import analysis_snapshot, case_book, native
from test_canvas_management import create_canvas, track
from test_funds_projection import flow
from test_graph_read_snapshot import assert_generation, change_graph, graph_request, graph_value, seeded

pytestmark = pytest.mark.skipif(native.core is None, reason="requires the large-case reader")


def test_one_snapshot_resolves_only_the_complete_marks_and_keeps_the_case_visible(
        client, database, make_case, monkeypatch):
    case = seeded(database, make_case)
    other = make_case("SYN unrelated case")
    flow(database, case, 4, "5.03", payer="", payee="")
    flow(database, case, 5, "12.01", payer="SYN-D", payee="SYN-F")
    flow(database, other, 6, "11.02", payer="SYN-A", payee="SYN-X")
    second = create_canvas(client, case, "SYN one event member and an undrawn observation")
    track(database, case, second, 1, 4)
    track(database, other, 0, 6)
    analysis_snapshot.invalidate(case)
    monkeypatch.setattr(case_book, "MOST_RECORDS", 3)
    with analysis_snapshot.case_read_snapshot(case, book=True):
        assert not database.snapshot_tables()
        for canvas, ids in [(0, [1, 2, 3]), (second, [1, 4]), (0, [1, 2, 3])]:
            query, params, visible, args = case_book.canvas(case, canvas)
            assert "selected_flows_" in query and params == []
            assert [r["id"] for r in database.q_raw(f"select id from ({query}) order by id", params)] == ids
            assert [r["id"] for r in database.q_raw(f"select id from {visible} order by id", args)] == ids
        assert len(database.snapshot_tables()) == 2
        assert [r["id"] for r in database.q_raw(
            "select id from effective_flows where case_id=? order by id", [case])] == list(range(1, 6))
    assert not database.snapshot_tables()
    assert case_book._tracked(case, 0) is None

    def graphs():
        body = {"case_id": case, "canvas_id": second, "start": "2026-01-01T09:00:00", "include_undated": False}
        return (graph_value(graph_request(client, "GET", case)),
                graph_value(client.post("/api/graph/view", json=body)))

    with monkeypatch.context() as legacy:
        legacy.setattr(native, "core", None)
        expected = graphs()
    seen = []
    snapshot = database.snapshot_table

    def observe(name, sql, params=None):
        if name.startswith("selected_flows_"):
            assert "effective_flows_among" in sql
            seen.append(params[1])
        snapshot(name, sql, params)

    monkeypatch.setattr(database, "snapshot_table", observe)
    assert graphs() == expected
    assert seen == [[1, 2, 3], [1, 4]]
    assert expected[1]["undrawn"]["count"] == 1

    # A fourth mark exceeds the threshold and must still be included.
    track(database, case, 0, 5)
    analysis_snapshot.invalidate(case)
    with analysis_snapshot.case_read_snapshot(case, book=True):
        assert case_book._tracked(case, 0) is None
    assert {int(i) for i in graph_value(graph_request(client, "GET", case))["tracked_ids"]} == {1, 2, 3, 5}
    assert len(seen) == 2


def test_marked_rows_and_accounts_hold_the_same_commit_across_a_write(client, database, make_case, monkeypatch):
    case = seeded(database, make_case)
    flow(database, case, 4, "5.03", payer="SYN-X", payee="SYN-Y")
    analysis_snapshot.invalidate(case)
    monkeypatch.setattr(case_book, "MOST_RECORDS", 3)

    def current():
        return graph_value(graph_request(client, "GET", case))

    before = current()
    assert_generation(before)
    tracked = case_book._tracked
    seen = []

    def write():
        with database.transaction():
            change_graph(database, case)

    def after_marks(*args):
        ids = tracked(*args)
        seen.append(ids)
        with ThreadPoolExecutor(1) as pool:
            pool.submit(write).result(timeout=4)
        return ids

    with monkeypatch.context() as pending:
        pending.setattr(case_book, "_tracked", after_marks)
        assert current() == before
    assert seen == [[1, 2, 3]]
    after = current()
    assert after["analysis_revision"] != before["analysis_revision"]
    assert_generation(after, new=True)
