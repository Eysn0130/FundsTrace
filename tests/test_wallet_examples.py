"""Check the downloadable examples through the same import and graph routes described in the guide."""
from decimal import Decimal
from pathlib import Path

import pytest

from test_counterparty_terminals import edge_money, flows, graph, track_all
from test_cross_source_support import cold_reopen, register, withdraw

SAMPLES = Path(__file__).resolve().parents[1] / "docs" / "examples" / "wallet"


def load(client, cid, name):
    file = SAMPLES / (name + ".csv")
    return register(client, cid, (file.name, file.read_bytes()))


def test_wechat_sample_bank_and_wrong_card_suffix(client, database, make_case):
    cid = make_case("SYN published wallet examples")
    wallet = load(client, cid, "wechat")

    def money():
        return sorted(entry["amount"] for entry in flows(client, cid))

    def lead():
        rows = client.get("/api/flows", params={"case_id": cid}).raise_for_status().json()["rows"]
        item, = [entry for entry in rows if entry["amount"] == "108.03" and entry.get("payment")]
        return item["payment"]["bank_candidates"]

    assert money() == ["108.03", "51.06", "8.02"]
    track_all(client, cid)
    assert sorted(edge_money(edge) for edge in graph(client, cid)["edges"]) == [
        Decimal("8.02"), Decimal("51.06"), Decimal("108.03")]
    assert not lead()
    bank = load(client, cid, "bank")
    cold_reopen(database)
    assert len(flows(client, cid)) == 5
    assert [row["account"] for row in lead()] == ["0000000000017001"]
    assert withdraw(client, cid, bank) == 200
    assert money() == ["108.03", "51.06", "8.02"] and not lead()
    assert withdraw(client, cid, wallet) == 200 and not money()


def test_personal_alipay_downloadable_statement(client, database, make_case):
    cid = make_case("SYN balance and savings")
    load(client, cid, "alipay")
    track_all(client, cid)
    cold_reopen(database)
    ledger = graph(client, cid)
    assert ledger["transaction_count"] == 3
    assert sorted(edge_money(edge) for edge in ledger["edges"]) == [
        Decimal("37.00"), Decimal("50.03"), Decimal("51.06")]
    assert len([node for node in ledger["nodes"] if node["account"].endswith("·余额宝")]) == 1
    assert all("13****" not in node["account"] for node in ledger["nodes"])


@pytest.mark.parametrize("order", [("alipay-orders", "alipay-balance"), ("alipay-balance", "alipay-orders")])
def test_institutional_pair_in_both_orders(client, database, make_case, order):
    cid = make_case("SYN statement order")
    first, last = [load(client, cid, name) for name in order]
    assert len(flows(client, cid)) == 3
    track_all(client, cid)
    cold_reopen(database)
    assert sorted(edge_money(edge) for edge in graph(client, cid)["edges"]) == [Decimal("3.57"), Decimal("100.00")]
    assert graph(client, cid)["transaction_count"] == 2
    assert withdraw(client, cid, last) == 200
    assert len(flows(client, cid)) == (2 if order[0] == "alipay-balance" else 1)
    assert withdraw(client, cid, first) == 200 and not flows(client, cid)


@pytest.mark.parametrize("order", [("alipay-orders", "alipay-balance"), ("alipay-balance", "alipay-orders")])
def test_payment_clock_is_not_the_date_or_bank_processing_clock(client, database, make_case, monkeypatch, order):
    from datetime import datetime
    from app import analytics, native
    from test_analysis_money import run

    case = make_case("SYN payment time roles")
    uploads = {name: load(client, case, name) for name in order}
    payer = "支付宝·用户ID·2088000000000001"
    payee = "支付宝·用户ID·2088000000000002"
    cold_reopen(database)
    rows = client.get("/api/flows", params={"case_id": case}).raise_for_status().json()["rows"]
    ordered, = [r for r in rows if r["payment"].get("paid")]
    booked, = [r for r in rows if r["payment"].get("processing_time", "").endswith("10:02:01.345000")]
    assert ordered["payment"]["paid"] == "2042-05-06 10:02:01"
    assert ordered["payment"]["created"] == "2042-05-06 10:00:00"
    assert booked["payment"]["transaction_date"] == "20420506"
    assert booked["payment"]["processing_time"] == "2042-05-06 10:02:01.345000"

    def get_path():
        paths = run(client, case, algorithms=["paths"], path_src=payer, path_dst=payee, path_max_hops=1)
        only, = paths["paths"]["paths"]
        leg, = only["path"]
        assert leg["amount"] == "3.57"
        return leg["time"], only["start_time"], only["end_time"]

    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        assert get_path() == ("2042-05-06 10:02:01",) * 3
    assert get_path() == ("2042-05-06 10:02:01",) * 3
    with database.read_lock():
        paid, = [row for row in analytics.load_flows(case) if row["payee_account"] == payee]
        assert analytics._ledger_clock(paid, payer)[0] == datetime(2042, 5, 6, 10, 2, 1)
        assert analytics._clock_entry_id(paid, payer) == str(ordered["id"])
        assert len(paid["_entries"]) == 2
    assert withdraw(client, case, uploads["alipay-orders"]) == 200
    cold_reopen(database)
    with database.read_lock():
        remaining, = [row for row in analytics.load_flows(case) if row["payee_account"] == payee]
        assert analytics._ledger_clock(remaining, payer)[2]
        assert analytics._clock_fields(remaining, payer, "posting")["posting_time"] == "2042-05-06"
    assert withdraw(client, case, uploads["alipay-balance"]) == 200 and not flows(client, case)
