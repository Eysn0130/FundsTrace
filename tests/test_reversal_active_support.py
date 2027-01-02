"""A same-table exclusion needs an unconsumed, unique original across all active statements."""
from copy import deepcopy
from hashlib import sha256
import io
import json

import pytest

from app import account_identity, event_resolution, reversal_support, source_ledger, table_import
from test_cross_source_support import cold_reopen, funds, register, withdraw
from test_mirror_pending_groups import export_import
from test_reversal_rivals import HEAD, PEER, posted
from test_reversal_rivals_across_files import receipt
from test_reversal_status_upgrade import previous
from test_signed_amount_direction import _csv


def entries(*, numbered=False, pin=False):
    serial = "SYN804608112913" if numbered else ""
    return {
        "S": posted("09:10:01", "成功", day=11, number=serial),
        "P": posted("09:15:01", "处理中", number="SYN108638564623" if numbered else ""),
        "R": posted("09:20:01", "", flag="进", mark="冲正", number=serial if pin else ""),
    }


def upload(client, case, rows, name):
    raw = _csv(HEAD, [rows[key] for key in name])
    doc = register(client, case, (name + ".csv", raw))
    assert account_identity.wait_idle(60)
    assert client.get(f"/api/v1/cases/{case}/sources/{doc['source_id']}/file").raise_for_status().content == raw
    return doc


def observations(client, database, case, rows, names, *, restored=False):
    """Compare each printed position, including both sources of a short/long print, with one movement."""
    assert account_identity.wait_idle(60)
    expected = {}
    for name in names:
        for i, key in enumerate(name, 2):
            expected.setdefault(key, set()).add((name, i))
    cold_reopen(database)
    base = f"/api/v1/cases/{case}"
    amount = {"PRS": "21.57", "PRST": "22.58", "PS": "14.38", "P": "7.19", "S": "7.19"}["".join(sorted(expected))]
    assert funds(client, case) == (len(expected), [{"currency": "CNY", "amount": amount}])
    items = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
    assert len(items) == len(expected)
    ids = {}
    for item in items:
        links = client.get(f"{base}/flows/{item['id']}/sources").raise_for_status().json()["items"]
        key, = {link["filename"][:-4][link["member_row"] - 2] for link in links}
        assert len(links) == len(expected[key])
        assert {(link["filename"][:-4], link["member_row"]) for link in links} == expected.pop(key)
        for link in links:
            name = link["filename"][:-4]
            assert link["source_available"] is (not restored)
            assert link["source_row"] == link["member_row"] - 1
            assert link["sha256"] == sha256(_csv(HEAD, [rows[k] for k in name])).hexdigest()
        own, peer = rows[key][1:3]
        assert (item["payer_account"], item["payee_account"]) == ((peer, own) if key in "RT" else (own, peer))
        assert (item["trade_time"], item["currency"], item["amount"]) == (
            rows[key][0], "CNY", "1.01" if key == "T" else "7.19")
        if key == "P":
            assert item["undecided"]
        ids[key] = item["id"]
    assert not expected
    return ids


def projection(db, case):
    return db.q_raw("""select s.source_id,s.source_row,s.disposition,s.flow_id,f.batch_id,f.amount,f.currency,
            f.payer_account,f.payee_account,x.role,x.paired,x.partner_source,x.partner_record
        from flow_sources s join flows f on f.case_id=s.case_id and f.id=s.flow_id
        left join case_reversals x on x.case_id=s.case_id and x.source_id=s.source_id and x.record_no=s.source_row
        where s.case_id=? order by s.source_id,s.source_row""", [case])


@pytest.mark.parametrize("held,other,prior", [("RS", "P", True), ("PR", "S", False)])
def test_held_pair_reopens_and_returns_without_rewriting_the_journal(client, database, make_case, monkeypatch, held, other, prior):
    case, rows = make_case(), entries()
    with monkeypatch.context() as old:
        if prior:
            previous(old)
        pair = upload(client, case, rows, held)
    assert funds(client, case) == (0, [])
    sid = pair["source_id"]
    frozen = receipt(client, case, sid)
    assert frozen[0]["amount_sign"] == ("amount-sign-reading-v32" if prior else "amount-sign-reading-v35")
    assert all(r["reason_code"] == "reversal_pair" and r["flow_id"] is None for r in pair["rows"].values())
    new = upload(client, case, rows, other)
    ids = observations(client, database, case, rows, [held, other])
    before = projection(database, case)
    assert len(before) == 3
    assert {str(r["batch_id"]) for r in before if r["source_id"] == sid} == {str(pair["batch_id"])}
    assert all(not r["paired"] for r in before)
    with database.transaction():
        event_resolution.rebuild(int(case), force_full=True, ledgers_read=True)
    assert projection(database, case) == before
    assert receipt(client, case, sid) == frozen
    _, restored = export_import(client, case)
    observations(client, database, restored, rows, [held, other], restored=True)
    assert withdraw(client, case, new) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert funds(client, case) == (0, [])
    remaining = projection(database, case)
    assert len(remaining) == 2 and all(r["paired"] for r in remaining)
    assert not source_ledger.open_questions(case)
    readded = upload(client, case, rows, other)
    assert readded["batch_id"] != new["batch_id"]
    after = observations(client, database, case, rows, [held, other])
    assert all(ids[key] == after[key] for key in held)
    assert receipt(client, case, sid) == frozen
    assert withdraw(client, case, pair) == 200
    observations(client, database, case, rows, [other])
    _, after_retirement = export_import(client, case)
    observations(client, database, after_retirement, rows, [other], restored=True)


@pytest.mark.parametrize("order,drop", [(("S", "P", "SR"), "SR"), (("SR", "P", "S"), "S")])
def test_a_short_print_is_one_payment_with_two_live_positions(client, database, make_case, order, drop):
    case, rows = make_case(), entries(numbered=True)
    docs = {name: upload(client, case, rows, name) for name in order}
    ids = observations(client, database, case, rows, order)
    assert withdraw(client, case, docs[drop]) == 200
    remaining = [name for name in order if name != drop]
    after = observations(client, database, case, rows, remaining)
    assert ids["S"] == after["S"]
    assert all(str(r["batch_id"]) != str(docs[drop]["batch_id"]) for r in projection(database, case))
    assert upload(client, case, rows, drop)["batch_id"] != docs[drop]["batch_id"]
    assert observations(client, database, case, rows, order)["S"] == ids["S"]


@pytest.mark.parametrize("negative", [False, True])
def test_return_preserves_the_printed_flag_and_the_separate_movement(client, database, make_case, negative):
    case, rows = make_case(), entries()
    rows["R"][3] = "出"
    if negative:
        rows["R"][4] = "-7.19"
        name = "PR"
    else:
        rows["T"] = posted("09:17:01", "成功", flag="进", balance="100.00")
        rows["T"][2], rows["T"][4], rows["R"][9] = "6200123400000003", "1.01", "107.19"
        name = "PTR"
    upload(client, case, rows, "S")
    pair = upload(client, case, rows, name)
    observations(client, database, case, rows, ["S", name])
    pending, back = [json.loads(r["details"][reversal_support.FIELD])["data"]
                     for r in pair["rows"].values() if r["reason_code"] == "reversal_pair"]
    assert json.loads(pending["question"])["field"] == "status" and back["question"] is None
    assert pending["ledger"]["reported_status"] == back["ledger"]["reported_status"] == "unknown"
    assert back["ledger"]["source_direction"] == "出" and back["ledger"]["signed_amount"] == rows["R"][4]
    assert back["movement"] == (None if negative else "in")
    _, restored = export_import(client, case)
    observations(client, database, restored, rows, ["S", name], restored=True)


def test_the_pair_is_bound_to_its_own_member_both_rows_and_the_complete_identity():
    rows = entries(numbered=True)
    raw = _csv(HEAD, [rows[k] for k in "PR"])
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _source_name="PR.csv", _structure_reading=True, _amount_sign=True)
    member = sha256(raw).hexdigest()

    def validate(journal, digest=member):
        pairs = reversal_support.Pairs()
        for r in journal:
            pairs.add("one", r["member_path"], digest, r["source_row"], r["record_no"], r["disposition"],
                      r["reason_code"], r["details"])
        pairs.finish()

    records = plan["records"]
    validate(records)
    for change in ("source", "position", "owner", "amount", "status", "direction", "partner", "clock"):
        bad = deepcopy(records)
        d = bad[0]["details"]
        evidence = json.loads(d[reversal_support.FIELD])
        ledger = evidence["data"]["ledger"]
        if change == "source":
            bad[1]["member_path"] = "other.csv"
        elif change == "position":
            bad[0]["source_row"] += 4
        elif change == "owner":
            ledger["row"]["self_account"] = PEER
        elif change == "amount":
            ledger["row"]["amount"] = "7.18"
        elif change == "status":
            evidence["data"]["question"] = None
        elif change == "direction":
            ledger["source_direction"] = "进"
        elif change == "partner":
            d["reversal_pair_row"] = "8"
        else:
            ledger["row"]["trade_time"] = "2026-08-12 09:15:02"
        d[reversal_support.FIELD] = json.dumps(evidence, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with pytest.raises(ValueError):
            validate(bad)
    with pytest.raises(ValueError):
        validate(records, "1" * 64)
    with pytest.raises(ValueError):
        validate(records[:1])


@pytest.mark.parametrize("basis", ["serial", "balance", "ineligible"])
def test_number_balance_or_ineligible_competitors_leave_the_pair_alone(client, database, make_case, basis):
    rows = entries(numbered=basis == "serial", pin=basis == "serial")
    case = make_case()
    if basis == "balance":
        rows["S"][9], rows["R"][9] = "92.81", "100.00"
    if basis == "ineligible":
        # The same book has a credit, an unrelated peer, another currency and a late payment.
        # A distinct 100.00 -> 107.19 step proves that R moved in, even with a copied outgoing flag.
        rows["R"][3] = "出"
        rows["T"] = posted("09:17:01", "成功", flag="进", balance="100.00")
        rows["T"][2], rows["T"][4], rows["R"][9] = "6200123400000003", "1.01", "107.19"
        rows["S"][3] = "进"
        rows["U"] = posted("09:11:01", "成功")
        rows["U"][2] = "6200123400000003"
        rows["V"] = posted("09:12:01", "成功")
        rows["V"][7] = "USD"
        rows["W"] = posted("09:25:01", "成功")
        rows["X"] = posted("09:13:01", "成功")
        rows["X"][1] = "6200123400000004"
        upload(client, case, rows, "PTR")
        upload(client, case, rows, "SUVWX")
        assert funds(client, case) == (6, [{"currency": "CNY", "amount": "29.77"}, {"currency": "USD", "amount": "7.19"}])
        assert {r["trade_time"] for r in database.q("select trade_time from source_effective_flows where case_id=?", [case])} == {
            rows[key][0] for key in "STUVWX"}
    else:
        upload(client, case, rows, "P")
        upload(client, case, rows, "SR")
        observations(client, database, case, rows, ["P"])
    assert not database.q_raw("select * from case_reversals where case_id=? and role='cited_rival'", [case])


def test_a_second_issued_return_consumes_the_pending_rival(client, database, make_case):
    rows, case = entries(numbered=True), make_case()
    rows["T"] = posted("09:16:01", "", flag="进", mark="冲正", number=rows["P"][8])
    upload(client, case, rows, "SR")
    upload(client, case, rows, "P")
    assert funds(client, case) == (3, [{"currency": "CNY", "amount": "21.57"}])
    later = upload(client, case, rows, "T")
    assert funds(client, case) == (0, [])
    active = projection(database, case)
    assert len(active) == 4 and all(r["paired"] for r in active)
    assert withdraw(client, case, later) == 200
    observations(client, database, case, rows, ["SR", "P"])


def test_a_frozen_receipt_without_a_complete_observation_cannot_invent_one(client, database, make_case, monkeypatch):
    case, rows = make_case(), entries()
    with monkeypatch.context() as legacy:
        legacy.setattr(reversal_support, "reserve", lambda *_: None)
        pair = upload(client, case, rows, "SR")
    frozen = receipt(client, case, pair["source_id"])
    other = upload(client, case, rows, "P")
    observations(client, database, case, rows, ["P"])
    assert len(projection(database, case)) == 1
    left = [q for q in source_ledger.open_questions(case) if q["source_id"] == pair["source_id"]]
    assert len(left) == 2 and all(q["state"] == "left_out" and q["flow_id"] is None for q in left)
    assert receipt(client, case, pair["source_id"]) == frozen
    assert withdraw(client, case, other) == 200
    assert account_identity.wait_idle(60)
    assert not source_ledger.open_questions(case)


def test_interruption_after_both_links_rolls_back_then_package_rechecks_each_leg(
        client, database, make_case, monkeypatch, tmp_path):
    from test_feedback_package import _archive, _members, _mutate
    from test_folder_evidence import complete
    from test_upgrade_reread import facts

    case, rows = make_case(), entries()
    pair = upload(client, case, rows, "SR")
    frozen = receipt(client, case, pair["source_id"])
    baseline = facts(database, case)
    written, original = [], source_ledger.reopen_held

    def interrupted(cid, legs, copies):
        original(cid, legs, copies)
        written.extend((leg["position"], leg["id"]) for leg in legs)
        raise RuntimeError("Synthetic stop after publishing both retained legs")

    view = client.post(f"/api/v1/cases/{case}/imports/preview",
                       files={"file": ("P.csv", _csv(HEAD, [rows["P"]]))}).raise_for_status().json()
    with monkeypatch.context() as stopping:
        stopping.setattr(source_ledger, "reopen_held", interrupted)
        result = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert result["stage"] == "error" and sorted(pos for pos, fid in written if fid) == [2, 3]
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert facts(database, case) == baseline and not projection(database, case)
    assert receipt(client, case, pair["source_id"]) == frozen
    upload(client, case, rows, "P")
    observations(client, database, case, rows, ["SR", "P"])
    package = client.get(f"/api/cases/{case}/export").raise_for_status().content
    before = database.q_raw("select id from cases order by id")
    for sql in (
        """update entries set details_json=replace(details_json,'7.19','7.18')
                  where reason_code='reversal_pair' and source_row=2""",
        """update entries set details_json=json_merge_patch(details_json,'{"reversal_support":null}')
                  where reason_code='reversal_pair' and source_row=3""",
    ):
        members = _members(package)
        _mutate(members, "import_records", sql, tmp_path)
        denied = client.post("/api/cases/import", files={"file": ("proof.fundcase", _archive(members))})
        assert denied.status_code == 400, denied.text
        assert database.q_raw("select id from cases order by id") == before
    observations(client, database, case, rows, ["SR", "P"])


@pytest.mark.parametrize("held,other", [("SR", "P"), ("PR", "S")])
def test_historical_absence_and_verified_readback_are_distinct(client, database, make_case, monkeypatch, held, other):
    from app.services import imports
    from test_feedback_package import _members, _archive

    rows, case = entries(), make_case()
    with monkeypatch.context() as old:
        previous(old)
        pair = upload(client, case, rows, held)
    sid = pair["source_id"]
    frozen = imports.progress(int(case), sid)["result"]
    assert frozen["readings"]["amount_sign"] == "amount-sign-reading-v32"
    assert frozen["readings"]["table_structure"] == "table-structure-reading-v36"

    def journal(cid):
        return database.q_raw("""select r.record_no,r.details_json from import_records r
            join import_sources p using(case_id,source_id) where r.case_id=? and p.filename=? order by r.record_no""",
            [cid, held + ".csv"])

    before = journal(case)
    assert len(before) == 2 and not any(reversal_support.FIELD in json.loads(r["details_json"]) for r in before)
    assert not database.q_raw("select 1 from reversal_readbacks where case_id=?", [case])
    # This package has neither a retained original nor a previously verified ordinary reading.
    _, early = export_import(client, case)
    upload(client, early, rows, other)
    observations(client, database, early, rows, [other])
    assert len(projection(database, early)) == 1 and journal(early) == before
    left = [q for q in source_ledger.open_questions(early) if q["state"] == "left_out"]
    assert len(left) == 2 and all(q["flow_id"] is None for q in left)
    assert not database.q_raw("select 1 from reversal_readbacks where case_id=?", [early])
    # The same append can recover both legs here. No question or link from the other case is evidence.
    upload(client, case, rows, other)
    observations(client, database, case, rows, [held, other])
    assert imports.progress(int(case), sid)["result"] == frozen and journal(case) == before
    package, later = export_import(client, case)
    observations(client, database, later, rows, [held, other], restored=True)
    assert journal(later) == before
    assert len(database.q_raw("select * from reversal_readbacks where case_id=?", [later])) == 2
    assert len(projection(database, early)) == 1
    # A new outer seal does not authorize moving the proof to a different source/physical row.
    members = _members(package)
    meta = json.loads(members["meta.json"])
    proofs = meta[reversal_support.META]
    proofs[0][2] = proofs[1][2]
    members["meta.json"] = json.dumps(meta, ensure_ascii=False).encode()
    denied = client.post("/api/cases/import", files={"file": ("changed.fundcase", _archive(members))})
    assert denied.status_code == 400


def test_p5_return_restores_the_legacy_journal_and_its_independent_readback(client, database, make_case, monkeypatch):
    from app.services import imports, upgrade_reread
    from test_upgrade_reread import facts, revert_current, status

    rows, case = entries(), int(make_case())
    with monkeypatch.context() as old:
        previous(old)
        pair = upload(client, case, rows, "SR")
    sid = pair["source_id"]
    frozen = imports.progress(case, sid)["result"]
    journal = receipt(client, case, sid)
    rival = upload(client, case, rows, "P")
    ids = observations(client, database, case, rows, ["SR", "P"])
    before = facts(database, case)
    proof = database.q_raw("select * from reversal_readbacks where case_id=? order by record_no", [case])
    assert len(proof) == 2 and all(reversal_support.FIELD not in details for _, _, details in journal[1])
    assert upgrade_reread.run_pending()["reread"] == 1 and account_identity.wait_idle(60)
    current = status(client, case)
    assert (current["state"], current["generation"], current["revert_available"]) == ("current", 128, True)
    observations(client, database, case, rows, ["SR", "P"])
    assert imports.progress(case, sid)["result"] == frozen
    assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
    assert observations(client, database, case, rows, ["SR", "P"]) == ids
    assert facts(database, case) == before and receipt(client, case, sid) == journal
    assert imports.progress(case, sid)["result"] == frozen
    assert database.q_raw("select * from reversal_readbacks where case_id=? order by record_no", [case]) == proof
    assert not upgrade_reread.run_pending()["reread"]
    assert withdraw(client, case, rival) == 200 and account_identity.wait_idle(60)
    assert funds(client, case) == (0, [])


@pytest.mark.parametrize("structure,signs", [(36, 32), (36, True), (True, 32), (35, 31), (33, 29)])
def test_only_a_new_combined_reading_can_record_ordinary_support(structure, signs):
    rows = entries()
    plan = table_import.parse(io.BytesIO(_csv(HEAD, [rows[k] for k in "PR"])), suffix=".csv", _source_name="PR.csv",
                              _structure_reading=structure, _amount_sign=signs)
    assert len(plan["records"]) == 2
    assert all(reversal_support.FIELD not in r["details"] for r in plan["records"])


@pytest.mark.parametrize("held,other", [("SR", "P"), ("PR", "S")])
def test_a_later_issued_number_can_name_the_other_payment(client, database, make_case, held, other):
    case, rows = make_case(), entries(numbered=True)
    rows["S"][0] = "2026-08-12 09:10:01"
    rows["R"][8] = rows[other][8]
    original = upload(client, case, rows, held)
    assert funds(client, case) == (0, [])
    later = upload(client, case, rows, other)
    assert funds(client, case) == (1, [{"currency": "CNY", "amount": "7.19"}])
    assert database.q("select trade_time from source_effective_flows where case_id=?", [case]) == [
        {"trade_time": rows[held[0]][0]}]
    assert {(r["source_id"], r["source_row"]) for r in projection(database, case) if r["paired"]} == {
        (original["source_id"], 2), (later["source_id"], 1)}
    questions = source_ledger.open_questions(case)
    assert [(r["source_id"], r["field"]) for r in questions] == ([(original["source_id"], "status")] if held == "PR" else [])
    assert withdraw(client, case, later) == 200 and account_identity.wait_idle(60)
    cold_reopen(database)
    assert funds(client, case) == (0, [])


def test_identical_complete_registration_is_one_pair_with_two_sources(client, database, make_case):
    rows, case = entries(), make_case()
    first = upload(client, case, rows, "SR")
    second = register(client, case, ("copy.csv", _csv(HEAD, [rows["S"], rows["R"]])))
    assert account_identity.wait_idle(60)
    upload(client, case, rows, "P")
    assert funds(client, case) == (3, [{"currency": "CNY", "amount": "21.57"}])
    links = projection(database, case)
    assert len(links) == 5 and len({r["flow_id"] for r in links}) == 3
    for pos in (1, 2):
        prints = [r for r in links if r["source_row"] == pos and r["source_id"] in {first["source_id"], second["source_id"]}]
        assert len(prints) == 2 and prints[0]["flow_id"] == prints[1]["flow_id"]
    assert withdraw(client, case, first) == 200 and account_identity.wait_idle(60)
    assert funds(client, case) == (3, [{"currency": "CNY", "amount": "21.57"}])
