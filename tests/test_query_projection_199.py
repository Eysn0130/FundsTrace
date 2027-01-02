"""Legacy listing shortcut against the full route, with independent synthetic ledger expectations."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib

import pytest

from app import account_identity, analysis_snapshot, case_book, db, funds_projection as funds, scoped_flows

HIGH = 9007199254741000
SWITCH = "FUNDS_TRACE_PLAIN_LISTING"


def add(case, number, amount, currency="CNY", *, payer="SYN-A", payee="SYN-B", own="SYN-A", balance=None):
    db.x("""insert into flows(id,case_id,trade_time,trade_no,payer_account,payee_account,self_account,
            payer_name,payee_name,self_name,payer_bank,payee_bank,amount,currency,balance)
        values (?,?,timestamp '2026-01-02 01:02:03.004','SYN-199',?,?,?,'甲','乙','甲',null,'0',?,?,?)""",
         [number, case, payer, payee, own, amount, currency, balance])


def ready(case):
    analysis_snapshot.invalidate(case, refresh_source_index=False)


@pytest.fixture
def compare(client, monkeypatch):
    # Take the large-case path with a handful of rows. Both requests still use the real HTTP
    # adapter, canvas checks, private snapshot, financial selector and review-state lookup.
    monkeypatch.setattr(case_book, "MOST_RECORDS", 0)

    def read(case, *, plain, **params):
        pages, fast, parts = [], [], []
        page, shortcut, partition = funds.ledger_page, funds._plain_page, scoped_flows._parts

        def capture(*args, **kwargs):
            result = page(*args, **kwargs)
            pages.append(deepcopy(result))
            return result

        def observe(*args, **kwargs):
            result = shortcut(*args, **kwargs)
            if result is not None:
                fast.append(True)
            return result

        def split(*args, **kwargs):
            parts.append(True)
            return partition(*args, **kwargs)

        def request(enabled):
            with monkeypatch.context() as patch:
                patch.setenv(SWITCH, enabled)
                patch.setattr(funds, "ledger_page", capture)
                patch.setattr(funds, "_plain_page", observe)
                patch.setattr(scoped_flows, "_parts", split)
                response = client.get("/api/flows", params={"case_id": case, "size": 50, **params})
                assert response.status_code == 200, response.text
                return response

        # The candidate must notice a newly damaged or repaired witness itself, before the
        # reference request has a chance to refresh the case's held review state.
        candidate = request("1")
        assert fast == ([True] if plain else [])
        if plain and params.get("counter_exact"):
            assert not parts
        fast.clear()
        parts.clear()
        control = request("0")
        assert not fast
        if params.get("counter_exact"):
            assert parts
        assert len(pages) == 2 and pages[0] == pages[1]
        assert candidate.content == control.content
        return candidate.json(), pages[1]
    return read


def test_plain_legacy_money_keys_clock_and_full_membership(compare, make_case, client):
    case, other = make_case("SYN plain listing"), make_case("SYN other ledger")
    add(case, HIGH, "9007199254740991.13", balance="9999999999999999.99")
    add(case, HIGH + 9, "0.01", payer="SYN-B", payee="SYN-A")
    add(case, HIGH + 3, "1.25", "USD", payee="000000")
    add(case, HIGH + 5, "2.03", "USD", payer="000000", payee="000000", own="000000")
    add(other, HIGH + 6, "88.88")
    db.x("insert into account_spellings values (?,'SYN-B','SYN-Z')", [other])
    db.x("update flows set trade_time_utc=timestamp '2020-01-01' where id=?", [HIGH + 3])
    db.x("update flows set trade_time=null where id=?", [HIGH + 5])
    for number in (HIGH, HIGH + 3, HIGH + 5):
        db.x("insert into tracked_flows(case_id,flow_id) values (?,?)", [case, number])
    ready(case)
    expected_digest = hashlib.sha256(f"{HIGH},{HIGH+3},{HIGH+5}".encode()).hexdigest()
    data, page = compare(case, plain=True, size=2)
    assert data["total"] == 4 and data["membership_digest"] == expected_digest
    assert [r["id"] for r in data["rows"]] == [HIGH + 3, HIGH + 9]
    first, second = data["rows"]
    assert first["payee_account"] == "" and first["raw_payee_account"] == first["payee_display_account"] == "000000"
    assert first["balance"] is None and first["payee_bank"] == "0" and first["payer_bank"] is None
    assert second["amount"] == "0.01" and second["observation_ids"] == [str(HIGH + 9)]
    assert page.currencies == 2 and page.selected == {"cnt": 4, "total": None, "amount_totals": [
        {"currency": "CNY", "amount": "9007199254740991.14"}, {"currency": "USD", "amount": "3.28"}]}
    exact = dict(counter_exact=True, counter="SYN-B", size=1, page=2)
    data, page = compare(case, plain=True, **exact)
    assert data["total"] == 2 and data["membership_digest"] == expected_digest
    assert [r["id"] for r in data["rows"]] == [HIGH]
    assert data["rows"][0]["balance"] == "9999999999999999.99" and page.selected["total"] == "9007199254740991.14"
    assert data["funds"]["totals"] == [
        {"currency": "CNY", "amount": None, "lower": "0.00", "upper": "9007199254740991.14"}]
    data, empty = compare(case, plain=True, **{**exact, "page": 3})
    assert data["rows"] == [] and empty.total == 2 and empty.selected == page.selected
    data, _ = compare(case, plain=True, counter="000000", counter_exact=True)
    assert [r["id"] for r in data["rows"]] == [HIGH + 5]
    assert data["rows"][0]["payer_account"] == "000000" and data["rows"][0]["payee_account"] == ""
    data, empty = compare(case, plain=True, counter="SYN-'?%", counter_exact=True)
    assert data["rows"] == [] and data["total"] == empty.currencies == 0
    assert empty.selected == {"cnt": 0, "total": "0.00", "amount_totals": []}
    [foreign] = db.q_raw("insert into canvases(case_id,name) values (?,'SYN other') returning id", [other])
    assert client.get("/api/flows", params={"case_id": case, "canvas_id": foreign["id"]}).status_code == 404
    data, _ = compare(case, plain=False, tracked=1, size=2)
    assert data["total"] == 3 and [r["id"] for r in data["rows"]] == [HIGH + 3, HIGH]


def test_null_amount_unlabelled_currency_and_negative_source(compare, make_case):
    case = make_case()
    add(case, 1, None)
    add(case, 2, "3.03", "")
    add(case, 3, "-1.02", None)
    add(case, 4, "0.00", "USD")
    ready(case)
    data, page = compare(case, plain=True)
    assert data["funds"]["status"] == "unknown" and data["funds"]["count"] == {"lower": 0, "upper": 4}
    assert data["funds"]["totals"] == [
        {"currency": code, "amount": None, "lower": "0.00", "upper": None} for code in ("CNY", "USD", None)]
    assert page.selected == {"cnt": 4, "total": None, "amount_totals": [
        {"currency": "", "amount": "2.01"}, {"currency": "CNY", "amount": None}, {"currency": "USD", "amount": "0.00"}]}
    assert page.currencies == 3
    assert [r["amount"] for r in data["rows"]] == ["0.00", "-1.02", "3.03", None]


def test_unselected_competing_currency_prevents_a_fold(compare, make_case):
    case = make_case()
    for number, code in enumerate(("01", "CNY", "USD"), 1):
        add(case, number, "7.19", code, payee=f"SYN-{number}", balance="11.22")
    ready(case)
    data, _ = compare(case, plain=False, counter="SYN-1", counter_exact=True)
    assert data["total"] == 1 and data["rows"][0]["currency"] == "01" and data["funds"]["status"] == "unknown"
    db.x("delete from flows where case_id=? and id=3", [case])
    ready(case)
    data, page = compare(case, plain=False)
    assert [r["id"] for r in data["rows"]] == [1]
    assert data["rows"][0]["currency"] == "CNY" and page.selected["total"] == "7.19"


def test_source_only_counter_and_paired_reversal_stay_visible_without_inflating_totals(compare, make_case):
    case = make_case()
    add(case, 1, "4.31")
    add(case, 2, "6.52")
    add(case, 3, "6.52", payer="SYN-B", payee="SYN-A")
    ready(case)
    db.x("insert into source_ledger_index(case_id,flow_id,counter_account) values (?,1,'SYN-C')", [case])
    data, page = compare(case, plain=False, counter="SYN-C", counter_exact=True)
    assert data["total"] == 1 and data["rows"][0]["source_counter_account"] == "SYN-C"
    assert data["funds"]["observation_count"] == page.selected["cnt"] == 0
    db.x("delete from source_ledger_index where case_id=?", [case])
    for n in (2, 3):
        db.x("insert into import_records values (?,?,1,'SYN.csv',2,'SYN','imported','','{}')", [case, f"SYN-{n}"])
        db.x("insert into case_reversals values (?,?,1,?,?,true,?,1)",
             [case, f"SYN-{n}", n, "original" if n == 2 else "reversal", f"SYN-{5-n}"])
    ready(case)
    data, page = compare(case, plain=False)
    assert data["total"] == 3 and page.selected["cnt"] == 1 and page.selected["total"] == "4.31"
    assert [r["source_ledger"]["signed_amount"] for r in data["rows"][:2]] == ["6.52", "-6.52"]
    assert all(r["source_ledger"]["economic_effect"] == "paired_cancellation" for r in data["rows"][:2])


def test_even_one_decision_outside_page_requires_complete_projection(compare, make_case):
    from test_funds_projection import event
    case = make_case()
    for n, amount in enumerate(("10.23", "10.23", "2.00", "3.00", "4.00"), 1):
        add(case, n, amount, balance="23.11")
    event(db, case, "SYN-199", [1, 2], "10.23")
    db.x("""insert into event_members(case_id,flow_id,status,reason,pending_group)
        values (?,3,'unknown','time_basis_incomparable','SYN-P'),(?,4,'unknown','time_basis_incomparable',null)""", [case, case])
    db.x("""insert into event_observation_cache(case_id,source_id,record_no,reference_key,flow_id,
              effective,source_typed,typed_accounts,evidence)
        values (?,'SYN',3,'R',3,true,false,false,''),(?,'SYN',4,'R',4,true,false,false,'')""", [case, case])
    ready(case)
    data, page = compare(case, plain=False, size=2, counter="SYN-B", counter_exact=True)
    assert data["total"] == 4 and page.selected == {"cnt": 4, "total": "19.23",
        "pending_observation_count": 2, "pending_pair_observation_count": 1,
        "amount_totals": [{"currency": "CNY", "amount": "19.23"}]}
    assert data["funds"]["totals"] == [{"currency": "CNY", "amount": None, "lower": "10.23", "upper": "19.23"}]
    assert [r["id"] for r in data["rows"]] == [5, 4] and data["rows"][1]["fact_time_pending"]
    data, _ = compare(case, plain=False, size=2, page=2)
    pending, confirmed = data["rows"]
    assert pending["id"] == 3 and pending["fact_time_pending"] and pending["fact_pair_pending"]
    assert confirmed["observation_ids"] == ["1", "2"] and confirmed["balance"] is None


def test_every_account_reader_and_cancellation_blocks_the_proof(make_case, monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    case = make_case()
    add(case, 1, "3.23")
    ready(case)
    assert not scoped_flows.plain_listing(case)  # A shared connection is never eligible.
    with analysis_snapshot.case_read_snapshot(case, book=True):
        assert scoped_flows.laid_out() and not scoped_flows.plain_listing(case)
    guards = {
        "counterparty_copies": "1,'payee','SYN-C','乙','SYN',1,null,null",
        "resolved_endpoints": "1,'counter','SYN-C','resolved','SYN','','','missing'",
        "flow_source_cards": "1,'payer','SYN-A','SYN-C'",
        "card_accounts": "'SYN-B','SYN-C'",
        "mirror_card_aliases": "'SYN-B','SYN-C','SYN'",
        "mirror_card_ends": "1,'payer','SYN-C','SYN'",
        "account_spellings": "'SYN-B','SYN-C'",
        "account_partials": "1,'SYN-B','SYN-C','SYN'",
        "own_transfers": "1,'out',true",
        "ledger_identities": "'SYN-A','SYN-C','SYN'",
        "ledger_leg_folds": "1,1,null,'SYN-C','SYN-C','SYN-B',null",
        "import_records": "'SYN',1,'SYN',2,'SYN','cancelled','matched_cancellation','{}'",
    }
    for table, values in guards.items():
        db.x(f"insert into {table} values (?,{values})", [case])
        with analysis_snapshot.case_read_snapshot(case):
            assert not scoped_flows.plain_listing(case), table
        db.x(f"delete from {table} where case_id=?", [case])
        with analysis_snapshot.case_read_snapshot(case):
            assert scoped_flows.plain_listing(case), table


def test_counter_binding_competition_stays_case_wide(compare, make_case):
    case = make_case()
    add(case, 1, "3.23", payee="SYN-CARD")
    add(case, 2, "1.02", payer="SYN-X", own="SYN-X")
    add(case, 3, "0.12", payer="SYN-Y", own="SYN-Y")
    ready(case)
    query = dict(size=1, counter="SYN-X", counter_exact=True)
    before, _ = compare(case, plain=True, **query)
    assert before["total"] == 1
    for n, own, expected in ((2, "SYN-X", 2), (3, "SYN-Y", 1)):
        db.x("insert into flow_source_cards values (?,?,'payer',?,'SYN-CARD')", [case, n, own])
        data, _ = compare(case, plain=False, **query)
        assert data["total"] == expected and data["rows"][0]["id"] == 2
        assert data["analysis_revision"] == before["analysis_revision"]
    db.x("delete from flow_source_cards where case_id=?", [case])
    db.x("insert into resolved_endpoints values (?,1,'counter','SYN-X','resolved','SYN','','','missing')", [case])
    data, page = compare(case, plain=False, **query)
    assert data["total"] == 2 and page.selected["total"] == "1.02"
    db.x("delete from resolved_endpoints where case_id=?", [case])
    again, _ = compare(case, plain=True, **query)
    assert again == before


def test_one_snapshot_pins_proof_totals_rows_and_canvas(client, make_case, monkeypatch):
    case = make_case()
    add(case, 1, "4.31")
    ready(case)
    monkeypatch.setattr(case_book, "MOST_RECORDS", 0)
    monkeypatch.setenv(SWITCH, "1")
    params = {"case_id": case, "counter": "SYN-B", "counter_exact": True}
    before = client.get("/api/flows", params=params).json()
    old_page = funds._page_rows
    visited = []

    def commit():
        with db.transaction():
            db.x("insert into tracked_flows(case_id,flow_id) values (?,1)", [case])
            db.x("update flows set amount=1.03 where case_id=?", [case])
            db.x("insert into account_spellings values (?,'SYN-B','SYN-Z')", [case])
            ready(case)

    def between(source, args, facts, observations, payload, **options):
        assert db.in_read_snapshot() and "visible_flow_rows(" not in payload[0]
        visited.append(True)
        with ThreadPoolExecutor(1) as writer:
            writer.submit(commit).result(5)
        return old_page(source, args, facts, observations, payload, **options)

    with monkeypatch.context() as patch:
        patch.setattr(funds, "_page_rows", between)
        during = client.get("/api/flows", params=params)
    assert visited == [True] and during.status_code == 200 and during.json() == before
    after = client.get("/api/flows", params=params).json()
    assert after["analysis_revision"] != before["analysis_revision"] and after["total"] == 0
    assert after["membership_digest"] != before["membership_digest"]
    changed = client.get("/api/flows", params={**params, "counter": "SYN-Z"}).json()
    assert [row["amount"] for row in changed["rows"]] == ["1.03"]


def test_import_and_package_rebuild_rebind_the_listing(client, compare, make_case):
    from test_cases import exported, import_package
    from test_near_times import account, brought

    case = make_case("SYN read and restore")
    own, peer = account(2), account(3)
    brought(client, case, {own: "交易时间,本方账号,对方账号,借贷标志,交易金额,交易流水号,余额\n"
        f"2026-01-10 11:12:13,{own},{peer},借,15.01,SYN-3213,20.02\n"
        f"2026-01-11 11:12:13,{own},{peer},贷,22.21,SYN-7218,42.23\n"})
    query = dict(counter=peer, counter_exact=True)
    initial, first = compare(case, plain=True, **query)
    assert [r["amount"] for r in initial["rows"]] == ["22.21", "15.01"] and first.selected["total"] == "37.22"
    response = import_package(client, exported(client, case))
    assert response.status_code == 200, response.text
    restored = response.json()["case_id"]
    assert restored != case and account_identity.wait_idle(60)
    current, second = compare(restored, plain=True, **query)
    assert current["analysis_revision"] != initial["analysis_revision"]
    assert current["funds"] == initial["funds"] and second.selected == first.selected
    assert [r["amount"] for r in current["rows"]] == ["22.21", "15.01"]
    assert all(r["case_id"] == restored for r in current["rows"])
    assert {r["id"] for r in current["rows"]}.isdisjoint(r["id"] for r in initial["rows"])


def test_damaged_and_repaired_witness_changes_open_rows_without_a_revision(client, make_case, compare):
    from app.services import imports
    from test_cross_source_support import base_rows, csv_carrier, register, workbook_carrier
    from test_reread_money_effects import _original_warning, _warnings

    case = make_case("SYN same-revision witness")
    # No source cards. The proof can pass while a retained original still needs a fresh check.
    rows = [{**row, "本方卡号": ""} for row in base_rows()]
    first = register(client, case, csv_carrier(rows))
    witness = register(client, case, workbook_carrier(rows))
    assert account_identity.wait_idle(60) and account_identity.unread(case) is None
    disputed = int(first["rows"][2]["flow_id"])
    assert int(witness["rows"][2]["flow_id"]) == disputed
    _warnings(case, _original_warning(case, first, 2))
    revision = analysis_snapshot.revision(case)
    path = imports._path(witness["source_id"], ".xlsx")
    saved = path.read_bytes()
    try:
        for damaged in (False, True, False):
            if damaged:
                path.write_bytes(bytes([saved[0] ^ 1]) + saved[1:])
            elif path.read_bytes() != saved:
                path.write_bytes(saved)
            data, page = compare(case, plain=True)
            assert data["analysis_revision"] == revision
            assert {r["id"] for r in data["rows"] if r.get("undecided")} == ({disputed} if damaged else set())
            assert page.selected["amount_totals"] == [
                {"currency": "CNY", "amount": "64.81"}, {"currency": "USD", "amount": "9.36"}]
            response = client.get(f"/api/v1/cases/{case}/flows")
            assert response.status_code == 200, response.text
            current = response.json()
            assert current["analysis_revision"] == revision and current["total"] == 4
            assert current["certainty"] == {
                "state": "settled",
                "confirmed": {"cnt": 3 if damaged else 4, "amount_totals": [
                    {"currency": "CNY", "amount": "24.60" if damaged else "64.81", "count": None},
                    {"currency": "USD", "amount": "9.36", "count": None}]},
                "open": {"cnt": int(damaged), "amount_totals": [
                    {"currency": "CNY", "amount": "40.21", "count": 1}] if damaged else []}}
    finally:
        path.write_bytes(saved)


def test_partition_limit_folds_and_covered_remainders_keep_the_original_selection(compare, make_case, monkeypatch):
    case = make_case()
    add(case, 1, "10.13")
    add(case, 2, "10.13")
    ready(case)
    with monkeypatch.context() as parts:
        parts.setattr(scoped_flows, "LARGEST_PART", 1)
        data, page = compare(case, plain=False, counter="SYN-B", counter_exact=True)
        assert [r["id"] for r in data["rows"]] == [2, 1] and page.selected["total"] == "20.26"
    for table, entries, role in (
            ("mirror_pairs", "(?,1,1,2,'synthetic'),(?,2,1,1,'synthetic')", "mirror_role"),
            ("same_side_folds", "(?,1,1),(?,2,1)", "same_side_role")):
        db.x(f"insert into {table} values {entries}", [case, case])
        ready(case)
        data, page = compare(case, plain=False)
        assert [(r["id"], r[role]) for r in data["rows"]] == [(2, "folded"), (1, "kept")]
        assert data["funds"]["folded_observation_count"] == 1 and page.selected["total"] == "10.13"
        db.x(f"delete from {table} where case_id=?", [case])
    db.x("update flows set amount=8.02 where case_id=? and id=2", [case])
    db.x("""insert into covered_payments values
        (?,1,'SYN','payer',true,true),(?,2,'SYN','payee',true,true)""", [case, case])
    ready(case)
    data, page = compare(case, plain=False)
    assert [r["amount"] for r in data["rows"]] == ["8.02", "10.13"]
    assert page.selected["cnt"] == 1 and page.selected["total"] == "10.13"
    assert data["funds"]["totals"][0]["upper"] == "10.13"


def test_shortcut_refuses_changed_payload_and_financial_contract(make_case, monkeypatch):
    from dataclasses import replace
    from app import source_ledger
    case = make_case()
    add(case, HIGH, "100.04")
    ready(case)
    monkeypatch.setenv(SWITCH, "1")
    with analysis_snapshot.case_read_snapshot(case):
        sql, params, financial = source_ledger.visible_selection(case, "case_id = ?", [case])
        payload = ("select * from visible_flow_rows(?,?::bigint[])", [case])
        assert funds._plain_page(sql, params, 50, 0, (payload[0], [case + 1]), financial) is None
        assert funds._plain_page(sql, params, 50, 0, payload, replace(financial, condition="false")) is None
        assert funds._plain_page(sql + " and false", params, 50, 0, payload, financial) is None
        read = db.q_raw

        def wrong_key(query, args=None):
            result = read(query, args)
            if query == scoped_flows.plain_page_sql():
                assert args == [case, [HIGH]]
                return [{**result[0], "case_id": case + 1}]
            return result

        monkeypatch.setattr(db, "q_raw", wrong_key)
        with pytest.raises(ValueError, match="payload does not match selected keys"):
            funds.ledger_page(sql, params, 50, 0, payload=payload, financial=financial)
