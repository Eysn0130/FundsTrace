"""The 159 proven postings remain individually traceable across a repeated withdrawal."""
from collections import Counter
from decimal import Decimal
from uuid import uuid4

from app import analysis_snapshot, db
from app.services import imports
from test_cross_source_support import cold_reopen, register
from test_export_integrity import records, workbook
import test_ledger_reprints_159 as ledger


def _exported(client, case, tickets):
    truth = ledger.postings()
    [identity] = db.q_raw("select ledger from ledger_identities where case_id=?", [case])
    kept = identity["ledger"]
    rows = db.q_raw("""select a.source_id,a.source_row,r.source_row printed,f.id,coalesce(m.kept_id,f.id) effective
          from flow_sources a join import_source_operations o using(case_id,source_id)
          join import_records r on r.case_id=a.case_id and r.source_id=a.source_id and r.record_no=a.source_row
          join flows f on f.case_id=a.case_id and f.id=a.flow_id
          left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id
         where a.case_id=? and o.active""", [case])
    assert Counter((r["source_id"], r["source_row"], r["printed"]) for r in rows) == Counter(
        (t["source_id"], i, i+1) for t in tickets for i in range(1, 319))
    originals, representatives = {}, {}
    for row in rows:
        side, offset = divmod(row["printed"]-2, 159)
        position = (side, offset)
        assert originals.setdefault(row["id"], position) == position
        assert representatives.setdefault(row["effective"], offset) == offset
    assert sorted(representatives.values()) == list(range(159))
    assert all(originals[key][1] == offset for key, offset in representatives.items())

    book = workbook(client, case)
    [totals] = records(book["资金统计"])
    assert (totals["币种"], totals["交易笔数"], Decimal(str(totals["交易金额"])), totals["待认定组数"]) == (
        "CNY", 159, Decimal("51304.55"), 0)
    printed = records(book["原始账簿观察"])
    assert Counter(int(r["原流水ID"]) for r in printed) == Counter(originals.keys())
    for item in printed:
        side, offset = originals[int(item["原流水ID"])]
        stamp, other, delta, balance, serial = truth[offset]
        own = ledger.OWN[side]
        pair = (own, other) if delta < 0 else (other, own)
        assert (str(item["交易时间"]), item["本方账号"], item["付款账号"], item["收款账号"], item["币种"],
                Decimal(str(item["观察金额"])), Decimal(str(item["本方原余额"])), item["原流水号"] or "") == (
            str(stamp), own, *pair, "CNY", ledger._money(abs(delta)), ledger._money(balance), serial)
    effective = records(book["追踪流水"])
    assert Counter(int(r["流水ID"]) for r in effective) == Counter(representatives.keys())
    for item in effective:
        stamp, other, delta, _, _ = truth[representatives[int(item["流水ID"])]]
        pair = (kept, other) if delta < 0 else (other, kept)
        assert (str(item["交易时间"]), item["付款账号"], item["收款账号"], item["币种"],
                Decimal(str(item["交易金额"]))) == (str(stamp), *pair, "CNY", ledger._money(abs(delta)))


def test_repeated_withdrawal_cannot_move_a_replacement_or_replay_committed_rows(client, database, make_case, monkeypatch):
    case = int(make_case("SYN two registered prints"))
    a, b = (ledger.carrier(label, ledger.postings()) for label in "AB")
    first, second = (register(client, case, data) for data in (a, b))
    ledger._check(client, case, [a, b])
    _exported(client, case, [first, second])
    sid, batch = first["source_id"], first["batch_id"]
    path = f"/api/v1/cases/{case}/sources/{sid}/operation"
    attempt = str(uuid4())

    def remove(key):
        return client.delete(path, params={"expected_batch_id": batch}, headers={"X-FundsTrace-Withdrawal": key})

    def status():
        return client.get(f"/api/batches/{batch}/withdrawal", params={
            "case_id": case, "source_id": sid, "operation_id": attempt}).raise_for_status().json()

    assert remove(attempt).status_code == 200
    ledger._check(client, case, [b])
    _exported(client, case, [second])
    prior = status()
    assert prior["state"] == "withdrawn" and prior["batch_active"] is False
    revision = analysis_snapshot.revision(case)
    assert remove(attempt).status_code == 409
    assert status() == prior and analysis_snapshot.revision(case) == revision
    cold_reopen(database)
    ledger._check(client, case, [b])
    new = register(client, case, a)
    assert new["source_id"] != sid and new["batch_id"] != batch
    ledger._check(client, case, [b, a])

    # Simulate the loss of the final response on the new registration.
    # No calls to a worker may be made while retrieving an existing receipt.
    def receipt():
        [saved] = db.q_raw("""select result_json from import_sessions where case_id=? and import_id=?
                    and result_json is not null""", [case, new["source_id"]])
        return saved["result_json"]

    announced = receipt()
    with db.transaction():
        db.x("update import_sessions set stage='importing',owner_token='SYN-prior' where case_id=? and import_id=?",
             [case, new["source_id"]])
    work = []
    run = imports._run

    def observe(*args, **kw):
        work.append(True)
        return run(*args, **kw)

    monkeypatch.setattr(imports, "_run", observe)
    for _ in range(2):
        cold_reopen(database)
        assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
        job = imports.progress(str(case), new["source_id"])
        assert job["stage"] == "done" and job["result"]["source_id"] == new["source_id"]
        assert receipt() == announced and not work
        ledger._check(client, case, [b, a])
        before = analysis_snapshot.revision(case)
        assert remove(str(uuid4())).status_code == 409
        assert analysis_snapshot.revision(case) == before
        _exported(client, case, [second, new])
