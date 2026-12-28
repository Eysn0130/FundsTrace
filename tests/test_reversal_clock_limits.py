"""A failed payment with incomplete time evidence can be a rival, never a timed match."""
import json

import pytest

from app import db
from test_case_reversals import A, B, C, _csv, _import
from test_reversal_unsure import HEADERS, _row


def _limited_statement(client, cid, rival, back, last):
    extra = ["记账时间"] * 9
    header = [*HEADERS, *extra]
    body = [[*rival, *(["2030-06-02 01:02:03"] * len(extra))],
            *[[*entry, *([""] * len(extra))] for entry in (back, last)]]
    view, _ = _import(client, cid, "second.csv", _csv(header, body))
    [record] = db.q_raw("""select details_json from import_records
        where case_id=? and source_id=? and source_row=2""", [cid, view["import_id"]])
    details = json.loads(record["details_json"])
    assert details["source_time_evidence_limited"] == "true" and "reversal_posting" in details


def _movements(cid):
    return [(row["payer_account"], row["payee_account"]) for row in db.q_raw(
        "select payer_account,payee_account from effective_flows where case_id=? and amount=20 order by payer_account", [cid])]


@pytest.mark.parametrize("basis,proof", [("Z", ""), ("", ""), ("Z", "number"), ("Z", "balance"), ("Z", "other party")])
def test_a_failed_rival_with_limited_clock_evidence_remains_possible(client, make_case, basis, proof):
    cid = make_case()
    number = "SYN-LONG-8" if proof == "number" else ""
    first = _row("08:00:00" + basis, "5.00", "进", "105.00" if proof == "balance" else "", party=C)
    paid = _row("09:00:00" + basis, "20.00", "出", "85.00" if proof == "balance" else "", number)
    rival = _row("09:01:00", "20.00", number="SYN-LONG-7" if number else "", status="失败",
                 party=C if proof == "other party" else B)
    back = _row("09:02:00" + basis, "20.00", "进", "105.00" if proof == "balance" else "", number, "冲正")
    last = _row("23:00:00" + basis, "1.00", "出", "104.00" if proof == "balance" else "", party=C)
    _import(client, cid, "first.csv", _csv(HEADERS, [first, paid]))
    _limited_statement(client, cid, rival, back, last)
    assert _movements(cid) == ([] if proof else [(A, B), (B, A)])
    if not proof and basis:
        package = client.get(f"/api/cases/{cid}/export").raise_for_status()
        restored = client.post("/api/cases/import", files={"file": ("clock.fundcase", package.content)}).raise_for_status()
        assert _movements(restored.json()["case_id"]) == [(A, B), (B, A)]


def test_a_failed_attempt_with_no_reliable_clock_cannot_itself_take_a_reversal_out(client, make_case):
    cid = make_case()
    number = "SYN-LONG-8"
    rival = _row("09:01:00", "20.00", number=number, status="失败")
    _limited_statement(client, cid, rival, _row("09:03:00", "1.00", party=C), _row("09:04:00", "2.00", party=C))
    back = _row("09:02:00", "20.00", "进", number=number, text="冲正")
    _import(client, cid, "back.csv", _csv(HEADERS, [back, _row("23:00:00", "3.00", party=C)]))
    assert _movements(cid) == [(B, A)]


def test_a_late_rival_can_only_keep_the_pair_open_until_its_source_is_withdrawn(client, make_case):
    cid = make_case()
    _import(client, cid, "payment.csv", _csv(HEADERS, [
        _row("08:00:00Z", "5.00", "进", party=C), _row("09:00:00Z", "20.00")]))
    _import(client, cid, "back.csv", _csv(HEADERS, [
        _row("09:02:00Z", "20.00", "进", text="冲正"), _row("23:00:00Z", "1.00", party=C)]))
    assert _movements(cid) == []
    _limited_statement(client, cid, _row("09:01:00", "20.00", status="失败"),
                       _row("09:03:00", "2.00", party=C), _row("09:04:00", "3.00", party=C))
    assert _movements(cid) == [(A, B), (B, A)]
    [batch] = db.q_raw("select id from batches where case_id=? and filename='second.csv'", [cid])
    client.delete(f"/api/batches/{batch['id']}", params={"case_id": cid}).raise_for_status()
    assert _movements(cid) == []


@pytest.mark.parametrize("limited,number", [(False, "3"), (True, "3"), (True, "4")])
def test_a_short_counter_on_an_untimed_rival_still_blocks_a_prior_day(client, make_case, limited, number):
    cid = make_case()
    _import(client, cid, "first.csv", _csv(HEADERS, [
        _row("08:00:00Z", "5.00", "进", party=C, number="1", day="2030-05-30"),
        _row("09:00:00Z", "20.00", number="3", day="2030-05-31")]))
    rival = _row("08:30:00", "20.00", number=number, status="失败")
    back = _row("09:02:00Z", "20.00", "进", number="9", text="冲正 原交易流水号：3")
    last = _row("23:00:00Z", "1.00", party=C)
    if limited:
        _limited_statement(client, cid, rival, back, last)
    else:
        _import(client, cid, "second.csv", _csv(HEADERS, [rival, back, last]))
    assert _movements(cid) == ([(A, B), (B, A)] if number == "3" else [])
    if limited and number == "3":
        [batch] = db.q_raw("select id from batches where case_id=? and filename='second.csv'", [cid])
        client.delete(f"/api/batches/{batch['id']}", params={"case_id": cid}).raise_for_status()
        assert _movements(cid) == [(A, B)]
