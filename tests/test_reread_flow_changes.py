"""P5 reports distinct payments separately from changes to their supporting rows."""
from decimal import Decimal

import pytest

from app.services import import_posting_overlap as overlap, upgrade_reread
from test_archive_reused_serial import export, original
from test_cross_source_support import cold_reopen
from test_folder_evidence import archive
from test_retired_duplicate_support import _unreadable_b
from test_same_ledger_repeat import OPENING, TWICE, _file, _row
from test_source_ledger import add_source
from test_table_contract_lifecycle import source_records
from test_upgrade_reread import revert_current, status, upgrade_amounts


def _currency(added, removed=0):
    return [{"currency": "CNY", "added": added, "removed": removed, "changed": 0,
             "added_amount": "100.00" if added else "0.00", "removed_amount": "100.00" if removed else "0.00"}]


def _pending_excerpt(client, database, make_case, monkeypatch, number):
    case = make_case()
    owner, a, b = original(client, case)
    # At first B could not be checked. The same local serial is used by
    # both payments. Only the separate payment number can settle the row.
    for table in ("source_number_cells", "source_number_members", "source_number_unnamed"):
        database.x(f"delete from {table} where case_id=? and source_id=? and member_path='two/b.csv'", [case, owner])
    with monkeypatch.context() as fault:
        _unreadable_b(fault)
        view, job = add_source(client, case, archive([("selection.csv", export(number))]), "selection.zip")
    sid = view["import_id"]
    assert source_records(client, case, sid)[0]["flow_id"] is None
    return case, owner, a, b, sid, job["result"]


@pytest.mark.parametrize("number,added", [("SYN_P1", 0), ("SYN-P3", 1)])
@pytest.mark.parametrize("later", [False, True])
def test_restored_excerpt_against_complete_ledger(client, database, make_case, monkeypatch, number, added, later):
    case, owner, a, b, sid, receipt = _pending_excerpt(client, database, make_case, monkeypatch, number)
    base = f"/api/v1/cases/{case}"
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    monkeypatch.setattr(upgrade_reread, "_DIFF_ROWS", 1)
    if later:
        path = database.DATA_DIR / "uploads" / (sid + ".zip")
        missing = path.rename(path.with_suffix(".missing"))
        upgrade_reread.run_pending()
        partial = status(client, case)
        assert [r["reason"] for r in partial["needs_review"]] == ["source_missing"]
        assert partial["revert_available"] and partial["summary"]["total"] == 0
        missing.rename(path)
    upgrade_reread.run_pending()

    def check():
        st = status(client, case)
        assert st["state"] == "current" and st["revert_available"] and not st["needs_review"], st
        stats = client.get(base + "/stats").raise_for_status().json()
        assert stats["amount_totals"] == [{"currency": "CNY", "amount": "300.00" if added else "200.00"}]
        flows = client.get(base + "/flows?granularity=observations").raise_for_status().json()["items"]
        members = [sorted(s["member_path"] for s in client.get(
            base + "/flows/" + f["id"] + "/sources").raise_for_status().json()["items"]) for f in flows]
        expected = [["one/a.csv"], ["selection.csv"], ["two/b.csv"]] if added else [
            ["one/a.csv", "selection.csv"], ["two/b.csv"]]
        assert sorted(members) == expected
        summary = st["summary"]
        assert (summary["added"], summary["removed"], summary["changed"], summary["total"]) == (added, 0, 0, added)
        assert summary["by_currency"] == _currency(added)
        [row] = [r for r in summary["rows"] if r["member_path"] == "selection.csv"]
        assert (row["source_row"], row["change"]) == (2, "added" if added else "other")
        assert client.get(f"{base}/imports/{sid}").raise_for_status().json()["result"] == receipt
        return st

    state = check()
    if later:
        assert state["summary"]["restored"] and partial["revert_revision"] != state["revert_revision"]
    cold_reopen(database)
    assert check() == state
    assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
    assert source_records(client, case, sid)[0]["flow_id"] is None
    assert {r["flow_id"] for r in source_records(client, case, owner)} == {a, b}
    client.post(base + "/reread/apply").raise_for_status()
    upgrade_reread.wait_idle()
    check()


def test_equal_amount_added_and_removed_on_separate_ledgers(client, make_case, monkeypatch):
    case = make_case()
    # Ledger 1 previously counted a second print. Ledger 2 previously
    # folded two distinct payments. The net change in CNY is zero.
    with monkeypatch.context() as old:
        old.setattr(overlap, "_same_ledger_repeats", lambda *a, **kw: None)
        _, first = add_source(client, case, TWICE, "one.csv")
    pay = _row("10:00:00", "贷", "100.00", "1200.00")
    close = _row("11:00:00", "借", "50.00", "1150.00", "SYN-Z")
    second = _file(OPENING, pay, pay, close).replace(b"SYN-OWN-1", b"SYN-OWN-2")
    with monkeypatch.context() as old:
        old.setattr(overlap, "_balance_proves_one_posting", lambda *args: True)
        _, other = add_source(client, case, second, "two.csv")
    assert (first["result"]["ok"], other["result"]["ok"]) == (4, 3)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread.run_pending()
    summary = status(client, case)["summary"]
    assert (summary["total"], summary["added"], summary["removed"]) == (2, 1, 1)
    assert summary["by_currency"] == _currency(1, 1)


def test_changed_payment_also_gains_a_source(client, database, make_case, monkeypatch):
    case, *_ = _pending_excerpt(client, database, make_case, monkeypatch, "SYN_P1")
    upgrade_amounts(monkeypatch, {("amount", Decimal("100")): Decimal("120")})
    upgrade_reread.run_pending()
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "240.00"}]
    summary = status(client, case)["summary"]
    assert (summary["total"], summary["added"], summary["removed"], summary["changed"]) == (2, 0, 0, 2)
    assert summary["by_currency"] == [{**_currency(0)[0], "changed": 2}]
    assert {r["member_path"]: r["change"] for r in summary["rows"]} == {
        "one/a.csv": "changed", "two/b.csv": "changed", "selection.csv": "other"}
