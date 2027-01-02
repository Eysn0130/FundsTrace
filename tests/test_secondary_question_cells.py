"""Physical references in v36 owner and scale questions beside another question."""
from copy import deepcopy
import json

import pytest

from app import table_amount_sign as sign, table_question_scope as scope
from test_an_own_account_only_in_a_name import OWN, read as parse
from test_ownership_scope_207 import busy, cold, receipt, sheet_bytes
from test_signed_amount_direction import _import
from test_unit_written_beside_the_table import HEAD, _rows


def _sheets():
    return [("未说明", busy(3, 0)), ("已说明", [["单位：万元"], HEAD, *_rows()])]


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@pytest.fixture(scope="module")
def anchor():
    plan, _, _ = parse(OWN + ".xlsx", _sheets())
    first = plan["records"][0]
    assert (first["member_path"], first["source_row"]) == ("worksheets/0001", 2)
    return first["details"]


def _change(details, key, **values):
    return {**details, key: _encode({**json.loads(details[key]), **values})}


@pytest.mark.parametrize("key", [scope.ALSO_OWNER, scope.ALSO_SCALE])
def test_secondary_cells_are_the_same_physical_excerpts(anchor, key):
    cells = json.loads(anchor[key])["cells"]
    assert cells == [
        {"role": "amount", "column": 2, "heading": "交易金额", "raw": "1"},
        {"role": "flag", "column": 3, "heading": "收付标志", "raw": "收"},
        {"role": "balance", "column": 5, "heading": "账户余额", "raw": "1001"},
    ]
    assert scope.valid(anchor, 2)
    bad = [{"column": column} for column in (0, -1, True, 2.0, 2.5, "2", 1, 3, 7, 256, 257)]
    bad += [{"role": value} for value in ("currency", "flag", "other", None, [])]
    bad += [{"heading": None}, {"heading": "余额"}, {"raw": 1}, {"raw": "2"}, {"raw": "元" * 2800},
            {"row": 3}, {"member_path": "worksheets/0002"}]
    for change in bad:
        changed = [{**cells[0], **change}, *cells[1:]]
        assert not scope.valid(_change(anchor, key, cells=changed), 2), change
    for missing in cells[0]:
        changed = deepcopy(cells)
        del changed[0][missing]
        assert not scope.valid(_change(anchor, key, cells=changed), 2), missing
    for changed in ([], [None], [cells[0], *cells], cells[::-1], [*cells, {**cells[0], "raw": "9"}]):
        assert not scope.valid(_change(anchor, key, cells=changed), 2), changed


def test_secondary_bindings_require_their_own_row_header_and_question(anchor):
    for row in (0, 1, 3, True, 2.0, 2.5, "2"):
        assert not scope.valid(anchor, row), row
    for key in (scope.ALSO_OWNER, scope.ALSO_SCALE):
        for change in ({"table": True}, {"table": 1.0}, {"table": 2}, {"reason": ""}, {"rules": []},
                       {"rules": ["column"]}, {"candidates": ["元", "元"]}, {"candidates": ["元", "千元"]},
                       {"candidates": ["statement", "dealings", "statement"]}, {"other": 1}):
            assert not scope.valid(_change(anchor, key, **change), 2), change
        assert not scope.valid({**anchor, key: anchor[key].replace('"column":2', '"column":0,"column":2')}, 2)
        assert not scope.valid({**anchor, sign.QUESTION: anchor[key]}, 2)
    for absent in (sign.QUESTION, scope.OWNER, scope.SCALE, "source_row", "table_structure_basis"):
        assert not scope.valid({k: v for k, v in anchor.items() if k != absent}, 2), absent
    for wrong in ("1/label/0", "1/above/2", "1/file/6200990000000000020", "1/sheet/" + OWN):
        assert not scope.valid({**anchor, scope.OWNER: wrong}, 2), wrong
    for header in (0, True, 1.5, 2):
        assert not scope.valid(_change(anchor, "source_ledger_evidence", header_scope=header), 2)
    assert not scope.valid(_change(anchor, sign.QUESTION, table=2), 2)


def test_public_restore_preserves_evidence_and_refuses_a_moved_anchor(client, database, make_case):
    from decimal import Decimal
    from test_cases import exported, import_package

    case = int(make_case("Synthetic questions on one physical row"))
    raw = sheet_bytes(_sheets())
    _, job = _import(client, case, OWN + ".xlsx", raw)
    src = job["result"]["source_id"]
    cold(database, case)
    before = receipt(client, case, src, raw)

    def evidence(cid):
        return database.q_raw("""select r.member_path,r.source_row,r.details_json,f.currency,f.amount,
                                        f.payer_account,f.payee_account
            from import_records r left join flow_sources s on s.case_id=r.case_id
                and s.source_id=r.source_id and s.source_row=r.record_no
            left join flows f on f.case_id=r.case_id and f.id=s.flow_id
            where r.case_id=? order by r.member_path,r.source_row""", [cid])

    original = evidence(case)
    assert [(r["member_path"], r["source_row"], r["currency"], r["amount"]) for r in original] == [
        ("worksheets/0001", 2, "UNK00", Decimal("1.00")),
        ("worksheets/0001", 3, "UNK01", Decimal("2.00")),
        ("worksheets/0001", 4, "UNK02", Decimal("3.00")),
        ("worksheets/0002", 1, None, None),
        *(("worksheets/0002", n, "CNY", Decimal("125000.00")) for n in (3, 4, 5)),
    ]
    assert all(row["payee_account"] == OWN for row in original[:3])
    seed = original[0]["details_json"]
    details = json.loads(seed)
    blob = exported(client, case)
    restored = int(import_package(client, blob).raise_for_status().json()["case_id"])
    cold(database, restored)
    assert evidence(restored) == original

    def write(text):
        database.x("""update import_records set details_json=? where case_id=? and source_id=?
                   and member_path='worksheets/0001' and source_row=2""", [text, case, src])

    def inventory():
        return database.q_raw("""select id,name,(select count(*) from import_records) as records,
                                 (select count(*) from import_sources) as sources,
                                 (select count(*) from flows) as flows from cases order by id""")

    intact = inventory()
    for key, column in ((scope.ALSO_SCALE, 0), (scope.ALSO_OWNER, 7)):
        cells = json.loads(details[key])["cells"]
        assert cells[0]["column"] == 2
        cells[0]["column"] = column
        try:
            write(_encode(_change(details, key, cells=cells)))
            damaged = exported(client, case)
        finally:
            write(seed)
        response = import_package(client, damaged)
        assert response.status_code == 400 and "待核问题" in response.text
        assert inventory() == intact
    cold(database, case)
    assert evidence(case) == evidence(restored) == original
    assert receipt(client, case, src, raw) == before
    second = int(import_package(client, exported(client, restored)).raise_for_status().json()["case_id"])
    cold(database, second)
    assert evidence(second) == original


def test_roles_follow_the_reader_even_when_physical_columns_run_backwards():
    _, rest = _sheets()
    swapped = [[line[i] for i in (0, 2, 1, 3, 4, 5)] for line in busy(3, 0)]
    plan, _, _ = parse(OWN + ".xlsx", [("反向列序", swapped), rest])
    details = plan["records"][0]["details"]
    for key in (scope.ALSO_OWNER, scope.ALSO_SCALE):
        assert [c["column"] for c in json.loads(details[key])["cells"]] == [3, 2, 5]
    assert scope.valid(details, 2)


def test_a_single_yuan_choice_and_an_oversized_excerpt_are_preserved():
    # The only row has a unit question and a secondary owner. The long
    # summary is omitted whole from both questions by the original reader.
    header, line = busy(0, 1)
    sheet = [["单位：元，按惯例折算"], [*header, "摘要"], [*line, "款" * 2800]]
    plan, _, _ = parse(OWN + ".xlsx", [("原格", sheet)])
    [record] = [r for r in plan["records"] if r["disposition"] == "accepted"]
    details = record["details"]
    primary = json.loads(details[sign.QUESTION])
    assert primary["field"] == "unit" and primary["candidates"] == ["元"]
    owner = json.loads(details[scope.ALSO_OWNER])
    assert primary["cells"] == owner["cells"]
    assert [c["column"] for c in owner["cells"]] == [2, 3, 5]
    assert scope.valid(details, 3)


def test_repeated_headings_stay_in_the_order_of_the_retained_excerpt(anchor):
    # Keep one secondary control. Two columns with the same heading and
    # different values are independently identified by their positions.
    details = {k: v for k, v in anchor.items() if k not in (scope.SCALE, scope.ALSO_SCALE)}
    base = json.loads(details[scope.ALSO_OWNER])["cells"]
    notes = [{"role": "summary", "column": n, "heading": "摘要", "raw": word}
             for n, word in ((7, "甲"), (8, "乙"))]
    primary = json.loads(details[sign.QUESTION])["cells"]
    details = _change(details, sign.QUESTION, cells=[*base, *notes, primary[-1]])
    intact = _change(details, scope.ALSO_OWNER, cells=[*base, *notes])
    assert scope.valid(intact, 2)
    assert not scope.valid(_change(details, scope.ALSO_OWNER, cells=[*base, *notes[::-1]]), 2)


def test_budget_measures_encoded_bytes_and_permits_a_shorter_whole_excerpt(anchor):
    primary, owner = (json.loads(anchor[key]) for key in (sign.QUESTION, scope.ALSO_OWNER))
    notes = {"role": "summary", "column": 7, "heading": "摘要", "raw": "款"}
    cells = [*owner["cells"], notes]
    notes["raw"] += "x" * (8192 - len(_encode({**owner, "cells": cells}).encode()))
    # One extra byte can be the difference between two legal excerpts of
    # the same original. A short excerpt must still be an exact prefix.
    for extra in ("", "x"):
        notes["raw"] += extra
        details = _change(anchor, sign.QUESTION, cells=[*cells, primary["cells"][-1]])
        details = _change(details, scope.ALSO_SCALE, cells=cells)
        assert len(details[scope.ALSO_SCALE].encode()) < 8192
        complete = _change(details, scope.ALSO_OWNER, cells=cells)
        assert len(complete[scope.ALSO_OWNER].encode()) == 8192 + len(extra)
        assert scope.valid(complete, 2) == (extra == "")
        assert scope.valid(details, 2) == (extra == "x")


def test_agreement_cannot_move_an_amount_to_a_retained_time_column(anchor):
    details = anchor
    assert json.loads(details["source_time_evidence"])["values"][0]["column_index"] == 1
    for key in (sign.QUESTION, scope.ALSO_OWNER, scope.ALSO_SCALE):
        cells = json.loads(details[key])["cells"]
        cells[0]["column"] = 1
        details = _change(details, key, cells=cells)
    assert not scope.valid(details, 2)


def test_the_member_and_observed_header_survive_an_absent_ledger(anchor):
    import hashlib

    # No original bytes are present. The standalone member digest was
    # recorded from the workbook digest, one-based sheet index and title.
    digest = "a" * 64
    member = hashlib.sha256(json.dumps([digest, 1, "未说明"], ensure_ascii=False).encode()).hexdigest()
    path = "worksheets/0001"
    details = {k: v for k, v in anchor.items() if k != "source_ledger_evidence"}
    assert scope.valid(details, 2)
    assert scope.valid_position(details, 1, path, member, digest)
    for header in (0, True, 1.0, None, 2):
        assert not scope.valid_position(details, header, path, member, digest)
    assert not scope.valid_position(details, 1, "worksheets/0002", member, digest)
    assert not scope.valid_position({**details, "sheet": "已说明"}, 1, path, member, digest)
    assert not scope.valid_position(details, 1, path, member, "b" * 64)
