"""Financial differential tests. The independent SQL/original-record
reader in test_bank_pair_scope_payload predates both the compact and Rust
readers. It returns full evidence, not only totals or matched IDs.
"""
import json
from copy import deepcopy

import pytest

from app import bank_posting_pairs, bank_projection, journal_index, native, source_ledger, table_import
from test_bank_pair_scope_payload import add_reference_field_record, legacy_projection
from test_bank_posting_pairs import entries, encoded
from test_bank_single_postings import entries as singles
from test_source_ledger import add_source
from test_source_ledger_scope_plan import card_sources, legacy_refresh_index, paged_card_source


pytestmark = pytest.mark.skipif(native.core is None, reason="build the native library to compare the two readers")


def _compare(database, cid, monkeypatch, *, excluded=()):
    expected_events, expected_members, raw = legacy_projection(database, cid, monkeypatch, excluded_ids=excluded)
    all_ids = {int(row["flow_id"]) for row in raw if row["flow_id"] is not None}
    active = {int(row["flow_id"]) for row in raw if row.get("effective") and row["flow_id"] is not None}
    with database.transaction(), bank_projection.reuse(cid):
        roles = bank_projection.source_roles(cid)
        events, members, (count, missing, effective, excluded_entries) = bank_projection.project(cid, excluded, all_ids)
    # The transaction is over, the journal is closed. The detached postings
    # are still complete and independently replayable.
    assert list(members) == list(members)
    assert sorted(members, key=lambda r: r["flow_id"]) == expected_members
    assert len(members) == len(expected_members)
    if members:
        assert members.confirmed == sum(m["status"] == "confirmed" for m in expected_members)
    assert [dict(e, evidence_json=e["evidence_json"].decode()) for e in events] == expected_events
    assert (count, missing) == (len(raw), sum(row["flow_id"] is None for row in raw))
    assert (set(effective), set(excluded_entries)) == (active, all_ids - active)
    assert roles == bank_posting_pairs.source_role_pairs(cid)


@pytest.mark.parametrize("change", [
    "plain", "lineage", "tied_before", "tied_after", "competition", "currency", "prior", "exclusion",
    "live_amount", "live_party", "independent", "unlocated", "retirement",
])
def test_typed_source_proofs_and_every_membership(database, make_case, client, monkeypatch, change):
    cid = make_case("SYN native original postings")
    rows = entries() + singles()
    for row in rows[:4]:
        row["对手开户银行"] = "123456"
    if change == "tied_before":
        rows.append({**rows[0], "交易流水号": "SYN-TIE", "交易余额": "1000.01"})
    if change == "tied_after":
        rows.append({**rows[3], "交易流水号": "SYN-TIE", "交易金额": "3.00"})
    if change == "competition":
        rows.append({**rows[3], "交易卡号": "SYN-C", "交易账号": "SYN-C", "交易金额": "1.00"})
    if change == "currency":
        rows[3]["交易币种"] = "USD"
    if change == "prior":
        rows[0]["交易余额"] = "999.99"
    if change == "independent":
        rows[1]["凭证号"] = "SYN-DIFFERENT"
    view, _ = add_source(client, cid, encoded(rows))
    if change == "lineage":
        add_source(client, cid, encoded(deepcopy(rows), archive=True), name="second.zip")
    if change == "retirement":
        database.x("update import_source_operations set active=false where case_id=?", [cid])
    if change == "unlocated":
        database.x("""insert into import_records
            select case_id,source_id,90000,member_path,90000,'SYN-HELD','unresolved','SYN-missing','{}'
            from import_records where case_id=? and source_id=? limit 1""", [cid, view["import_id"]])
    if change.startswith("live_"):
        field = "amount=37.42" if change == "live_amount" else "payer_account='SYN-OTHER'"
        database.x(f"update flows set {field} where case_id=? and trade_no='SYN-PAIR'", [cid])
    excluded = set()
    if change == "exclusion":
        excluded = {row["id"] for row in database.q_raw(
            "select id from flows where case_id=? and trade_no='SYN-SINGLE-1'", [cid])}
        assert excluded
    _compare(database, cid, monkeypatch, excluded=excluded)


@pytest.mark.parametrize("form", ["array", "object", "unrelated", "legacy", "retired", "foreign", "missing-member"])
def test_a_primary_number_in_another_column_can_defeat_a_single_proof(database, client, make_case, monkeypatch, form):
    cid = make_case("SYN historic reference")
    add_source(client, cid, encoded(singles()))
    add_reference_field_record(database, cid, "SYN-SINGLE-1", " 交\t易流水号 " if form != "unrelated" else "备注",
                               state=form if form in {"retired", "foreign", "missing-member"} else "legacy")
    if form in {"array", "object", "unrelated"}:
        database.x("update import_sources set parser_version=? where source_id='SYN-NAMED-FIELD'", [table_import.PROFILE])
    if form == "object":
        details = {"source_field_evidence": json.dumps({"field": {"column": "交易流水号", "raw": "SYN-SINGLE-1"}})}
        database.x("update import_records set details_json=? where source_id='SYN-NAMED-FIELD'", [json.dumps(details)])
    _compare(database, cid, monkeypatch)


def test_last_partial_batch_of_claims_blocks_an_otherwise_proved_posting(
        database, client, make_case, monkeypatch):
    from app import bank_single_postings
    cid = make_case("SYN final primary claim")
    add_source(client, cid, encoded(singles()[:2]))
    claims = bank_single_postings.primary_claims
    assert len(bank_projection.project(cid, (), ())[0]) == 1
    add_reference_field_record(database, cid, "SYN-SINGLE-1", "交易流水号")

    def paged(*args, **kwargs):
        for index in range(4096):
            yield "unused.csv", "a" * 64, index + 1, f"SYN-UNRELATED-{index}"
        yield from claims(*args, **kwargs)

    monkeypatch.setattr(bank_single_postings, "primary_claims", paged)
    events, members, _ = bank_projection.project(cid, (), ())
    assert not events
    assert any(row["reason"] == "single_posting_primary_reused" for row in members)
    _compare(database, cid, monkeypatch)


def _indexes(database):
    return [database.q_raw(f"select * from {table} order by 1,2,3,4,5")
            for table in ("flow_source_cards", "source_ledger_index")]


@pytest.mark.parametrize("scope", ["all", "case", "append", "sparse"])
def test_shared_source_decode_is_the_complete_original_view(database, make_case, monkeypatch, scope):
    monkeypatch.setattr(journal_index, "_MIN_RECORDS", 0)
    if scope == "sparse":
        cid, *_ = paged_card_source(database, make_case)
    else:
        cid, _ = card_sources(database, make_case)
    con = database.con()
    legacy_refresh_index(con)
    expected = _indexes(database)
    target = None if scope == "all" else cid
    if scope == "append":
        for table in ("flow_source_cards", "source_ledger_index"):
            database.x(f"delete from {table} where case_id=?", [cid])
        for row in database.q_raw("select source_id from import_sources where case_id=? order by source_id", [cid]):
            source_ledger.refresh_index(con, cid, row["source_id"])
    else:
        source_ledger.refresh_index(con, target)
    assert _indexes(database) == expected


def test_two_full_pages_and_an_unusual_tail_use_the_complete_source_indexes(database, make_case, monkeypatch):
    """Use the production threshold. Keep both the SQL fallback and the last row."""
    cid = make_case("SYN medium journal")
    sid = "a" * 32
    database.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version)
        values (?,?,'SYN.csv',?,0,'B','{}','',?)""", [sid, cid, "c" * 64, table_import.PROFILE])
    database.x("insert into import_members values (?,?,'SYN.csv','table',?,0,'utf-8-sig',8193)",
               [cid, sid, "e" * 64])
    evidence = {"policy": source_ledger.POLICY, "kind": "ledger", "direction": "in",
                "row": {"self_account": "SYN-甲"}, "own_card": "SYN-乙",
                "counterparty": {"account": "SYN-丙", "name": 'SYN-"Ω"\\', "bank": None}}

    def payload(card):
        value = json.dumps(dict(evidence, own_card=card), ensure_ascii=False)
        return json.dumps({source_ledger.FIELD: value}, ensure_ascii=False)

    # A non-text JSON scalar requires the original DuckDB string conversion.
    # Link that row to the same flow as the first. Both card keys must remain.
    database.x("""insert into import_records
        select ?,?,i*3-7,'SYN.csv',i+1,'SYN-key','imported','SYN-reason',
            case when i=8193 then ? else ? end from range(1,8194) t(i)""",
               [cid, sid, payload(724), payload("SYN-乙")])
    database.x("""insert into flow_sources select ?,?,i*3-7,case when i=8193 then 1 else i end,'imported'
        from range(1,8194) t(i)""", [cid, sid])
    con = database.con()
    legacy_refresh_index(con, cid)
    expected = _indexes(database)
    assert list(map(len, expected)) == [8193, 8192]
    assert {r["own_card"] for r in expected[0] if r["flow_id"] == 1} == {"724", "SYN-乙"}
    pages = []
    read = native.core.ledger_index_page

    def observe(rows, *policies):
        result = read(rows, *policies)
        pages.append((len(rows), result is not None))
        return result

    monkeypatch.setattr(native.core, "ledger_index_page", observe)
    for source in (sid, None):
        pages.clear()
        for table in ("source_ledger_index", "flow_source_cards"):
            database.x(f"delete from {table} where case_id=?", [cid])
        source_ledger.refresh_index(con, cid, source)
        assert _indexes(database) == expected
        assert pages == [(4096, True), (4096, True), (1, False)]


def test_page_rolls_back_on_an_index_write_failure(database, make_case, monkeypatch):
    cid, _ = card_sources(database, make_case)
    monkeypatch.setattr(journal_index, "_MIN_RECORDS", 0)
    expected = _indexes(database)
    publish = journal_index._write

    def fail(connection, case, entries, cards):
        publish(connection, case, entries, cards)
        if cards:
            raise RuntimeError("SYN interrupted after both updates")

    monkeypatch.setattr(journal_index, "_write", fail)
    with pytest.raises(RuntimeError, match="SYN interrupted"), database.transaction():
        source_ledger.refresh_index(database.con(), cid)
    assert _indexes(database) == expected


def _ordinary(trade_no="SYN-DISJOINT", *, cross=False):
    from test_wallet_statement import csv_file
    row = (["2044-05-01 10:01:20", "SYN-SINGLE-B", "合成乙", "SYN-SINGLE-A", "合成甲", "贷", "12.34"]
           if cross else ["2044-05-01 10:01:20", "SYN-NEW", "合成新", "SYN-ELSE", "合成外", "借", "827.67"])
    return "ordinary.csv", csv_file(["交易时间 本方账号 本方户名 对方账号 对方户名 借贷标志 交易金额 余额 币种 交易流水号 交易类型 摘要".split(),
                                      [*row, "", "CNY", trade_no, "转账", "合成明细"]])


def _published(database, cid):
    from app import event_resolution, evidence_resolution
    items = [event_resolution.summary(cid), evidence_resolution.summary(cid), *_indexes(database)]
    for table in ("event_members", "resolved_events", "resolved_endpoints", "resolution_entities", "own_transfers",
                  "same_side_folds", "mirror_pairs"):
        items.append(database.q_raw(f"select * from {table} where case_id=? order by all", [cid]))
    return items


def _forced(database, cid):
    from app import event_resolution, evidence_resolution
    with database.transaction(), bank_projection.reuse(cid):
        source_ledger.refresh_index(database.con(), cid)
        evidence_resolution.rebuild(cid)
        event_resolution.rebuild(cid, force_full=True)
    return _published(database, cid)


def _scope(database, cid):
    row, = database.q_raw("select inputs,tags,integrity from bank_projection_scope where case_id=?", [cid])
    return row


def _accepted_scope(database, cid):
    from app import independent_postings, journal_delta
    row = _scope(database, cid)
    stamp = json.loads(row["inputs"])
    assert stamp["reading"] and stamp["reading"] == independent_postings.reading(cid)
    assert stamp["folds"] and stamp["folds"] == independent_postings.signature(cid)
    assert journal_delta._seal(cid, stamp, row["tags"]) == row["integrity"]
    return row


def test_finishing_a_bank_reading_requires_intact_folds_and_an_accepted_ledger(
        client, database, make_case, monkeypatch):
    from app import account_identity, journal_delta

    monkeypatch.setattr(journal_delta, "_MIN_RECORDS", 1)
    cid = make_case("SYN bank proof cannot be repaired by a ledger read")
    add_source(client, cid, encoded(singles()))
    assert account_identity.wait_idle(30)
    complete = _accepted_scope(database, cid)
    stamp = dict(json.loads(complete["inputs"]), reading=None)

    def unchanged():
        before = _scope(database, cid)
        journal_delta.after_identity_read(cid)
        assert _scope(database, cid) == before

    with database.transaction():
        journal_delta._publish(cid, stamp, complete["tags"])
        database.x("update ledger_identity_state set recheck='memory' where case_id=?", [cid])
        unchanged()
        database.x("update ledger_identity_state set recheck=null where case_id=?", [cid])
        database.x("update bank_projection_scope set integrity='broken' where case_id=?", [cid])
        unchanged()
        for value in (None, "SYN changed folds"):
            journal_delta._publish(cid, dict(stamp, folds=value), complete["tags"])
            unchanged()
        journal_delta._publish(cid, stamp, complete["tags"])
        journal_delta.after_identity_read(cid)
        assert _scope(database, cid) == complete


def test_disjoint_append_and_withdraw_both_equal_a_full_replay_after_reopen(client, database, make_case, monkeypatch):
    from app import account_identity, event_resolution, evidence_resolution, journal_delta
    from test_cross_source_support import cold_reopen, register, withdraw
    monkeypatch.setattr(journal_delta, "_MIN_RECORDS", 1)
    cid = make_case("SYN bank payment and disjoint file")
    add_source(client, cid, encoded(singles()))
    assert account_identity.wait_idle(30)
    baseline = _published(database, cid)
    _accepted_scope(database, cid)
    cold_reopen(database)
    effects = []
    real = journal_delta.Change.apply

    def count(change, case):
        carried = real(change, case)
        effects.append(bool(carried))
        return carried

    monkeypatch.setattr(journal_delta.Change, "apply", count)
    source = register(client, cid, _ordinary())
    assert account_identity.wait_idle(30)
    assert effects == [True]
    appended = _published(database, cid)
    assert appended[0]["observed_entries"] == baseline[0]["observed_entries"] + 1
    assert appended[0]["confirmed_entries"] == baseline[0]["confirmed_entries"]
    assert appended[0]["revision"] != baseline[0]["revision"]
    append_scope = _accepted_scope(database, cid)
    assert appended == _forced(database, cid)
    assert account_identity.wait_idle(30)
    assert append_scope == _accepted_scope(database, cid)
    cold_reopen(database)
    assert withdraw(client, cid, source) == 200
    assert account_identity.wait_idle(30)
    assert effects == [True, True]
    withdraw_scope = _accepted_scope(database, cid)
    assert _published(database, cid) == baseline == _forced(database, cid)
    assert account_identity.wait_idle(30)
    assert withdraw_scope == _accepted_scope(database, cid)
    assert event_resolution.summary(cid)["confirmed_entries"] == 2
    assert evidence_resolution.summary(cid) == baseline[1]


@pytest.mark.parametrize("reason", ["same_reference", "opposite_book", "changed_facts", "corrupt_scope", "unknown_program"])
def test_any_old_competition_or_bad_mark_selects_full_read(client, database, make_case, monkeypatch, reason):
    from app import account_identity, event_resolution, journal_delta
    from test_cross_source_support import register
    monkeypatch.setattr(journal_delta, "_MIN_RECORDS", 1)
    cid = make_case("SYN competitor")
    add_source(client, cid, encoded(singles()))
    assert account_identity.wait_idle(30)
    if reason == "changed_facts":
        database.x("update flows set balance=900.00 where case_id=? and trade_no='SYN-SINGLE-1'", [cid])
    elif reason == "corrupt_scope":
        database.x("update bank_projection_scope set tags='bad'::blob where case_id=?", [cid])
    elif reason == "unknown_program":
        monkeypatch.setattr(source_ledger, "_program", lambda: None)
    calls = []
    real = event_resolution._full_rebuild

    def full(*args, **kwargs):
        calls.append(int(args[0]))
        return real(*args, **kwargs)

    monkeypatch.setattr(event_resolution, "_full_rebuild", full)
    extra = (_ordinary("SYN-SINGLE-1") if reason == "same_reference"
             else _ordinary(cross=reason == "opposite_book"))
    register(client, cid, extra)
    assert account_identity.wait_idle(30)
    assert int(cid) in calls
    assert _published(database, cid) == _forced(database, cid)
    if reason in {"same_reference", "opposite_book"}:
        assert event_resolution.summary(cid)["confirmed_entries"] < 2


def test_independent_withdrawal_rolls_back_both_indexes_and_preserves_the_previous_decision(
        client, database, make_case, monkeypatch):
    from app import journal_delta, account_identity
    from app.services import imports
    from test_cross_source_support import register
    monkeypatch.setattr(journal_delta, "_MIN_RECORDS", 1)
    cid = make_case("SYN later rollback")
    add_source(client, cid, encoded(singles()))
    ordinary = register(client, cid, _ordinary())
    assert account_identity.wait_idle(30)
    before = _published(database, cid)
    stored = database.q_raw("select * from bank_projection_scope where case_id=?", [cid])
    real = journal_delta._publish

    def stop(*args):
        real(*args)
        raise RuntimeError("SYN interrupted at new scope")

    monkeypatch.setattr(journal_delta, "_publish", stop)
    with pytest.raises(RuntimeError, match="SYN interrupted at new scope"), database.transaction():
        imports._withdraw_batch(int(cid), int(ordinary["batch_id"]))
    assert before == _published(database, cid)
    assert stored == database.q_raw("select * from bank_projection_scope where case_id=?", [cid])


def test_full_account_separation_is_required_for_reusing_folded_payments(client, database, make_case, monkeypatch):
    from app import account_identity, journal_delta, mirror_pairs, same_side_pairs
    from test_cross_source_support import cold_reopen, register, withdraw

    monkeypatch.setattr(journal_delta, "_MIN_RECORDS", 1)
    cid = make_case("SYN isolated journal and a late related entry")
    add_source(client, cid, encoded(singles()))
    assert account_identity.wait_idle(60)
    baseline = _published(database, cid)
    cold_reopen(database)
    passes = []
    for subject in (mirror_pairs, same_side_pairs):
        original = subject.rebuild
        def count(*args, original=original, **kw):
            passes.append(original.__module__)
            return original(*args, **kw)
        monkeypatch.setattr(subject, "rebuild", count)
    solo = register(client, cid, _ordinary())
    assert account_identity.wait_idle(60)
    assert not passes
    first = _published(database, cid)
    assert first == _forced(database, cid)
    assert account_identity.wait_idle(60)
    passes.clear()
    cold_reopen(database)
    assert withdraw(client, cid, solo) == 200
    assert account_identity.wait_idle(60)
    assert not passes
    assert _published(database, cid) == baseline
    # No amount or bank reference in common. Naming one prior account
    # nevertheless puts the complete competition back in scope.
    name, data = _ordinary("SYN-DIFFERENT")
    register(client, cid, (name, data.replace(b"SYN-ELSE", b"SYN-SINGLE-B")))
    assert account_identity.wait_idle(60)
    assert "app.same_side_pairs" in passes and "app.mirror_pairs" in passes
    assert _published(database, cid) == _forced(database, cid)


@pytest.mark.parametrize("alter", ["lost_mark", "changed_group", "same_amount", "changed_source", "masked"])
def test_incomplete_domains_never_qualify_as_isolated(client, database, make_case, monkeypatch, alter):
    from app import account_identity, journal_delta, mirror_pairs
    from test_cross_source_support import register

    monkeypatch.setattr(journal_delta, "_MIN_RECORDS", 1)
    cid = make_case("SYN incomplete independence " + alter)
    add_source(client, cid, encoded(singles()))
    assert account_identity.wait_idle(60)
    name, data = _ordinary("SYN-EXTRA")
    if alter == "lost_mark":
        database.x("delete from mirror_state where case_id=?", [cid])
    elif alter == "changed_group":
        database.x("""insert into same_side_groups(case_id,group_key,oversize,policy)
            values (?,'SYN-altered',true,'SYN')""", [cid])
    elif alter == "same_amount":
        data = data.replace(b"827.67", b"12.34").replace(b"2044-05-01", b"2039-04-05")
    elif alter == "masked":
        data = data.replace(b"SYN-ELSE", b"6222****0000")
    elif alter == "changed_source":
        database.x("""update import_records set details_json=json_merge_patch(details_json,'{"SYN_flag":"Y"}')
                    where case_id=? and disposition='imported'""", [cid])
    passes = []
    original = mirror_pairs.rebuild
    def count(case):
        passes.append(case)
        return original(case)
    monkeypatch.setattr(mirror_pairs, "rebuild", count)
    register(client, cid, (name, data))
    assert account_identity.wait_idle(60) and cid in passes
    assert _published(database, cid) == _forced(database, cid)


def test_independent_ledger_cannot_pair_with_itself_or_contain_unspecified_clocks():
    clear = ("A", "B", "A", 123, "CNY", 1, None, "transaction-1")
    second = ("C", "A", "A", 124, "USD", 2, None, "transaction-2")
    choose = native.core.independent_accounts
    assert choose([clear, second]) == ["A", "B", "C"]
    for i, other in enumerate(["A", "C", "C", 0, None, 1, 100, "transaction-1"]):
        changed = list(second)
        changed[i] = other
        assert choose([clear, tuple(changed)]) is None
    assert choose([]) is None


def test_an_isolated_ledger_keeps_only_an_already_proved_complete_comparison(
        client, database, make_case, monkeypatch):
    from app import account_identity, evidence_resolution, event_resolution, journal_delta
    from test_cross_source_support import register, withdraw
    from test_ledger_identity import ACCOUNT, CARD, _book, _busy, _read

    monkeypatch.setattr(journal_delta, "_MIN_RECORDS", 1)
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", "on")
    cid = make_case("SYN three separate ledgers")
    add_source(client, cid, encoded(singles()))
    for key, heading, filename in [(ACCOUNT, "本方账号", "account.csv"), (CARD, "本方卡号", "card.csv")]:
        register(client, cid, _book(filename, heading, key, _busy()))
        assert account_identity.wait_idle(60)
    assert _read(cid)[2] == {"records": 120, "legs": 60, "held": 0}
    compared = account_identity._compared
    actual_reads = []

    def read(case):
        actual_reads.append(case)
        return compared(case)

    def reference():
        # The comparison really is complete. Confirm over the entire input
        # without consulting either the carried result or its negative proof.
        with database.import_transaction(single_thread=True):
            with monkeypatch.context() as sql:
                sql.setattr(native, "core", None)
                expected = compared(cid)
            assert not account_identity.refresh(cid, expected)
            source_ledger.refresh_index(database.con(), cid)
            evidence_resolution.rebuild(cid)
            event_resolution.rebuild(cid, force_full=True, ledgers_read=True)

    reference()
    baseline = _published(database, cid)
    monkeypatch.setattr(account_identity, "_compared", read)
    ordinary = register(client, cid, _ordinary("SYN-NEW-LEG"))
    assert account_identity.wait_idle(60)
    assert not actual_reads
    appended = _published(database, cid)
    reference()
    assert _published(database, cid) == appended
    assert withdraw(client, cid, ordinary) == 200
    assert account_identity.wait_idle(60)
    assert not actual_reads and _published(database, cid) == baseline
    reference()
    assert _published(database, cid) == baseline

    # A still pending earlier read cannot be discharged by this proof.
    database.x("update ledger_identity_state set recheck='pending' where case_id=?", [cid])
    register(client, cid, _ordinary("SYN-ANOTHER-LEG"))
    assert account_identity.wait_idle(60)
    assert cid in actual_reads


def test_bank_page_never_fills_a_sparse_key_gap_or_loses_a_missing_link(database, client, make_case):
    from app import account_identity
    cid = make_case("SYN sparse physical journal")
    receipt, _ = add_source(client, cid, encoded(singles()))
    assert account_identity.wait_idle(60)
    source = receipt["import_id"]
    with database.transaction() as con:
        keys = [row["record_no"] for row in database.q_raw("""select record_no from import_records
                 where case_id=? and source_id=? and disposition='imported' order by record_no""", [cid, source])]
        assert len(keys) >= 2
        database.x("delete from flow_sources where case_id=? and source_id=? and source_row=?", [cid, source, keys[0]])
        all_keys = [row["record_no"] for row in database.q_raw("""select record_no from import_records
            where case_id=? and source_id=? order by record_no""", [cid, source])]
        side = [all_keys[0], all_keys[-1]]
        assert side[0] + 1 < side[-1]
        expected = {}
        with bank_posting_pairs._input_rows(cid) as raw:
            for row in raw:
                expected[row["record_no"]] = (row["member_path"], row["record_no"], row["source_row"], row["flow_id"],
                                              row["disposition"], row["ledger_evidence"], row["pair_evidence"], row["trade_no_basis"])
        for selected in (keys, side, all_keys):
            result = bank_projection._page(con, cid, source, selected)
            assert sorted(row[:8] for row in result) == sorted(expected[n] for n in selected if n in expected)
        assert expected[keys[0]][3] is None
        # A foreign or detached source always has an empty projection.
        assert bank_projection._page(con, cid + 1000, source, side) == []


@pytest.mark.parametrize("amount", ["827.67", "824.15"])
def test_an_internal_business_number_link_still_gets_the_whole_fold_read(
        client, database, make_case, monkeypatch, amount):
    from app import account_identity, journal_delta
    from test_cross_source_support import cold_reopen, register, withdraw
    from test_wallet_statement import csv_file
    from app import financial_membership
    monkeypatch.setattr(journal_delta, "_MIN_RECORDS", 1)
    monkeypatch.setattr(financial_membership, "_MIN_ROWS", 1)
    cid = make_case("SYN internal number link")
    add_source(client, cid, encoded(singles()))
    assert account_identity.wait_idle(60)
    baseline = _published(database, cid)
    head = "交易时间 本方账号 本方户名 对方账号 对方户名 借贷标志 交易金额 余额 币种 交易流水号 交易类型 摘要 业务单号".split()
    a = ["2044-05-01 10:01:20", "SYN-NEW", "合成新", "SYN-ELSE", "合成外", "借", "827.67",
         "", "CNY", "SYN-A100", "转账", "合成明细", ""]
    b = a[:]
    b[0], b[6], b[9], b[12] = "2044-05-01 10:01:21", amount, "SYN-B200", "SYN-A100"
    posted = register(client, cid, ("references.csv", csv_file([head, a, b])))
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    ids = sorted(item["flow_id"] for item in posted["rows"].values() if item.get("flow_id"))
    assert len(ids) == 2

    def fresh():
        return (client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["funds"],
                *[database.q_raw(f"select * from {table} where case_id=? order by all", [cid])
                  for table in ("same_side_groups", "same_side_group_members", "same_side_group_pairs",
                                "same_side_folds")])

    def affected(table):
        return database.q_raw(f"select * from {table} where case_id=? and flow_id in (?,?)", [cid, *ids])

    initial = fresh()
    assert len(affected("same_side_folds")) == (2 if amount == "827.67" else 0)
    assert len(affected("same_side_group_members")) == (0 if amount == "827.67" else 2)
    incremental = _published(database, cid)
    assert incremental == _forced(database, cid)
    assert account_identity.wait_idle(60)
    assert fresh() == initial
    assert withdraw(client, cid, posted) == 200
    assert account_identity.wait_idle(60)
    assert _published(database, cid) == baseline


def test_number_backfill_only_skips_a_current_policy_without_competitors(database, make_case, monkeypatch):
    from app import same_side_pairs as pairs
    case = make_case("SYN number marker only")
    with database.transaction():
        database.x("""insert into flows(case_id,payer_account,payee_account,self_account,
            amount,currency,trade_time) values (?,'SYN-A','SYN-B','SYN-A',1.01,'CNY','2042-01-01')""", [case])
        database.x("insert into same_side_state(case_id,policy,numbers_version) values (?,?,'')",
                   [case, pairs.POLICY])
    reads = []
    original = pairs.rebuild

    def read(cid):
        reads.append(cid)
        return original(cid)

    monkeypatch.setattr(pairs, "rebuild", read)
    with database._lock:
        pairs.ensure()
        assert case not in reads
        assert database.q_raw("select numbers_version from same_side_state where case_id=?", [case]) == [
            {"numbers_version": pairs.NUMBERS_VERSION}]
        database.x("update same_side_state set policy='SYN-OLD',numbers_version='' where case_id=?", [case])
        pairs.ensure()
        assert reads.count(case) == 1
        pairs.ensure()
        assert reads.count(case) == 1


def test_same_side_screen_is_only_a_negative_proof(database, make_case, monkeypatch):
    from app import financial_membership, same_side_pairs as pairs
    monkeypatch.setattr(financial_membership, "_MIN_ROWS", 1)
    case, other = make_case("SYN clocks"), make_case("SYN other clocks")
    scans = []
    query = database.q_raw

    def observe(sql, params=None):
        if "qualify count(*) over" in sql.lower():
            scans.append(True)
        return query(sql, params)

    monkeypatch.setattr(database, "q_raw", observe)
    with database.transaction():
        database.x("""insert into flows(id,case_id,amount,trade_time,trade_time_utc)
            values (811,?,1.01,'2042-01-01',null),(812,?,1.02,'2042-01-01',null),
                   (813,?,1.01,'2042-01-01',null)""", [case, case, other])
        database.x("""insert into flow_sources values (?, 'SYN',1,811,'imported'),
                     (?, 'SYN',2,812,'imported')""", [case, case])
        assert pairs._candidates(case) == [] and not scans
        # The instants coincide, but the time domains do not. Do not
        # infer equivalence from a hit in the preliminary grouping.
        database.x("""update flows set amount=1.01, trade_time_utc=trade_time where id=812""")
        assert pairs._candidates(case) == [] and scans
        # Neither a missing time nor a missing amount may hide a pair.
        database.x("update flows set amount=null,trade_time=null,trade_time_utc=null where case_id=?", [case])
        assert pairs._candidates(case) == [[811, 812]]
        database.x("delete from flow_sources where case_id=?", [case])
        scans.clear()
        assert pairs._candidates(case) == [] and not scans


def test_the_posting_index_reads_source_and_live_pages_directly(database, client, make_case, monkeypatch):
    cid = make_case("SYN native page bridge")
    rows = entries() + singles()
    for row in rows[:4]:
        row["对手开户银行"] = "123456"
    add_source(client, cid, encoded(rows))
    implementation = native.core.Journal
    seen = set()

    class Observed:
        def __init__(self):
            self.engine = implementation()

        def __getattr__(self, name):
            return getattr(self.engine, name)

        def ingest(self, batch, members):
            assert 0 < len(batch) <= 1024
            assert all(len(record) == 9 and record[0] in members for record in batch)
            result = self.engine.ingest(batch, members)
            seen.add("source")
            return result

        def current(self, batch):
            self.engine.current(batch)
            seen.add("current")

        def set_effective(self, batch):
            self.engine.set_effective(batch)
            seen.add("effective")

    monkeypatch.setattr(native.core, "Journal", Observed)
    _compare(database, cid, monkeypatch)
    assert seen == {"source", "current", "effective"}
    original = bank_projection._page

    def corrupt(*args):
        page = original(*args)
        # The last registration must still reach the full validator,
        # even if every preceding posting used the ordinary Rust reader.
        page[-1] = (*page[-1][:5], "{}", *page[-1][6:])
        return page

    monkeypatch.setattr(bank_projection, "_page", corrupt)
    with database.transaction(), pytest.raises(ValueError, match="来源记账"):
        bank_projection._read(cid)


def test_registration_offsets_and_view_rows_are_not_borrowed_beyond_the_call():
    journal = native.core.Journal()
    members = {name: journal.register("SYN", name, "SYN" + name, False, False, False)
               for name in ("一", "二")}
    page = [("一", 1, 3, 7, "duplicate", None, None, None, None),
            ("二", 4, 9, None, "unresolved", "{}", None, "source_transaction_id", None)]
    assert journal.ingest(page, members) == [(1, 1)]
    page.clear()
    members.clear()
    with pytest.raises(ValueError):
        journal.finish()  # the pending check cannot disappear when its Python page is released
    empty = native.core.Journal()
    assert empty.finish() == 0
    empty.begin([])
    current = [(7, "SYN", "甲", "乙", "甲", "CNY", 10203, 12345, 123, None)]
    with pytest.raises((ValueError, TypeError)):
        empty.current([*current, ("bad",)])
    empty.current(current)  # no partial row was stored by the invalid batch
    current.clear()
    effective = [(7, "甲", "乙", "甲")]
    with pytest.raises((ValueError, TypeError)):
        empty.set_effective([*effective, ("bad",)])
    empty.set_effective(effective)
    effective.clear()
    with pytest.raises(ValueError):
        empty.project(False)  # cannot publish before checking competing postings
    wanted = empty.single_requests()
    empty.known_cross(wanted)
    assert empty.project(False)[0] == 0
    empty.release_view()
