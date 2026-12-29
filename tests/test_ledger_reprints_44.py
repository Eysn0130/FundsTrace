"""Original short-number acceptance assertions for the registered exports."""
import pytest

from app import account_identity, db, same_side_pairs
from benchmarks.upgrade_books import _exports, _statement, _total
from test_cross_source_support import cold_reopen, register, withdraw


def _counted(client, cid):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    # A reading that stopped with an error leaves every print counted, and every question unasked.
    assert account_identity.unread(int(cid)) is None
    return client.get(f"/api/v1/cases/{cid}/stats").json()["flows"]


@pytest.mark.parametrize("order,blank", [((0, 1, 2), ""), ((1, 0, 2), "-"), ((2, 1, 0), "")])
def test_each_payment_counts_once_whatever_export_comes_first(client, make_case, order, blank):
    cid, rows = make_case(), _statement()
    files = _exports(rows, blank)
    for at in order:
        register(client, cid, files[at])
        assert _counted(client, cid) == len(rows)
        assert not same_side_pairs.undecided_count(int(cid))
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": _total(rows)}]


def test_the_count_stands_through_copies_restart_package_and_withdrawal(client, make_case, database):
    from test_cases import exported, import_package
    cid, rows = make_case(), _statement()
    a, b, _ = _exports(rows)
    # The same statement saved again: other bytes, the same rows.
    again = "b2.csv", b[1].replace(b"\n", b"\r\n")
    held = [register(client, cid, file) for file in (a, b, again, a)]

    def check(case):
        assert _counted(client, case) == len(rows)
        assert not same_side_pairs.undecided_count(int(case))

    check(cid)
    cold_reopen(database)
    check(cid)
    restored = import_package(client, exported(client, cid)).json()["case_id"]
    check(restored)
    for source in held[:-1]:
        assert withdraw(client, cid, source) == 200
        check(cid)
    assert withdraw(client, cid, held[-1]) == 200
    assert not db.q_raw("select * from flows where case_id=?", [cid])
