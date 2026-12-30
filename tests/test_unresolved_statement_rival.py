"""A numbered but unposted observation is evidence, never another posting."""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
import json

import pytest

from app import account_identity, analysis_snapshot, db, same_side_pairs
from benchmarks import upgrade_books as books
from test_cross_source_support import register, withdraw
from test_dual_statement_proof import _answer, _check, _settled
from test_export_integrity import records, workbook
from test_ledger_publication import _check_screen, _positions
from test_ledger_witness import _open
from test_statement_offsets import A, B, C, _source


def _capture_filter(monkeypatch):
    from app import native

    if native.core is None:
        return None
    original = native.core.ReferenceFilter
    calls = []

    class Observe:
        def __init__(self, keys):
            self.index = original(keys)

        def possible(self, rows):
            return self.index.possible(rows)

        def possible_fields(self, field, rows):
            result = self.index.possible_fields(field, rows)
            calls.append((field, len(rows), len(result)))
            return result

    monkeypatch.setattr(native.core, "ReferenceFilter", Observe)
    return calls


def _later(serial):
    return _source("SYN outstanding reference", [
        ("2040-09-09 15:09:01", C, B, "3.19", "进", "7.19", "USD", "SYN-extra", "转账"),
        ("2040-09-09 11:42:26", A, B, "16.03", "", "", "CNY", serial, "转账")])


def _check_rows(client, case, statement, extra, serial, *, disputed):
    _settled(case)
    sid = extra["source_id"]
    # Physical row 3 has an issued number but no direction. Do not make
    # another 16.03 posting or attach this occurrence to either print.
    assert extra["rows"][3]["disposition"] == "unresolved"
    [unposted] = db.q_raw("""select r.details_json,l.flow_id,r.disposition
        from import_records r join import_source_operations o using(case_id,source_id)
        left join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id
          and l.source_row=r.record_no
        where r.case_id=? and o.active and r.source_id=? and r.source_row=3""", [case, sid])
    assert unposted["flow_id"] is None and unposted["disposition"] == "unresolved"
    details = json.loads(unposted["details_json"])
    fields = json.loads(details["source_field_evidence"])
    assert [c["raw"] for c in fields if c["field"] == "trade_no" and c["column"] == "交易流水号"] == [serial]
    [third] = db.q_raw("""select l.source_row,f.self_account,f.payer_account,f.payee_account,
            f.currency,f.amount,f.balance,f.trade_no
        from flow_sources l join flows f on f.case_id=l.case_id and f.id=l.flow_id
        where l.case_id=? and l.source_id=?""", [case, sid])
    assert third == {"source_row": 1, "self_account": C, "payer_account": B, "payee_account": C,
                     "currency": "USD", "amount": Decimal("3.19"), "balance": Decimal("7.19"),
                     "trade_no": "SYN-extra"}
    positions = _positions(case, statement)
    representatives = Counter(row["kept"] for row in positions)
    assert len(representatives) == (88 if disputed else 44)
    assert set(representatives.values()) == ({1} if disputed else {2})
    questions = 44 if disputed else 0
    assert same_side_pairs.undecided_count(case) == questions
    amount = "25626.00" if disputed else "12813.00"
    for url in ("/api/stats", f"/api/v1/cases/{case}/stats"):
        stats = client.get(url, params={"case_id": case}).raise_for_status().json()
        assert stats["flows"] == len(representatives) + 1
        assert stats["funds"]["count"] == {"lower": 0, "upper": stats["flows"]}
        assert stats["funds"]["observation_count"] == 89
        assert stats["funds"]["confirmed_event_count"] == 0
        assert sorted((r["currency"], r["amount"]) for r in stats["amount_totals"]) == [
            ("CNY", amount), ("USD", "3.19")]


def _track_all(client, case, statement, extra):
    ids = [r["id"] for r in _positions(case, statement)] + [int(extra["rows"][2]["flow_id"])]
    client.post("/api/track", json={"case_id": case, "flow_ids": sorted(ids)}).raise_for_status()


def _disputed_view(client, case, statement, other, *, answer=None, waiting=False, export=False, usd=Decimal("3.19")):
    links = _positions(case, statement)
    original = {r["id"]: r for r in links}
    kept = {r["kept"] for r in links}
    pairs = db.q_raw("""select left_id,right_id,relation,group_key,judged
        from same_side_group_pairs where case_id=?""", [case])
    if waiting:
        assert not pairs and answer is None
    else:
        assert len(pairs) == len({r["group_key"] for r in pairs}) == 44
        got = sorted((*sorted(original[r[k]]["original"] for k in ("left_id", "right_id")),
                       r["relation"], r["judged"]) for r in pairs)
        assert got == [(i, i+44, "statement", answer if i == 2 else None) for i in range(2, 46)]
    assert len(kept) == (87 if answer == "same" else 88)
    if answer == "same":
        assert links[0]["kept"] == links[44]["kept"]
    assert all(r["kept"] == r["id"] for r in links if answer != "same" or r["original"] not in (2, 46))
    original[other] = {"payer_account": B, "payee_account": C, "self_account": C, "amount": usd,
                       "balance": Decimal("7.19"), "currency": "USD", "serial": "SYN-extra",
                       "trade_time": datetime(2040, 9, 9, 15, 9, 1)}
    kept.add(other)
    questions = 0 if waiting else 44-int(answer is not None)
    pending = "pending" if waiting else None
    revision = analysis_snapshot.revision(case)
    yuan = Decimal("24726.00" if answer == "same" else "25626.00")
    assert same_side_pairs.undecided_count(case) == questions
    for url in ("/api/stats", f"/api/v1/cases/{case}/stats"):
        summary = client.get(url, params={"case_id": case}).raise_for_status().json()
        assert summary["analysis_revision"] == revision and summary.get("ledgers_unread") == pending
        assert summary["flows"] == len(kept)
        assert summary["undecided_groups"] == ([{"currency": "CNY", "count": questions}] if questions else [])
        assert summary["funds"]["confirmed_event_count"] == 0
        assert summary["funds"]["count"] == {"lower": 0, "upper": len(kept)}
        assert summary["funds"]["observation_count"] == len(original) == 89
        assert sorted((x["currency"], Decimal(x["amount"])) for x in summary["amount_totals"]) == [
            ("CNY", yuan), ("USD", usd)]
    graph = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()
    assert graph["analysis_revision"] == revision and graph["ledgers_unread"] == pending
    assert graph["transaction_count"] == len(kept)
    assert Counter(map(int, graph["tracked_ids"])) == Counter(original.keys())
    attached = Counter()
    for ident, row in original.items():
        representative = original[row.get("kept", ident)]
        attached[representative["payer_account"], representative["payee_account"], ident] += 1
    assert Counter((e["source"], e["target"], int(ident)) for e in graph["edges"] for ident in e["ids"]) == attached
    money = defaultdict(list)
    for ident in kept:
        r = original[ident]
        money[r["payer_account"], r["payee_account"]].append(r["amount"])
    assert sorted((e["source"], e["target"], e["cnt"], Decimal(e["total"])) for e in graph["edges"]) == sorted(
        (a, b, len(amounts), sum(amounts)) for (a, b), amounts in money.items())
    if export:
        book = workbook(client, case)
        totals = records(book["资金统计"])
        assert sorted((t["币种"], t["交易笔数"], Decimal(str(t["交易金额"]))) for t in totals) == [
            ("CNY", len(kept)-1, yuan), ("USD", 1, usd)]
        for t in totals:
            assert t["修订"] == revision and bool(t.get("同账核对")) == waiting
        audit = records(book["原始账簿观察"])
        assert Counter(int(t["原流水ID"]) for t in audit) == Counter(original.keys())
        for t in audit:
            r = original[int(t["原流水ID"])]
            assert (t["付款账号"], t["收款账号"], t["本方账号"], t["币种"], Decimal(str(t["观察金额"])),
                    Decimal(str(t["本方原余额"])), str(t["交易时间"]), t["原流水号"] or "") == (
                        r["payer_account"], r["payee_account"], r["self_account"], r["currency"],
                        r["amount"], r["balance"], str(r["trade_time"]), r["serial"])
        effective = records(book["追踪流水"])
        assert Counter(int(t["流水ID"]) for t in effective) == Counter(kept)
        for t in effective:
            r = original[int(t["流水ID"])]
            assert (t["付款账号"], t["收款账号"], t["币种"], Decimal(str(t["交易金额"])), str(t["交易时间"])) == (
                r["payer_account"], r["payee_account"], r["currency"], r["amount"], str(r["trade_time"]))
    return revision


@pytest.mark.parametrize("early,serial,disputed", [
    (False, "SYN-R-71003", True), (True, "SYN-R-71003", True),
    (False, "SYN-R-other", False)])
def test_unposted_third_owner_cannot_authorize_a_join(client, make_case, database, early, serial, disputed, monkeypatch):
    calls = _capture_filter(monkeypatch)
    case = int(make_case("SYN issued number with no direction"))
    sample = books._exports(books._statement())[0]
    if early:
        extra = register(client, case, _later(serial))
    statement = register(client, case, sample)
    if not early:
        _check(case, client, [sample])
        extra = register(client, case, _later(serial))
    _check_rows(client, case, statement, extra, serial, disputed=disputed)
    if calls is not None:
        assert set(calls) == {("trade_no", 1, int(disputed))}
    if disputed:
        _track_all(client, case, statement, extra)
    _open(database)
    _check_rows(client, case, statement, extra, serial, disputed=disputed)
    if disputed:
        _disputed_view(client, case, statement, int(extra["rows"][2]["flow_id"]), export=True)
    assert withdraw(client, case, extra) == 200
    assert withdraw(client, case, extra) == 404
    _check(case, client, [sample], inspect_export=True)


def _only_reference(number):
    return _source("SYN held direction", [
        ("2040-09-09 11:42:26", A, B, "16.03", "", "", "CNY", number, "转账")])


def test_only_an_unresolved_position_changes_and_an_answer_survives(client, make_case, database, monkeypatch):
    case = int(make_case("SYN no additional posting"))
    sample = books._exports(books._statement())[0]
    statement = register(client, case, sample)
    _check(case, client, [sample], inspect_export=True)
    ids = sorted(r["id"] for r in _positions(case, statement))
    held = _only_reference("ＳＹＮ．Ｒ．071003")
    requests = []
    original = account_identity.read_later

    def observed(cid):
        result = original(cid)
        if int(cid) == case:
            requests.append(bool(db.q_raw("select 1 from standing_ledger_identities where case_id=?", [cid])))
        return result

    with monkeypatch.context() as fault:
        fault.setattr(account_identity, "read_later", observed)
        first = register(client, case, held)
    assert first["rows"][2]["disposition"] == "unresolved" and not first["rows"][2]["flow_id"]
    assert requests and not any(requests)
    _settled(case)
    _check_screen(client, case, statement, pending=None, questions=44, exported=True)
    _answer(client, case, "separate")
    duplicate = register(client, case, held)
    assert duplicate["source_id"] != first["source_id"]
    _open(database)
    _settled(case)
    _check_screen(client, case, statement, pending=None, questions=43, answer="separate")
    assert withdraw(client, case, first) == 200
    _settled(case)
    revision = _check_screen(client, case, statement, pending=None, questions=43, answer="separate")
    assert withdraw(client, case, first) == 404
    assert revision == analysis_snapshot.revision(case)
    _answer(client, case, "open", "separate")
    _settled(case)
    _check_screen(client, case, statement, pending=None, questions=44)
    assert withdraw(client, case, duplicate) == 200
    _check(case, client, [sample], inspect_export=True)
    assert sorted(r["id"] for r in _positions(case, statement)) == ids


def test_active_unposted_number_pages(database, monkeypatch):
    """The page edge, role and source operation all matter, even without a posting."""
    from app import listed_books

    def encoded(number):
        fields = [
            {"field": "summary", "column": "备注", "role": "source_statement", "raw": "SYN-R-3"},
            {"field": "trade_no", "column": "凭证号", "role": "independent_voucher_reference", "raw": "SYN-R-4"},
            {"field": "trade_no", "column": "交易流水号", "role": "trade_no", "raw": number}]
        return json.dumps({"source_field_evidence": json.dumps(fields, ensure_ascii=False)}, ensure_ascii=False)

    with db.transaction() as con:
        case = con.execute("insert into cases(name) values ('SYN reference roles') returning id").fetchone()[0]
        batch = con.execute("insert into batches(case_id,filename) values (?, 'SYN series') returning id",
                            [case]).fetchone()[0]
        con.execute("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,
            mapping_json,sheet,parser_version,row_kind)
            select id,?,id,'synthetic',0,'A','{}','','synthetic','table_record'
            from (values ('live'),('legacy'),('retired'),('orphan')) as t(id)""", [case])
        con.execute("""insert into import_source_operations(case_id,source_id,batch_id,active)
            values (?, 'live', ?, true), (?, 'retired', ?, false), (?, 'orphan', null, true)""",
            [case, batch, case, batch, case])
        con.execute("""insert into import_records(case_id,source_id,record_no,member_path,source_row,
                      record_key,disposition,reason_code,details_json)
            select ?, 'live', i, '', i, 'n'||i, 'unresolved', 'SYN',
                   case i when 511 then ? when 512 then ? when 513 then ? else ? end
            from range(1,1026) r(i)""", [case, encoded("SYN-R-01"), encoded("ＳＹＮ．Ｒ．００２"),
                                         encoded("SYN-R-1"), encoded("SYN-R-X")])
        con.execute("""insert into import_records(case_id,source_id,record_no,member_path,source_row,
                      record_key,disposition,reason_code,details_json)
            select ?, id, 1, '', 1, 'n1', 'unresolved', 'SYN', data
            from (values ('legacy',?),('retired',?),('orphan',?)) t(id,data)""",
            [case, encoded("SYN-R-5"), encoded("SYN-R-6"), encoded("SYN-R-7")])
    index = {listed_books._serial(f"SYN-R-{i}"): (i, ()) for i in range(1, 8)}
    checked = []

    def query(sql, params):
        rows = account_identity._query(sql, params)
        if rows and "fields_" in rows[0]:
            assert len(rows) <= 512
            checked.append(len(rows))
        return rows

    calls = _capture_filter(monkeypatch)

    disputed = listed_books._unposted_disputes(case, index, query, lambda: None)
    assert Counter(disputed) == Counter([1, 2, 1, 5])
    assert sum(checked) == 1026
    if calls is not None:
        # Even an ineligible voucher bearing a matching number must go
        # to the role reader. The filter only knows the requested field.
        assert calls == [("trade_no", size, size) for size in checked]


def test_a_truncated_issued_reference_cannot_clear_exclusivity(client, make_case):
    """The retained row shows a possible spelling that the compact excerpt cannot hold."""
    from app import listed_books

    case = int(make_case("SYN long reference"))
    sample = books._exports(books._statement())[0]
    statement = register(client, case, sample)
    _check(case, client, [sample], inspect_export=True)
    serial = "SYN-R-" + "0"*2100 + "71003"
    assert listed_books._serial(serial) == listed_books._serial("SYN-R-71003")
    held = register(client, case, _only_reference(serial))
    [r] = db.q_raw("""select disposition,details_json from import_records
                      where case_id=? and source_id=? and source_row=2""", [case, held["source_id"]])
    assert r["disposition"] == "unresolved"
    details = json.loads(r["details_json"])
    assert details.get("source_field_evidence_limited")
    assert serial not in details.get("source_field_evidence", "")
    _settled(case)
    _check_screen(client, case, statement, pending=None, questions=44, exported=True)
    assert withdraw(client, case, held) == 200
    _check(case, client, [sample], inspect_export=True)


def _cent_view(client, case, usd, answer):
    # The independent signed direction, physical row, and other amount are
    # fixed. A one-cent change never changes which held row challenges the
    # statement, even when P5 has replaced both registrations.
    _settled(case)
    active = db.q_raw("""select r.source_id,count(*) n
              from import_records r join import_source_operations o using(case_id,source_id)
              where o.active and r.case_id=? group by r.source_id order by n""", [case])
    assert [r["n"] for r in active] == [2, 88]
    extra, statement = active
    credit, pending = db.q_raw("""select r.record_no,r.source_row,r.disposition,l.flow_id,r.details_json,
            f.self_account,f.payer_account,f.payee_account,f.currency,f.amount,f.balance,f.trade_no,f.trade_time
        from import_records r left join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id
            and l.source_row=r.record_no
        left join flows f on f.case_id=l.case_id and f.id=l.flow_id
        where r.case_id=? and r.source_id=? order by r.record_no""", [case, extra["source_id"]])
    assert (credit["record_no"], credit["source_row"], credit["disposition"], credit["self_account"],
            credit["payer_account"], credit["payee_account"], credit["currency"], credit["amount"],
            credit["balance"], credit["trade_no"], credit["trade_time"]) == (
        1, 2, "imported", C, B, C, "USD", usd, Decimal("7.19"), "SYN-extra", datetime(2040, 9, 9, 15, 9, 1))
    assert (pending["record_no"], pending["source_row"], pending["disposition"], pending["flow_id"]) == (
        2, 3, "unresolved", None)
    cells = json.loads(json.loads(pending["details_json"])["source_field_evidence"])
    assert [(item["column"], item["raw"]) for item in cells if item["field"] == "trade_no"] == [
        ("交易流水号", "SYN-R-71003")]
    assert db.q_raw("select count(*) n from flows where case_id=?", [case]) == [{"n": 89}]
    _disputed_view(client, case, statement, credit["flow_id"], answer=answer, export=True, usd=usd)
    return statement["source_id"], extra["source_id"], credit["flow_id"], tuple(
        row["id"] for row in _positions(case, statement))


def _report_only(case, sid, monkeypatch):
    from app.services import imports

    query = "select stage,result_json,attempt from import_sessions where case_id=? and import_id=?"
    receipt, = db.q_raw(query, [case, sid])
    assert receipt["stage"] == "done" and receipt["result_json"]
    with db.transaction():
        db.x("update import_sessions set stage='importing',owner_token='SYN-previous' where case_id=? and import_id=?",
             [case, sid])
    with monkeypatch.context() as guard:
        def forbidden(*args, **kwargs):
            pytest.fail("A committed receipt was replayed")

        guard.setattr(imports, "_run", forbidden)
        for _ in range(2):
            assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
            assert db.q_raw(query, [case, sid]) == [receipt]


def _change_and_undo(client, case, monkeypatch, answer):
    from app.services import upgrade_reread
    from test_upgrade_reread import revert_current, status, upgrade_amounts

    first, second = Decimal("3.19"), Decimal("3.20")
    previous = _cent_view(client, case, first, answer)
    _report_only(case, previous[1], monkeypatch)
    old = analysis_snapshot.revision(case)
    upgrade_amounts(monkeypatch, {("amount", first): second})
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    _settled(case)
    assert status(client, case)["state"] == "current"
    current = _cent_view(client, case, second, answer)
    assert previous[1] != current[1]
    assert old != analysis_snapshot.revision(case)
    _report_only(case, current[1], monkeypatch)
    assert status(client, case)["revert_available"]
    revert_current(client, case).raise_for_status()
    _settled(case)
    assert status(client, case)["state"] == "reverted"
    assert _cent_view(client, case, first, answer) == previous


def test_reread_and_undo_with_outstanding_reference_and_saved_answer(client, make_case, monkeypatch):
    case = int(make_case("SYN same count, different cent"))
    statement = register(client, case, books._exports(books._statement())[0])
    extra = register(client, case, _later("SYN-R-71003"))
    _settled(case)
    _track_all(client, case, statement, extra)
    _answer(client, case, "separate")
    _change_and_undo(client, case, monkeypatch, "separate")
