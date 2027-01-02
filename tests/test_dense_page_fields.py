"""Fields, filters and orders the dense case, account and flow pages read."""
import pytest

from test_account_registry import listing as plain_listing, profile
from test_cases import insert_flow
from test_raw_source_display import add_source, encoded, entries, targets, unknown, upload_bytes
from test_mirror_pending_groups import confirm_local_pair


def listing(client, cid, **params):
    return plain_listing(client, cid, with_activity=True, **params)


def page(client, cid, status=200, **params):
    response = client.get(f"/api/v1/cases/{cid}/flows", params=params)
    assert response.status_code == status, response.text
    return response.json()


def assert_rows_match_profiles(client, cid, rows):
    for row in rows:
        own = profile(client, cid, row["account"])
        for key in ("cnt", "in_cnt", "out_cnt", "in_totals", "out_totals", "tmin", "tmax", "time_basis"):
            assert row[key] == own[key], (row["account"], key)


@pytest.fixture
def mixed(client, database, make_case, flow_row):
    """Two currencies, one unmarked, an undated flow, an unknown amount and a self transfer."""
    cid, other = make_case("Synthetic dense"), make_case("Synthetic dense other")
    rows = [("A", "B", "10.00", "CNY", "2026-01-01 08:00:00"), ("B", "A", "9999999999999999.99", "CNY", "2026-01-02 08:00:00"),
            ("A", "C", "500.00", "USD", "2026-01-03 08:00:00"), (" A", "A", "3.00", "CNY", "2026-01-04 08:00:00"),
            ("C", "B", "7.00", "", None), ("D", "B", None, "CNY", "2026-01-05 08:00:00")]
    ids = [insert_flow(database, cid, flow_row, payer_account=payer, payee_account=payee, amount=amount, currency=currency,
                       trade_time=when, payer_bank="合成银行甲" if payer.strip() == "A" else "", payee_bank="")
           for payer, payee, amount, currency, when in rows]
    insert_flow(database, other, flow_row, payer_account="A", payee_account="Z", amount="1.00")
    return cid, [str(value) for value in ids]


def test_each_account_row_states_its_profile_numbers(client, mixed):
    cid, _ = mixed
    rows = listing(client, cid)["items"]
    assert [row["account"] for row in rows] == ["A", "B", "C", "D"]
    assert_rows_match_profiles(client, cid, rows)
    a, b, c, d = rows
    plain = plain_listing(client, cid)["items"]
    assert "cnt" not in plain[0] and all(row.items() >= item.items() for row, item in zip(rows, plain))
    assert (a["cnt"], a["in_cnt"], a["out_cnt"]) == (4, 2, 3)  # The transfer to itself is one transaction.
    assert a["in_totals"] == [{"currency": "CNY", "amount": "10000000000000002.99"}]
    assert a["out_totals"] == [{"currency": "CNY", "amount": "13.00"}, {"currency": "USD", "amount": "500.00"}]
    assert a["banks"] == ["合成银行甲"] and b["banks"] == []
    assert d["out_totals"] == [{"currency": "CNY", "amount": None}]
    assert listing(client, cid, q="b")["items"] == [b]
    assert listing(client, cid, q="B", account_exact=True)["items"] == [b]


def test_a_fold_across_accounts_keeps_each_accounts_own_record(client, database, make_case, flow_row):
    """Two records of one payment between different accounts: the case counts one, each account still its own."""
    cid = make_case("Synthetic cross fold")
    kept, folded, _ = (insert_flow(database, cid, flow_row, payer_account=payer, payee_account=payee, amount="8.00")
                       for payer, payee in (("A", "B"), ("A2", "B"), ("A2", "C")))
    for flow, peer in ((kept, folded), (folded, kept)):
        database.x("insert into mirror_pairs values (?,?,?,?,'user')", [cid, flow, kept, peer])
    rows = listing(client, cid)["items"]
    assert {row["account"]: row["cnt"] for row in rows} == {"A": 1, "A2": 2, "B": 1, "C": 1}
    assert_rows_match_profiles(client, cid, rows)
    assert [row["account"] for row in listing(client, cid, sort="count")["items"]] == ["A2", "A", "B", "C"]
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 2


def test_accounts_are_ranked_within_one_currency(client, mixed, make_case):
    cid, _ = mixed

    def order(**params):
        whole = listing(client, cid, **params)
        paged = [listing(client, cid, page=n, page_size=1, **params)["items"][0] for n in range(1, 5)]
        assert paged == whole["items"] and whole["total"] == 4
        return [row["account"] for row in whole["items"]]

    assert order(order="desc") == ["D", "C", "B", "A"]
    assert order(sort="count") == ["A", "B", "C", "D"]
    assert order(sort="count", order="asc") == ["D", "C", "A", "B"]
    assert order(sort="in_amount", currency="CNY") == ["A", "B", "C", "D"]
    assert order(sort="out_amount", currency="CNY") == ["B", "A", "C", "D"]  # D's amount is unknown: last, not zero.
    assert order(sort="out_amount", currency="CNY", order="asc") == ["A", "B", "C", "D"]
    assert order(sort="in_amount", currency="__none__") == ["B", "A", "C", "D"]
    refused = client.get("/api/account-registry", params={"case_id": cid, "sort": "in_amount"})
    assert refused.status_code == 422 and "币种" in refused.json()["detail"]
    assert listing(client, make_case("Synthetic empty"), sort="in_amount")["items"] == []


def test_case_statistics_and_opt_in_case_counts(client, mixed, database):
    cid, _ = mixed
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["currency_counts"] == [{"currency": "", "count": 1}, {"currency": "CNY", "count": 4}, {"currency": "USD", "count": 1}]
    assert sum(item["count"] for item in stats["currency_counts"]) == stats["flows"] == 6
    assert (stats["tmin"], stats["tmax"], stats["time_basis"]) == ("2026-01-01 08:00:00", "2026-01-05 08:00:00", "unqualified")
    assert stats["undecided_groups"] == []
    plain = client.get("/api/v1/cases").json()["items"]
    assert all(set(item) == {"id", "name", "created_at"} for item in plain)
    counted = {item["id"]: item for item in client.get("/api/v1/cases", params={"with_counts": True}).json()["items"]}
    assert (counted[str(cid)]["flow_count"], counted[str(cid)]["account_count"]) == (stats["flows"], stats["accounts"])
    assert list(counted) == [item["id"] for item in plain]


@pytest.mark.parametrize("sort,expected", [
    ("time_desc", [5, 3, 2, 1, 0, 4]), ("time_asc", [0, 1, 2, 3, 5, 4])])
def test_time_orders_page_without_gap_or_repeat(client, mixed, sort, expected):
    cid, ids = mixed
    pages = [page(client, cid, sort=sort, page_size=2, page=n) for n in (1, 2, 3)]
    assert [row["id"] for value in pages for row in value["items"]] == [ids[index] for index in expected]
    assert {value["total"] for value in pages} == {6}


def test_equal_keys_keep_a_total_order(client, database, make_case, flow_row):
    cid = make_case("Synthetic ties")
    ids = {str(insert_flow(database, cid, flow_row, amount="5.00")) for _ in range(7)}
    for sort in ("time_desc", "time_asc", "amount_desc", "amount_asc"):
        for granularity in ("events", "observations"):
            seen = [row["id"] for n in (1, 2, 3, 4) for row in
                    page(client, cid, sort=sort, page=n, page_size=2, granularity=granularity)["items"]]
            assert len(seen) == 7 and set(seen) == ids


def test_flow_filters_and_amount_orders(client, mixed):
    cid, ids = mixed

    def picked(**params):
        value = page(client, cid, **params)
        assert value["total"] == value["cnt"] == len(value["items"])
        return [ids.index(row["id"]) for row in value["items"]]

    assert picked(currency="CNY", sort="amount_desc") == [1, 0, 3, 5]
    assert picked(currency="CNY", sort="amount_asc") == [3, 0, 1, 5]
    assert picked(currency="__none__") == [4]
    assert len(picked(currency="")) == 6  # An empty value filters nothing, as the other parameters.
    assert picked(min_amount="3.00", max_amount="10.00") == [3, 0, 4]  # Bounds are inclusive; an unknown amount is out.
    assert picked(time_from="2026-01-02", time_to="2026-01-04") == [3, 2, 1]  # A bare end date holds that whole day.
    totals = page(client, cid, time_from="2026-01-03")["amount_totals"]
    assert totals == [{"currency": "CNY", "amount": None}, {"currency": "USD", "amount": "500.00"}]
    assert page(client, cid, 422, sort="amount_desc")["error"]["code"] == "currency_required"
    assert picked(sort="amount_desc", min_amount="400.00", max_amount="600.00") == [2]
    for params, code in (({"min_amount": "2", "max_amount": "1"}, "invalid_amount_range"),
                         ({"min_amount": "0.001"}, "invalid_amount_range"), ({"time_from": "昨天"}, "invalid_time_range"),
                         ({"time_from": "2026-01-01", "time_to": "2026-01-02T00:00:00+08:00"}, "invalid_time_range"),
                         ({"time_from": "2026-01-01T00:00:00+08:00"}, "time_basis_incomparable"),
                         ({"sort": "amount"}, "invalid_request")):
        assert page(client, cid, 422, **params)["error"]["code"] == code, params


def test_a_same_transfer_decision_moves_every_surface_together(client, make_case):
    cid = make_case("SYN dense decision")
    rows = entries()
    rows[0]["交易余额"] = "1000.01"
    # The second bank numbers its own book: one number in both would prove one transfer at once.
    receipt, = [row for row in rows if row["交易流水号"] == "SYN-PAIR1" and row["收付标志"] == "进"]
    receipt["交易流水号"] = "SYN-PAIR2"
    add_source(client, cid, encoded(rows))
    observed = targets(client, cid)

    def read():
        stats = client.get(f"/api/v1/cases/{cid}/stats").json()
        counted, = [item for item in client.get("/api/v1/cases?with_counts=true").json()["items"] if item["id"] == str(cid)]
        flows = page(client, cid)
        run = client.post("/api/analysis/run", json={"case_id": cid, "params": {"algorithms": ["cycles"]}}).json()["source_snapshot"]
        accounts = listing(client, cid)["items"]
        assert_rows_match_profiles(client, cid, accounts)
        assert stats["flows"] == counted["flow_count"] == flows["cnt"] == run["flows"] == sum(
            item["count"] for item in stats["currency_counts"])
        assert stats["amount_totals"] == flows["amount_totals"] == run["amount_totals"]
        assert stats["undecided_groups"] == counted["undecided_groups"] == run["undecided_groups"]
        return stats["flows"], stats["amount_totals"][0]["amount"], stats["undecided_groups"], flows["total"]

    # The two postings of 1.00 in the second before are asked too: a payment and a receipt of two books within seconds (PR 973).
    assert read() == (4, "76.82", [{"currency": "CNY", "count": 2}], 4)
    confirm_local_pair(client, cid, [row["id"] for row in observed])
    assert read() == (3, "39.41", [{"currency": "CNY", "count": 1}], 4)


def test_an_account_without_transactions_ranks_as_zero_and_not_as_unknown(client, database, make_case, flow_row):
    cid = make_case("Synthetic zero count")
    for payer in ("F1", "F3", "F3", "F3"):
        insert_flow(database, cid, flow_row, payer_account=payer, payee_account="")
    for account in ("F1", "F3", "IDONLY"):
        database.x("insert into account_ids(case_id,account,id_no) values (?,?,'110101199001010011')", [cid, account])
    for order, expected in (("asc", [("IDONLY", 0), ("F1", 1), ("F3", 3)]), ("desc", [("F3", 3), ("F1", 1), ("IDONLY", 0)])):
        rows = listing(client, cid, source="identity", sort="count", order=order)["items"]
        assert [(row["account"], row["cnt"]) for row in rows] == expected


def test_time_span_of_mixed_clocks_and_of_no_time(client, database, make_case, flow_row):
    def span(cid):
        stats = client.get(f"/api/v1/cases/{cid}/stats").json()
        assert_rows_match_profiles(client, cid, listing(client, cid)["items"])
        return stats["flows"], stats["tmin"], stats["tmax"], stats["time_basis"]

    mixed_clocks, undated = make_case("Synthetic clocks"), make_case("Synthetic undated")
    insert_flow(database, mixed_clocks, flow_row, trade_time="2026-01-01 08:00:00")
    insert_flow(database, undated, flow_row, trade_time=None)
    assert span(mixed_clocks) == (1, "2026-01-01 08:00:00", "2026-01-01 08:00:00", "unqualified")
    insert_flow(database, mixed_clocks, flow_row, trade_time="2026-01-02 08:00:00", trade_time_utc="2026-01-02 00:00:00",
                trade_time_original="2026-01-02T08:00:00+08:00", trade_time_offset="+08:00")
    assert span(mixed_clocks) == (2, None, None, "mixed")
    assert span(undated) == (1, None, None, "unqualified")


def test_a_source_entry_without_known_effect_is_listed_but_not_counted(client, make_case):
    cid = make_case("Synthetic neutral entry")
    raw, name = upload_bytes([unknown("1.23")])
    add_source(client, cid, raw, name)
    value = page(client, cid)
    assert (value["total"], value["cnt"], value["amount_totals"]) == (1, 0, [])


def test_one_scan_gives_both_summaries_with_unknown_codes(client, mixed, database):
    from app import funds_projection as funds
    cid, _ = mixed
    source = "select * from effective_flows where case_id=?"
    bounded, selected, counts = funds.summaries(source, [cid])
    assert bounded == funds.summary(source, [cid]) and selected == funds.summary(source, [cid], selected=True)
    assert counts == [{"currency": "", "count": 1}, {"currency": "CNY", "count": 4}, {"currency": "USD", "count": 1}]


def test_another_column_or_currency_does_not_sum_the_case_again(client, mixed, database, flow_row, monkeypatch):
    from app.services import accounts
    cid, _ = mixed
    reads, read = [], accounts._read_rankings
    monkeypatch.setattr(accounts, "_read_rankings", lambda case: reads.append(case) or read(case))
    monkeypatch.setattr(accounts, "_RANKING", None)
    orders = {}
    for params in ({"sort": "count"}, {"sort": "in_amount", "currency": "CNY"}, {"sort": "out_amount", "currency": "CNY"},
                   {"sort": "in_amount", "currency": "__none__"}, {"sort": "out_amount", "currency": "__none__", "order": "asc"},
                   {"sort": "count", "order": "asc"}):
        for page in (1, 2):
            orders[tuple(params.items()), page] = [row["account"] for row in listing(client, cid, page=page, page_size=2, **params)["items"]]
    assert reads == [cid]
    # The same answers as when each is summed on its own.
    for (params, page), shown in orders.items():
        monkeypatch.setattr(accounts, "_RANKING", None)
        assert [row["account"] for row in listing(client, cid, page=page, page_size=2, **dict(params))["items"]] == shown
    # A change to the case is summed anew.
    reads.clear()
    insert_flow(database, cid, flow_row, payer_account="A", payee_account="Z", amount="1.00", currency="CNY")
    from app import analysis_snapshot
    with database.transaction():
        analysis_snapshot.invalidate(cid)
    assert "Z" in [row["account"] for row in listing(client, cid, sort="count")["items"]]
    listing(client, cid, sort="in_amount", currency="CNY")
    assert reads == [cid]
