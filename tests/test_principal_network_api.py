"""Public evidence assessment and separate explicitly conditioned model tests."""
import pytest

from app import analysis_snapshot, db, mirror_pairs, principal_multihop
from app.principal_routes import NetworkIn
from test_event_import import csv_rows, transaction, event_number
from test_folder_evidence import accepted
from test_proven_destinations import imported


def own(own_account,payer,payee,ref,minute,balance,amount="100.00"):
    return transaction(own_account,**{"付款账号":payer,"收款账号":payee,"跨账簿事件参考号":event_number(ref),
        "交易时间":f"2026-01-01 10:{minute:02d}:00","本笔交易后账面余额":balance,"交易金额":amount})


def imported_network(client,cid,*,references=True):
    rows=[own("SYN-B","SYN-A","SYN-B","SYN-E1",0,"100.00"),
          own("SYN-B","SYN-B","SYN-C","SYN-E2",1,"0.00"),
          own("SYN-C","SYN-B","SYN-C","SYN-E2",1,"100.00"),
          own("SYN-C","SYN-C","SYN-D","SYN-E3",2,"0.00")]
    if not references:
        for row in rows:
            for key in ("参考号机构","参考号渠道","参考号业务域","跨账簿事件参考号"):
                row.pop(key)
    accepted(client,cid,[("synthetic-network.csv",csv_rows(rows))],scope_bank=None)
    response=client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"})
    assert response.status_code == 200,response.text
    records=response.json()["items"]
    source=next(row for row in records if row["raw_payer_account"]=="SYN-A")
    target=next(row for row in records if row["raw_payee_account"]=="SYN-D")
    accounts={row["self_account"] for row in records}
    return {"case_id":str(cid),"currency":"CNY","start":"2026-01-01T00:00:00","end":"2026-01-01T23:59:59",
            "source_flow_id":source["id"],"target_flow_ids":[target["id"]],
            "accounts":[{"account":account,"conditions":{"coverage":"complete_declared","no_overdraft":True,"funds_available":True,
                         "opening_balance":"0.00","balance_kind":"post_book"}} for account in sorted(accounts)],
            "boundary":"terminal_no_return_declared"}


def test_same_process_import_does_not_certify_coverage_and_export_retains_gaps(client,database,make_case):
    cid=make_case("Synthetic continuous network")
    request=imported_network(client,cid)
    result=client.post("/api/analysis/principal/network",json=request)
    assert result.status_code==200,result.text
    value=result.json()
    assert value["status"]=="ok", value
    assert value["condition_basis"]=="source_evidence"
    assert all(item["conditions"]["coverage"]=="unknown" for item in value["accounts"])
    assert value["model_scope"]["boundary"] == "first_exit"
    assert value["targets"][0]["min"] == value["targets"][0]["max"] == "100.00"
    assert "external_boundary_returns_unknown" in value["limitations"]
    # This internal model has explicit assumptions. It is not a public source
    # proof; keep the exact allocation integration covered separately.
    model=principal_multihop._calculate_conditioned(cid,NetworkIn.model_validate(request))
    assert model["status"]=="ok",model
    assert model["event_count"]==3 and model["ledger_count"]==4
    target=model["targets"][0]
    assert (target["amount"],target["min"],target["max"],target["fifo"]) == ("100.00",)*4
    assert model["source_amount"] == model["fifo_witness"]["external_total"] == "100.00"
    assert model["fifo_witness"]["retained_total"] == "0.00"
    stats=client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["event_summary"]["confirmed_events"]==1
    # A→B, the proved B→C pair once, and C→D: three CNY100 transfers.
    assert stats["flows"] == 3
    assert stats["amount_totals"]==[{"currency":"CNY","amount":"300.00"}]
    assert stats["funds"]["count"]=={"lower":1,"upper":3}
    assert stats["funds"]["totals"]==[{"currency":"CNY","amount":None,"lower":"100.00","upper":"300.00"}]
    assert stats["analysis_revision"]==value["revision"]
    exported=client.post("/api/analysis/principal/network/export",json={**request,"expected_revision":value["revision"]})
    assert exported.status_code==200 and value["revision"] in exported.text
    assert "external_boundary_returns_unknown" in exported.text


def test_internal_pair_without_scoped_evidence_is_unknown(client,make_case):
    cid=make_case()
    request=imported_network(client,cid,references=False)
    value=client.post("/api/analysis/principal/network",json=request).json()
    assert value["status"]=="unknown" and value["targets"]==[]
    assert value["reasons"] == ["internal_transfer_requires_confirmed_opposite_ledgers"]
    assert principal_multihop._calculate_conditioned(cid,NetworkIn.model_validate(request))["reasons"]==["internal_transfer_requires_confirmed_opposite_ledgers"]


def _two_books(client, make_case, *more, received="10:02:02", number=None):
    """A: 600, then 50,000 comes in and 50,400 goes to B. B: 105, that receipt, then 50,450 goes out. No reference:
    the case joins the 50,400 by its own rules. ``more``: further receipts of B, (clock, amount)."""
    a, b, x = "6222000010000001", "6222000020000002", "6222000090000009"
    def book(name, own, left, *moves):
        lines = ["交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,账户余额,摘要,交易流水号"]
        for at, (clock, counter, way, amount) in enumerate(moves):
            left += amount if way == "进" else -amount
            lines.append(f"2026-01-01 {clock},{own},{name},{counter},,{way},{amount}.00,CNY,{left}.00,转账,S{own[-1]}{at}")
        imported(client, cid, ("\n".join(lines) + "\n").encode(), f"book-{own[-1]}.csv")
    cid = make_case("SYN two books")
    book("甲", a, 100, ("09:00:00", x, "进", 500), ("10:00:00", x, "进", 50000), ("10:02:00", number or b, "出", 50400), ("18:00:00", x, "进", 1))
    book("乙", b, 5, ("09:00:00", x, "进", 100), (received, a, "进", 50400), *((clock, a, "进", amount) for clock, amount in more),
         ("10:03:00", x, "出", 50450), ("18:00:00", x, "进", 2))
    found = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
    ids = {(row["raw_self_account"], row["amount"]): row for row in found}
    return cid, ids, {"case_id": str(cid), "currency": "CNY", "start": "2026-01-01T00:00:00", "end": "2026-01-01T23:59:59",
                      "source_flow_id": ids[a, "50000.00"]["id"], "target_flow_ids": [ids[b, "50450.00"]["id"]],
                      "accounts": [{"account": ids[key]["self_account"]} for key in ((a, "500.00"), (b, "100.00"))]}


def _range(client, request):
    value = client.post("/api/analysis/principal/network", json=request).raise_for_status().json()
    return (value["targets"][0]["min"], value["targets"][0]["max"]) if value["status"] == "ok" else value["reasons"]


_UNCONFIRMED = ["internal_transfer_requires_confirmed_opposite_ledgers"]


def _joins(cid, *pairs):
    db.x("delete from mirror_pairs where case_id=?", [cid])
    for one, other, rule in pairs:
        db.x("insert into mirror_pairs values (?,?,?,?,?),(?,?,?,?,?)", [cid, one, one, other, rule, cid, other, one, one, rule])


def test_a_payment_the_case_counts_as_one_joins_the_two_books(client, make_case):
    cid, ids, request = _two_books(client, make_case)
    pair = [int(ids[key, "50400.00"]["id"]) for key in ("6222000010000001", "6222000020000002")]
    assert {row["flow_id"] for row in db.q_raw("select flow_id from mirror_pairs where case_id=?", [cid])} == set(pair)
    assert _range(client, request) == ("49745.00", "50000.00")
    _joins(cid)
    assert _range(client, request) == _UNCONFIRMED


@pytest.mark.parametrize("received,answered", [("10:02:02", True), ("10:02:59", True), ("10:01:58", False), ("10:01:00", False)])
def test_a_receipt_before_its_payment_answers_nothing(client, make_case, received, answered):
    cid, ids, request = _two_books(client, make_case, received=received)
    one, other = (int(ids[key, "50400.00"]["id"]) for key in ("6222000010000001", "6222000020000002"))
    db.x("delete from mirror_group_members where case_id=?", [cid])
    _joins(cid, (one, other, "mutual"))
    assert _range(client, request) == (("49745.00", "50000.00") if answered else _UNCONFIRMED)


def test_the_users_answer_joins_and_a_models_does_not(client, make_case, monkeypatch):
    """A pays a number the case has no book for; the user says that B's receipt is that payment."""
    cid, ids, request = _two_books(client, make_case, number="6222000077770005")
    one, other = (int(ids[key, "50400.00"]["id"]) for key in ("6222000010000001", "6222000020000002"))
    assert _range(client, request) == _UNCONFIRMED
    [group] = mirror_pairs.groups_for_rows(cid, [one])
    mirror_pairs.decide(cid, group["group_key"], [one, other], "same", analysis_snapshot.revision(cid))
    value = client.post("/api/analysis/principal/network", json=request).raise_for_status().json()
    assert (value["targets"][0]["min"], value["targets"][0]["max"]) == ("49745.00", "50000.00")
    assert value["joined_transfers"] == [{"flow_ids": [str(one), str(other)], "basis": "user_judged"}]
    db.x("update mirror_decisions set actor='model' where case_id=?", [cid])
    assert _range(client, request) == _UNCONFIRMED


@pytest.mark.parametrize("change", ["a group folded by count", "grouped", "still asked", "another amount", "one direction"])
def test_a_join_the_two_books_do_not_carry_as_one_answers_nothing(client, make_case, change):
    cid, ids, request = _two_books(client, make_case)
    one, other = (int(ids[key, "50400.00"]["id"]) for key in ("6222000010000001", "6222000020000002"))
    if change == "another amount":
        other = int(ids["6222000020000002", "100.00"]["id"])
    if change == "one direction":
        other = int(ids["6222000020000002", "50450.00"]["id"])
    _joins(cid, (one, other, "mutual_group" if change == "a group folded by count" else "mutual"))
    if change == "grouped":
        db.x("insert into mirror_fold_groups values (?,?,'g'),(?,?,'g')", [cid, one, cid, other])
    if change == "still asked":
        db.x("delete from mirror_groups where case_id=?", [cid])
        db.x("delete from mirror_group_members where case_id=?", [cid])
        db.x("""insert into mirror_groups(case_id,group_key,stage,question,candidates,candidates_complete,location_json,source_revision,
            oversize,score_same,facts_json,policy) values (?,'g','same_pair','same_transfer','[]',true,'[]','',false,50,'{}','')""", [cid])
        db.x("insert into mirror_group_members(case_id,flow_id,group_key,side) values (?,?,'g','payer')", [cid, one])
    assert _range(client, request) == _UNCONFIRMED


def test_two_equal_receipts_leave_the_range_unknown(client, make_case):
    """B has two receipts of the payment's amount at its time; the case does not say which is whose."""
    _cid, _ids, request = _two_books(client, make_case, ("10:02:02", 50400))
    assert _range(client, request) == _UNCONFIRMED


@pytest.mark.parametrize("linked", [True, False])
def test_trial_network_reads_opposite_originals_and_keeps_unlinked_rows_open(client, make_case, monkeypatch, linked):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case()
    request = imported_network(client, cid, references=linked)
    response = client.post("/api/analysis/principal/network", json=request)
    assert response.status_code == 200, response.text
    value = response.json()
    if linked:
        assert value["status"] == "ok" and value["event_count"] == 3 and value["ledger_count"] == 4
        [transfer] = value["internal_transfers"]
        assert len(transfer["observations"]) == 2
        assert len({row["flow_id"] for row in transfer["observations"]}) == 2
        for row in transfer["observations"]:
            [original] = client.get(row["record_url"]).json()["items"]
            assert original["source_row"] == row["source_row"]
    else:
        assert value["status"] == "unknown" and value["targets"] == []
        pending = value["internal_transfer_review"]
        assert pending["reason"] == "opposite_rows_unlinked"
        assert len(pending["opposite_flow_ids"]) == 1
        assert pending["anchor_flow_id"] not in pending["opposite_flow_ids"]


def test_request_boundary_and_openings_do_not_override_source_book_model(client,make_case):
    cid=make_case()
    request=imported_network(client,cid)
    request["boundary"]="unknown"
    value=client.post("/api/analysis/principal/network",json=request).json()
    assert value["status"] == "ok"
    assert "external_boundary_returns_unknown" in value["limitations"]
    request["boundary"]="terminal_no_return_declared"
    request["accounts"][0]["conditions"]["opening_balance"]=None
    value=client.post("/api/analysis/principal/network",json=request).json()
    assert value["status"] == "ok"
    assert "external_boundary_returns_unknown" in value["limitations"]
    assert all(item["conditions"]["opening_balance"] == "0.00" for item in value["accounts"])
