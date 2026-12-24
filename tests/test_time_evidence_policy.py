"""Only a record whose workbook date cell the import writes as the sheet shows it carries source-time-roles-v2.

Every other record keeps source-time-roles-v1, which reads the same under the
midnight rule, so a case package of ordinary CSV imports still restores in a
version that knows only v1. Synthetic rows on 2026-03-04: R2 a date (A pays B
10.00), R3 a midnight (A pays C 20.00), R4 09:00:00 (A pays D 30.00).
"""
import io
import json
import zipfile

import pytest

from app import duckdb_engine, table_time_formats
from test_time_playback_explicit_midnight import CONTENT, DATES, MIDNIGHTS, rows, tracked

V1_KEYS = {"role", "column", "column_index", "raw", "wall_clock", "offset", "utc", "basis"}


def packaged(client, cid, tmp_path):
    """Each packaged record's retained time cells, by trade number."""
    packed = client.get(f"/api/cases/{cid}/export")
    assert packed.status_code == 200, packed.text
    with zipfile.ZipFile(io.BytesIO(packed.content)) as archive:
        archive.extract("import_records.parquet", tmp_path)
    records = duckdb_engine.connect().execute(f"select details_json from read_parquet('{tmp_path / 'import_records.parquet'}')").fetchall()
    result = {}
    for (details,) in records:
        details = json.loads(details)
        if "source_time_evidence" in details:
            evidence = json.loads(details["source_time_evidence"])
            result[evidence["values"][0]["raw"]] = (evidence, details["source_time_evidence"], packed.content)
    return result


def readable_before_v2(raw):
    """The check a version that knows only source-time-roles-v1 applies to a packaged record."""
    value = json.loads(raw)
    return (value["policy"] == "source-time-roles-v1" and all(set(item) == V1_KEYS for item in value["values"])
            and table_time_formats.validate_source_time_evidence(raw))


@pytest.mark.parametrize("suffix,day_kind,midnight_kind", [("csv", "text", "text"), ("xlsx", "text", "text"),
                                                         ("xls", "date_format", "datetime_seconds")])
def test_records_without_a_rewritten_date_cell_stay_v1_and_package_for_older_versions(
        client, make_case, tmp_path, suffix, day_kind, midnight_kind):
    cid, _ = tracked(client, make_case, CONTENT[suffix](rows(DATES[day_kind], MIDNIGHTS[midnight_kind])), "synthetic." + suffix)
    cells = packaged(client, cid, tmp_path)
    assert sorted(cells) == ["2026-03-04", "2026-03-04 00:00:00", "2026-03-04 09:00:00"]
    assert all(readable_before_v2(raw) for _, raw, _ in cells.values())
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", next(iter(cells.values()))[2])})
    assert restored.status_code == 200, restored.text


def test_a_workbook_date_cell_written_as_its_date_marks_only_its_record_v2(client, make_case, tmp_path):
    cid, _ = tracked(client, make_case, CONTENT["xlsx"](rows(DATES["date_format"], MIDNIGHTS["datetime_seconds"])), "synthetic.xlsx")
    cells = packaged(client, cid, tmp_path)
    assert {raw: evidence["policy"] for raw, (evidence, _, _) in cells.items()} == {
        "2026-03-04": "source-time-roles-v2", "2026-03-04 00:00:00": "source-time-roles-v1",
        "2026-03-04 09:00:00": "source-time-roles-v1"}
    assert not readable_before_v2(cells["2026-03-04"][1])
    assert table_time_formats.validate_source_time_evidence(cells["2026-03-04"][1])


@pytest.mark.parametrize("suffix", ["xlsx", "xls"])
@pytest.mark.parametrize("number_format", ["YYYY-MM-DD", "DD/MM/YYYY", "yyyy-mm-dd"])
def test_a_date_only_number_format_is_read_whatever_its_letter_case(client, make_case, tmp_path, suffix, number_format):
    from datetime import datetime
    from test_time_playback_explicit_midnight import Typed
    cid, _ = tracked(client, make_case, CONTENT[suffix](rows(Typed(datetime(2026, 3, 4), number_format), MIDNIGHTS["text"])),
                     "synthetic." + suffix)
    cells = packaged(client, cid, tmp_path)
    # The date cell is retained as its date; XLS always read it so (v1), XLSX now writes it so (v2).
    assert sorted(cells) == ["2026-03-04", "2026-03-04 00:00:00", "2026-03-04 09:00:00"]
    assert cells["2026-03-04"][0]["policy"] == ("source-time-roles-v2" if suffix == "xlsx" else "source-time-roles-v1")
