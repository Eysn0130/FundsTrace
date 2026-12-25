"""An import review may query its region's granted columns with a read-only SELECT. Every value is synthetic."""
import pytest

from app.services import case_database
from app.services.decisions import evidence_import
from app.services.decisions.evidence import Unavailable

BINDING = {"case_id": 7, "preview_revision": "r1"}


def _region(rows=120):
    """Four columns: a date, a made-up account, a flag and an amount written as text."""
    return evidence_import.region("合成/明细.csv", 1, {1: "日期", 2: "账号", 3: "标志", 4: "发生额"}, [
        (row, {1: f"2025-01-{row % 28 + 1:02d}", 2: f"62220000{row:011d}", 3: "借" if row % 3 else "贷",
               4: f"{row * 10}.00"}) for row in range(2, rows + 2)])


def _ask(rows, sql, region=None):
    region = _region() if region is None else region
    return rows.tool(lambda binding: region).run(BINDING, {"sql": sql})


def test_the_granted_columns_are_counted_and_filtered_by_a_select():
    rows = evidence_import.RegionRows({3, 4})
    try:
        found = _ask(rows, f"select c3, count(*) n from {evidence_import.ROWS_TABLE} group by c3 order by c3")
        assert "借 | 80" in found.text and "贷 | 40" in found.text and found.numbers == {"rows": 2, "listed": 2, "more": 0}
        # A lead only: it cites no cell, so it can never stand in for the column tools' own reading.
        assert found.cited == () and "只作线索" in found.text
        total = _ask(rows, f"select sum(try_cast(c4 as decimal(18,2))) s from {evidence_import.ROWS_TABLE} where c3='贷'")
        assert str(sum(row * 10 for row in range(2, 122) if not row % 3)) in total.text
    finally:
        rows.close()


def test_a_column_outside_the_grant_is_not_in_the_table():
    rows = evidence_import.RegionRows({3})
    try:
        refused = _ask(rows, f"select c2 from {evidence_import.ROWS_TABLE}")
        # The account column was not granted: the statement fails, and no value of it is in the answer.
        assert refused.numbers == {"refused": 1} and "6222" not in refused.text
        assert "c3" in _ask(rows, f"select * from {evidence_import.ROWS_TABLE} limit 1").text
    finally:
        rows.close()


@pytest.mark.parametrize("sql", [
    "select * from read_csv('/etc/hosts')", "select * from '/etc/hosts'", "copy import_rows to '/tmp/x.csv'",
    "select * from ledger_rows", "select * from duckdb_settings()", "attach ':memory:' as other",
    "insert into import_rows values (1, 'x')", "drop table import_rows", "set threads=8",
    "select 1; select 2", "pragma database_list",
])
def test_nothing_but_one_select_over_the_region_is_run(sql):
    rows = evidence_import.RegionRows({3})
    try:
        refused = _ask(rows, sql)
        assert refused.numbers == {"refused": 1}
        assert _ask(rows, f"select count(*) n from {evidence_import.ROWS_TABLE}").text.splitlines()[1] == "120"
    finally:
        rows.close()


def test_a_long_result_lists_fifty_rows_and_says_how_to_ask_for_the_next_page():
    rows = evidence_import.RegionRows({3})
    try:
        page = _ask(rows, f"select src_row from {evidence_import.ROWS_TABLE} order by src_row")
        assert page.numbers == {"rows": 120, "listed": 50, "more": 0} and page.truncated
        assert page.text.endswith("下一页：同一条 SQL 先按 src_row 排序，末尾写 LIMIT 50 OFFSET 50"
                                  "（原有的 LIMIT、OFFSET 换掉）。每页可能因篇幅列不满。")
        assert len(page.text) <= evidence_import.QUERY_CHARS
        following = _ask(rows, f"select src_row from {evidence_import.ROWS_TABLE} order by src_row limit 50 offset 50")
        assert following.text.splitlines()[1] == "52"
    finally:
        rows.close()


def test_the_table_is_built_once_for_a_region_and_ends_with_the_investigation():
    rows, region = evidence_import.RegionRows({3}), _region()
    sql = f"select count(*) n from {evidence_import.ROWS_TABLE}"
    _ask(rows, sql, region)
    first = rows._built[1]
    _ask(rows, sql, region)
    assert rows._built[1] is first
    # Another reading of the region (the preview moved on and was read again) is a new table.
    _ask(rows, sql, _region(rows=5))
    assert first.closed and rows._built[1] is not first
    last = rows._built[1]
    rows.close()
    assert last.closed and rows._built is None


def test_a_read_refused_by_the_grant_reads_nothing():
    rows = evidence_import.RegionRows({3})

    def revoked(binding):
        raise Unavailable("stale")

    with pytest.raises(Unavailable):
        rows.tool(revoked).run(BINDING, {"sql": f"select 1 from {evidence_import.ROWS_TABLE}"})
    assert rows._built is None


def test_the_case_tables_keep_their_own_check():
    # The default tables of a query are still the case's: the region's name is no table of a case snapshot.
    assert evidence_import.ROWS_TABLE not in case_database.TABLES
