"""Synthetic original books, with independent amounts, positions and active support."""
from collections import Counter
from decimal import Decimal
import json

import pytest

from app import account_identity, event_resolution as events
from test_cross_source_support import cold_reopen
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted, archive, complete, preview
from test_mirror_pending_groups import export_import


@pytest.fixture
def paths(monkeypatch):
    """Observe actual branches, including a full fallback *inside* a delta."""
    calls = []
    incremental, full, resolve = events._incremental, events._full_rebuild, events.resolve

    def delta(case_id, sources):
        calls.append((case_id, "delta", tuple(sources)))
        return incremental(case_id, sources)

    def replay(case_id, **options):
        calls.append((case_id, "full", ()))
        return full(case_id, **options)

    def groups(rows, **options):
        proofs = (json.loads(row["evidence"]) for row in rows)
        calls.append((None, "resolve", Counter((p["business_scope"], p["reference"]) for p in proofs)))
        return resolve(rows, **options)

    monkeypatch.setattr(events, "_incremental", delta)
    monkeypatch.setattr(events, "_full_rebuild", replay)
    monkeypatch.setattr(events, "resolve", groups)
    return calls


def branches(paths, cid):
    return [name for case, name, _ in paths if case == cid]


def book(client, cid, *files):
    receipt = accepted(client, cid, list(files), scope_bank=None)[1]
    assert account_identity.wait_idle(30) and account_identity.unread(cid) is None
    return receipt


def withdraw(client, cid, receipt, *, batch=False):
    if batch:
        response = client.delete(f"/api/batches/{receipt['batch_id']}", params={"case_id": cid})
    else:
        response = client.delete(f"/api/v1/cases/{cid}/sources/{receipt['source_id']}/operation",
                                 params={"expected_batch_id": str(receipt["batch_id"])})
    assert response.status_code == 200, response.text
    assert account_identity.wait_idle(30) and account_identity.unread(cid) is None


def payment(index, amount="10.01", currency="CNY", *, payer="SYN-A", payee="SYN-B"):
    return [transaction(own, 交易流水号=f"SYN-{index}-{own}", 跨账簿事件参考号=f"SYN-E{index}",
                        交易时间=f"2026-02-{index:02d} 10:00:00", 交易金额=amount, 交易币种=currency,
                        付款账号=payer, 收款账号=payee, 本笔交易后账面余额=balance, 记账顺序号=str(index))
            for own, balance in ((payer, "89.99"), (payee, "310.01"))]


def get(client, cid, path):
    return client.get(f"/api/v1/cases/{cid}/{path}").raise_for_status().json()


def check_books(client, cid, originals, confirmed, totals, *, conflicts=()):
    """Expected groups are stated by hand. Compare with the actual files, independent of allocated IDs."""
    observed = get(client, cid, "flows?granularity=observations")
    rows = {row["trade_no"]: row for row in observed["items"]}
    assert len(rows) == observed["total"] == len(originals)
    assert len({row["id"] for row in rows.values()}) == len(rows)
    groups, accounts = {}, {}
    for stated in originals:
        row = rows[stated["交易流水号"]]
        assert isinstance(row["id"], str)
        assert (row["raw_payer_account"], row["raw_payee_account"], row["raw_self_account"], row["trade_time"],
                row["currency"], row["amount"], row["balance"]) == (
            stated["付款账号"], stated["收款账号"], stated["本方账号"], stated["交易时间"],
            stated["交易币种"], stated["交易金额"], stated["本笔交易后账面余额"] or None)
        for role in ("payer", "payee", "self"):
            key = row[f"{role}_account"]
            assert key and accounts.setdefault(row[f"raw_{role}_account"], key) == key
        reference = stated["跨账簿事件参考号"]
        if reference in confirmed:
            assert row["event_state"] == "confirmed" and row["event_id"]
            assert groups.setdefault(reference, row["event_id"]) == row["event_id"]
        else:
            assert row["event_id"] is None
            assert row["event_state"] == ("conflict" if reference in conflicts else "unknown")
    assert len(set(accounts.values())) == len(accounts)
    assert set(groups) == set(confirmed) and len(set(groups.values())) == len(confirmed)
    stats = get(client, cid, "stats")
    listed = get(client, cid, "flows")
    assert stats["analysis_revision"] == listed["analysis_revision"] == observed["analysis_revision"]
    assert listed["funds"] == stats["funds"] == observed["funds"]
    assert stats["flows"] == listed["total"] == len(originals) - len(confirmed)
    assert stats["amount_totals"] == [dict(currency=currency, amount=amount) for currency, amount in totals]
    assert stats["funds"]["count"] == dict(lower=len(confirmed), upper=stats["flows"])
    expected = {event: {r["id"] for r in rows.values() if r["event_id"] == event} for event in groups.values()}
    assert {r["event_id"]: set(r["observation_ids"]) for r in listed["items"] if r["event_id"]} == expected
    assert all(r["balance"] is None for r in listed["items"] if r["event_id"])
    return rows, groups, stats["funds"]


def test_overlap_restart_withdrawal_and_package_match_clean_originals(client, database, make_case, paths):
    cid = make_case("Synthetic overlapping ledgers")
    a, b = payment(1)
    dollars = payment(2, "0.03", "USD", payer="SYN-B", payee="SYN-A")
    large = payment(3, "9007199254740993.13", payer="SYN-C", payee="SYN-D")
    large[0]["本笔交易后账面余额"], large[1]["本笔交易后账面余额"] = "0.01", "9007199254740993.14"
    original = (("first.csv", csv_rows([a])), ("other.csv", csv_rows([*dollars, *large])))
    overlap = (("both.csv", csv_rows([b, a])),)
    totals = [("CNY", "9007199254741003.14"), ("USD", "0.03")]
    first = book(client, cid, *original)
    assert branches(paths, cid) == ["full"]
    before, other, _ = check_books(client, cid, [a, *dollars, *large], {"SYN-E2", "SYN-E3"}, totals)
    paths.clear()
    second = book(client, cid, *overlap)
    assert (second["ok"], second["rows_dup"]) == (1, 1)
    assert paths == [(cid, "delta", (second["source_id"],)),
                     (None, "resolve", Counter({("Synthetic transfer 2026", "SYN-E1"): 3}))]
    all_rows = [a, b, *dollars, *large]
    references = {"SYN-E1", "SYN-E2", "SYN-E3"}
    after, groups, funds = check_books(client, cid, all_rows, references, totals)
    assert other.items() <= groups.items()
    assert all(after[key]["id"] == row["id"] for key, row in before.items())
    assert funds["totals"] == [dict(currency=c, amount=v, lower=v, upper=v) for c, v in totals]
    anchor = after[a["交易流水号"]]["id"]

    def supports(case, flow, *, available=True):
        links = get(client, case, f"flows/{flow}/sources")
        assert links["total"] == len(links["items"])
        assert all(item["source_available"] is available for item in links["items"])
        return sorted((item["member_path"], item["member_row"], item["source_row"], item["observation_account"],
                       item["observation_amount"], item["observation_balance"]) for item in links["items"])

    kept = [("both.csv", 2, 1, "SYN-B", "10.01", "310.01"), ("both.csv", 3, 2, "SYN-A", "10.01", "89.99")]
    assert supports(cid, anchor) == [*kept, ("first.csv", 2, 1, "SYN-A", "10.01", "89.99")]
    metadata = events.ledger_metadata(cid, [anchor])[anchor]
    assert metadata["source_ids"] == sorted([first["source_id"], second["source_id"]])
    assert len(metadata["order_scopes"]) == 2 and metadata["posting_order"] == "1"
    # One new case, one commit of exactly the same CSV bytes. No copied projections.
    clean = make_case("Synthetic fresh books")
    book(client, clean, *original, *overlap)
    assert branches(paths, clean) == ["full"]
    assert check_books(client, clean, all_rows, references, totals)[1:] == (groups, funds)
    cold_reopen(database)
    assert check_books(client, cid, all_rows, references, totals) == (after, groups, funds)
    paths.clear()
    withdraw(client, cid, first)
    assert branches(paths, cid)[0] == "delta" and "full" not in branches(paths, cid)
    pair = [a, b], {"SYN-E1"}, [("CNY", "10.01")]
    remaining, active, _ = check_books(client, cid, *pair)
    assert remaining[a["交易流水号"]]["id"] == anchor and active["SYN-E1"] == groups["SYN-E1"]
    assert supports(cid, anchor) == kept
    retained = events.ledger_metadata(cid, [anchor])[anchor]
    assert retained["source_ids"] == [second["source_id"]] and retained["balance_kind"] == "post_book"
    assert len(retained["order_scopes"]) == 1 and set(retained["order_scopes"]) < set(metadata["order_scopes"])
    journal = get(client, cid, f"imports/{second['source_id']}/review?member_path=both.csv&view=all")
    assert {row["source_row"]: [cell["value"] for cell in row["original"] if cell["column"] in (1, 10)]
            for row in journal["items"]} == {2: ["SYN-1-SYN-B", "310.01"], 3: ["SYN-1-SYN-A", "89.99"]}
    _, restored = export_import(client, cid)
    assert account_identity.wait_idle(30)
    assert branches(paths, int(restored)) == ["full"]
    copied, restored_groups, _ = check_books(client, restored, *pair)
    assert restored_groups == active
    copied_anchor = copied[a["交易流水号"]]["id"]
    assert copied_anchor != anchor and supports(restored, copied_anchor, available=False) == kept
    paths.clear()
    withdraw(client, cid, second, batch=True)
    assert branches(paths, cid)[0] == "delta"
    assert not events.members(cid) and events.summary(cid)["confirmed_amount_totals"] == []
    assert get(client, cid, "flows")["items"] == [] and get(client, cid, "stats")["flows"] == 0
    assert check_books(client, restored, *pair)[1] == active


def test_withdrawing_a_damaged_link_cannot_leave_its_event_counted(client, database, make_case, paths):
    cid = make_case("Synthetic departing dependency")
    departing = book(client, cid, ("first.csv", csv_rows(payment(1))))
    kept = ("kept.csv", csv_rows(payment(2, "0.03", "USD")))
    book(client, cid, kept)
    assert branches(paths, cid) == ["full", "delta"]
    # Both rows are about to disappear. Checking only the *next* cache
    # cannot establish which old memberships have to go.
    database.x("update event_observation_cache set flow_id=null where case_id=? and source_id=?",
               [cid, departing["source_id"]])
    paths.clear()
    withdraw(client, cid, departing)
    result = events.summary(cid)
    assert result["confirmed_amount_totals"] == [{"currency": "USD", "amount": "0.03"}]
    assert (result["observed_entries"], result["confirmed_entries"], result["unknown_entries"]) == (2, 2, 0)
    assert len(events.members(cid)) == 2
    assert branches(paths, cid)[-1] == "full"


def test_retained_cache_cannot_substitute_another_valid_declaration(client, database, make_case, paths):
    cid = make_case("Synthetic substituted reference")
    first = ("first.csv", csv_rows(payment(1)))
    second = ("second.csv", csv_rows(payment(2, "1.17")))
    booked = book(client, cid, first, second)
    assert len(events.members(cid)) == 4
    # Leave count, source, link, effective facts and the evidence's own
    # digest valid. The original on the other side still says SYN-E1.
    database.x("""update event_observation_cache a set evidence=b.evidence,reference_key=b.reference_key
        from event_observation_cache b where a.case_id=? and b.case_id=a.case_id
          and a.source_id=? and b.source_id=a.source_id and a.record_no=1 and b.record_no=3""",
        [cid, booked["source_id"]])
    paths.clear()
    again = book(client, cid, second)
    assert again["ok"] == 0 and again["rows_dup"] == 2
    assert events.summary(cid)["confirmed_amount_totals"] == [{"currency": "CNY", "amount": "11.18"}]
    assert [m["status"] for m in events.members(cid)] == ["confirmed"] * 4
    assert branches(paths, cid)[-1] == "full"


def test_unhinted_return_of_a_record_missing_from_the_old_cache(client, database, make_case, paths):
    cid = make_case("Synthetic restored unresolved record")
    pair = payment(1)
    file = ("three.csv", csv_rows([*pair, dict(pair[0], 交易金额="invalid")]))
    receipt = book(client, cid, file)
    assert events.summary(cid)["unresolved_reference_observations"] == 1
    # A legacy journal loses one active row, then gets that very row back.
    # No file, parser, source activation, links or retained facts change.
    location = [cid, receipt["source_id"]]
    change = "update import_records set disposition=? where case_id=? and source_id=? and record_no=3"
    with database.transaction():
        database.x(change, ["removed", *location])
        events.rebuild(cid, ledgers_read=True, changed_sources=[receipt["source_id"]])
    assert events.summary(cid)["confirmed_amount_totals"] == [{"currency": "CNY", "amount": "10.01"}]
    paths.clear()
    with database.transaction():
        database.x(change, ["unresolved", *location])
        events.rebuild(cid, ledgers_read=True, changed_sources=[])
    assert events.summary(cid)["confirmed_events"] == 0
    assert events.summary(cid)["conflict_entries"] == 2 and branches(paths, cid)[-1] == "full"
    fresh = make_case("Synthetic entire unresolved journal")
    book(client, fresh, file)
    assert events.summary(fresh)["unresolved_reference_observations"] == 1
    assert get(client, cid, "stats")["funds"] == get(client, fresh, "stats")["funds"]


def test_restart_replaces_previous_projection_and_malformed_cache_from_journal(client, database, make_case, paths):
    cid = make_case("Synthetic previous projection on disk")
    pair = payment(2)
    book(client, cid, ("both.csv", csv_rows(pair)))
    other = make_case("Synthetic intact sibling")
    book(client, other, ("both.csv", csv_rows(payment(2, "0.01", "USD"))))
    original = database.q_raw("select * from import_records where case_id=? order by record_no", [cid])
    previous = events.summary(cid)
    # A former projection could retain a confirmed peer after withdrawing
    # a damaged link. Recovery must not wait until the next user write.
    with database.transaction():
        database.x("update event_projection_cache_state set version='event-observation-cache-v3' where case_id=?", [cid])
        database.x("delete from event_members where case_id=? and flow_id=(select min(id) from flows where case_id=?)",
                   [cid, cid])
    paths.clear()
    cold_reopen(database)
    assert len(events.members(cid)) == 2 and branches(paths, cid) == ["full"]
    assert events.summary(cid) == previous
    database.x("update event_observation_cache set evidence='{' where case_id=? and record_no=1", [cid])
    paths.clear()
    cold_reopen(database)
    assert events.summary(cid) == previous and branches(paths, cid) == ["full"]
    # Damage the output alone, keeping row counts and the cache version.
    # The public list must not display the wrong amount on its first read.
    database.x("update resolved_events set amount=10.02 where case_id=?", [cid])
    paths.clear()
    cold_reopen(database)
    assert get(client, cid, "flows")["amount_totals"] == [{"currency": "CNY", "amount": "10.01"}]
    assert branches(paths, cid) == ["full"] and not branches(paths, other)
    assert get(client, other, "flows")["amount_totals"] == [{"currency": "USD", "amount": "0.01"}]
    assert database.q_raw("select * from import_records where case_id=? order by record_no", [cid]) == original
    check_books(client, cid, pair, {"SYN-E2"}, [("CNY", "10.01")])


def test_conflict_cannot_be_downgraded_by_registration_order():
    # One unresolved declaration vetoes this group even when another
    # declaration has an incomplete endpoint. A source UUID is not a vote.
    proof = json.dumps(dict(policy=events.POLICY, issuer="Synthetic issuer", channel="Synthetic clearing",
                            business_scope="Synthetic 2026", reference="SYN-113"))
    unknown = dict(evidence=proof, flow_id=1, effective=True, payer_account="SYN-A", payee_account="SYN-B",
                   self_account="SYN-A", currency="CNY", amount=Decimal("10.01"),
                   trade_time="2026-02-01 10:00:00", typed_accounts=False)
    unresolved = dict(evidence=proof, flow_id=None, effective=False)
    for rows in ([unknown, unresolved], [unresolved, unknown]):
        resolved, members = events.resolve(rows)
        assert not resolved and members == [dict(flow_id="1", event_id=None, status="conflict",
                                                reason="unresolved_or_excluded_observation")]


def test_an_unresolved_claim_keeps_incomplete_books_apart_in_either_order(client, make_case, paths):
    pair = [dict(row, 付款人开户行="", 收款人开户行="", 本方开户银行="") for row in payment(1)]
    invalid = dict(pair[0], 交易金额="unreadable")
    for n, rows in enumerate(([invalid, *pair], [*pair, invalid])):
        cid = make_case(f"Synthetic registration order {n}")
        book(client, cid, ("untyped.csv", csv_rows(rows)))
        assert branches(paths, cid) == ["full"]
        assert events.summary(cid)["unresolved_reference_observations"] == 1
        assert {m["reason"] for m in events.members(cid)} == {"unresolved_or_excluded_observation"}
        _, _, funds = check_books(client, cid, pair, set(), [("CNY", "20.02")], conflicts={"SYN-E1"})
        assert funds["count"] == {"lower": 0, "upper": 2}


def test_scope_bridges_follow_the_complete_old_and_new_component(client, make_case, paths):
    cid = make_case("Synthetic connected postings")
    # The printed number is the same in five separate domains. Each file
    # below gives an existing posting a declaration in another domain.
    pairs = [[dict(row, 参考号业务域=f"Scope {n}", 跨账簿事件参考号="SYN-R113") for row in payment(n)]
             for n in range(1, 6)]
    originals = ("books.csv", csv_rows([row for pair in pairs for row in pair]))
    book(client, cid, originals)
    assert events.summary(cid)["confirmed_events"] == 5

    def links(*indices):
        return csv_rows([dict(pairs[n - 1][1], 参考号业务域=f"Scope {n + 1}") for n in indices])

    def component(case):
        page = get(client, case, "flows?granularity=observations")
        assert page["total"] == 10 and page["cnt"] == 9
        assert page["amount_totals"] == [dict(currency="CNY", amount="90.09")]
        assert {r["trade_no"]: r["event_state"] for r in page["items"]} == {
            r["交易流水号"]: "confirmed" if n == 5 else "conflict"
            for n, pair in enumerate(pairs, 1) for r in pair}
        return page["funds"]

    outside = ("outer.csv", links(1, 3))
    inside = ("middle.csv", links(2))
    ends = book(client, cid, outside)
    assert (ends["ok"], ends["rows_dup"]) == (0, 2)
    paths.clear()
    joined = book(client, cid, inside)
    assert (joined["ok"], joined["rows_dup"]) == (0, 1)
    assert paths == [(cid, "delta", (joined["source_id"],)),
                     (None, "resolve", Counter({(f"Scope {n}", "SYN-R113"): count
                                               for n, count in enumerate((2, 3, 3, 3), 1)}))]
    assert events.summary(cid)["confirmed_events"] == 1
    assert events.summary(cid)["conflict_entries"] == 8
    paths.clear()
    repeat = ("tail.csv", csv_rows([pairs[3][0]]))
    tail = book(client, cid, repeat)
    assert paths == [(cid, "delta", (tail["source_id"],)),
                     (None, "resolve", Counter({(f"Scope {n}", "SYN-R113"): count
                                               for n, count in enumerate((2, 3, 3, 4), 1)}))]
    clean = make_case("Synthetic connected books in one upload")
    book(client, clean, originals, outside, inside, repeat)
    assert branches(paths, clean) == ["full"]
    assert component(cid) == component(clean)
    paths.clear()
    withdraw(client, cid, joined)
    assert paths == [(cid, "delta", (joined["source_id"],)),
                     (None, "resolve", Counter({(f"Scope {n}", "SYN-R113"): count
                                               for n, count in enumerate((2, 3, 2, 4), 1)}))]
    assert events.summary(cid)["conflict_entries"] == 8
    withdraw(client, cid, ends)
    assert "full" not in branches(paths, cid)
    assert events.summary(cid)["confirmed_events"] == 5
    assert events.summary(cid)["reference_observations"] == 11


def test_competitors_displace_the_pair_atomically_and_withdraw(client, database, make_case, paths, monkeypatch):
    cid = make_case("Synthetic competing postings")
    pair = payment(1)
    # The same amount and clock, but paid to someone else, and in the other direction.
    rivals = [payment(1, payee="SYN-C")[1],
              dict(payment(1, payer="SYN-B", payee="SYN-A")[0], 交易流水号="SYN-REV113")]
    rivals[0]["本笔交易后账面余额"] = ""
    original = ("two.csv", csv_rows(pair))
    additional = ("different.csv", csv_rows(rivals))
    book(client, cid, original)
    exact = pair, {"SYN-E1"}, [("CNY", "10.01")]
    rows, groups, funds = check_books(client, cid, *exact)
    client.post("/api/track", json={"case_id": cid, "flow_ids": [r["id"] for r in rows.values()]}).raise_for_status()

    def canvas():
        return client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()

    def stored():
        tables = ("flows", "batches", "flow_sources", "import_sources", "import_records", "import_source_operations",
                  "evidence_sources", "resolution_state", "event_observation_cache", "event_projection_cache_state",
                  "event_members", "resolved_events", "event_state", "analysis_state", "tracked_flows")
        return {name: database.q_raw(f"select * from {name} where case_id=? order by all", [cid]) for name in tables}

    before = canvas()
    assert before["edges"][0]["total"] == "10.01" and before["funds"] == funds
    previous = stored()
    paths.clear()
    write, failed = database.x, []

    def interrupt(sql, *params):
        result = write(sql, *params)
        if sql.startswith("insert into event_projection_cache_state"):
            failed.append(True)
            raise RuntimeError("Synthetic failure after the projection marker")
        return result

    view = preview(client, cid, [additional], scope_bank=None)
    with monkeypatch.context() as failure:
        failure.setattr(database, "x", interrupt)
        assert complete(client, cid, view)["stage"] == "error"
    assert failed == [True] and branches(paths, cid) == ["delta"]
    assert stored() == previous
    cold_reopen(database)
    assert canvas()["analysis_revision"] == before["analysis_revision"]
    assert check_books(client, cid, *exact)[1:] == (groups, funds)

    paths.clear()
    competing = book(client, cid, additional)
    assert branches(paths, cid) == ["delta"]
    four = [*pair, *rivals], set(), [("CNY", "40.04")]
    disputed = check_books(client, cid, *four, conflicts={"SYN-E1"})[2]
    assert disputed["totals"] == [dict(currency="CNY", amount=None, lower="0.00", upper="40.04")]
    selected = canvas()
    assert selected["analysis_revision"] != before["analysis_revision"]
    assert selected["edges"][0]["total"] == "20.02"
    assert selected["funds"]["count"] == {"lower": 0, "upper": 2}
    assert selected["case_event_summary"]["conflict_entries"] == 4
    fresh = make_case("Synthetic no prior pair")
    book(client, fresh, additional, original)
    assert branches(paths, fresh) == ["full"]
    assert check_books(client, fresh, *four, conflicts={"SYN-E1"})[2] == disputed
    previous = stored()
    failed.clear()
    paths.clear()
    with monkeypatch.context() as failure:
        failure.setattr(database, "x", interrupt)
        with pytest.raises(RuntimeError, match="Synthetic failure after the projection marker"):
            withdraw(client, cid, competing, batch=True)
    assert failed == [True] and branches(paths, cid) == ["delta"]
    assert account_identity.wait_idle(30)
    assert stored() == previous
    assert canvas()["analysis_revision"] == selected["analysis_revision"]
    assert get(client, cid, "stats")["funds"] == disputed
    paths.clear()
    withdraw(client, cid, competing, batch=True)
    assert "delta" in branches(paths, cid) and "full" not in branches(paths, cid)
    assert check_books(client, cid, *exact)[1:] == (groups, funds)
    assert canvas()["funds"] == funds


def test_reversal_removes_one_side_and_reinstates_it_on_withdrawal(client, database, make_case, paths):
    cid = make_case("Synthetic withdrawn reversal")
    debit, credit = payment(4)
    original = ("payment.csv", csv_rows([debit, credit]))
    reversal = dict(交易时间="2026-02-04 10:06:00", 本方账号="SYN-A", 对方账号="SYN-B",
                    本方开户银行="Synthetic bank", 对方开户行="Synthetic bank", 收付标志="进", 交易金额="10.01",
                    币种="CNY", 余额="100.00", 交易流水号="SYN-RETURN113", 摘要="冲正 原交易流水号：SYN-4-SYN-A")
    undo = ("back.csv", csv_rows([reversal]))
    book(client, cid, original)
    exact = [debit, credit], {"SYN-E4"}, [("CNY", "10.01")]
    before, groups, funds = check_books(client, cid, *exact)
    paths.clear()
    back = book(client, cid, undo)
    assert branches(paths, cid) == ["delta", "full"]

    def remaining(case):
        paired = database.q_raw("""select r.role,f.trade_no,f.balance from case_reversals r join flows f
            on f.case_id=r.case_id and f.id=r.flow_id where r.case_id=? and r.paired order by r.role""", [case])
        assert paired == [dict(role="reversal", trade_no="SYN-RETURN113", balance=Decimal("100.00")),
                          dict(role="reversed", trade_no="SYN-4-SYN-A", balance=Decimal("89.99"))]
        result = events.summary(case)
        assert (result["confirmed_entries"], result["excluded_reference_entries"], result["conflict_entries"],
                result["observed_entries"], result["unknown_entries"]) == (0, 1, 1, 1, 0)
        page = get(client, case, "flows?granularity=observations")
        assert page["total"] == 3 and page["cnt"] == 1
        assert page["amount_totals"] == [dict(currency="CNY", amount="10.01")]
        assert {r["trade_no"]: r["source_ledger"]["economic_effect"] for r in page["items"] if r["source_ledger"]} == {
            "SYN-4-SYN-A": "paired_cancellation", "SYN-RETURN113": "paired_cancellation"}
        [kept] = [r for r in page["items"] if not r["source_ledger"]]
        assert (kept["trade_no"], kept["balance"], kept["event_state"]) == ("SYN-4-SYN-B", "310.01", "conflict")
        return page["funds"]

    disputed = remaining(cid)
    clean = make_case("Synthetic simultaneous reversal")
    book(client, clean, undo, original)
    assert remaining(clean) == disputed
    paths.clear()
    withdraw(client, cid, back)
    assert branches(paths, cid)[0] == "full"
    after, restored, current = check_books(client, cid, *exact)
    assert (restored, current) == (groups, funds)
    assert {k: row["id"] for k, row in before.items()} == {k: row["id"] for k, row in after.items()}


def plain(client, cid, file):
    from test_posting_prints import load
    result = load(client, cid, file)
    assert account_identity.wait_idle(30) and account_identity.unread(cid) is None
    return result


def test_colliding_prints_keep_the_entry_and_only_the_supported_counterparty(client, make_case, paths):
    from test_counterparty_copies import C, OWN, print_of
    from test_posting_prints import carried

    blank, named, rival = carried("csv", [print_of(name) for name in ("blank", "C", "D")])
    cid = make_case("Synthetic conflicting payees")

    def visible(case, party, sources):
        page = get(client, case, "flows?granularity=observations")
        assert page["cnt"] == page["total"] == 2
        assert page["amount_totals"] == [{"currency": "CNY", "amount": "150.00"}]
        [row] = [item for item in page["items"] if item["trade_no"] == "SYN-88"]
        assert (row["payer_account"], row["payee_account"], row["amount"], row["balance"]) == (
            OWN, party, "50.00", "950.00")
        assert row["event_id"] is None and page["funds"]["confirmed_event_count"] == 0
        links = get(client, case, f"flows/{row['id']}/sources")
        assert sorted((item["filename"], item["member_row"]) for item in links["items"]) == [
            (name, 3) for name, _ in sources]
        return row["id"], page["funds"]

    plain(client, cid, blank)
    previous = visible(cid, "", [blank])
    supported = plain(client, cid, named)
    assert visible(cid, C, [blank, named]) == previous
    answer = plain(client, cid, rival)
    assert branches(paths, cid) == ["full", "delta", "delta"]
    assert all(name != "resolve" for _, name, _ in paths)
    assert visible(cid, "", [blank, named, rival]) == previous
    withdraw(client, cid, answer)
    assert visible(cid, C, [blank, named]) == previous
    clean = make_case("Synthetic two surviving prints")
    plain(client, clean, named)
    plain(client, clean, blank)
    assert visible(clean, C, [blank, named])[1] == previous[1]
    withdraw(client, cid, supported, batch=True)
    assert visible(cid, "", [blank]) == previous
    assert events.summary(cid) is None


def test_card_repayment_is_income_on_the_card_and_one_payment_across_books(client, database, make_case, paths):
    savings = ("savings.csv", """交易时间,本方账号,对方账号,收付标志,交易金额,币种,摘要,余额
2026-03-01 09:00:00,1100000000000000011,1100000000000000042,进,125.01,CNY,工资,125.01
2026-03-03 10:00:00,1100000000000000011,6250000000000000019,出,25.01,CNY,信用卡还款,100.00
2026-03-05 09:00:00,1100000000000000011,1100000000000000042,出,2.00,CNY,转账,98.00
""".encode())
    card = ("card.csv", """信用卡账单（合成）,,,,,,
交易时间,本方账号,对方账号,交易金额,币种,摘要,余额
2026-03-02 09:00:00,6250000000000000019,1100000000000000035,75.19,CNY,消费,75.19
2026-03-03 10:00:01,6250000000000000019,1100000000000000011,-25.01,CNY,还款,50.18
2026-03-04 09:00:00,6250000000000000019,1100000000000000035,5.00,CNY,消费,55.18
""".encode())

    def repaid(case):
        observed = get(client, case, "flows?granularity=observations")
        assert observed["total"] == 6 and observed["cnt"] == 5
        assert observed["amount_totals"] == [{"currency": "CNY", "amount": "232.21"}]
        assert observed["funds"]["confirmed_event_count"] == 0
        assert observed["funds"]["folded_observation_count"] == 1
        pair = [r for r in observed["items"] if r["amount"] == "25.01"]
        assert len(pair) == 2 and {r["balance"] for r in pair} == {"100.00", "50.18"}
        listed = get(client, case, "flows")["items"]
        a, b = [r["id"] for r in pair]
        assert {r["id"]: r["mirror_peer_id"] for r in listed if r["mirror_peer_id"]} == {a: b, b: a}
        assert {(r["payer_account"], r["payee_account"]) for r in pair} == {
            ("1100000000000000011", "6250000000000000019")}
        assert not database.q_raw("select * from case_reversals where case_id=?", [case])
        return observed["funds"]

    cid = make_case("Synthetic repayment")
    plain(client, cid, savings)
    paid = plain(client, cid, card)
    assert branches(paths, cid) == ["full", "delta"]
    seen = repaid(cid)
    clean = make_case("Synthetic card first")
    plain(client, clean, ("both.zip", archive([card, savings])))
    assert branches(paths, clean) == ["full"]
    assert repaid(clean) == seen
    withdraw(client, cid, paid)
    stats = get(client, cid, "stats")
    assert stats["flows"] == 3 and stats["amount_totals"] == [{"currency": "CNY", "amount": "152.02"}]
    assert not stats["funds"].get("folded_observation_count")
