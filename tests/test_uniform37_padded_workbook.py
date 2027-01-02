"""A workbook copy of the 37-column uniform feedback keeps its reference roles.

The uniform feedback CSV names its two trailing empty columns "Unnamed: 35/36".
The same export saved as a workbook leaves those two header cells empty. An
ordinary workbook upload with the 35 business labels unchanged selects its own
parser version: the registered closed layouts plus this one header form, where
the transaction number and the independent voucher keep separate roles and a
row with a value in either trailing cell stays out. Trial uploads, CSV text,
saved sessions and every earlier version keep the interpretation they had.
"""
import csv
import io
import json

import pytest
from openpyxl import Workbook

from app import import_preview_cache, table_import
from test_api_v1 import poll
from test_automatic_table_import import preview
from test_cross_source_support import CSV_HEADERS, HEADERS, base_rows, csv_carrier, funds, supports, withdraw
from test_trace_review import review
from xls_fixtures import workbook as xls_workbook

TABLE, XLS, EVIDENCE = "funds-trace-table-v186", "funds-trace-table-v187", "funds-trace-table-v188"
ADMITTED, CONFLICT = ("imported", "transaction_valid"), ("unresolved", "conflicting_field")


def variants(tag=""):
    rows = base_rows()
    for row in rows:
        row["交易流水号"] = tag + row["交易流水号"]
        if tag:  # another day's postings, so two regions never describe one observation
            row["交易时间"] = row["交易时间"].replace("2032-06-07", "2032-06-08")
    rows[0].update({"凭证号": tag + "VOUCHER-2"})                       # serial and voucher differ
    rows[1].update({"凭证号": rows[1]["交易流水号"]})                    # serial and voucher equal
    rows[2].update({"交易流水号": "", "凭证号": tag + "VOUCHER-4"})      # voucher only
    rows[3].update({"传票号": "SLIP-5", "日志号": "LOG-5"})              # slip and log never become the number
    return rows


def table(rows, headers=HEADERS, tail=("", ""), spill=None):
    """One physical table; ``spill`` fills the trailing cells of chosen source rows."""
    blank = ("",) * len(tail)
    return [[*headers, *tail], *[[*(row.get(name, "") for name in headers), *(spill or {}).get(number, blank)]
                                 for number, row in enumerate(rows, 2)]]


def literal(rows):
    return table(rows, CSV_HEADERS, tail=())


def xlsx(*tables):
    book = Workbook()
    book.remove(book.active)
    for number, rows in enumerate(tables, 1):
        sheet = book.create_sheet(f"Sheet{number}")
        for row in rows:
            sheet.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return "copy.xlsx", stream.getvalue()


def xls(*tables):
    return "copy.xls", xls_workbook([(f"Sheet{number}", rows) for number, rows in enumerate(tables, 1)])


def text(rows):
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    return "copy.csv", stream.getvalue().encode("utf-8")


def committed(client, cid, view):
    url = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    response = client.post(url + "/commit", json=body)
    assert response.status_code == 200, response.text
    job = poll(client, cid, view["import_id"])
    assert job["stage"] == "done", job
    result = job["result"]
    sheets = [{item["source_row"]: item for item in client.get(url + "/records", params={
        "member_path": document["member_path"], "include_preview": False, "page_size": 100}).json()["items"]}
        for document in result["table_summary"]["documents"]]
    return {"source_id": result["source_id"], "batch_id": result["batch_id"], "profile": result["table_summary"]["profile"],
            "sheets": sheets, "rows": sheets[0]}


def imported(client, cid, carrier, *, reference_policy=None):
    """An ordinary upload and its commit, with every member's journal by source row."""
    name, blob = carrier
    view = preview(client, cid, blob, name)
    if reference_policy:
        view = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview", json={
            "mode": view["mode"], "mapping": view["mapping"], "reference_policy": reference_policy}).raise_for_status().json()
    return {**committed(client, cid, view), "roles": {
        (entry["field"], entry["column"], entry["basis"], entry["candidate_count"])
        for entry in view["table_summary"]["mapping_evidence"]}, "offer": {key: view[key] for key in (
            "automatic", "reference_policy", "reference_policy_basis", "reference_policy_available")}}


ALL_ADMITTED = dict.fromkeys((2, 3, 4, 5), ADMITTED)
# A voucher beside a transaction number is another number, no contradiction, and a cell under no heading says nothing
# of the number beside it (F84, F85, rulings of 2026-12-24): whichever version reads the table, the row counts once,
# under its transaction number.
NUMBERS = {2: "PUBLIC-2", 3: "PUBLIC-3", 4: "VOUCHER-4", 5: "PUBLIC-5"}


def outcome(rows):
    return {number: (row["disposition"], row["reason_code"]) for number, row in sorted(rows.items())}


def numbers(client, cid, rows):
    stored = {item["id"]: item["trade_no"] for item in client.get(
        f"/api/v1/cases/{cid}/flows", params={"granularity": "observations", "page_size": 100}).json()["items"]}
    return {number: stored[row["flow_id"]] if row["flow_id"] else None for number, row in sorted(rows.items())}


def references(rows):
    return {number: (row["details"]["trade_no_basis"], {entry["role"]: entry["raw"] for entry in json.loads(
        row["details"]["source_field_evidence"]) if entry["field"] == "trade_no"}) for number, row in sorted(rows.items())}


def statistics(client, cid):
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    # The event revision is bound to this case's own source and flow identifiers.
    events = {key: value for key, value in (stats["event_summary"] or {}).items() if key != "revision"}
    return {"event_summary": events, **{key: stats[key] for key in (
        "funds", "amount_totals", "flows", "accounts", "source_ledger", "import_coverage")}}


def test_ordinary_workbook_selects_its_version_and_matches_the_uniform_csv(client, make_case):
    left, right = make_case("Synthetic CSV"), make_case("Synthetic workbook")
    plain, book = imported(client, left, csv_carrier(variants())), imported(client, right, xlsx(table(variants())))
    assert (plain["profile"], book["profile"]) == ("funds-trace-table-v78", TABLE)
    assert outcome(book["rows"]) == outcome(plain["rows"]) == dict.fromkeys((2, 3, 4, 5), ADMITTED)
    assert numbers(client, right, book["rows"]) == numbers(client, left, plain["rows"]) == {
        2: "PUBLIC-2", 3: "PUBLIC-3", 4: "VOUCHER-4", 5: "PUBLIC-5"}
    assert references(book["rows"]) == references(plain["rows"])
    assert references(book["rows"])[2] == ("source_transaction_id", {
        "source_transaction_id": "PUBLIC-2", "independent_voucher_reference": "VOUCHER-2"})
    assert (book["roles"], book["offer"]) == (plain["roles"], plain["offer"])
    assert (book["offer"]["reference_policy"], book["offer"]["reference_policy_basis"]) == (None, None)
    assert statistics(client, right) == statistics(client, left)
    assert statistics(client, right)["import_coverage"]["unresolved_records"] == 0


def test_padded_workbook_independently_supports_the_csv_observation(client, make_case):
    cid = make_case("Synthetic two carriers with vouchers")
    first = imported(client, cid, csv_carrier(variants()))
    second = imported(client, cid, xlsx(table(variants())))
    # Three rows are proved by a transaction number of their own. The one that states a voucher alone is alike in every
    # cell, its second and the balance after it included: that posting again (ruling of 2026-12-24).
    assert {n: row["disposition"] for n, row in second["rows"].items()} == {
        2: "duplicate", 3: "duplicate", 4: "duplicate", 5: "duplicate"}
    assert [second["rows"][n]["flow_id"] for n in (2, 3, 4, 5)] == [
        first["rows"][n]["flow_id"] for n in (2, 3, 4, 5)]
    assert [supports(client, cid, first["rows"][n]["flow_id"]) for n in (2, 3, 4, 5)] == [2, 2, 2, 2]
    assert funds(client, cid)[0] == 4
    assert withdraw(client, cid, first) == 200
    assert [supports(client, cid, first["rows"][n]["flow_id"]) for n in (2, 3, 4, 5)] == [1, 1, 1, 1]
    assert funds(client, cid)[0] == 4


@pytest.mark.parametrize("tail", [("附注", ""), ("", "Unnamed: 36"), ("备用", "备用2"), (" ", ""), (0, ""), ("",), ("", "", "")])
def test_only_two_empty_trailing_header_cells_are_the_workbook_form(client, make_case, tail):
    cid = make_case("Synthetic other trailing header")
    source = imported(client, cid, xlsx(table(variants(), tail=tail)))
    assert source["profile"] == "funds-trace-table-v69"
    assert outcome(source["rows"]) == ALL_ADMITTED and numbers(client, cid, source["rows"]) == NUMBERS


@pytest.mark.parametrize("build,earlier", [(xlsx, "funds-trace-table-v69"), (xls, "funds-trace-table-v70")])
def test_a_formula_in_a_trailing_header_cell_is_content(client, make_case, build, earlier):
    import xlwt

    rows = table(variants())
    # Both cells display nothing: the XLSX formula yields empty text and the BIFF8 writer caches an empty result.
    rows[0][-1] = '=""' if build is xlsx else xlwt.Formula("1+2")
    cid = make_case("Synthetic formula header")
    source = imported(client, cid, build(rows))
    assert source["profile"] == earlier
    assert outcome(source["rows"]) == ALL_ADMITTED and numbers(client, cid, source["rows"]) == NUMBERS


def test_a_value_in_a_trailing_cell_keeps_no_row_out(client, make_case):
    cid = make_case("Synthetic trailing value")
    source = imported(client, cid, xlsx(table(variants(), spill={3: ("", "备注外溢")})))
    assert source["profile"] == TABLE
    assert outcome(source["rows"]) == ALL_ADMITTED and numbers(client, cid, source["rows"]) == NUMBERS


def test_csv_text_with_two_empty_trailing_names_keeps_its_interpretation(client, make_case):
    plain = imported(client, make_case("Synthetic 35 column text"), text(table(variants(), tail=())))
    tailed = imported(client, make_case("Synthetic empty tail text"), text(table(variants())))
    assert tailed["profile"] == plain["profile"]
    assert tailed["profile"] not in table_import.CLOSED_BANK_PROFILES
    assert outcome(tailed["rows"]) == outcome(plain["rows"]) == ALL_ADMITTED


def test_trial_upload_keeps_the_reference_choice_to_confirm(client, make_case, monkeypatch):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    name, blob = xlsx(table(variants()))
    view = preview(client, make_case("Synthetic trial workbook"), blob, name)
    assert view["table_summary"]["profile"] == "funds-trace-table-v69"
    assert (view["reference_policy"], view["reference_policy_basis"], view["automatic"]) == (
        "transaction-reference-v1", "uniform35_source_header", False)
    assert view["stats"]["accepted"] == 4


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_every_region_of_one_workbook_follows_the_selected_version(client, make_case, order):
    cid = make_case("Synthetic literal and workbook regions")
    tables = literal(variants("L-")), table(variants())
    source = imported(client, cid, xlsx(*(tables[index] for index in order)))
    assert source["profile"] == TABLE
    named, padded = (source["sheets"][order.index(index)] for index in (0, 1))
    assert outcome(named) == outcome(padded) == dict.fromkeys((2, 3, 4, 5), ADMITTED)
    assert numbers(client, cid, named) == {2: "L-PUBLIC-2", 3: "L-PUBLIC-3", 4: "L-VOUCHER-4", 5: "L-PUBLIC-5"}
    assert numbers(client, cid, padded) == {2: "PUBLIC-2", 3: "PUBLIC-3", 4: "VOUCHER-4", 5: "PUBLIC-5"}


def parsed(plan):
    accepted = {row["_record_key"]: row["trade_no"] for row in plan["rows"]}
    sheets = {}
    for record in plan["records"]:
        if record["reason_code"] != "repeated_header":
            sheets.setdefault(record["member_path"], {})[record["source_row"]] = (
                record["reason_code"], accepted.get(record["record_key"]))
    return [sheets[path] for path in sorted(sheets)]


@pytest.mark.parametrize("profile", [f"funds-trace-table-v{number}" for number in range(69, 81)])
def test_earlier_versions_replay_the_same_bytes_unchanged(profile):
    build = xls if profile in table_import.STANDALONE_XLS_PROFILES else xlsx
    name, blob = build(literal(variants("L-")), table(variants(), spill={5: ("", "备注外溢")}))
    plan = table_import.parse(blob, suffix=name[4:], profile=profile)
    named, padded = parsed(plan)
    assert plan["profile"] == profile
    separated = profile in table_import.CLOSED_BANK_PROFILES
    assert named == {2: ("transaction_valid", "L-PUBLIC-2") if separated else ("conflicting_field", None),
                     3: ("transaction_valid", "L-PUBLIC-3"), 4: ("transaction_valid", "L-VOUCHER-4"),
                     5: ("transaction_valid", "L-PUBLIC-5")}
    assert padded == {2: ("conflicting_field", None), 3: ("transaction_valid", "PUBLIC-3"),
                      4: ("transaction_valid", "VOUCHER-4"), 5: ("transaction_valid", "PUBLIC-5")}


@pytest.mark.parametrize("profile", [TABLE, XLS, EVIDENCE])
def test_the_new_versions_replay_both_regions_with_separate_roles(profile):
    build = xls if profile == XLS else xlsx
    name, blob = build(literal(variants("L-")), table(variants(), spill={5: ("", "备注外溢")}))
    named, padded = parsed(table_import.parse(blob, suffix=name[4:], profile=profile))
    assert named == {2: ("transaction_valid", "L-PUBLIC-2"), 3: ("transaction_valid", "L-PUBLIC-3"),
                     4: ("transaction_valid", "L-VOUCHER-4"), 5: ("transaction_valid", "L-PUBLIC-5")}
    assert padded == {2: ("transaction_valid", "PUBLIC-2"), 3: ("transaction_valid", "PUBLIC-3"),
                      4: ("transaction_valid", "VOUCHER-4"), 5: ("conflicting_field", None)}


def test_xls_copy_selects_its_version_and_matches_the_literal_xls(client, make_case):
    left, right = make_case("Synthetic literal XLS"), make_case("Synthetic XLS copy")
    # BIFF8 drops empty trailing cells, so one wider row is what gives the sheet its two empty header cells.
    # The literal sheet carries the same stray value in its second named placeholder.
    spilled = variants()
    spilled[3]["Unnamed: 36"] = "备注外溢"
    named = imported(client, left, xls(literal(spilled)))
    book = imported(client, right, xls(table(variants(), spill={5: ("", "备注外溢")})))
    assert (named["profile"], book["profile"]) == ("funds-trace-table-v79", XLS)
    assert outcome(book["rows"]) == outcome(named["rows"]) == ALL_ADMITTED
    assert numbers(client, right, book["rows"]) == numbers(client, left, named["rows"]) == NUMBERS
    assert references(book["rows"]) == references(named["rows"])
    assert (book["roles"], book["offer"]) == (named["roles"], named["offer"])
    assert statistics(client, right) == statistics(client, left)


def test_declared_events_with_the_workbook_form_select_the_evidence_version(client, make_case):
    from test_event_import import transaction
    from test_single_file_event_profile import matrix

    events = matrix([transaction("SYN-A"), transaction("SYN-B")])
    left, right = make_case("Synthetic events and literal sheet"), make_case("Synthetic events and workbook form")
    named = imported(client, left, xlsx(events, literal(variants())))
    book = imported(client, right, xlsx(events, table(variants())))
    assert (named["profile"], book["profile"]) == ("funds-trace-table-v80", EVIDENCE)
    assert outcome(book["sheets"][1]) == outcome(named["sheets"][1]) == dict.fromkeys((2, 3, 4, 5), ADMITTED)
    assert numbers(client, right, book["sheets"][1]) == {2: "PUBLIC-2", 3: "PUBLIC-3", 4: "VOUCHER-4", 5: "PUBLIC-5"}
    assert references(book["sheets"][1]) == references(named["sheets"][1])
    assert statistics(client, right) == statistics(client, left)
    confirmed = statistics(client, right)["funds"]
    assert (confirmed["confirmed_event_count"], confirmed["observation_count"]) == (1, 6)


def test_session_saved_by_an_earlier_release_keeps_its_version(client, make_case, monkeypatch):
    cid = make_case("Synthetic saved session")
    name, blob = xlsx(table(variants()))
    with monkeypatch.context() as earlier:
        # A release without this version registered the same bytes under the ordinary profile.
        earlier.setattr(table_import, "_uniform37_workbook_header", lambda headers, profile: False)
        view = preview(client, cid, blob, name)
    assert view["table_summary"]["profile"] == "funds-trace-table-v69"
    import_preview_cache.discard()
    again = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview",
                        json={"mode": view["mode"], "mapping": view["mapping"]}).raise_for_status().json()
    assert again["table_summary"]["profile"] == "funds-trace-table-v69"
    import_preview_cache.discard()
    source = committed(client, cid, again)
    assert source["profile"] == "funds-trace-table-v69"
    assert outcome(source["rows"]) == ALL_ADMITTED and numbers(client, cid, source["rows"]) == NUMBERS


@pytest.mark.parametrize("version,earlier", [(TABLE, "funds-trace-table-v69"),
                                                      (XLS, "funds-trace-table-v70"),
                                                      (EVIDENCE, "funds-trace-table-v71")])
def test_reupload_after_an_earlier_release_resolves_the_same_physical_rows(client, make_case, monkeypatch, version,
                                                                         earlier):
    from test_event_import import transaction
    from test_single_file_event_profile import matrix

    rows = variants()
    if version == XLS:
        # The wider row also carries two numbers, so it stays undecided under either version.
        rows[3]["凭证号"] = "VOUCHER-5"
        name, blob = xls(table(rows, spill={5: ("", "备注外溢")}))
    else:
        name, blob = xlsx(table(rows), *([matrix([transaction("SYN-A"), transaction("SYN-B")])] if version == EVIDENCE else []))
    cid = make_case("Synthetic explicit reupload")
    with monkeypatch.context() as past:
        past.setattr(table_import, "_uniform37_workbook_header", lambda headers, profile: False)
        before = committed(client, cid, preview(client, cid, blob, name))
    assert before["profile"] == earlier and outcome(before["rows"]) == ALL_ADMITTED
    money = funds(client, cid)
    import_preview_cache.discard()
    after = imported(client, cid, (name, blob))
    assert after["profile"] == version
    assert {row["disposition"] for row in after["rows"].values()} == {"duplicate"}
    assert numbers(client, cid, after["rows"]) == NUMBERS
    assert funds(client, cid) == money


def test_native_postings_beside_the_workbook_form_keep_their_pair_proof(client, make_case):
    from test_bank_posting_pairs import entries, tracked_graph
    from test_source_contract_68 import HEADERS as NATIVE

    native = table(entries(), NATIVE, tail=())
    left, right = make_case("Synthetic native and literal sheets"), make_case("Synthetic native and workbook form")
    named = imported(client, left, xlsx(native, literal(variants())))
    book = imported(client, right, xlsx(native, table(variants())))
    assert (named["profile"], book["profile"]) == ("funds-trace-table-v78", TABLE)
    assert outcome(book["sheets"][0]) == outcome(named["sheets"][0]) == dict.fromkeys((2, 3, 4, 5), ADMITTED)
    assert statistics(client, right) == statistics(client, left)
    for cid in (left, right):
        paired = [item for item in client.get(f"/api/v1/cases/{cid}/flows", params={
            "granularity": "observations", "page_size": 100}).json()["items"] if item["trade_no"] == "SYN-PAIR1"]
        graph = tracked_graph(client, cid, paired)
        assert (graph["transaction_count"], graph["edges"][0]["total"]) == (1, "37.41")
        assert graph["funds"]["status"] == "exact" and graph["funds"]["observation_count"] == 2


def currency_facts(rows):
    facts = {}
    for number, row in sorted(rows.items()):
        ledger = json.loads(row["details"]["source_ledger_evidence"])
        facts[number] = (row["disposition"], row["reason_code"], row["details"].get("validation_issues"),
                         row["details"].get("currency_basis"), ledger["kind"], ledger["direction"],
                         ledger["source_currency"], ledger["row"]["currency"], ledger["row"]["amount"])
    return facts


@pytest.mark.parametrize("policy", [None, "transaction-reference-v1"])
@pytest.mark.parametrize("earlier,version", [("funds-trace-table-v78", TABLE), ("funds-trace-table-v79", XLS),
                                             ("funds-trace-table-v80", EVIDENCE)])
def test_native_sheet_reads_alike_beside_the_literal_and_the_workbook_form(client, make_case, earlier, version, policy):
    from test_bank31_variants import extension_currency_matrix
    from test_event_import import transaction
    from test_single_file_event_profile import matrix

    build = xls if version == XLS else xlsx
    events = [matrix([transaction("SYN-A"), transaction("SYN-B")])] if version == EVIDENCE else []
    native = extension_currency_matrix()  # missing, invalid and valid source currencies beside an unknown extension
    named = imported(client, make_case("Synthetic native and literal sheets"), build(native, literal(variants()), *events),
                     reference_policy=policy)
    book = imported(client, make_case("Synthetic native and workbook form"),
                    build(native, table(variants(), spill={5: ("", "备注外溢")}), *events), reference_policy=policy)
    assert (named["profile"], book["profile"]) == (earlier, version)
    assert currency_facts(book["sheets"][0]) == currency_facts(named["sheets"][0])
    # A value in a column no heading names keeps no row out (F85, ruling of 2026-12-24): a blank currency is yuan
    # there as anywhere, and only the row whose currency nobody can read, under a heading that writes 人民币,
    # waits, never the whole import.
    assert outcome(book["sheets"][0]) == {2: ADMITTED, 3: ("unresolved", "currency_unit_conflict"), 4: ADMITTED, 5: ADMITTED}
    assert book["sheets"][0][2]["details"]["currency_basis"] == table_import.BLANK_CURRENCY_CNY_BASIS


@pytest.mark.parametrize("version", [TABLE, XLS, EVIDENCE])
def test_case_package_restores_each_version(client, database, make_case, version):
    from test_event_import import transaction
    from test_single_file_event_profile import matrix

    carrier = {TABLE: lambda: xlsx(table(variants())),
               XLS: lambda: xls(table(variants(), spill={5: ("", "备注外溢")})),
               EVIDENCE: lambda: xlsx(matrix([transaction("SYN-A"), transaction("SYN-B")]), table(variants()))}[version]()
    cid = make_case("Synthetic package source")
    source = imported(client, cid, carrier)
    assert source["profile"] == version
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    copy = restored.json()["case_id"]
    assert database.q_raw("select parser_version from import_sources where case_id=?", [copy]) == [{"parser_version": version}]
    assert statistics(client, copy) == statistics(client, cid)
    kept = {item["trade_no"] for item in client.get(f"/api/v1/cases/{copy}/flows", params={
        "granularity": "observations", "page_size": 100}).json()["items"]}
    assert "PUBLIC-2" in kept and "VOUCHER-2" not in kept


def test_ordinary_card_reads_the_next_recorded_debit_from_the_workbook_copy(client, make_case):
    cid = make_case("Synthetic recorded destination")
    source = imported(client, cid, xlsx(table(variants())))
    assert source["profile"] == TABLE
    # Row 2 is the credit at 09:00:00; the first later debit in its currency is row 4 at 09:00:04.
    proof = review(client, cid, source["rows"][2]["flow_id"])["review"]["source_recorded_destination"]
    assert (proof["member_path"], proof["first_row"], proof["last_row"], proof["anchor_row"]) == ("worksheets/0001", 2, 5, 2)
    debit = proof["debit"]
    assert (debit["id"], debit["source_row"], debit["amount"], debit["currency"]) == (
        source["rows"][4]["flow_id"], 4, "11.16", "CNY")
    assert debit["counterparty_account"] == {"column": HEADERS.index("交易对方账号") + 1, "heading": "交易对方账号",
                                             "present": True, "value": "10004"}


def test_trial_comparison_reads_an_ordinary_workbook_copy(client, make_case, monkeypatch):
    cid = make_case("Synthetic compared source")
    source = imported(client, cid, xlsx(table(variants())))
    assert source["profile"] == TABLE
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    columns = {"own_account_column": HEADERS.index("本方账号") + 1, "direction_column": HEADERS.index("借贷标志") + 1}

    def compare(*pair):
        answer = client.post(f"/api/v1/cases/{cid}/imports/{source['source_id']}/review/compare", json={
            "member_path": "worksheets/0001", "record_nos": [source["rows"][n]["record_no"] for n in pair]})
        assert answer.status_code == 200, answer.text
        return answer.json()

    same = compare(3, 4)
    assert (same["status"], same["reason"]) == ("excluded", "same_ledger_same_direction")
    assert same["rows"] == [{"record_no": source["rows"][n]["record_no"], "source_row": n, **columns, "direction": "out"}
                            for n in (3, 4)]
    opposite = compare(2, 3)
    assert (opposite["status"], opposite["reason"]) == ("pending", "different_direction")
    assert [row["direction"] for row in opposite["rows"]] == ["in", "out"]


def test_trial_review_reads_blank_peer_directions_from_an_ordinary_workbook_copy(client, make_case, monkeypatch):
    from test_uniform35_reference import COLUMNS, row, workbook

    cid = make_case("Synthetic blank peer directions")
    base = f"/api/v1/cases/{cid}"
    postings = [row(**{"本方账号": "SYN-OWN", "本方卡号": "", "查询账号": "SYN-OTHER-QUERY", "交易对方账号": "",
                       "交易对方卡号": "", "交易对方名称": "", "交易时间": stamp, "借贷标志": side,
                       "交易流水号": number, "凭证号": number + "-VOUCHER", "交易是否成功": "成功"})
                for number, stamp, side in (("DEBIT", "20460101080100", "出"), ("CREDIT", "20460101080500", "进"))]
    source = committed(client, cid, preview(client, cid, workbook(postings, headers=COLUMNS, stale=True, padding=("", "")),
                                            "copy.xlsx"))
    assert source["profile"] == TABLE and outcome(source["rows"]) == dict.fromkeys((2, 3), ADMITTED)
    debit, credit = (source["rows"][n]["flow_id"] for n in (2, 3))
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    answer = client.post(base + "/review-model-trial", json={
        "kind": "trace_target", "anchor_id": credit, "canvas_id": "0", "source_flow_ids": [credit],
        "target_flow_ids": [debit], "review_token": review(client, cid, credit, x=20)["review"]["token"]})
    assert answer.status_code == 200, answer.text
    facts = answer.json()["packet"]["facts"]
    assert facts["checks"]["ledger_roles"] and facts["reasons"] == ["selected_debits_precede_all_credits"]
