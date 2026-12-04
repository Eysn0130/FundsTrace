"""A balance that cannot be read, or that disagrees, does not withhold its amount (F11).

Synthetic single-ledger CSVs through the public preview/commit and flow reads.
The expected amounts and balances are the written cells, read by hand.
"""
import pytest

from test_feedback_import_api import complete

OWN = "6222000011112222"


def imported(client, cid, content):
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("synthetic-balance.csv", content)})
    assert response.status_code == 200, response.text
    view = response.json()
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    flows = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    return view["table_summary"], flows, records


def running(balances):
    header = "交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,余额,币种\n"
    rows = [("2026-04-01 09:00:00", "SYN-EXT1", "收", "100.00"), ("2026-04-01 09:10:00", "SYN-EXT2", "收", "80.00")]
    return (header + "".join(f'{stamp},{OWN},{other},李四,{direction},{amount},"{balance}",CNY\n'
                             for (stamp, other, direction, amount), balance in zip(rows, balances))).encode()


@pytest.mark.parametrize("written,expected", [
    ("1,000.00 贷", "1000.00"),   # a credit balance, read as an amount is
    ("1,000.00 借", "-1000.00"),  # a debit (overdrawn) balance
    ("abc", None),                 # unreadable: left empty, the cell stays in the original
    ("2180.00元", None),           # unreadable until the shared amount spellings read 元
])
def test_an_unreadable_or_marked_balance_keeps_the_amount(client, make_case, written, expected):
    cid = make_case("Synthetic balance spelling")
    summary, flows, records = imported(client, cid, running(["1,100.00", written]))
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)
    assert summary["currency_totals"] == {"CNY": "180.00"}
    by_amount = {row["amount"]: row for row in flows}
    assert by_amount["100.00"]["balance"] == "1100.00"
    assert by_amount["80.00"]["balance"] == expected
    second = next(row for row in records if row["source_row"] == 3)
    assert second["disposition"] == "imported"
    if expected is None:
        assert written in second["details"]["balance_reading"]


@pytest.mark.xfail(strict=True, reason="the shared amount reader (cell-format branch) adds 元; balances then read it too")
def test_a_balance_written_with_yuan_reads_as_its_amount(client, make_case):
    cid = make_case("Synthetic balance with unit")
    _, flows, _ = imported(client, cid, running(["1,100.00", "2180.00元"]))
    assert {row["amount"]: row["balance"] for row in flows}["80.00"] == "2180.00"


def same_entry(direction):
    header = "交易时间,本方账号,对方账号,对方户名" + (",收付标志" if direction else "") + ",交易金额,交易前账面余额,交易后账面余额,币种\n"
    cells = f"2026-04-02 09:00:00,{OWN},SYN-EXT,李四" + (f",{direction}" if direction else "") + ",100.00,1000.00,1050.00,CNY\n"
    return (header + cells).encode()


def test_a_written_direction_is_booked_when_its_own_balances_disagree(client, make_case):
    cid = make_case("Synthetic same-entry break")
    summary, flows, records = imported(client, cid, same_entry("收"))
    # Amount and direction are written and agree: booked as written; only the break is recorded.
    assert (summary["accepted"], summary["unresolved"]) == (1, 0)
    assert summary["currency_totals"] == {"CNY": "100.00"}
    [flow] = flows
    assert (flow["amount"], flow["payee_account"], flow["balance"]) == ("100.00", OWN, "1050.00")
    [record] = records
    assert record["disposition"] == "imported" and record["details"]["balance_basis"] == "same_entry_break"


def test_a_direction_resting_on_disagreeing_balances_stays_undecided(client, make_case):
    cid = make_case("Synthetic same-entry undecided")
    summary, flows, records = imported(client, cid, same_entry(""))
    # Only the balances could give the direction, and they disagree with the amount.
    assert (summary["accepted"], summary["unresolved"], summary["currency_totals"]) == (0, 1, {})
    assert flows == []
    [record] = records
    assert (record["disposition"], record["reason_code"]) == ("unresolved", "balance_amount_conflict")
    assert record["details"]["reason"]
