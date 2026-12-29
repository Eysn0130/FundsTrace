"""Foreign, ambiguous and local readings at the cold-open and original-replay boundaries."""
import json

import pytest

from app import importer
from app.services import upgrade_reread
from test_cross_source_support import cold_reopen

LEGACY = {"table_structure": "table-structure-reading-v14", "cell_reading": "cell-reading-v7",
          "posting_identity": "posting-identity-v12+unmapped-source-reference-v5",
          "amount_sign": "amount-sign-reading-v12", "unit_statement": "unit-statement-reading-v3"}


@pytest.mark.parametrize("unknown", [
    {"_interpretation_generation": 49, "_readings": {"table_structure": 13, "amount_sign": 13}},
    {"_readings": {"table_structure": 14}},
    {"_readings": {"table_structure": 14, "amount_sign": 15, "unit_statement": 4}},
    {"_readings": {"table_structure": 15, "amount_sign": 12}},
    {"_interpretation_generation": 88, "_readings": {"table_structure": 25, "amount_sign": 28}},
    {"_interpretation_generation": 50, "_reading_family": "different"},
    {"_interpretation_generation": 50},
    {"_posting_identity_interpretation": 13},
    {"_cell_reading_interpretation": 8},
    {"_readings": {"cell_reading": 8}},
    {"_reading_family": "fundstrace-62d3-v1", "_readings": {"cell_reading": 9}},
    {"_interpretation_generation": 51, "_reading_family": "fundstrace-62d3-v1",
     "_posting_identity_interpretation": 14},
])
def test_unknown_session_cannot_open_as_a_local_case(database, make_case, unknown):
    case = make_case("SYN incompatible")
    request = json.dumps(unknown)
    database.x("""insert into import_sessions(import_id,case_id,surface,filename,suffix,sha256,
                   size_bytes,request_json,stage) values ('syn',?,'v1','SYN.csv','.csv','syn',1,?,'importing')""",
               [case, request])
    cold_reopen(database)
    with database._lock, pytest.raises(RuntimeError, match="流水读法"):
        database.con()
    # A refused open cannot spend a retry or advance a session.
    assert database._con is None
    con = database._connect(database.DB_PATH)
    try:
        assert con.execute("select request_json,stage,attempt from import_sessions").fetchall() == [
            (request, "importing", 0)]
    finally:
        con.close()


def test_future_revision_cannot_be_mistaken_for_a_restoring_snapshot(database, make_case):
    case = make_case("SYN foreign revision")
    upgrade_reread._set(case, generation=88, state="current", restore_due=True)
    cold_reopen(database)
    with database._lock, pytest.raises(RuntimeError, match="流水读法"):
        database.con()
    assert database._con is None


def test_original_label_is_not_enough_to_replay_or_accept_a_package():
    assert importer.valid_readings(LEGACY)
    for field in LEGACY.keys() - {"table_structure"}:
        assert not importer.valid_readings({k: v for k, v in LEGACY.items() if k != field})
    assert not importer.valid_readings({**LEGACY, "amount_sign": "amount-sign-reading-v11"})
    assert not importer.valid_readings({**LEGACY, "amount_sign": "amount-sign-reading-v15"})
    assert not importer.valid_readings({**LEGACY, "table_structure": "table-structure-reading-v25"})


def test_frozen_transfer_keeps_its_headers_and_payments():
    from app import reading_lineage, table_structure_reading as structure

    saved = {"_interpretation_generation": 49, "_readings": {
        "table_structure": 14, "cell_reading": 7, "amount_sign": 12, "unit_statement": 3}}
    assert reading_lineage.compatible_request(saved, upgrade_reread.REREAD_GENERATION)
    assert importer.valid_readings(LEGACY)
    with structure.reading(structure.session_reading(14)):
        assert structure.fixed_headings() and structure.payment_statements()
        assert json.loads(structure.detail({}))["policy"] == LEGACY["table_structure"]
    with structure.reading(structure.session_reading(13)):
        assert structure.fixed_headings() and not structure.payment_statements()
        assert json.loads(structure.detail({}))["policy"] == "table-structure-reading-v13"
    with structure.reading(structure.session_reading(15)):
        assert structure.fixed_headings() and structure.payment_statements() and not structure.statement_sections()
        assert json.loads(structure.detail({}))["policy"] == "table-structure-62d3-v15"
    with structure.reading(True):
        assert structure.fixed_headings() and structure.payment_statements() and structure.statement_sections()
        assert json.loads(structure.detail({}))["policy"] == "table-structure-62d3-v16"


def test_stale_ready_cannot_be_confirmed_after_sampling_another_reading(client, make_case, database):
    from test_wallet_statement import WX, WX_OUT, workbook

    case = make_case("SYN stale wallet")
    data = workbook([["微信支付账单明细"], ["微信昵称：[演示昵称]"], [], WX, WX_OUT])
    base = f"/api/v1/cases/{case}/imports"
    view = client.post(base + "/preview", files={"file": ("SYN.xlsx", data)}).raise_for_status().json()
    key = view["import_id"]
    [row] = database.q_raw("select request_json from import_sessions where import_id=?", [key])
    original = json.loads(row["request_json"])
    assert original["_reading_family"] == "fundstrace-62d3-v1"
    stored = dict(original)
    stored.pop("_reading_family")
    stored["_readings"].update(table_structure=14, amount_sign=15, unit_statement=4)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), key])
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    response = client.post(f"{base}/{key}/commit", json=body)
    assert response.status_code == 409 and response.json()["error"]["code"] == "preview_changed"
    assert not database.q_raw("select * from flows where case_id=?", [case])
    assert not database.q_raw("select * from import_sources where case_id=?", [case])
    assert database.q_raw("select stage,attempt from import_sessions where import_id=?", [key]) == [
        {"stage": "ready", "attempt": 0}]


def test_resealed_archive_with_ambiguous_v14_creates_no_case(client, database, make_case, tmp_path):
    from test_cases import archive_of, exported, import_package, members, rewrite_parquet
    from test_cross_source_support import register
    from test_wallet_statement import WX, WX_OUT, workbook

    case = make_case("SYN package reading")
    data = workbook([["微信支付账单明细"], ["微信昵称：[演示昵称]"], [], WX, WX_OUT])
    register(client, case, ("SYN.xlsx", data))
    before = database.q_raw("select id from cases order by id")
    content = exported(client, case)
    entries = members(content)
    rewrite_parquet(entries, "import_sources", """update rows set readings_json=
        '{"table_structure":"table-structure-reading-v14","amount_sign":"amount-sign-reading-v12"}'""", tmp_path)
    refused = import_package(client, archive_of(entries))
    assert refused.status_code == 400 and "来源读法" in refused.text
    assert database.q_raw("select id from cases order by id") == before
    copy = int(import_package(client, content).raise_for_status().json()["case_id"])
    cold_reopen(database)
    assert client.get(f"/api/v1/cases/{copy}/stats").raise_for_status().json()["amount_totals"] == [
        {"currency": "CNY", "amount": "108.03"}]
    assert not upgrade_reread._eligible(copy)
    assert not database.q_raw("select 1 from import_sessions where case_id=?", [copy])


def test_only_the_name_of_matching_v14_may_compare_equal():
    current = {"table_structure": "table-structure-62d3-v15"}
    assert upgrade_reread._local_structure(LEGACY) == {**LEGACY, **current}
    changed = {**LEGACY, "amount_sign": "amount-sign-reading-v13"}
    assert upgrade_reread._local_structure(changed) == changed
    assert LEGACY["table_structure"] == "table-structure-reading-v14"


def test_unmarked_generation_49_cannot_prove_a_resume_operation(database, make_case):
    case = make_case("SYN ambiguous restore")
    upgrade_reread._set(case, generation=49, state="current", restore_due=True)
    database.x("update case_rereads set reading_family=null where case_id=?", [case])
    cold_reopen(database)
    with database._lock, pytest.raises(RuntimeError, match="流水读法"):
        database.con()


def test_legacy_restore_with_qualified_source_reopens_without_rewriting_receipt(database, make_case):
    case = make_case("SYN local transfer")
    upgrade_reread._set(case, generation=49, state="current", restore_due=True)
    database.x("update case_rereads set reading_family=null where case_id=?", [case])
    label = json.dumps(LEGACY)
    database.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,
                parser_version,readings_json) values ('syn',?,'SYN.csv','syn',1,'A','{}','','funds-trace-table-v69',?)""",
               [case, label])
    cold_reopen(database)
    assert database.q_raw("select readings_json from import_sources where case_id=?", [case]) == [{"readings_json": label}]
    assert upgrade_reread._row(case)["generation"] == 49


def test_malformed_reading_does_not_put_request_content_in_the_open_error(database, make_case):
    case = make_case("SYN invalid envelope")
    database.x("""insert into import_sessions(import_id,case_id,surface,filename,suffix,sha256,
                   size_bytes,request_json,stage) values ('syn',?,'v1','SYN.csv','.csv','syn',1,?,'importing')""",
               [case, '{"_readings":"SYN-TRUNCATED'])
    cold_reopen(database)
    with database._lock, pytest.raises(RuntimeError, match="流水读法") as error:
        database.con()
    assert "SYN-TRUNCATED" not in str(error.value)
