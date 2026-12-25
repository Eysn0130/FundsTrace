"""Payrolls and fees book hundreds of equal payments in one second: comparing them must not grow with the square."""
import csv
import datetime as dt
import io
import random
import time
from collections import defaultdict
from decimal import Decimal
from types import SimpleNamespace

import duckdb
import pytest

from app.services import import_posting_overlap, import_reprints
from test_automatic_table_import import preview as upload
from test_folder_evidence import complete

HEADERS = ("本方账号", "本方户名", "交易时间", "收付标志", "交易金额", "余额", "对方账号", "对方户名", "交易流水号", "摘要")
ROWS = 600
# Measured 1 to 3 s; the comparison of every row with every other took 15 to 40 s.
SECONDS = 10


def _batch(numbers, balances, start=10_000_000):
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(HEADERS)
    for index in range(ROWS):
        start -= 100
        writer.writerow(("6222000000000000011", "合成甲", "2024-01-05 10:00:00", "出", "100.00",
                         f"{start}.00" if balances else "", "6222000000000000022", "合成乙",
                         f"{numbers}{index:06d}" if numbers else "", "代发"))
    return text.getvalue().encode("utf-8-sig")


@pytest.mark.parametrize("first,second,kept", [
    pytest.param(("A", True), ("B", True, 20_000_000), ROWS, id="numbers and balances"),
    pytest.param(("A", False), ("B", False), ROWS, id="numbers"),
    pytest.param(("", True), ("", True, 20_000_000), ROWS, id="balances"),
    pytest.param(("A", True), ("", False), ROWS, id="one side writes neither"),
    pytest.param(("A", True), ("A", True), 0, id="the same rows")])
def test_a_second_file_of_equal_payments_is_compared_in_linear_time(client, database, make_case, monkeypatch, first, second, kept):
    held, spent = import_posting_overlap.held_rows, []

    def timed(*args, **kwargs):
        before = time.thread_time()
        try:
            return held(*args, **kwargs)
        finally:
            spent.append(time.thread_time() - before)
    monkeypatch.setattr(import_posting_overlap, "held_rows", timed)
    cid = make_case("SYN equal payments")
    for name, content in (("a.csv", _batch(*first)), ("b.csv", _batch(*second))):
        view = upload(client, cid, content, name)
        assert complete(client, cid, view, ready=True)["stage"] == "done"
    assert spent and max(spent) < SECONDS
    counted = database.q_raw("select count(*) n from import_records where case_id=? and source_id=? and disposition='imported'",
                             [cid, view["import_id"]])
    assert counted[0]["n"] == kept


@pytest.mark.parametrize("seed", range(6))
def test_a_crowd_gives_the_pairs_that_comparing_each_with_each_gives(monkeypatch, seed):
    """The pairs are counted by what rows write; the answer is that of the plain comparison, at the limit too."""
    draw, limit = random.Random(seed), (3, 20, 100)[seed % 3]
    monkeypatch.setattr(import_reprints, "PAIR_LIMIT", limit)
    con = duckdb.connect()

    def q_raw(sql, params):
        cursor = con.execute(sql, params)
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]
    monkeypatch.setattr(import_reprints, "db", SimpleNamespace(q_raw=q_raw))
    kinds = {"id": "bigint", "balance": "decimal(38,2)", "amount": "decimal(38,2)", "trade_time": "timestamp", "trade_time_utc": "timestamp"}
    columns = [*dict.fromkeys(["id", "case_id", "currency", "self_account", "trade_no", "payer_account", "payee_account",
                               "balance", "amount", "trade_time", "trade_time_utc", *import_reprints.FIELDS])]
    con.execute(f"create table flows({','.join(name + ' ' + kinds.get(name, 'varchar') for name in columns)})")
    exceeded = 0
    for _ in range(12):
        numbers, balances, ends = (draw.choice((1, 2, 30)) for _ in range(3))

        def written():
            other, paid = draw.choice(("", None, *(f"SYN-{end}" for end in range(ends)))), draw.random() < .8
            return {"self_account": "SYN", "payer_account": "SYN" if paid else other, "payee_account": other if paid else "SYN",
                    "trade_time": dt.datetime(2026, 1, 1, 10, 0, draw.randrange(2)), "trade_time_utc": None, "amount": Decimal("100.00"),
                    "currency": "CNY", "balance": draw.choice((None, *map(Decimal, range(balances)))),
                    "trade_no": draw.choice(("", None, *(f"N{number}" for number in range(numbers))))}
        flows = [{**written(), "id": number, "case_id": "c"} for number in range(1, draw.choice((8, 60)))]
        rows = [{**written(), "_source_row": number} for number in range(1, draw.choice((8, 60)))]
        con.execute("delete from flows")
        con.executemany(f"insert into flows values({','.join('?' * len(columns))})", [[flow.get(name) for name in columns] for flow in flows])

        def end(row):
            return row["payee_account" if row["payer_account"] == "SYN" else "payer_account"]
        groups = defaultdict(list)
        for row in rows:
            for flow in flows:
                if flow["payer_account"] is None or any(row[name] != flow[name] for name in ("trade_time", "amount")) or (row["payer_account"] == "SYN") != (flow["payer_account"] == "SYN"):
                    continue
                number = bool(row["trade_no"]) and row["trade_no"] == flow["trade_no"]
                balance = row["balance"] is not None and row["balance"] == flow["balance"]
                if (balance or None in (row["balance"], flow["balance"])) and (
                        not end(row) or end(flow) in ("", end(row)) or number and balance):
                    groups[row["trade_time"], row["payer_account"] == "SYN"].append((row["_source_row"], flow["id"], number, balance))
        expected = set()
        for pairs in groups.values():
            exceeded += len(pairs) > limit
            for chosen in (pairs, [pair for pair in pairs if pair[2]], [pair for pair in pairs if pair[3]]):
                if len(chosen) <= limit:
                    expected.update(pair[:2] for pair in chosen)
        found = import_reprints.candidates("c", {0: rows}, {}, set())
        assert {(row, flow) for row, same in found.items() for flow in same} == expected
    assert exceeded
