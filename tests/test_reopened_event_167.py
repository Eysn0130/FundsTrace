"""A scoped event must survive a reversal statement and a portable round trip."""
import pytest

from app import source_ledger
from test_cross_file_reversal_124 import _get, _money, _originals, _settle, _upload, _withdraw, csv_rows
from test_cross_source_support import cold_reopen
from test_mirror_pending_groups import export_import


@pytest.mark.parametrize("layout", ["complete", "earlier", "return-first", "same-serial", "zip"])
def test_an_opposite_ledger_can_support_one_of_the_two_held_rows(client, database, make_case, layout):
    payment, reversal = _originals()
    receipt = dict(payment, 本方账号="SYN-B", 交易流水号="SYN-CREDIT-4", 本笔交易后账面余额="210.01")
    if layout == "same-serial":
        receipt = dict(payment, 本方账号="SYN-B")
    cid = make_case()
    full = ("pair.csv", csv_rows([payment, reversal]))
    opposite = ("receipt.csv", csv_rows([receipt]))
    if layout == "zip":
        _upload(client, cid, [full, opposite], zipped=True)
    else:
        if layout == "return-first":
            _upload(client, cid, [("return.csv", csv_rows([reversal]))])
        if layout == "earlier":
            _, witness = _upload(client, cid, [opposite])
        view, _ = _upload(client, cid, [full])
        originals = _get(client, cid, f"imports/{view['import_id']}/records")["items"]
        assert [r["reason_code"] for r in originals] == ["reversal_pair", "reversal_pair"]
        if layout != "earlier":
            _money(client, cid, 0)
            assert all(r["flow_id"] is None for r in originals)
            _, witness = _upload(client, cid, [opposite])
    _, restored = export_import(client, cid)
    for case in (cid, restored):
        cold_reopen(database)
        _settle(case)
        rows = _money(client, case, 2, CNY="20.02")
        assert len(rows) == 2 and all(row["source_ledger"] is None for row in rows)
        [event] = [row for row in rows if row["granularity"] == "confirmed_event"]
        assert event["trade_time"] == payment["交易时间"]
        assert {row["trade_no"] for row in rows if row is not event} == {reversal["交易流水号"]}
        stats = _get(client, case, "stats")
        assert stats["event_summary"]["confirmed_amount_totals"] == [{"currency": "CNY", "amount": "10.01"}]
        assert source_ledger.reversal_counts(int(case))["possible_reversal"] == 1
        assert stats["certainty"]["confirmed"]["cnt"] == 2 and stats["certainty"]["open"]["cnt"] == 0
    if layout != "zip":
        _withdraw(client, cid, witness)
        _money(client, cid, 0)
        assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == 0
        _money(client, restored, 2, CNY="20.02")
