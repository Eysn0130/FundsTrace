"""Two personal exports with the very same numbers, timestamps and amounts.

Exercise the registered import and canvas lifecycle. Each platform has its own
bank candidate. No timing uses a pre-parsed or partially committed wallet.
"""
from decimal import Decimal
import os

from app import db
from benchmarks.statement_cells import fixture
from test_counterparty_terminals import edge_money, graph
from test_cross_source_support import cold_reopen, funds, register, withdraw
from test_registered_question_scale import _timing
from test_wallet_statement import csv_file


def _walk(client, case, marking, active):
    current = graph(client, case)
    assert sorted(edge_money(edge) for edge in current["edges"]) == [Decimal("12.11")] * len(marking)
    assert all("SYN-BANK" not in node["account"] for node in current["nodes"])
    return [_lookup(client, case, current, flow, bank if active else None) for flow, bank in marking]


def _lookup(client, case, graph, flow, bank):
    bound = {"case_id": case, "canvas_id": 0, "flow_id": str(flow), "page": 1,
             "analysis_revision": graph["analysis_revision"], "membership_digest": graph["membership_digest"]}
    result = client.post("/api/flows/payment-candidates", json=bound).raise_for_status().json()
    assert result["count"] == len(result["candidates"]) == int(bank is not None)
    if bank:
        [candidate] = result["candidates"]
        assert candidate["account"] == bank
        assert candidate["basis"] == ["支付订单号", "银行记录标注支付平台"]
    return bound


def _check_records(case, source, n, platform):
    # Ground truth in cents, using the independent ordinal of every source row.
    # A repeated, missing or silently folded row fails even if the total holds.
    [answer] = db.q_raw("""
        with posted as (
           select r.record_no-1 i,r.source_row,r.disposition,l.flow_id,
                  f.trade_no,f.trade_time,f.self_account,f.payer_account,f.payee_account,f.amount,f.currency
           from import_records r
           left join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
           left join flows f on f.case_id=l.case_id and f.id=l.flow_id
           where r.case_id=? and r.source_id=?
        )
        select count(*) n, count(distinct i) serials, count(distinct flow_id) flows,
            count(*) filter (where disposition='imported' and source_row=i+2 and i>=0 and i<?
            and trade_no=lpad((i+1)::varchar,30,'0')
            and trade_time=timestamp '2042-05-01 10:00:00'+to_days(i%28)+to_seconds(i%3600)
            and starts_with(self_account,?) and self_account=payer_account and coalesce(payee_account,'')=''
            and amount*100=(i+1)*100+i%100 and currency='CNY') correct
        from posted""", [case, source["source_id"], n, platform + "·"])
    assert answer == dict.fromkeys(("n", "serials", "flows", "correct"), n)


def test_same_order_in_two_wallets_remains_two_traceable_observations(client, database, make_case):
    n = int(os.environ.get("FT_BENCH_WALLET_ROWS", "12"))
    assert 12 <= n <= 100_000
    print("synthetic wallet rows per file", n, flush=True)
    case = make_case("SYN shared references")
    one = Decimal(sum(100 * (i + 1) + i % 100 for i in range(n))).scaleb(-2)
    sources, marking = [], []
    for wallet, platform in (("wechat", "微信支付"), ("alipay", "支付宝")):
        carrier = (wallet + ".csv", fixture(wallet, n))
        with _timing(wallet + "_registration"):
            source = register(client, case, carrier, timeout=30 if n == 12 else 7200)
        sources.append(source)
        _check_records(case, source, n, platform)
        marking.append((source["rows"][13]["flow_id"], "SYN-BANK-" + wallet))
    assert funds(client, case) == (2 * n, [{"currency": "CNY", "amount": format(2 * one, ".2f")}])
    assert client.post("/api/track", json={"case_id": case, "flow_ids": [i for i, _ in marking]}).is_success
    _walk(client, case, marking, False)
    # The third bank reference differs by no field except its channel and account.
    carrier = ("bank.csv", csv_file([
        ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "币种", "交易流水号", "摘要"],
        *[["2042-05-12 10:00:11", bank, "SYN-CHANNEL", "12.11", "支", "CNY", f"{12:030d}", marker]
          for bank, marker in ((marking[0][1], "财付通"), (marking[1][1], "支付宝"), ("SYN-OTHER", "其他"))]]))
    with _timing("bank_registration"):
        bank = register(client, case, carrier, timeout=30 if n == 12 else 7200)
    cold_reopen(database)
    with _timing("cold_canvas_and_candidates"):
        previous = _walk(client, case, marking, True)
    assert funds(client, case) == (2 * n + 3, [{"currency": "CNY", "amount": format(2 * one + Decimal("36.33"), ".2f")}])
    with _timing("withdraw_bank"):
        assert withdraw(client, case, bank) == 200
    for bound in previous:
        assert client.post("/api/flows/payment-candidates", json=bound).status_code == 409
    _walk(client, case, marking, False)
    for index in (1, 0):
        with _timing("withdraw_" + ("alipay" if index else "wechat")):
            assert withdraw(client, case, sources[index]) == 200
        cold_reopen(database)
        _walk(client, case, marking[:index], False)
        if index:
            _check_records(case, sources[0], n, "微信支付")
            assert funds(client, case) == (n, [{"currency": "CNY", "amount": format(one, ".2f")}])
        else:
            assert funds(client, case) == (0, [])
