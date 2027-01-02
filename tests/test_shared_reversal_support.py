"""The same issued return cannot be spent once in each of two extracts."""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app import account_identity, event_resolution, source_ledger
from test_cross_source_support import cold_reopen, funds, withdraw
from test_folder_evidence import complete
from test_mirror_pending_groups import export_import
from test_reversal_active_support import observations, projection, upload
from test_reversal_rivals import HEAD, posted
from test_reversal_rivals_across_files import receipt
from test_signed_amount_direction import _csv


def ledger():
    return {
        "S": posted("09:10:01", "成功", number="PAID2026081200001"),
        "P": posted("09:15:01", "处理中", number="WAIT2026081200002"),
        "R": posted("09:20:01", "", flag="进", mark="冲正", number="BACK2026081200003"),
    }


def remove(client, case, doc):
    assert withdraw(client, case, doc) == 200
    assert account_identity.wait_idle(60)


def rebuild(database, case):
    with database.transaction():
        event_resolution.rebuild(int(case), force_full=True, ledgers_read=True)
    cold_reopen(database)


@pytest.mark.parametrize("first,second,drop", [("SR", "PR", "SR"), ("RP", "RS", "RP")])
def test_one_return_has_two_claims_and_one_surviving_link(client, database, make_case, first, second, drop):
    rows, case = ledger(), make_case()
    pair = upload(client, case, rows, first)
    assert funds(client, case) == (0, [])
    frozen = receipt(client, case, pair["source_id"])
    docs = {first: pair, second: upload(client, case, rows, second)}
    ids = observations(client, database, case, rows, docs)
    links = projection(database, case)
    assert len(links) == 4 and {r["role"] for r in links} == {"cited_rival"}
    assert {q["flow_id"] for q in source_ledger.open_questions(case)} == set(ids.values())
    assert receipt(client, case, pair["source_id"]) == frozen
    rebuild(database, case)
    assert projection(database, case) == links
    _, restored = export_import(client, case)
    observations(client, database, restored, rows, docs, restored=True)
    remove(client, case, docs[drop])
    assert funds(client, case) == (0, [])
    assert not source_ledger.open_questions(case)
    left = second if first == drop else first
    survivors = projection(database, case)
    assert len(survivors) == 2 and all(r["paired"] for r in survivors)
    assert {str(r["flow_id"]) for r in survivors} == {ids[k] for k in left}
    assert {str(r["batch_id"]) for r in survivors} == {str(docs[left]["batch_id"])}
    assert upload(client, case, rows, drop)["batch_id"] != docs[drop]["batch_id"]
    again = observations(client, database, case, rows, docs)
    assert all(again[k] == ids[k] for k in left)


@pytest.mark.parametrize("descending", [True, False])
def test_late_receipt_reuses_live_positions_before_allocating(client, database, make_case, descending):
    case, rows = make_case(), ledger()
    url = f"/api/v1/cases/{case}/imports"
    raw = _csv(HEAD, [rows["S"], rows["R"]])
    views = [client.post(url + "/preview", files={"file": (name, raw)}).raise_for_status().json()
             for name in ("one.csv", "two.csv")]
    early, late = sorted(views, key=lambda v: v["import_id"], reverse=descending)

    def commit(view):
        done = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
        assert done["stage"] == "done" and account_identity.wait_idle(60)
        assert client.get(f"/api/v1/cases/{case}/sources/{view['import_id']}/file").raise_for_status().content == raw
        return done["result"]

    first = commit(early)
    upload(client, case, rows, "P")
    assert funds(client, case) == (3, [{"currency": "CNY", "amount": "21.57"}])
    frozen = receipt(client, case, first["source_id"])

    def linked(doc):
        return {r["source_row"]: r["flow_id"] for r in projection(database, case) if r["source_id"] == doc["source_id"]}

    ids = linked(first)
    assert set(ids) == {1, 2} and len(set(ids.values())) == 2
    refreshed = client.post(f"{url}/{late['import_id']}/preview",
                            json={"mode": late["mode"], "mapping": late["mapping"]}).raise_for_status().json()
    assert refreshed["import_id"] == late["import_id"]
    other = commit(refreshed)
    rebuild(database, case)
    assert linked(other) == linked(first) == ids and receipt(client, case, first["source_id"]) == frozen
    assert funds(client, case) == (3, [{"currency": "CNY", "amount": "21.57"}])
    removed, kept = (first, other) if descending else (other, first)
    remove(client, case, removed)
    assert linked(kept) == ids and not linked(removed)
    assert funds(client, case) == (3, [{"currency": "CNY", "amount": "21.57"}])


def test_competitor_instants_determine_each_original_even_when_gross_is_unchanged(client, database, make_case):
    rows, case = {}, make_case()
    for index, (keys, clock) in enumerate([("SPR", "09:15:01+08:00"), ("ABC", "09:15:01+07:00"),
                                           ("XYZ", "10:15:01+09:00")], 1):
        for key, row in zip(keys, ledger().values()):
            row[1], row[2] = f"620054320000000{index}", f"620012340000009{index}"
            row[8] += str(index)
            row[0] += "+08:00"
            rows[key] = row
        rows[keys[1]][0] = "2026-08-12 " + clock
    original = upload(client, case, rows, "SRACXZ")
    frozen = receipt(client, case, original["source_id"])
    rival = upload(client, case, rows, "PBY")
    # UTC S/R in all books are 01:10:01/01:20:01. Only B at 02:15:01 is too late.
    expected = []
    for key in "SPRBXYZ":
        wall, own, other, way, _, _, _, currency, number, _ = rows[key]
        at = datetime.fromisoformat(wall)
        expected.append((own, number, currency, Decimal("7.19"), own if way == "出" else other,
                         other if way == "出" else own, at.astimezone(timezone.utc).replace(tzinfo=None),
                         at.replace(tzinfo=None), wall, wall[-6:]))
    _, restored = export_import(client, case)
    for cid in (case, restored):
        cold_reopen(database)
        assert funds(client, cid) == (7, [{"currency": "CNY", "amount": "50.33"}])
        got = database.q_raw("""select self_account,trade_no,currency,amount,payer_account,payee_account,
            trade_time_utc,trade_time,trade_time_original,trade_time_offset
            from source_effective_flows where case_id=?""", [cid])
        assert sorted(tuple(r.values()) for r in got) == sorted(expected)
    assert receipt(client, case, original["source_id"]) == frozen
    remove(client, case, rival)
    assert funds(client, case) == (0, [])


def test_another_issued_return_can_discharge_one_claim_without_merging_it(client, database, make_case):
    case, rows = make_case(), ledger()
    rows["T"] = posted("09:16:01", "", flag="进", mark="冲正", number=rows["P"][8])
    upload(client, case, rows, "SR")
    upload(client, case, rows, "PR")
    before = observations(client, database, case, rows, ["SR", "PR"])
    later = upload(client, case, rows, "T")
    assert funds(client, case) == (0, [])
    links = projection(database, case)
    assert len(links) == 5 and all(link["paired"] for link in links)
    assert len({link["flow_id"] for link in links}) == 4
    assert not source_ledger.open_questions(case)
    remove(client, case, later)
    assert observations(client, database, case, rows, ["SR", "PR"]) == before


def test_two_different_issued_returns_cancel_two_different_debits(client, database, make_case):
    rows, case = ledger(), make_case()
    rows["T"] = rows["R"].copy()
    rows["T"][8] = "BACK2026081200004"
    for name in ("PR", "ST"):
        upload(client, case, rows, name)
    rebuild(database, case)
    assert not projection(database, case)
    assert not source_ledger.open_questions(case)
    assert funds(client, case) == (0, [])


@pytest.mark.parametrize("order", ["AP", "PA"])
def test_balance_omitted_on_one_numbered_print_stays_absent(client, database, make_case, order):
    rows, case = ledger(), make_case()
    rows["A"] = rows["S"].copy()
    rows["S"][9] = "92.81"
    original = upload(client, case, rows, "SR")
    frozen = receipt(client, case, original["source_id"])
    docs = {}
    for key in order:
        docs[key] = upload(client, case, rows, key)
        if len(docs) == 1:
            assert funds(client, case) == ((0, []) if key == "A" else (3, [{"currency": "CNY", "amount": "21.57"}]))
    _, restored = export_import(client, case)
    for cid in (case, restored):
        rebuild(database, cid)
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert (stats["flows"], stats["amount_totals"]) == (3, [{"currency": "CNY", "amount": "21.57"}])
        observed = database.q_raw("""select p.filename,r.source_row,f.trade_no,f.balance,f.amount,f.currency,
                    f.payer_account,f.payee_account,coalesce(d.kept_id,f.id) representative
                from source_effective_flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
                join import_sources p on p.case_id=s.case_id and p.source_id=s.source_id
                join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
                left join same_side_folds d on d.case_id=f.case_id and d.flow_id=f.id
                where f.case_id=? order by p.filename,r.source_row""", [cid])
        assert len(observed) == 4 and len({v["representative"] for v in observed}) == 3
        assert observed[0]["representative"] == observed[2]["representative"]
        for row, name, position, key in zip(observed, ("A", "P", "SR", "SR"), (2, 2, 2, 3), "APSR"):
            value = rows[key]
            assert (row["filename"], row["source_row"], row["trade_no"], row["balance"]) == (
                name + ".csv", position, value[8], Decimal("92.81") if key == "S" else None)
            assert (row["amount"], row["currency"]) == (Decimal("7.19"), "CNY")
            assert [row["payer_account"], row["payee_account"]] == (value[2:0:-1] if key == "R" else value[1:3])
    assert receipt(client, case, original["source_id"]) == frozen
    remove(client, case, docs["A"])
    observations(client, database, case, rows, ["SR", "P"])


def test_already_separate_receipt_ids_are_folded_without_rewriting_either_source(
        client, database, make_case, monkeypatch):
    case, rows = make_case(), ledger()
    upload(client, case, rows, "P")
    owner = upload(client, case, rows, "SR")
    reopen = source_ledger.reopen_held

    def earlier_empty_index(cid, legs, copies):
        # Reproduce the previous empty print index at allocation only. The
        # ordinary parser and writer still validate each member and journal.
        reopen(cid, legs, {leg["record_no"]: set() for leg in legs})

    with monkeypatch.context() as prior:
        prior.setattr(source_ledger, "reopen_held", earlier_empty_index)
        copy = upload(client, case, rows, "SR")
    before = projection(database, case)
    assert len({r["flow_id"] for r in before}) == 5
    snapshots = {d["source_id"]: receipt(client, case, d["source_id"]) for d in (owner, copy)}
    rebuild(database, case)
    assert projection(database, case) == before
    assert all(receipt(client, case, sid) == frozen for sid, frozen in snapshots.items())
    _, restored = export_import(client, case)
    for cid in (case, restored):
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert (stats["flows"], stats["amount_totals"]) == (3, [{"currency": "CNY", "amount": "21.57"}])
        assert len({r["flow_id"] for r in projection(database, cid)}) == 5
        assert len({r["fact"] for r in source_ledger.open_questions(cid)}) == 3
    remove(client, case, owner)
    assert {r["flow_id"] for r in projection(database, case)} == {
        r["flow_id"] for r in before if r["source_id"] != owner["source_id"]}
    assert funds(client, case) == (3, [{"currency": "CNY", "amount": "21.57"}])


def test_longer_member_with_a_zero_and_an_existing_credit_id(client, database, make_case):
    rows, case = ledger(), make_case()
    rows["Z"] = posted("09:04:01", "成功", number="0000000", balance="0.00")
    rows["Z"][4] = "0.00"
    existing = upload(client, case, rows, "R")
    assert funds(client, case) == (1, [{"currency": "CNY", "amount": "7.19"}])
    credit = existing["rows"][2]["flow_id"]
    held = upload(client, case, rows, "ZSR")
    assert funds(client, case) == (0, [])
    upload(client, case, rows, "PR")
    assert funds(client, case) == (3, [{"currency": "CNY", "amount": "21.57"}])
    links = projection(database, case)
    assert len([r for r in links if str(r["flow_id"]) == str(credit)]) == 3
    assert {r["amount"] for r in links} == {Decimal("0.00"), Decimal("7.19")}
    assert [(r["source_row"], r["reason_code"]) for r in held["rows"].values() if r["reason_code"] == "reversal_pair"] == [
        (3, "reversal_pair"), (4, "reversal_pair")]
    remove(client, case, held)
    assert funds(client, case) == (0, [])


def test_zero_balance_and_placeholder_number_do_not_identify_a_return():
    from app import case_reversals

    empty = dict(number="0000-0000", balance="0.00")
    assert not case_reversals._same_posting(empty, empty)
    real = dict(empty, number="BACK2026081200003")
    assert case_reversals._same_posting(real, real)
    assert not case_reversals._same_posting(real, dict(real, number="BACK2026081200004"))


def test_an_offset_is_not_a_wall_clock_and_microseconds_order_active_returns(client, database, make_case):
    case, rows = make_case(), {}
    for n, (pair, paid, returned) in enumerate([
            ("SR", "09:10:01", "09:20:01+08:00"),
            ("UV", "09:10:01.000001+08:00", "01:10:01.000002Z"),
            ("XY", "01:10:01.000002Z", "09:10:01.000001+08:00")], 1):
        for k, entry, stamp in zip(pair, ("S", "R"), (paid, returned)):
            row = ledger()[entry]
            row[0] = "2026-08-12 " + stamp
            row[1], row[2] = f"620054320000000{n}", f"620012340000009{n}"
            row[8] += str(n)
            rows[k] = row
    upload(client, case, rows, "SUX")
    upload(client, case, rows, "RVY")
    rebuild(database, case)
    # S/R cannot be ordered. V follows U by one microsecond, Y precedes X by one.
    assert funds(client, case) == (4, [{"currency": "CNY", "amount": "28.76"}])
    actual = database.q_raw("select self_account,trade_no,trade_time_utc from source_effective_flows where case_id=?", [case])
    assert {(r["self_account"], r["trade_no"]) for r in actual} == {(rows[k][1], rows[k][8]) for k in "SRXY"}
    assert [r["trade_no"] for r in actual if r["trade_time_utc"] is None] == [rows["S"][8]]


def test_two_historical_pairs_need_existing_readback_authority(client, database, make_case, monkeypatch):
    from app import reversal_support
    from test_reversal_status_upgrade import previous

    case, rows = make_case(), ledger()
    # The two old journals alone do not authorize any new original access.
    with monkeypatch.context() as old:
        previous(old)
        documents = [upload(client, case, rows, name) for name in ("SR", "PR")]
    frozen = {d["source_id"]: receipt(client, case, d["source_id"]) for d in documents}
    assert all(readings["amount_sign"] == "amount-sign-reading-v32" and
               all(reversal_support.FIELD not in details for _, _, details in entries)
               for readings, entries in frozen.values())

    def proofs(cid):
        return database.q_raw("select source_id,record_no from reversal_readbacks where case_id=?", [cid])

    assert not proofs(case) and not projection(database, case)
    _, early = export_import(client, case)
    assert not proofs(early) and not projection(database, early)
    for cid in (case, early):
        questions = source_ledger.open_questions(cid)
        assert len(questions) == 4 and all(q["state"] == "left_out" and q["flow_id"] is None for q in questions)
    # An ordinary active registration supplies the same pre-existing
    # readback trigger as a single historical pair. The package has no original.
    upload(client, case, rows, "R")
    assert len(proofs(case)) == 4
    observations(client, database, case, rows, ["SR", "PR", "R"])
    assert all(receipt(client, case, sid) == original for sid, original in frozen.items())
    _, restored = export_import(client, case)
    assert len(proofs(restored)) == 4
    observations(client, database, restored, rows, ["SR", "PR", "R"], restored=True)
    assert not proofs(early) and not projection(database, early)
