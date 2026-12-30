"""A write against an already open case cannot reuse missing statement support."""
from collections import Counter
from contextlib import nullcontext
from datetime import timedelta
from decimal import Decimal

import pytest

from app import analysis_snapshot, db, same_side_pairs
from benchmarks import upgrade_books as books
from test_booking_clocks import EPOCH, _id, _post, _source
from test_cross_source_support import register, withdraw
from test_dual_statement_proof import _answer, _check, _settled
from test_ledger_publication import _check_screen, _positions
from test_ledger_witness import _absent, _open
from test_statement_retained import _replacement


def _other():
    # Two debit rows really were paid separately. A credit from another
    # party differs by one cent. None can support a yuan statement.
    return _source("unrelated", [
        _post(EPOCH, _id(1910), _id(1920), -90000, "", None, "USD"),
        _post(EPOCH, _id(1910), _id(1920), -90000, "", None, "USD"),
        _post(EPOCH+timedelta(seconds=47), _id(1910), _id(1930), 90001, "", None, "USD")])


def _verify(client, case, statement, extra, *, supported, decision=None):
    _settled(case)
    original = _positions(case, statement)
    representatives = Counter(r["kept"] for r in original)
    count = 44 if supported else 87 if decision == "same" else 88
    assert len(representatives) == count
    if supported:
        assert set(representatives.values()) == {2}
    else:
        assert all(r["kept"] == r["id"] for r in original
                   if decision != "same" or r["record_no"] not in (1, 45))
        if decision == "same":
            assert original[0]["kept"] == original[44]["kept"]
    matches = db.q_raw("""select a.source_id,a.source_row,r.source_row printed,
            f.id,f.trade_time,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
            f.balance,m.kept_id,o.batch_id,f.batch_id batch
        from flow_sources a join import_source_operations o using(case_id,source_id)
        join import_records r on r.case_id=a.case_id and r.source_id=a.source_id and r.record_no=a.source_row
        join flows f on f.case_id=a.case_id and f.id=a.flow_id
        left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id
        where o.active and a.case_id=? and a.source_id<>?""", [case, statement["source_id"]])
    assert len(matches) == 3*len(extra)
    positions = {}
    source_batches = {item["source_id"]: int(item["batch_id"]) for item in extra}
    expected = {(sid, i) for sid in source_batches for i in (1, 2, 3)}
    for row in matches:
        sid, n = row["source_id"], row["source_row"]
        expected.remove((sid, n))
        assert positions.setdefault(n, row["id"]) == row["id"]
        assert row["batch_id"] == source_batches[sid] and row["batch"] == min(source_batches.values())
        incoming = n == 3
        ends = (_id(1930), _id(1910)) if incoming else (_id(1910), _id(1920))
        assert (row["printed"], row["trade_time"], row["payer_account"], row["payee_account"],
                row["self_account"], row["amount"], row["currency"], row["balance"], row["kept_id"]) == (
            n+1, EPOCH+timedelta(seconds=47 if incoming else 0), *ends, _id(1910),
            Decimal("900.01" if incoming else "900.00"), "USD", None, None)
    assert not expected and len(set(positions.values())) == 3
    questions = 0 if supported else 44 - int(decision is not None)
    assert same_side_pairs.undecided_count(case) == questions
    yuan = {44: "12813.00", 87: "24726.00", 88: "25626.00"}[count]
    for url in ("/api/stats", f"/api/v1/cases/{case}/stats"):
        result = client.get(url, params={"case_id": case}).raise_for_status().json()
        assert result["analysis_revision"] == analysis_snapshot.revision(case)
        assert result["flows"] == count+3 and result.get("ledgers_unread") is None
        assert result["funds"]["count"] == {"lower": 0, "upper": count+3}
        assert result["funds"]["confirmed_event_count"] == 0
        assert result["funds"]["observation_count"] == 91
        assert sorted((r["currency"], r["amount"]) for r in result["amount_totals"]) == [
            ("CNY", yuan), ("USD", "2700.01")]
    return positions


@pytest.mark.parametrize("change,decision", [("intact", None), ("absent", "separate"), ("changed", "same")])
def test_unrelated_writes_recheck_the_live_upload_without_a_restart(
        client, make_case, database, change, decision):
    case = int(make_case("SYN retained source at commit"))
    sample = books._exports(books._statement())[0]
    statement = register(client, case, sample)
    _check(case, client, [sample], inspect_export=True)
    revision = analysis_snapshot.revision(case)
    loss = (_absent(case, statement) if change == "absent" else
            _replacement(case, statement, sample[1]) if change == "changed" else nullcontext())
    with loss:
        first = register(client, case, _other())
        before = _verify(client, case, statement, [first], supported=not decision)
        assert analysis_snapshot.revision(case) != revision
        if decision:
            _answer(client, case, decision)
        second = register(client, case, _other())
        assert first["source_id"] != second["source_id"]
        assert _verify(client, case, statement, [first, second], supported=not decision, decision=decision) == before
        assert withdraw(client, case, first) == 200
        current = _verify(client, case, statement, [second], supported=not decision, decision=decision)
        stamp = analysis_snapshot.revision(case)
        assert withdraw(client, case, first) == 404
        assert _verify(client, case, statement, [second], supported=not decision, decision=decision) == current
        assert analysis_snapshot.revision(case) == stamp
    assert withdraw(client, case, second) == 200
    _settled(case)
    if decision:
        _check_screen(client, case, statement, pending=None, questions=43, answer=decision, exported=True)
        _open(database)
        _answer(client, case, None, decision)
        _answer(client, case, "open", decision)
    _check(case, client, [sample], inspect_export=True)
