"""Money and the complete page must survive the small-selection boundary."""
from collections import Counter
from decimal import Decimal

from app import funds_projection as funds
from test_funds_projection import flow


def test_bounded_financial_ids_and_unchanged_full_totals(database, make_case, monkeypatch):
    case = int(make_case("SYN page id budget"))
    for i in range(1, 10):
        flow(database, case, i, "1.01" if i % 2 else "4.22", "CNY" if i % 2 else "USD")

    # Count the actual values passed to the optional list aggregate. A CASE
    # around the result alone cannot bound the size of an aggregate state.
    visits, selections = [], []
    query, summaries = database.q_raw, funds.summaries

    def visit(ident):
        visits.append(ident)
        return ident

    def measured(sql, params=None):
        if "_funds_page_source as materialized" in sql:
            sql = sql.replace("coalesce(list(id)", "coalesce(list(synthetic_page_reference(id))")
        return query(sql, params)

    def counted(sql, params, **kwargs):
        selections.append((sql, params))
        return summaries(sql, params, **kwargs)

    monkeypatch.setattr(database, "q_raw", measured)
    monkeypatch.setattr(funds, "summaries", counted)
    con = database.con()
    con.create_function("synthetic_page_reference", visit, ["BIGINT"], "BIGINT", side_effects=True)
    try:
        source = "select * from flows where case_id=?"
        smaller = source + " and id%3=0"
        by_ids = source + " and id in (select unnest(?::bigint[]))"
        full = funds.Financial(source, None, by_ids, [case])
        selected = funds.Financial(smaller, "case_id=? and id%3=0", by_ids, [case])
        for choice in (full, selected, None):
            baseline = None
            ids = [3, 6, 9] if choice is selected else list(range(1, 10))
            money = {"USD": Decimal("4.22"), "CNY": Decimal("2.02")} if choice is selected else {
                "USD": Decimal("16.88"), "CNY": Decimal("5.05")}
            for limit in (9, 8, 3, 0, -1):
                monkeypatch.setattr(funds, "_COUNTED_BY_IDS", limit)
                selections.clear()
                visits.clear()
                page = funds.ledger_page(source, [case], 2, 3, order="id", financial=choice)
                assert [row["id"] for row in page.rows] == [4, 5] and page.total == 9 and page.currencies == 2
                assert {row["currency"]: Decimal(row["amount"]) for row in page.selected["amount_totals"]} == money
                assert page.funds["observation_count"] == len(ids)
                if baseline is None:
                    baseline = page
                assert page == baseline
                [(sql, bindings)] = selections
                if choice is not None and limit >= 9:
                    assert sql == by_ids and Counter(bindings[-1]) == Counter(ids)
                    # DuckDB can evaluate inputs before the aggregate's
                    # FILTER. Only the IDs actually bound above are counted.
                    assert set(ids) <= set(visits) <= set(range(1, 10))
                    assert len(visits) == len(set(visits))
                else:
                    assert sql == (smaller if choice is selected else source) and bindings == [case]
                    assert len(visits) <= (limit + 1 if choice is not None else 0)
    finally:
        con.remove_function("synthetic_page_reference")
