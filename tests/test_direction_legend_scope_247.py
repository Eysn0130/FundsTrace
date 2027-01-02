"""B30 limits on the physical marker, the decision it can prove and saved readings."""

import pytest

from app import direction_legend, importer, table_amount_sign as sign, table_structure_reading as structure
from app.services import imports
from app.services.decisions import evidence_import, import_queue
from test_explicit_direction_headings_132 import read, simple
from test_explicit_letter_legend_208 import DC, JD, PLAIN, _row_sides, _waiting


@pytest.mark.parametrize("heading", [
    "交易方向（借方:DR,贷方:CR）", "收支类型【D=支出；C=收入】", "资金流向(D=debit|C=credit)",
    "借贷标志（ＣＲＤＴ：贷｜ＤＢＩＴ：借）", "Direction(C:Credit;D:Debit)",
])
def test_a_debit_spelled_out_in_the_heading_has_only_its_own_scope(heading):
    plan = read(simple(heading, ["Ｄ", "ｊ", "c", "d"]))
    _row_sides(plan, ["-1.09", "3.09", "-4.09"])
    _waiting(plan, [3])


@pytest.mark.parametrize("heading", [
    "交易方向(D:借|C:贷]", "交易方向(D:借|C:贷|)", "交易方向(D:借||C:贷)", "交易方向(D:借|C:贷)示例",
    "收款人方向(D:借|C:贷)", "对方开户行(D:借|C:贷)", "交易状态(D:借|C:贷)", "余额方向(D:借|C:贷)",
    "交易备注：交易方向(D:借|C:贷)", "代收方标志(D:借|C:贷)", "D/C", "DR/CR", "J/D",
])
def test_a_partial_match_is_no_assignment(heading):
    assert direction_legend.read(heading) is None


@pytest.mark.parametrize("heading,codes", [
    (DC, ["J转入", "J人民币借", "J-借-CNY", "J:支出", "收款Ｊ"]),
    (JD, ["C转入", "C人民币贷", "C-贷-CNY", "C:收入", "付款Ｃ"]),
])
def test_an_unknown_key_cannot_hide_beside_an_ordinary_word_or_currency(heading, codes):
    plan = read(simple(heading, codes))
    _row_sides(plan, [])
    _waiting(plan, [2, 3, 4, 5, 6])


def test_competing_bank_status_and_collector_columns_cannot_label_a_posting():
    # Two banks and a collector quote the other pair. Only the transaction
    # status can exclude the unsuccessful D, not turn either of the other two.
    lines = simple(DC, "DJDDC")
    lines[0] += ["本方开户行", "代收方", "交易状态(D:成功|J:失败)", "备注"]
    for i, row in enumerate(lines[1:]):
        row += ["合成甲银行" if i < 2 else "合成乙银行", "JDJDJ"[i], "DDJDD"[i], JD]
    result = read([[JD], *lines])
    _row_sides(result, ["-1.09", "-4.09", "5.09"])
    _waiting(result, [4])
    assert [(r["source_row"], r["reason_code"]) for r in result["records"] if r["reason_code"] == "failed_transaction"] == [
        (5, "failed_transaction")]
    assert result["stats"]["currency_direction_totals"] == {"CNY": {"in": "5.09", "out": "5.18"}}


@pytest.mark.parametrize("version", [True, False, 35.0, 36.0, "35", "36", 0, -1, 999, None, [], {}])
def test_a_malformed_saved_version_cannot_acquire_the_new_legend(version):
    # Explicit saved values win over the legacy alias even when malformed.
    key = structure.RECEIPT_KEY
    request = {imports.READINGS_KEY: {**imports._current_readings(), key: version}, structure.SESSION_KEY: 36}
    assert imports._pending_readings(request) == [key]
    mode = imports._reading_options({"filename": "letters.csv"}, request)["structure_reading"]
    assert mode is False and imports._reading_off(key, request)["structure_reading"] is False
    assert direction_legend.for_reading(DC, mode) is None
    assert not importer.valid_readings({key: version})


def test_later_or_missing_policy_names_do_not_default_to_the_printed_key():
    for value in ("table-structure-reading-v036", "table-structure-reading-v36 ", "table-structure-reading-v999", ""):
        assert not structure.structured({structure.RECEIPT_KEY: value})
        assert not importer.valid_readings({structure.RECEIPT_KEY: value})
    current = {structure.SESSION_KEY: structure.VERSION}
    former = {structure.SESSION_KEY: 35}
    for request, expectation in ((current, True), (former, False), ({}, False)):
        mode = imports._reading_options({"filename": "letters.csv"}, request)["structure_reading"]
        assert bool(direction_legend.for_reading(DC, mode)) is expectation
    for value in (35.0, 36.0, 999, "36", None):
        with structure.reading(True):
            assert direction_legend.for_reading(DC, value) is None


@pytest.mark.parametrize("self_transfer", [False, True])
def test_unexplained_opposing_pair_retains_the_original_balance_veto(client, make_case, self_transfer):
    from test_automatic_table_import import preview
    from test_decisions_evidence_import import _binding
    from test_decisions_import_proofs import _HEADER, _ROWS, _ledger

    # The two FT200 scenarios, through their original preview and veto
    # without requesting an answer from a model.
    header = _HEADER.rsplit(",", 1)[0].replace("本账借贷标记", "标记")
    rows = [r.rsplit(",", 1)[0].replace("贷", "J").replace("借", "D") for r in _ROWS]
    if self_transfer:
        rows[-1] = rows[-1].replace("SYN-F", "00000123")
    view = preview(client, make_case("SYN contrary book"), _ledger(rows, header))
    summary = view["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (0, 4)
    region = evidence_import._read(_binding(view))
    assert region.balance_objections and not region.accepted_rows
    assert region.cells[3] == ("J", "D", "D", "J")
    assert import_queue._direction_refusal(region, 3, require_pair=True) == import_queue.SHAPE_VETO


@pytest.mark.parametrize("summary,decided", [("交易明细附言", False), ("业务附言", True)])
def test_a_mixed_question_keeps_its_genuine_unassigned_columns(client, make_case, summary, decided):
    from test_automatic_table_import import preview
    from test_decisions_evidence_import import _binding
    from test_decisions_import_queue import NO_DIRECTION

    case = make_case("SYN simultaneous questions")
    view = preview(client, case, NO_DIRECTION.replace("对方".encode(), summary.encode()))
    region = evidence_import._read(_binding(view))
    assert 3 not in region.decided
    assert (region.decided.get(5) == "summary") is decided
    assert set(region.cells) - region.decided.keys() == ({3} if decided else {3, 5})
    assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


def test_explicit_positive_sign_and_debit_disagree_while_the_unsigned_amount_is_a_magnitude():
    rows = simple(DC, "DCDJ")
    for row in rows[1:]:
        row[4] = "+" + row[4]
    _row_sides(read(rows), ["-1.09", "2.09", "-3.09"])
    rows[0][4] = "带符号交易金额"
    result = read(rows)
    _row_sides(result, ["2.09"])
    assert [(r["source_row"], r["reason_code"]) for r in result["records"] if r["disposition"] == "unresolved"] == [
        (2, "conflicting_direction"), (4, "conflicting_direction"), (5, "invalid_direction")]
    assert all(sign.QUESTION in result["records"][i]["details"] for i in (0, 2, 3))


@pytest.mark.parametrize("heading,codes,valid", [
    (DC, "CD", True), (JD, "DJ", True), (JD, "CD", False), (DC, "DJ", False), ("交易方向(D:贷|C:借)", "CD", False),
])
def test_a_table_cannot_prove_its_scale_with_another_direction_dictionary(client, database, make_case, heading, codes, valid):
    import json
    from app.services import import_column_decision
    from test_automatic_table_import import preview
    from test_decisions_evidence_import import _binding
    from test_import_readings import UNKNOWN, _csv, _rows

    # Eight credits and sixteen debits. The 24 printed amounts are in fen.
    rows = _rows()
    for row in rows:
        row[3] = codes[row[3] == "支出"]
    case = int(make_case("SYN balance under a named direction convention"))
    view = preview(client, case, _csv(rows, 收支标志=heading, **UNKNOWN))
    request = json.loads(imports._session(case, view["import_id"])["request_json"])
    held = import_column_decision.frozen_readings(request)
    assert [(item["reading"], item["column"], item["value"]) for item in held] == ([("unit", 5, "分")] if valid else [])
    summary = view["table_summary"]
    assert summary["reason_counts"] == ({"transaction_valid": 24} if valid else {"unknown_unit": 24})
    if valid:
        assert summary["currency_direction_totals"] == {"CNY": {"in": "403.00", "out": "863.00"}}
    else:
        assert not summary.get("currency_direction_totals")
    region = evidence_import._read(_binding(view))
    assert region.cells[4] == tuple(row[3] for row in rows)
    assert import_queue._direction_refusal(region, 4, require_pair=True) == (None if valid else import_queue.SHAPE_VETO)
    assert not database.q_raw("select 1 from flows where case_id=?", [case])


def test_the_same_keys_are_used_for_a_date_proof_without_changing_the_original():
    from test_import_readings import _dated, _order

    rows, build = _dated()
    for row in rows:
        row[3] = "D" if row[3] == "收入" else "J"
    original = build()
    current = original._replace(headings={**original.headings, 4: JD}, structure_reading=True)
    assert _order(current) == [("day_order", 1, "dmy")]
    assert _order(current._replace(headings={**current.headings, 4: DC})) == []
    assert _order(current._replace(structure_reading=35)) == []
    assert current.cells == original.cells and current.cells[4] == tuple(row[3] for row in rows)


def test_competing_or_unbound_columns_cannot_supply_a_balance_proof():
    from test_import_readings import _dated

    _, build = _dated()
    original = build()
    current = original._replace(headings={**original.headings, 4: DC}, structure_reading=True)
    for rival in (PLAIN, JD):
        both = current._replace(headings={**current.headings, 8: rival},
                                cells={**current.cells, 8: current.cells[4]},
                                decided={**current.decided, 8: "direction"})
        assert import_queue._declared_flags(both) is None
    assert import_queue._declared_flags(current._replace(decided={})) is None
    assert import_queue._declared_flags(current._replace(balance_objections=frozenset({3}))) is None


@pytest.mark.parametrize("heading,codes,expected", [
    (DC, "CD", 1), (JD, "DJ", 1), (JD, "CD", None), (DC, "DJ", None), ("交易方向(D:贷|C:借)", "CD", None),
])
def test_a_missing_role_needs_a_closed_header_proof_under_its_own_keys(heading, codes, expected):
    from test_import_header_row import AMOUNT, TIME, _read
    from test_import_readings import _rows

    rows = _rows(scale=1)
    for row in rows:
        row[3] = codes[row[3] == "支出"]
    for template in (AMOUNT, TIME):
        names = template.copy()
        names[3] = heading
        assert _read(names, *rows) == expected


@pytest.mark.parametrize("label,value", [("带符号交易金额", "+1.09"), ("交易金额", "-1.09")])
def test_a_same_row_balance_cannot_reverse_a_documented_debit(label, value):
    lines = simple(DC, "D")
    lines[0][4] = label
    lines[1][4] = value
    lines[0] += ["交易前账面余额", "交易后账面余额", "交易币种"]
    lines[1] += ["100.00", "101.09", "CNY"]
    plan = read(lines)
    _row_sides(plan, [])
    _waiting(plan, [2])
    [record] = plan["records"]
    assert record["details"]["direction_basis"] == "undetermined"
    assert sign.BOOK_CONFLICT in record["details"]["validation_issues"]


def test_a_proved_movement_cannot_supply_the_missing_j_definition():
    rows = simple(DC, "DJ")
    for row, pair in zip(rows, [("交易前账面余额", "交易后账面余额"), ("101.09", "100.00"), ("100.00", "102.09")], strict=True):
        row.extend(pair)
    plan = read(rows)
    _row_sides(plan, ["-1.09"])
    _waiting(plan, [3])
    assert plan["records"][1]["details"]["direction_basis"] == "undetermined"
