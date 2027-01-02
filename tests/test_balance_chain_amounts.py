"""An amount written past the cent is never rounded; the balance chain may prove it (F13).

Synthetic single-ledger CSVs through the public preview/commit, flows and stats.
Expected values follow by hand from the written balances: 1000.00 → 1100.01
can only be a credit of 100.01, one of the two cent values 100.005 lies between.
"""
import pytest

from test_feedback_import_api import complete

OWN = "0000000011112222"


def imported(client, cid, rows, balance=True):
    header = "交易时间,本方账号,对方账号,对方户名,收付标志,交易金额," + ("余额," if balance else "") + "币种\n"
    content = (header + "".join(
        f"{stamp},{OWN},{other},李四,{direction},{amount}," + (f"{written}," if balance else "") + "CNY\n"
        for stamp, other, direction, amount, written in rows)).encode()
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("synthetic-precision.csv", content)})
    assert response.status_code == 200, response.text
    view = response.json()
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    flows = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    return view["table_summary"], flows, records


def rows(third_balance="1100.01", amount="100.005", order=1):
    ledger = [("2026-05-01 09:00:00", "SYN-EXT1", "收", "50.00", "1000.00"),
              ("2026-05-01 09:10:00", "SYN-EXT2", "收", amount, third_balance),
              ("2026-05-01 09:20:00", "SYN-OUT1", "付", "0.01", "1100.00" if third_balance == "1100.01" else "1100.01")]
    return ledger[::order]


@pytest.mark.parametrize("order", [1, -1])
def test_the_chain_proves_the_cent_value_of_an_over_precise_amount(client, make_case, order):
    cid = make_case("Synthetic over-precise amount")
    summary, flows, records = imported(client, cid, rows(order=order))
    assert (summary["accepted"], summary["unresolved"]) == (3, 0)
    assert summary["currency_totals"] == {"CNY": "150.02"}
    assert sorted(row["amount"] for row in flows) == ["0.01", "100.01", "50.00"]
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["import_coverage"]["unresolved_records"] == 0
    record = next(row for row in records if row["details"].get("balance_chain_basis"))
    assert record["disposition"] == "imported"
    assert "100.005" in record["details"]["balance_chain_basis"] and "100.01" in record["details"]["balance_chain_basis"]


@pytest.mark.parametrize("case", ["no_balance", "unproved_balance"])
def test_an_unproved_over_precise_amount_stays_undecided_and_uncounted(client, make_case, case):
    cid = make_case("Synthetic undecided precision")
    ledger = rows("1100.02") if case == "unproved_balance" else rows()
    summary, flows, records = imported(client, cid, ledger, balance=case != "no_balance")
    # Never rounded: the row keeps its place and reason, adds nothing, raises no error.
    assert (summary["accepted"], summary["unresolved"]) == (2, 1)
    assert summary["currency_totals"] == {"CNY": "50.01"}
    assert "100.00" not in {row["amount"] for row in flows} and "100.01" not in {row["amount"] for row in flows}
    record = next(row for row in records if row["source_row"] == 3)
    assert (record["disposition"], record["reason_code"]) == ("unresolved", "amount_precision")
    assert record["flow_id"] is None and record["details"]["reason"]
