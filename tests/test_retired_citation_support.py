"""The original attaching a reference may itself have disqualified it."""
import json

import pytest

from app.services import import_posting_overlap as overlap
from test_cross_source_support import CNY_USD, base_rows, cold_reopen, csv_carrier, funds, register, supports
from test_folder_evidence import archive


@pytest.mark.parametrize("carrier", ["zip", "csv", "exact"])
@pytest.mark.parametrize("cited", [True, False])
def test_first_read_of_previous_support_checks_the_full_original(
        client, make_case, database, monkeypatch, cited, carrier):
    case = make_case()
    rows = base_rows()
    if cited:
        rows[2]["备注"] = "PUBLIC-3仅用于查询前笔，不是本笔流水号"

    def package(name, lines):
        if carrier != "zip":
            return name + ".csv", csv_carrier(lines)[1]
        return name + ".zip", archive([(name + ".csv", csv_carrier(lines)[1])])

    # Run the former one-sided reading, including its real journal and link.
    read = overlap.held_rows
    with monkeypatch.context() as previous:
        previous.setattr(overlap, "POSTING_IDENTITY_VERSION", 12)
        previous.setattr(overlap, "POSTING_IDENTITY_READING", "posting-identity-v12+unmapped-source-reference-v5")
        previous.setattr(overlap, "held_rows", lambda *a, **kw: read(*a, legacy_citations=True, **kw))
        full = register(client, case, package("all", rows))
        part = register(client, case, package("part", rows if carrier == "exact" else rows[:2]))

    fid = full["rows"][3]["flow_id"]
    assert part["rows"][3]["flow_id"] == fid and supports(client, case, fid) == 2
    sid = part["source_id"]
    [old] = database.q_raw("select result_json from import_sessions where import_id=?", [sid])
    rejected = cited and carrier != "exact"
    for _ in range(2):
        cold_reopen(database)
        assert supports(client, case, fid) == (1 if rejected else 2)
        assert supports(client, case, full["rows"][2]["flow_id"]) == 2
        assert funds(client, case) == (4, CNY_USD)
        assert database.q_raw("select result_json from import_sessions where import_id=?", [sid]) == [old]
        retired = database.q_raw("select flow_id,details_json from retired_duplicate_support where source_id=?", [sid])
        if rejected:
            [item] = retired
            assert str(item["flow_id"]) == str(fid)
            assert (overlap.SUPPORT_NOTE in json.loads(item["details_json"])["reason"]) == (carrier == "zip")
        else:
            assert retired == []
