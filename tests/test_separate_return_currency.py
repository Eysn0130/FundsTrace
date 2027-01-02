"""A mixed currency declaration does not authorize folding a return into CNY."""
from decimal import Decimal

import pytest

from app import account_identity
from app.services import import_reprints
from test_case_reversals import AFTER, BACK, BEFORE, HEAD, PAID, _csv
from test_cross_source_support import cold_reopen, funds, register, withdraw
from test_mirror_pending_groups import export_import


def _receipts(basis):
    body = [list(r) for r in [HEAD, *BEFORE, PAID]]
    if basis:
        for row in body[1:]:
            row[8] = basis
        charge = _csv(body[0], body[1:])
    else:
        for row in body:
            del row[8]
        charge = "币种：人民币/美元\n".encode() + _csv(body[0], body[1:])
    return {"payment": charge, "return": _csv(HEAD, [BACK, *AFTER])}


def _inspect(client, database, case, basis):
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    active = database.q_raw("""select trade_no,currency,self_account=payer_account paid,amount
        from effective_flows where case_id=? and amount=300 order by trade_no""", [case])
    expected = [] if basis == "CNY" else [("N3", basis, True), ("N4", "CNY", False)]
    assert [(r["trade_no"], r["currency"], r["paid"]) for r in active] == expected
    count, amounts = funds(client, case)
    assert count == (3 if basis == "CNY" else 5)
    totals = {r["currency"] or "": r["amount"] for r in amounts}
    assert totals == ({"CNY": "9533.00"} if basis == "CNY" else {basis: "9800.00", "CNY": "333.00"})


@pytest.mark.parametrize("basis", ["", "USD", "CNY"])
@pytest.mark.parametrize("reverse", [False, True])
def test_mixed_currency_debit_does_not_cancel_the_cny_credit(client, database, make_case, basis, reverse):
    case = make_case()
    files = _receipts(basis)
    docs = {}
    for name in reversed(files) if reverse else files:
        source = docs[name] = register(client, case, (name + ".csv", files[name]))
        assert account_identity.wait_idle(60)
        assert client.get(f"/api/v1/cases/{case}/sources/{source['source_id']}/file").raise_for_status().content == files[name]
    _inspect(client, database, case, basis)
    if not basis:
        _, copy = export_import(client, case)
        _inspect(client, database, copy, basis)
        assert withdraw(client, case, docs["return"]) == 200
        cold_reopen(database)
        assert funds(client, case)[0] == 3
        [one] = database.q_raw("select trade_no, currency from effective_flows where case_id=? and amount=300", [case])
        assert (one["trade_no"], one["currency"]) == ("N3", "")
        registered = register(client, case, ("return.csv", files["return"]))
        assert registered["batch_id"] != docs["return"]["batch_id"]
        _inspect(client, database, case, basis)
        _inspect(client, database, copy, basis)


def test_an_unknown_unit_never_borrows_a_return_in_a_known_unit(database, make_case):
    cid = int(make_case())
    row = {"trade_time": "2026-08-12 11:10:00", "self_account": "SYN-A", "amount": Decimal("1.00"),
           "payer_account": "SYN-A", "payee_account": "SYN-B", "currency": ""}
    returned = dict(row, trade_time="2026-08-12 11:10:01", payer_account="SYN-B", payee_account="SYN-A", currency="CNY")
    plan = {"records": [{"member_path": "one.csv"}] * 2}
    for left, right, expected in (("", "CNY", set()), ("CNY", "", set()), (None, "CNY", {1}),
                                  ("CNY", "CNY", {1}), ("USD", "CNY", set())):
        books = {1: dict(row, currency=left), 2: dict(returned, currency=right)}
        assert import_reprints._turned_back(cid, plan, books, [1]) == expected
