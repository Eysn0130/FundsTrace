"""An original can remain visible while its amount does not count."""
import pytest

from app import account_identity, analysis_snapshot, db, financial_membership, funds_projection, native
from app.services import cases
from test_case_stats_coverage import shared_pair
from test_funds_projection import flow
from test_large_case_pages import open_page
from test_stats_account_count import account_case


def _more(cid):
    # Two marked returns, a negative source record, 64 individual cents,
    # an independent high precision amount and a row with no endpoints.
    for i in (7, 8):
        flow(db, cid, i, "50.11", payer="RETURN-A", payee="RETURN-B")
        db.x("insert into statement_reversal_links values (?,?,?)", [cid, i, 15-i])
    flow(db, cid, 9, "7.12", payer="", payee="")
    flow(db, cid, 10, "9999999999999999.99", currency="USD")
    db.x("insert into source_ledger_index(case_id,flow_id) values (?,7),(?,9)", [cid, cid])
    db.x("""insert into flows(case_id,id,trade_time,amount,currency,payer_account,payee_account)
            select ?,i,timestamp '2042-01-01',0.01,'CNY','A','B' from range(200,264) s(i)""", [cid])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)


def _observing(monkeypatch):
    sql = []
    read = db.q_raw

    def traced(query, *args, **kwargs):
        sql.append(query)
        return read(query, *args, **kwargs)

    monkeypatch.setattr(db, "q_raw", traced)
    return sql


@pytest.mark.parametrize("legacy", [False, True])
def test_first_table_keeps_the_two_books_distinct(client, database, make_case, monkeypatch, legacy):
    cid, _ = account_case(database, make_case, nonrepresentative=True)
    _more(cid)
    opts = {"granularity": "observations", "size" if legacy else "page_size": 100}
    with monkeypatch.context() as control:
        control.setattr(native, "core", None)
        full = open_page(client, cid, legacy, opts)
    assert full["total"] == 74
    rows = full["rows" if legacy else "items"]
    ids = set(range(1, 11)) | set(range(200, 264))
    assert len(rows) == len(ids) and {int(r["id"]) for r in rows} == ids
    # The signed source record, two returns and unnamed observation
    # are visible. None is counted. The event combines records 1 and 2.
    assert full["funds"]["observation_count"] == 70
    if not legacy:
        assert full["cnt"] == 69
        assert full["amount_totals"] == [{"currency": "CNY", "amount": "103.64"},
                                          {"currency": "USD", "amount": "9999999999999999.99"}]
    queries = _observing(monkeypatch)
    for limit in (128, 3):
        monkeypatch.setattr(funds_projection, "_COUNTED_BY_IDS", limit)
        assert open_page(client, cid, legacy, opts) == full
    plans = [q for q in queries if "_funds_page_source as materialized" in q]
    assert len(plans) == 2
    assert all(("from source_visible_flows" not in q) == bool(native.core) for q in plans)
    assert financial_membership._SCOPE.get() is None


def test_summary_never_counts_the_source_only_amount(database, make_case, monkeypatch):
    cid, expected = account_case(database, make_case, nonrepresentative=True)
    _more(cid)
    with db.read_lock():
        with monkeypatch.context() as control:
            control.setattr(native, "core", None)
            reference, _ = cases.case_summary(cid)
            count = cases.account_count(cid)
        assert count == len(expected | {"RETURN-A", "RETURN-B", "SYN-A", "SYN-B"})
        assert reference[1]["amount_totals"] == [{"currency": "CNY", "amount": "103.64"},
                                                  {"currency": "USD", "amount": "9999999999999999.99"}]
        queries = _observing(monkeypatch)
        summary, accounts = cases.case_summary(cid)
        assert summary == reference
        assert accounts == (count if native.core else None)
        assert any("scoped_case_rows" in q for q in queries) == bool(native.core)
        assert financial_membership._SCOPE.get() is None


def test_cancelled_copy_enters_the_page_only_with_a_ledger_witness(client, database, make_case, monkeypatch):
    cid = make_case("SYN cancelled record on the page")
    shared_pair(client, cid, zero_witness=True)
    assert account_identity.wait_idle(30)
    original, = db.q_raw("select id from flows where case_id=?", [cid])
    flow(db, cid, 2**53 + 1, "0.03", "USD")
    monkeypatch.setattr(financial_membership, "_MIN_ROWS", 1)
    for visible in (False, True, False):
        if visible:
            db.x("insert into source_ledger_index(case_id,flow_id) values (?,?)", [cid, original["id"]])
        else:
            db.x("delete from source_ledger_index where case_id=? and flow_id=?", [cid, original["id"]])
        analysis_snapshot.invalidate(cid, refresh_source_index=False)
        with monkeypatch.context() as control:
            control.setattr(native, "core", None)
            expected = open_page(client, cid, False, {})
        actual = open_page(client, cid, False, {})
        assert actual == expected
        assert actual["cnt"] == 1
        assert actual["amount_totals"] == [{"currency": "USD", "amount": "0.03"}]
        assert {int(r["id"]) for r in actual["items"]} == (
            {2**53 + 1, original["id"]} if visible else {2**53 + 1})
        assert financial_membership._SCOPE.get() is None


@pytest.mark.parametrize("observations,limit", [(False, 100), (True, 1)])
def test_a_filtered_page_agrees_with_complete_shared_facts(database, make_case, monkeypatch, observations, limit):
    from app import source_ledger
    from test_funds_page_payload import wide_listing
    from test_large_case_pages import shared_case

    # Confirmed events, two kinds of folds, missing facts and time bases,
    # balances, unknown currencies, and competitors outside the page.
    cid, ids, draw = shared_case(database, make_case, 681)
    monkeypatch.setattr(financial_membership, "_MIN_ROWS", 1)
    monkeypatch.setattr(funds_projection, "_COUNTED_BY_IDS", limit)
    where = "case_id=? and id in (select unnest(?::bigint[]))"
    opts = {"order": "amount desc nulls last,id desc", "observations": observations}
    with db.read_snapshot():
        for chosen in (ids, draw.sample(ids, 41), []):
            params = [cid, chosen]
            expected = wide_listing("select * from flows where " + where, params, 9, 6,
                                    payload=None, financial=None, **opts)
            actual = source_ledger.visible_page(cid, where, params, 9, 6, **opts)
            assert actual == expected
            assert financial_membership._SCOPE.get() is None


def test_no_membership_escapes_an_interrupted_page(database, make_case, monkeypatch):
    from app import source_ledger

    cid, _ = account_case(database, make_case)
    monkeypatch.setattr(financial_membership, "_MIN_ROWS", 1)

    class Interrupted(Exception):
        pass

    def stop(*_, **kwargs):
        assert bool(financial_membership.physical_page(cid)) == bool(native.core)
        raise Interrupted()

    with db.read_lock():
        with monkeypatch.context() as patched:
            patched.setattr(funds_projection, "ledger_page", stop)
            with pytest.raises(Interrupted):
                source_ledger.visible_page(cid, "case_id=?", [cid], 9, 0, observations=True)
        assert financial_membership._SCOPE.get() is None
        # A newly registered return must affect the next financial selection,
        # without removing the two physical rows or their original amounts.
        def page():
            return source_ledger.visible_page(cid, "case_id=? and id in (4,5)", [cid], 2, 0, observations=True)

        before = page()
        assert before.selected["cnt"] == 2
        db.x("insert into statement_reversal_links values (?,4,5),(?,5,4)", [cid, cid])
        after = page()
        assert after.selected["cnt"] == 0
        assert before.total == after.total == 2
        assert {row["id"]: row["amount"] for row in after.rows} == {row["id"]: row["amount"] for row in before.rows}
        db.x("delete from statement_reversal_links where case_id=?", [cid])
        assert page() == before
        assert financial_membership._SCOPE.get() is None


def test_a_price_boundary_keeps_every_source_in_the_page_order(client, database, make_case):
    cid, _ = account_case(database, make_case)
    _more(cid)
    options = {"granularity": "observations", "currency": "CNY", "min_amount": "0.01",
               "max_amount": "0.01", "page_size": 7, "page": 9}
    for order, expected in (("amount_asc", list(range(256, 263))), ("amount_desc", list(range(207, 200, -1)))):
        answer = open_page(client, cid, False, {**options, "sort": order})
        assert [int(row["id"]) for row in answer["items"]] == expected
        assert answer["cnt"] == answer["total"] == answer["funds"]["observation_count"] == 64
        assert answer["amount_totals"] == [{"currency": "CNY", "amount": "0.64"}]
    high = open_page(client, cid, False, {"min_amount": "9999999999999999.99", "currency": "USD"})
    assert [int(row["id"]) for row in high["items"]] == [10]
    assert high["amount_totals"] == [{"currency": "USD", "amount": "9999999999999999.99"}]
