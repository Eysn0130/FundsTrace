"""Independent synthetic bank postings, including contradictions and revocation."""
import csv
from collections.abc import Mapping
from copy import deepcopy
from decimal import Decimal
import hashlib
import io
import json
import sys
import weakref
import zipfile

from openpyxl import load_workbook
import pytest

from test_source_contract_68 import HEADERS
from test_source_ledger import add_source


def entries():
    result = []
    for own, other, reference, direction, stamp, amount, balance in [
        ("SYN-A", "SYN-PREV-X", "SYN-PREV-A1", "出", "09:00:00", "1.00", "1000.00"),
        ("SYN-A", "SYN-B", "SYN-PAIR1", "出", "09:00:01", "37.41", "962.59"),
        ("SYN-B", "SYN-PREV-Y", "SYN-PREV-B1", "进", "09:00:00", "1.00", "2000.00"),
        ("SYN-B", "SYN-A", "SYN-PAIR1", "进", "09:00:01", "37.41", "2037.41"),
    ]:
        row = dict.fromkeys(HEADERS, "")
        row.update({"交易账号": own, "交易卡号": own, "交易方户名": "SYN owner",
                    "交易对手账卡号": other, "对手开户银行": "SYN Bank",
                    "交易流水号": reference, "收付标志": direction, "交易金额": amount,
                    "交易余额": balance, "交易时间": "2038-02-04 " + stamp, "交易币种": "CNY",
                    "交易是否成功": "01", "查询反馈结果原因": "SYN feedback", "日志号": "0",
                    "传票号": "-", "凭证号": "-"})
        result.append(row)
    return result


def encoded(rows, *, archive=False, headers=HEADERS):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(headers)
    writer.writerows([row.get(key, "") for key in headers] for row in rows)
    raw = out.getvalue().encode("utf-8-sig")
    if not archive:
        return raw
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("source.csv", raw)
    return out.getvalue()


def targets(client, cid):
    response = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"})
    assert response.status_code == 200, response.text
    return [row for row in response.json()["items"] if not row["trade_no"].startswith("SYN-PREV")]


def tracked_graph(client, cid, rows):
    response = client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in rows]})
    assert response.status_code == 200, response.text
    response = client.get("/api/graph", params={"case_id": cid})
    assert response.status_code == 200, response.text
    return response.json()


def test_retained_posting_row_budget_preserves_shared_books_and_public_proof(client, make_case, record_property):
    from app import bank_posting_pairs

    cid = make_case('SYN compact posting rows')
    add_source(client, cid, encoded(entries()))
    graph = tracked_graph(client, cid, targets(client, cid))
    assert (graph['transaction_count'], graph['edges'][0]['total']) == (1, '37.41')
    assert graph['funds']['status'] == 'exact' and graph['funds']['observation_count'] == 2
    candidates, books, unlocated = bank_posting_pairs._inputs(cid)
    kept = {id(row): row for row in candidates}
    kept.update((id(row), row) for book in books.values() for row in book)
    assert len(kept) == len(candidates) == sum(map(len, books.values())) == 4 and not unlocated
    before = sum(sys.getsizeof(dict(row)) for row in kept.values())
    after = sum(sys.getsizeof(row) for row in kept.values())
    record_property('posting_row_storage', json.dumps({'rows': len(kept), 'before_bytes': before,
                                                     'after_bytes': after}, sort_keys=True))
    print(json.dumps({'rows': len(kept), 'before_bytes': before, 'after_bytes': after}, sort_keys=True))
    assert before - after >= 272 * len(kept)


def test_posting_row_keeps_optional_fields_key_order_and_mutable_aliases():
    from app import bank_posting_pairs
    class Text(str):
        pass
    class Source(dict):
        pass
    source = Source(source_id=Text('SYN-source'), record_no=0, member_path=Text('SYN.csv'), source_row=2,
                    disposition=Text('unresolved'), parser_version=Text('SYN-profile'), member_sha256='a' * 64,
                    flow_id=None, trade_no_basis=None)
    expected = dict(source)
    row = bank_posting_pairs._PostingRow(source)
    assert isinstance(row, Mapping) and not isinstance(row, dict) and not hasattr(row, '__dict__')
    assert list(row) == list(expected) and len(row) == len(expected)
    missing = object()
    assert row.get('effective', missing) is missing and row.get('flow_id', missing) is None
    evidence, candidate, physical = {'row': {'SYN': []}}, (False, '', ''), {2}
    values = dict(contract=None, evidence=evidence, _candidate=candidate)
    row.update(values); expected.update(values)
    assert row.pop('_candidate') is expected.pop('_candidate') is candidate
    values = dict(position_path=None, _physical_rows=physical, authority=False, reference='', bank='', effective=False)
    row.update(**values); expected.update(values)
    assert list(row) == list(expected) and list(row.items()) == list(expected.items())
    assert len(row) == len(expected) and all(row[key] is value for key, value in expected.items())
    physical.add(3); evidence['row']['SYN'].append(None)
    assert row['_physical_rows'] is physical and row['evidence'] is evidence
    clone = deepcopy([row, {'book': row}])
    assert clone[0] is clone[1]['book'] and dict(clone[0]) == expected
    for key in ('missing', '_candidate', '_FIELDS', '_KEYS', '_ABSENT', '__class__'):
        assert row.get(key, missing) is missing and row.pop(key, missing) is missing
        with pytest.raises(KeyError): row[key]
    with pytest.raises(KeyError): row['missing'] = None
    assert row.pop('position_path') is None
    assert 'position_path' not in row
    with pytest.raises(KeyError): row.pop('position_path')
    reference = weakref.ref(source)
    del source
    assert reference() is None


@pytest.mark.parametrize("archive", [False, True], ids=["csv", "zip"])
def test_paired_postings_count_once_and_retain_both_balances_status_and_proof(client, database, make_case, archive):
    cid = make_case("SYN independently witnessed postings")
    raw = encoded(entries(), archive=archive)
    view, _ = add_source(client, cid, raw, "source.zip" if archive else "source.csv")
    rows = targets(client, cid)
    assert len(rows) == 2
    assert {row["balance"] for row in rows} == {"962.59", "2037.41"}
    single = tracked_graph(client, cid, [rows[int(archive)]])
    assert (single["transaction_count"], single["edges"][0]["total"]) == (1, "37.41")
    graph = tracked_graph(client, cid, rows)
    edge, = graph["edges"]
    assert (graph["transaction_count"], edge["cnt"], edge["total"]) == (1, 1, "37.41")
    stats = client.get(f"/api/v1/cases/{cid}/stats")
    assert stats.status_code == 200, stats.text
    assert (stats.json()["flows"], stats.json()["amount_total"]) == (3, "39.41")
    assert graph["funds"]["status"] == "exact" and graph["funds"]["observation_count"] == 2
    canonical = client.get(f"/api/v1/cases/{cid}/flows", params={"kw": "SYN-PAIR1"}).json()
    assert canonical["total"] == 1 and canonical["items"][0]["observation_count"] == 2
    assert canonical["items"][0]["balance"] is None
    sources = client.get(f"/api/v1/cases/{cid}/flows/{canonical['items'][0]['id']}/sources").json()
    assert sources["total"] == 2
    assert {source["observation_balance"] for source in sources["items"]} == {"962.59", "2037.41"}
    assert all(source["record_details"]["reported_status"] == "unknown" for source in sources["items"])
    proof, = database.q_raw("select evidence_json from resolved_events where case_id=?", [cid])
    proof = json.loads(proof["evidence_json"])
    assert proof["policy"] == "bank-feedback31-paired-postings-v1"
    assert proof["source_primary_reference"] == "SYN-PAIR1"
    assert proof["source_counterparty_bank"] == "SYN Bank"
    assert len(proof["member_sha256"]) == 64
    assert not {"issuer", "channel", "business_scope", "reference"} & proof.keys()
    for source in sources["items"]:
        assert json.loads(source["record_details"]["current_bank_posting_pair_proof"]) == proof
        assert "event_reference_evidence" not in source["record_details"]
    assert {side["difference"] for side in proof["sides"]} == {"-37.41", "37.41"}
    assert {side["previous_source_row"] for side in proof["sides"]} == {2, 4}
    assert "settlement_and_ultimate_ownership_unproved" in proof["meaning"]
    assert client.get(f"/api/v1/cases/{cid}/sources/{view['import_id']}/file").content == raw
    xlsx = client.get("/api/export/tracked.xlsx", params={"case_id": cid})
    assert xlsx.status_code == 200, xlsx.text
    book = load_workbook(io.BytesIO(xlsx.content))
    assert not {"参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号"} & {
        value for sheet in book for row in sheet.values for value in row if isinstance(value, str)}
    observed = list(book["原始账簿观察"].values)
    assert {dict(zip(observed[0], row))["本方原余额"] for row in observed[1:]} == {"962.59", "2037.41"}
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("paired.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    restored_graph = client.get("/api/graph", params={"case_id": restored.json()["case_id"]}).json()
    assert (restored_graph["transaction_count"], restored_graph["edges"][0]["total"]) == (1, "37.41")


def _unproved_pair(graph, observed, folded):
    # No posting contract proves an event. One number of one second on rows that name each other still folds them
    # (v44); without it both original rows count.
    assert len(observed) == 2 and all(row["amount"] == "37.41" for row in observed)
    ids = {row["id"] for row in observed}
    edge, = graph["edges"]
    assert set(map(str, edge["ids"])) == ids
    assert [set(group["member_ids"]) for group in graph["mirror_pending"]] == ([] if folded else [ids])
    count, total = (1, "37.41") if folded else (2, "74.82")
    assert (graph["transaction_count"], edge["cnt"], edge["total"]) == (count, count, total)
    funds = graph["funds"]
    assert funds["confirmed_event_count"] == 0 and funds["observation_count"] == 2
    assert funds.get("folded_observation_count", 0) == int(folded)
    assert funds["count"] == {"lower": 0, "upper": count}
    assert funds["totals"] == [{"currency": "CNY", "amount": None, "lower": "0.00", "upper": total}]
    return edge


@pytest.mark.parametrize("changes,pending,folded", [
    ([(3, {"交易余额": ""})], True, True), ([(3, {"交易余额": "2037.42"})], True, True),
    ([(2, {"交易余额": ""})], True, True),
    # The payee's row left out for want of an amount may be the one its book lacks, and the payer's two rows prove
    # nothing: one transfer in truth, but not proved.
    ([(2, {"交易金额": ""})], True, False),
    ([(2, {"交易是否成功": "失败"})], True, True),
    ([(3, {"交易时间": "2038-02-04 09:00:02"})], False, False),
    ([(2, {"交易时间": "2038-02-04 09:00:01"})], True, True),
    ([(3, {"交易时间": "2038-02-04T09:00:01+08:00"})], True, False),
    ([(3, {"对手开户银行": "SYN Other Institution"})], False, True), ([(3, {"对手开户银行": ""})], False, True),
    ([(1, {"对手开户银行": "不详"}), (3, {"对手开户银行": "不详"})], False, True),
    ([(1, {"对手开户银行": "未知"}), (3, {"对手开户银行": "未知"})], False, True),
    # Different/missing primary IDs do not prove a merge; v2 also withholds
    # certainty when a different owner may be the opposite source observation.
    ([(3, {"交易流水号": "SYN independent transaction1"})], True, False), ([(3, {"交易流水号": "-"})], True, False),
    ([(3, {"日志号": "SYN independent log1"})], False, True), ([(3, {"凭证号": "SYN independent voucher1"})], False, True),
    ([(3, {"凭证号": "SYN-" + "V" * 129})], False, True),
    ([(3, {"交易卡号": "SYN different subledger card"})], True, True),
])
def test_missing_or_conflicting_pair_evidence_proves_no_event(client, make_case, changes, pending, folded):
    rows = entries()
    for index, change in changes:
        rows[index].update(change)
    cid = make_case("SYN non-pairing evidence")
    raw = encoded(rows)
    view, _ = add_source(client, cid, raw)
    observed = targets(client, cid)
    edge = _unproved_pair(tracked_graph(client, cid, observed), observed, folded)
    # Bank posting candidates have a separate disclosure from the mirror
    # question. Neither creates an event or a time-basis decision.
    # An absent primary leaves only the other posting registered as a
    # single-book candidate. Both observations still participate in review.
    candidates = sum(row["交易流水号"] != "-" for row in (rows[1], rows[3])) if pending else 0
    candidates = min(candidates, edge["cnt"])  # A folded pair is disclosed once.
    assert edge.get("pending_observation_count", 0) == candidates
    assert edge.get("pending_pair_observation_count", 0) == candidates
    assert not edge.get("time_basis_pending")
    assert client.get(f"/api/v1/cases/{cid}/sources/{view['import_id']}/file").content == raw


@pytest.mark.parametrize("previous_amount", ["0.00", "-1.00"])
def test_nonfinancial_preceding_balance_is_a_source_observation_not_an_event(client, make_case, previous_amount):
    rows = entries()
    rows[2]["交易金额"] = previous_amount
    cid = make_case("SYN source-only preceding balance witness")
    add_source(client, cid, encoded(rows))
    graph = tracked_graph(client, cid, targets(client, cid))
    assert (graph["transaction_count"], graph["edges"][0]["total"]) == (1, "37.41")
    sources = client.get(f"/api/v1/cases/{cid}/flows/{targets(client, cid)[0]['id']}/sources").json()
    proof = json.loads(sources["items"][0]["record_details"]["current_bank_posting_pair_proof"])
    side = next(side for side in proof["sides"] if side["own_account"] == "SYN-B")
    assert (side["previous_source_row"], side["before"], side["difference"]) == (4, "2000.00", "37.41")


@pytest.mark.parametrize("same_reference", [False, True], ids=["independent-references", "reused-reference"])
@pytest.mark.parametrize("amount,first_balance,second_balance,total", [
    ("37.41", "962.59", "925.18", "74.82"), ("144.00", "856.00", "712.00", "288.00"),
])
def test_legitimate_same_amount_debits_and_reused_reference_are_not_paired(client, make_case, same_reference, amount, first_balance, second_balance, total):
    rows = entries()
    rows[1].update({"交易金额": amount, "交易余额": first_balance})
    rows[3].update({"交易账号": "SYN-A", "交易卡号": "SYN-A", "交易对手账卡号": "SYN-B",
                    "收付标志": "出", "交易时间": "2038-02-04 09:00:02", "交易金额": amount, "交易余额": second_balance})
    if not same_reference:
        rows[3]["交易流水号"] = "SYN independent transaction1"
    cid = make_case("SYN two legitimate same-amount debits")
    add_source(client, cid, encoded(rows))
    graph = tracked_graph(client, cid, targets(client, cid))
    assert (graph["transaction_count"], graph["edges"][0]["total"]) == (2, total)
    assert graph["funds"]["confirmed_event_count"] == (0 if same_reference else 2)
    assert graph["funds"]["totals"][0]["amount"] == (None if same_reference else total)


@pytest.mark.parametrize("selection", ["both", "debit", "credit", "with-known-event"])
def test_balance_ambiguity_keeps_observations_and_ranges_without_certain_money(client, database, make_case, selection):
    from test_event_import import csv_rows, transaction
    from test_folder_evidence import accepted
    cid = make_case("SYN one-cent ambiguous pair")
    rows = entries()
    rows[0]["交易余额"] = "1000.01"
    # The two rows before the pair pay one amount to two others. At one second the two books might have them between each other.
    rows[2]["交易时间"] = "2038-02-04 08:30:00"
    add_source(client, cid, encoded(rows))
    observed = targets(client, cid)
    chosen = [row for row in observed if selection not in {"debit", "credit"}
              or row["balance"] == ("962.59" if selection == "debit" else "2037.41")]
    if selection == "with-known-event":
        known = [transaction(own, **{"付款账号": "SYN-C", "收款账号": "SYN-D", "交易金额": "11.13",
                    "跨账簿事件参考号": "SYN-KNOWN-EVENT1", "交易流水号": "SYN-KNOWN-1" + own})
                 for own in ("SYN-C", "SYN-D")]
        accepted(client, cid, [("known.csv", csv_rows(known))], scope_bank=None)
        extra = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations", "kw": "SYN-KNOWN-"}).json()["items"]
        assert len(extra) == 2
        chosen.append(extra[0])
    graph = tracked_graph(client, cid, chosen)
    ambiguous = next(edge for edge in graph["edges"] if edge.get("pending_pair_observation_count"))
    expected_observations = 1 if selection in {"debit", "credit"} else 2
    # A cent missing on the payer ledger defeats the bank posting proof: no event. The one number of one second
    # still folds the two rows (v44); a balance that is off by a cent says nothing of a second transfer.
    folded = expected_observations - 1
    expected_amount = "37.41"
    assert graph["transaction_count"] == len(chosen) - folded
    assert (ambiguous["cnt"], ambiguous["total"]) == (1, expected_amount)
    assert ambiguous["funds"]["confirmed_event_count"] == 0
    assert ambiguous["funds"].get("folded_observation_count", 0) == folded
    stats = client.get(f"/api/v1/cases/{cid}/stats")
    assert stats.status_code == 200, stats.text
    assert stats.json()["flows"] == (4 if selection == "with-known-event" else 3)
    assert stats.json()["amount_total"] == ("50.54" if selection == "with-known-event" else "39.41")
    assert ambiguous["amount_totals"] == [{"currency": "CNY", "amount": expected_amount}]
    assert ambiguous["pending_observation_count"] == ambiguous["pending_pair_observation_count"] == 1
    assert ambiguous["funds"]["observation_count"] == expected_observations and ambiguous["funds_pending"] is True
    assert not ambiguous.get("time_basis_pending")
    assert ambiguous["funds"]["totals"] == [{"currency": "CNY", "amount": None, "lower": "0.00", "upper": expected_amount}]
    if selection == "with-known-event":
        unrelated, = [edge for edge in graph["edges"] if not edge.get("pending_pair_observation_count")]
        assert (unrelated["cnt"], unrelated["total"], unrelated["funds"]["status"]) == (1, "11.13", "exact")
        assert not unrelated.get("pending_observation_count")
    filtered = client.get("/api/flows", params={"case_id": cid, "ids": ",".join(row["id"] for row in chosen[:expected_observations]),
                          "min_amount": "37.41", "max_amount": "37.41"}).json()
    assert len(filtered["rows"]) == expected_observations
    assert all(row["amount"] == "37.41" and row["fact_pair_pending"] for row in filtered["rows"])
    assert filtered["funds"]["totals"][0]["amount"] is None
    sources = client.get(f"/api/v1/cases/{cid}/flows/{observed[0]['id']}/sources").json()
    assert sources["total"] == 2
    assert {source["observation_balance"] for source in sources["items"]} == {"962.59", "2037.41"}
    assert all(source["record_details"].get("current_bank_posting_pair_pending")
               and "current_bank_posting_pair_proof" not in source["record_details"] for source in sources["items"])
    book = load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": cid}).content))
    main = list(book["追踪流水"].values)
    projected = [dict(zip(main[0], row)) for row in main[1:]]
    pending = [row for row in projected if row["资金关联说明"]]
    # The export counts the folded pair once and lists both original rows.
    assert len(pending) == 1 and all(row["交易金额"] == "37.41" for row in pending)
    original = list(book["原始账簿观察"].values)
    original = [dict(zip(original[0], row)) for row in original[1:]]
    assert sum(row["观察金额"] == "37.41" for row in original) == expected_observations
    if selection == "with-known-event":
        assert [row["交易金额"] for row in projected if not row["资金关联说明"]] == ["11.13"]
    if selection == "both":
        package = client.get(f"/api/cases/{cid}/export")
        restored = client.post("/api/cases/import", files={"file": ("pending.fundcase", package.content)})
        assert restored.status_code == 200, restored.text
        reopened = client.get("/api/graph", params={"case_id": restored.json()["case_id"]}).json()
        assert reopened["transaction_count"] == 1 and reopened["edges"][0]["total"] == "37.41"
        assert reopened["funds"] == graph["funds"]
        assert not reopened["mirror_pending"]
    if expected_observations == 2:
        # The user may tell the folded pair apart, and take that back.
        # The bank evidence and the unrelated event keep their original status.
        from test_mirror_pending_groups import decide
        from test_mirror_recheck_fixes import modal_groups
        group, = modal_groups(client, cid, observed[0]["id"])
        assert set(group["member_ids"]) == {row["id"] for row in observed} and group["facts"]["rule"] == "serial"
        assert not graph["mirror_pending"] and decide(client, cid, group, "separate").status_code == 200
        apart = client.get("/api/graph", params={"case_id": cid}).json()
        assert apart["transaction_count"] == len(chosen)
        group, = modal_groups(client, cid, observed[0]["id"])
        answer = decide(client, cid, group, "same")
        assert answer.status_code == 200, answer.text
        judged = client.get("/api/graph", params={"case_id": cid}).json()
        assert judged["transaction_count"] == len(chosen) - 1 and not judged["mirror_pending"]
        pair = next(edge for edge in judged["edges"] if edge.get("pending_pair_observation_count"))
        assert (pair["cnt"], pair["total"], pair["pending_observation_count"]) == (1, "37.41", 1)
        assert pair["funds"]["confirmed_event_count"] == 0 and pair["funds"]["observation_count"] == 2
        assert pair["funds"]["totals"] == [{"currency": "CNY", "amount": None, "lower": "0.00", "upper": "37.41"}]
        stats = client.get(f"/api/v1/cases/{cid}/stats").json()
        assert (stats["flows"], stats["amount_total"]) == (
            (4, "50.54") if selection == "with-known-event" else (3, "39.41"))
    decisions = database.q_raw("select event_id,status,pending_group from event_members where case_id=? and pending_group is not null", [cid])
    assert len(decisions) == 2 and all(row["event_id"] is None and row["status"] == "unknown" for row in decisions)


def test_currencies_and_members_do_not_create_cross_source_pair_authority(client, make_case):
    rows = entries()
    rows[3]["交易币种"] = "USD"
    cid = make_case("SYN currency contradiction")
    add_source(client, cid, encoded(rows))
    graph = tracked_graph(client, cid, targets(client, cid))
    assert graph["transaction_count"] == 2 and graph["funds"]["confirmed_event_count"] == 0
    assert graph["edges"][0]["amount_totals"] == [{"currency": "CNY", "amount": "37.41"}, {"currency": "USD", "amount": "37.41"}]
    cid = make_case("SYN separate source members")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("a.csv", encoded(entries()[:2]))
        z.writestr("b.csv", encoded(entries()[2:]))
    add_source(client, cid, out.getvalue(), "separate.zip")
    observed = targets(client, cid)
    _unproved_pair(tracked_graph(client, cid, observed), observed, True)


def test_generic_primary_field_and_nonreciprocal_parties_do_not_gain_bank_pair_authority(client, make_case):
    rows = entries()
    for row in rows:
        row["本方账号"] = row["交易账号"]
    generic = ["交易时间", "本方账号", "交易对手账卡号", "交易金额", "交易余额", "收付标志", "交易币种", "交易流水号", "对手开户银行"]
    cid = make_case("SYN unregistered source family")
    add_source(client, cid, encoded(rows, headers=generic))
    observed = targets(client, cid)
    _unproved_pair(tracked_graph(client, cid, observed), observed, True)
    rows = entries()
    rows[3]["交易对手账卡号"] = "SYN-C"
    cid = make_case("SYN nonreciprocal accounts")
    add_source(client, cid, encoded(rows))
    graph = tracked_graph(client, cid, targets(client, cid))
    assert graph["transaction_count"] == 2 and graph["funds"]["confirmed_event_count"] == 0
    assert {(edge["source"], edge["target"], edge["total"]) for edge in graph["edges"]} == {
        ("SYN-A", "SYN-B", "37.41"), ("SYN-C", "SYN-B", "37.41")}


def test_flow_sources_uses_equality_join_and_keeps_proof_confirmed_only(client, database, make_case, monkeypatch):
    cid = make_case("SYN source proof join")
    add_source(client, cid, encoded(entries()))
    observed = {row["balance"]: row["id"] for row in targets(client, cid)}
    balances = ("962.59", "2037.41")
    flow_ids = [observed[balance] for balance in balances]
    url = f"/api/v1/cases/{cid}/flows/{flow_ids[1]}/sources"

    def page(number):
        response = client.get(url, params={"page": number, "page_size": 1})
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["page"], body["page_size"], body["total"]) == (number, 1, 2)
        return body["items"]

    original_query = database.q_raw
    queries = []

    def capture_page(sql, params=None):
        if any(table in sql for table in ("flow_sources", "event_members", "resolved_events", "import_records")):
            queries.append((sql, params))
        return original_query(sql, params)

    with monkeypatch.context() as capture:
        capture.setattr(database, "q_raw", capture_page)
        debit, = page(1)
    assert sum("evidence_json" in sql for sql, _ in queries) == 1 and any("join import_sources" in sql for sql, _ in queries)
    nodes = [node for sql, params in queries
             for node in json.loads(original_query("explain (format json) " + sql, params)[0]["explain_value"])]
    while nodes:
        node = nodes.pop()
        assert node["name"] != "BLOCKWISE_NL_JOIN"
        nodes.extend(node["children"])

    credit, = page(2)
    assert page(3) == []
    for item, flow_id, balance in zip((debit, credit), flow_ids, balances):
        assert (item["observation_flow_id"], item["observation_balance"]) == (flow_id, balance)
        proof = json.loads(item["record_details"]["current_bank_posting_pair_proof"])
        assert proof["policy"] == "bank-feedback31-paired-postings-v1"
        assert proof["source_primary_reference"] == "SYN-PAIR1"

    # Retain the event IDs and proof so the join must check membership status.
    database.x("""update event_members set status='unknown',reason='bank_pair_reference_reused',
                  pending_group='SYN-pending' where case_id=? and flow_id in (?,?)""", [cid, *flow_ids])
    for number, flow_id in enumerate(flow_ids, 1):
        item, = page(number)
        assert item["observation_flow_id"] == flow_id
        assert item["record_details"]["current_bank_posting_pair_pending"] == "bank_pair_reference_reused"
        assert "current_bank_posting_pair_proof" not in item["record_details"]


def test_late_third_row_revokes_pair_outside_canvas_and_withdrawal_reassesses(client, make_case):
    cid = make_case("SYN mutable posting proof")
    add_source(client, cid, encoded(entries()))
    original = targets(client, cid)
    assert tracked_graph(client, cid, original)["edges"][0]["total"] == "37.41"
    third = dict(entries()[1])
    third.update({"交易时间": "2038-02-04 09:00:02", "交易余额": "925.18"})
    other = make_case("SYN isolated competing reference")
    add_source(client, other, encoded([third]), "other-case.csv")
    assert client.get("/api/graph", params={"case_id": cid}).json()["edges"][0]["total"] == "37.41"
    _, late = add_source(client, cid, encoded([third]), "late.csv")
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    # The competing row revokes the pair proof. Two debits against one credit in
    # one 120-second window: the least gap is no evidence of which debit has no
    # counterpart, so the tracked pair is no longer folded by rule; each record
    # counts and the edge waits for judgment with a dot (P0-M, ruling 2026-12-10).
    assert (graph["transaction_count"], graph["edges"][0]["total"]) == (2, "74.82")
    assert len(graph["mirror_pending"]) == 1
    assert graph["funds"]["confirmed_event_count"] == 0
    for row in original:
        sources = client.get(f"/api/v1/cases/{cid}/flows/{row['id']}/sources").json()
        assert all("current_bank_posting_pair_proof" not in source["record_details"] for source in sources["items"])
        assert all(source["record_details"].get("current_bank_posting_pair_pending") for source in sources["items"])
    # Not certain money: until judged, each record's amount counts toward the upper bound.
    assert graph["funds"]["totals"][0]["upper"] == "74.82" and graph["funds"]["totals"][0]["amount"] is None
    response = client.delete(f"/api/batches/{late['result']['batch_id']}", params={"case_id": cid})
    assert response.status_code == 200, response.text
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert (graph["transaction_count"], graph["edges"][0]["total"]) == (1, "37.41")
    sources = client.get(f"/api/v1/cases/{cid}/flows/{original[0]['id']}/sources").json()
    assert all("current_bank_posting_pair_proof" in source["record_details"]
               and "current_bank_posting_pair_pending" not in source["record_details"] for source in sources["items"])


@pytest.mark.parametrize("second_archive", [False, True], ids=["repeat-csv", "same-member-in-zip"])
def test_repeat_import_and_proof_support_withdrawal_keep_observations_and_exact_money(client, make_case, second_archive):
    cid = make_case("SYN duplicate posting support")
    _, first = add_source(client, cid, encoded(entries()))
    rows = targets(client, cid)
    before = tracked_graph(client, cid, rows)
    _, second = add_source(client, cid, encoded(entries(), archive=second_archive), "source.zip" if second_archive else "source.csv")
    assert {row["id"] for row in targets(client, cid)} == {row["id"] for row in rows}
    for job, expected in ((first, 1), (second, 0)):
        response = client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": cid})
        assert response.status_code == 200, response.text
        graph = client.get("/api/graph", params={"case_id": cid}).json()
        assert graph["transaction_count"] == expected
        if expected:
            assert graph["funds"] == before["funds"] and graph["edges"][0]["total"] == "37.41"


def test_old_ready_parser_replays_old_interpretation_until_explicit_new_import(client, make_case, monkeypatch):
    from app import table_import
    from app.services import imports
    from test_automatic_table_import import preview
    from test_folder_evidence import complete
    cid = make_case("SYN versioned bank posting interpretation")
    raw = encoded(entries())
    with monkeypatch.context() as old:
        old.setattr(imports, "TABLE_PROFILE", table_import.SOURCE_LEDGER_PROFILE)
        view = preview(client, cid, raw)
    assert complete(client, cid, view)["stage"] == "done"
    receipt = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}").json()
    rows = targets(client, cid)
    # The frozen old parser never registered bank proof. Only an explicit
    # new import supplies the missing contract for this same member.
    _unproved_pair(tracked_graph(client, cid, rows), rows, True)
    add_source(client, cid, raw)
    current = client.get("/api/graph", params={"case_id": cid}).json()
    assert (current["transaction_count"], current["edges"][0]["total"]) == (1, "37.41")
    assert current["funds"]["confirmed_event_count"] == 1 and not current["mirror_pending"]
    assert client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}").json() == receipt


def test_registered_posting_repetitions_keep_one_pair_with_original_rows(client, make_case):
    rows = entries()
    rows += [dict(rows[1]), dict(rows[3])]
    cid = make_case("SYN repeated posting rows")
    view, _ = add_source(client, cid, encoded(rows))
    graph = tracked_graph(client, cid, targets(client, cid))
    assert (graph["transaction_count"], graph["edges"][0]["total"]) == (1, "37.41")
    report = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()
    assert report["total"] == 6


@pytest.mark.parametrize("independent_field", ["日志号", "凭证号"])
def test_repeated_support_cannot_hide_a_retained_independent_reference(client, make_case, independent_field):
    rows = entries()
    repeat = dict(rows[1])
    repeat[independent_field] = "SYN independent evidence"
    rows.append(repeat)
    cid = make_case("SYN independent reference on repeated support")
    view, _ = add_source(client, cid, encoded(rows))
    observed = targets(client, cid)
    _unproved_pair(tracked_graph(client, cid, observed), observed, True)
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    assert len(records) == 5 and records[4]["flow_id"] == records[1]["flow_id"]
    assert json.loads(records[4]["details"]["bank_posting_pair_evidence"])["independent_references"]


@pytest.mark.parametrize("field,value", [("source_primary_reference", "SYN forged reference"), ("source_counterparty_bank", "SYN Other Institution"),
                                         ("source_fields", "null"), ("source_fields", "{}"), ("source_fields", "[42]")])
def test_package_rejects_pair_contract_that_disagrees_with_retained_source(client, make_case, tmp_path, field, value):
    from test_feedback_package import _members, _mutate, _archive
    cid = make_case("SYN portable posting proof admission")
    view, _ = add_source(client, cid, encoded(entries()))
    details = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"][1]["details"]
    contract = json.loads(details["bank_posting_pair_evidence"])
    if field == "source_fields":
        details["source_field_evidence"] = value
    else:
        contract[field] = value
        details["bank_posting_pair_evidence"] = json.dumps(contract)
    text = json.dumps(details, ensure_ascii=False).replace("'", "''")
    members = _members(client.get(f"/api/cases/{cid}/export").content)
    _mutate(members, "import_records", f"update entries set details_json='{text}' where record_no=2", tmp_path)
    response = client.post("/api/cases/import", files={"file": ("tampered.fundcase", _archive(members))})
    assert response.status_code == 400, response.text


def test_multiple_bank_event_revisions_use_stable_ids_without_invented_issuer_scope(client, database, make_case):
    from app import bank_posting_pairs, event_resolution
    cid = make_case("SYN independent source pair revisions")
    for suffix in ("", "-SECOND"):
        rows = entries()
        for row in rows:
            for key in ("交易账号", "交易卡号", "交易对手账卡号", "交易流水号"):
                row[key] += suffix
        add_source(client, cid, encoded(rows), "source" + suffix + ".csv")
    summary = event_resolution.summary(cid)
    revision = summary.pop("revision")
    resolved, memberships, _ = bank_posting_pairs.project(cid)
    assert len(resolved) == 2 and summary["confirmed_events"] == 2
    canonical = [{key: str(value) if isinstance(value, Decimal) or hasattr(value, "isoformat") else value
                  for key, value in event.items()} for event in sorted(resolved, key=lambda event: event["event_id"])]
    memberships.sort(key=lambda member: member["flow_id"])
    assert revision == hashlib.sha256(event_resolution._json([summary, canonical, memberships]).encode()).hexdigest()
    with database._lock:
        assert event_resolution.rebuild(cid, force_full=True)["revision"] == revision


def test_earlier_bank_draft_reopens_with_rebuilt_pending_fields_and_unchanged_sources(client, database, make_case):
    from app import event_resolution
    cid = make_case("SYN earlier derived bank schema")
    rows = entries()
    rows[0]["交易余额"] = "1000.01"
    view, _ = add_source(client, cid, encoded(rows))
    observed = targets(client, cid)
    tracked_graph(client, cid, observed)
    receipt = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}").json()
    before = database.q_raw("select * from import_records where case_id=? order by record_no", [cid])
    old_summary = event_resolution.summary(cid)
    old_summary["policy"] = "scoped-source-postings-v2"
    with database._lock:
        database.x("update event_state set summary_json=? where case_id=?", [json.dumps(old_summary), cid])
        database.con().execute("alter table event_members drop column pending_group")
        database.con().execute("checkpoint")
        database._con.close()
        database._con = None
        database.con()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    # Rebuild both kinds of pending information, retaining the original amounts.
    edge = _unproved_pair(graph, observed, True)
    assert edge["pending_observation_count"] == edge["pending_pair_observation_count"] == 1
    assert graph["case_event_summary"]["policy"] == event_resolution.BANK_SUMMARY_POLICY
    assert database.q_raw("select * from import_records where case_id=? order by record_no", [cid]) == before
    assert client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}").json() == receipt
    revision = graph["case_event_summary"]["revision"]
    event_resolution.ensure_bank_projection()
    assert event_resolution.summary(cid)["revision"] == revision


def test_failed_late_import_rolls_back_pending_members_with_source_facts(client, database, make_case, monkeypatch):
    from test_automatic_table_import import preview
    from test_folder_evidence import complete
    cid = make_case("SYN atomic pending projection")
    add_source(client, cid, encoded(entries()))
    observed = targets(client, cid)
    before_graph = tracked_graph(client, cid, observed)
    before = database.q_raw("select * from event_members where case_id=? order by flow_id", [cid])
    third = dict(entries()[1])
    third.update({"交易时间": "2038-02-04 09:00:02", "交易余额": "925.18"})
    view = preview(client, cid, encoded([third]), "late.csv")
    writer = database.insert_dataframe
    def fail_after_projection(table, frame, columns):
        result = writer(table, frame, columns)
        if table == "event_members":
            raise RuntimeError("SYN pending projection failure")
        return result
    monkeypatch.setattr(database, "insert_dataframe", fail_after_projection)
    assert complete(client, cid, view)["stage"] == "error"
    assert database.q_raw("select * from event_members where case_id=? order by flow_id", [cid]) == before
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert (graph["transaction_count"], graph["edges"][0]["total"], graph["funds"]) == (1, "37.41", before_graph["funds"])


def test_member_primary_reuse_is_not_split_by_counterparty_bank_and_old_confirmation_is_revoked(client, database, make_case):
    from app import event_resolution
    cid = make_case("SYN same-member primary namespace")
    rows = entries()
    rows[0].update({"交易流水号": "SYN-PAIR1", "交易金额": "23.54", "对手开户银行": "SYN Context Bank"})
    view, _ = add_source(client, cid, encoded(rows))
    observed = targets(client, cid)
    paired = [row for row in observed if row["amount"] == "37.41"]
    context, = [row for row in observed if row["amount"] == "23.54"]
    graph = tracked_graph(client, cid, observed)
    assert graph["funds"]["confirmed_event_count"] == 0
    pending = next(edge for edge in graph["edges"] if edge.get("pending_pair_observation_count"))
    assert pending["cnt"] == 1 and pending["total"] == '37.41'  # pending group counted once (P0-2)
    separate = next(edge for edge in graph["edges"] if str(context["id"]) in set(map(str, edge["ids"])))
    assert (separate["cnt"], separate["total"]) == (1, "23.54")
    receipt = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}").json()
    records = database.q_raw("select * from import_records where case_id=? order by record_no", [cid])
    # Reproduce the earlier draft's persisted wrong projection, retaining all source facts.
    old_summary = event_resolution.summary(cid)
    old_summary["policy"] = "scoped-source-postings-v3"
    with database.transaction():
        database.x("insert into resolved_events(case_id,event_id,payer_account,payee_account,currency,amount,evidence_json) values (?,'SYN-OLD-WRONG','SYN-A','SYN-B','CNY',37.41,'{}')", [cid])
        database.x("update event_members set event_id='SYN-OLD-WRONG',status='confirmed',pending_group=null where case_id=? and flow_id in (select unnest(?::bigint[]))", [cid, [int(row["id"]) for row in paired]])
        database.x("update event_state set summary_json=? where case_id=?", [json.dumps(old_summary), cid])
    with database._lock:
        database.con().execute("checkpoint")
        database._con.close()
        database._con = None
        database.con()
    reopened = client.get("/api/graph", params={"case_id": cid}).json()
    assert reopened["funds"]["confirmed_event_count"] == 0
    assert reopened["case_event_summary"]["policy"] == event_resolution.BANK_SUMMARY_POLICY
    assert database.q_raw("select * from import_records where case_id=? order by record_no", [cid]) == records
    assert client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}").json() == receipt


def test_an_event_confirmed_on_a_word_is_withdrawn_when_the_case_opens(client, database, make_case, monkeypatch):
    """Before v7 two opposite rows with 网银转账 in the number cell were one confirmed event."""
    from app import event_resolution
    from app.services import import_posting_overlap
    word, real = "网银转账", import_posting_overlap.is_placeholder
    cid = make_case("SYN bank event on a word")
    with monkeypatch.context() as before:
        before.setattr(import_posting_overlap, "is_placeholder", lambda text: text != word and real(text))
        add_source(client, cid, encoded([{**row, "交易流水号": row["交易流水号"].replace("SYN-PAIR1", word)} for row in entries()]))
    summary = event_resolution.summary(cid)
    assert summary["confirmed_events"] == 1
    summary["policy"] = "scoped-source-postings-v6"
    database.x("update event_state set summary_json=? where case_id=?", [json.dumps(summary), cid])
    event_resolution.ensure_bank_projection()
    assert event_resolution.summary(cid)["confirmed_events"] == 0


@pytest.mark.parametrize("word", ["网银转账", "TRANSFER", "000000"])
def test_a_word_is_no_matching_reference(word):
    from app.services import trial_pair_comparison
    assert not trial_pair_comparison._matching_reference(word, word)
    assert trial_pair_comparison._matching_reference("SYN-1", "SYN-1")


def test_bank_projection_startup_commits_case_by_case(client, database, make_case, monkeypatch):
    # A start stopped at the second stale case keeps the first one upgraded;
    # the next start only does the rest.
    from app import event_resolution
    cases = []
    for n in range(3):
        cid = make_case(f"SYN bank startup case {n}")
        add_source(client, cid, encoded(entries()))
        cases.append(cid)
    for cid in cases:
        summary = event_resolution.summary(cid)
        summary["policy"] = "scoped-source-postings-v2"
        database.x("update event_state set summary_json=? where case_id=?", [json.dumps(summary), cid])
    real, seen = event_resolution.rebuild, []

    def stop_at_second(case_id, *args, **kwargs):
        seen.append(case_id)
        if len(seen) == 2:
            raise RuntimeError("Synthetic startup interruption")
        return real(case_id, *args, **kwargs)

    monkeypatch.setattr(event_resolution, "rebuild", stop_at_second)
    with pytest.raises(RuntimeError):
        event_resolution.ensure_bank_projection()
    policies = {cid: event_resolution.summary(cid)["policy"] for cid in cases}
    assert policies[seen[0]] == event_resolution.BANK_SUMMARY_POLICY
    assert policies[seen[1]] == "scoped-source-postings-v2"
    monkeypatch.setattr(event_resolution, "rebuild", lambda case_id, *a, **k: seen.append(case_id) or real(case_id, *a, **k))
    event_resolution.ensure_bank_projection()
    assert set(seen[2:]) == set(cases) - {seen[0]}
    assert {event_resolution.summary(cid)["policy"] for cid in cases} == {event_resolution.BANK_SUMMARY_POLICY}


@pytest.mark.parametrize("change", ["debit-balance", "credit-balance", "different-second"])
def test_reused_primary_number_needs_both_independent_balance_changes_at_one_instant(
        client, make_case, change):
    cid = make_case("SYN reused primary requires both movements")
    rows = entries()
    rows[0].update({"交易流水号": "SYN-PAIR1", "交易金额": "23.54", "对手开户银行": "SYN Context Bank"})
    if change == "different-second":
        rows[3]["交易时间"] = "2038-02-04 09:00:02"
    elif change == "debit-balance":
        rows[1]["交易余额"] = "962.58"
    else:
        rows[3]["交易余额"] = "2037.40"
    add_source(client, cid, encoded(rows))
    observed = [row for row in targets(client, cid) if row["amount"] == "37.41"]
    assert len(observed) == 2
    graph = tracked_graph(client, cid, observed)
    assert graph["funds"]["confirmed_event_count"] == 0
    pair, = graph["edges"]
    assert set(map(str, pair["ids"])) == {row["id"] for row in observed}
    assert (graph["transaction_count"], pair["cnt"], pair["total"]) == (2, 2, "74.82")
    assert bool(pair.get("pending_pair_observation_count")) is (change != "different-second")
    assert len(graph["mirror_pending"]) == 1


def _reused_book():
    rows = entries()
    rows[0].update({"交易流水号": "SYN-PAIR1", "交易金额": "23.54", "对手开户银行": "SYN Context Bank"})
    return rows


def _check_reused_pair(client, cid, *, folded):
    observed = [row for row in targets(client, cid) if row["amount"] == "37.41" and row["trade_no"] == "SYN-PAIR1"]
    assert len(observed) == 2
    graph = tracked_graph(client, cid, observed)
    edge = next(e for e in graph["edges"] if set(map(str, e["ids"])) == {r["id"] for r in observed})
    assert graph["funds"]["confirmed_event_count"] == 0
    assert (edge["cnt"], edge["total"]) == ((1, "37.41") if folded else (2, "74.82"))
    assert bool(graph["mirror_pending"]) is not folded


@pytest.mark.parametrize("account,unit,folded", [
    ("SYN-A", "CNY", False), ("SYN-B", "CNY", False),
    ("SYN-A", "USD", True), ("SYN-X", "CNY", True),
])
def test_reused_number_respects_balance_kind_and_revocation(client, make_case, monkeypatch, account, unit, folded):
    from test_cross_source_support import withdraw
    from test_trial_trace_decision import AVAILABLE, declaration, intake_note

    cid = make_case("SYN native balance declaration")
    add_source(client, cid, encoded(_reused_book()))
    _check_reused_pair(client, cid, folded=True)
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    note = intake_note(client, cid, declaration(account=account, issuer="SYN Bank", currency=unit,
                                                day="2038-02-04", balance=AVAILABLE))
    _check_reused_pair(client, cid, folded=folded)
    assert withdraw(client, cid, note) == 200
    _check_reused_pair(client, cid, folded=True)


@pytest.mark.parametrize("index,stamp,folded", [
    (0, "2038-02-04 09:00", False), (2, "2038-02-04 09:00", False),
    (0, "2038-02-04", False), (0, "2038-02-04 08:59", True),
])
def test_reused_number_needs_an_earlier_balance_at_source_precision(client, make_case, index, stamp, folded):
    cid = make_case("SYN balance witness precision")
    rows = _reused_book()
    rows[index]["交易时间"] = stamp
    add_source(client, cid, encoded(rows))
    _check_reused_pair(client, cid, folded=folded)


@pytest.mark.parametrize("account,stamp,variant,folded", [
    ("SYN-A", "09:00:00.500", "external", False),
    ("SYN-B", "09:00:00.500", "external", False),
    ("SYN-Z", "09:00:00.500", "external", True),
    ("SYN-A", "09:00:00.500", "other-card", False),
    ("SYN-B", "09:00:01", "equal", False),
    ("SYN-A", "", "external", False),
    ("SYN-B", "09:00:02", "unknown", False),
    ("SYN-Z", "09:00:02", "unknown", True),
    ("SYN-B", "12:00:02", "unknown", True),
    ("SYN-B", "09:00:01.500", "external", False),
])
def test_native_balance_witness_counts_other_cards_and_files(client, make_case, account, stamp, variant, folded):
    cid = make_case("SYN independent account movements")
    rows = _reused_book()
    extra = {**rows[0], "交易账号": account, "交易卡号": account, "交易对手账卡号": "SYN-C",
             "交易时间": "2038-02-04 " + stamp if stamp else "", "交易流水号": "SYN-OTHER-OP1",
             "交易金额": "5.00", "交易余额": "995.00" if account == "SYN-A" else "2005.00",
             "收付标志": "出" if account == "SYN-A" else "进"}
    if variant in {"unknown", "equal"}:
        extra.update({"收付标志": "未释义" if variant == "unknown" else "进",
                      "交易金额": "37.41", "交易对手账卡号": "SYN-A", "交易余额": "2074.82"})
    if variant == "other-card":
        rows.append({**extra, "交易卡号": "SYN-A-SECOND"})
    add_source(client, cid, encoded(rows))
    if variant != "other-card":
        add_source(client, cid, encoded([extra]), "extra.csv")
    _check_reused_pair(client, cid, folded=folded)


@pytest.mark.parametrize("minute,folded", [("08:59", False), ("08:58", True)])
def test_balance_declaration_can_overlap_part_of_a_witness_minute(client, make_case, monkeypatch, minute, folded):
    from test_trial_trace_decision import AVAILABLE, declaration, intake_note

    cid = make_case("SYN partial minute balance declaration")
    rows = _reused_book()
    rows[0]["交易时间"] = "2038-02-04 08:59"
    add_source(client, cid, encoded(rows))
    _check_reused_pair(client, cid, folded=True)
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    intake_note(client, cid, declaration(account="SYN-A", issuer="SYN Bank", currency="CNY", day="2038-02-04",
                                         since=f"{minute}:31", until=f"{minute}:40", balance=AVAILABLE))
    _check_reused_pair(client, cid, folded=folded)
