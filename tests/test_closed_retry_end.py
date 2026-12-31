"""Signed balances beside copied reversal rows, through the ordinary import API."""
import csv
from decimal import Decimal
import io

import pytest

from app import account_identity
from test_cross_source_support import cold_reopen, register, withdraw
from test_mirror_pending_groups import export_import


HEADER = "交易时间 本方账号 对方账号 交易金额 收付标志 余额 交易币种 交易流水号 摘要 交易状态".split()
OWN = "0000SYNA"
PEER = "0000SYNB"
DAY = "2031-07-12"


def create(pattern, reverse):
    # Account starts at 98.00. The first known 2.00 credit closes at 100.00.
    # 79.77 plus the final 3.00 debit leaves 82.77 before that debit, exactly
    # one payment below 100.00. A final 97.00 instead means the funds returned.
    after = Decimal("100.00")
    amount = Decimal("17.23")
    closing = Decimal("97.00" if pattern == "offset" else "79.77")
    start = ("2031-07-11 17:00:00", OWN, PEER, "2.00", "进", str(after), "CNY", "", "转账", "成功")
    end = ("2031-07-13 10:00:00", OWN, PEER, "3.00", "出", str(closing), "CNY", "", "转账", "成功")
    sequence = {"simple": "DRD", "copy": "DRRD", "copied_triple": "DRRRD", "offset": "DRRD",
                "marked_time": "DRRD", "distinct_refs": "DRD"}[pattern]
    rows = [start]
    for i, kind in enumerate(sequence):
        back = kind == "R"
        moment = DAY
        serial = ""
        if pattern == "marked_time":
            moment += (" 10:00:00", " 10:01:00", " 10:01:00", " 10:02:00")[i]
        if pattern == "distinct_refs":
            moment += f" 10:0{i}:00"
            serial = "SYN-090" + str(i)
        rows.append((moment, OWN, PEER, str(amount), "进" if back else "出", str(after if back else after - amount),
                     "CNY", serial, "冲正" if back else "转账", "成功"))
    rows.append(end)
    stream = io.StringIO()
    csv.writer(stream).writerows([HEADER, *(rows[::-1] if reverse else rows)])
    return stream.getvalue().encode("utf-8-sig"), closing - Decimal("98.00"), len(rows)


def observe(client, db, cid):
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(int(cid)) is None
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    movements = db.q_raw("""select amount, currency, payer_account, payee_account
                             from effective_flows where case_id=?""", [cid])
    assert all({m["payer_account"], m["payee_account"]} == {OWN, PEER} and m["currency"] == "CNY" for m in movements)
    amounts = sorted(m["amount"] if m["payee_account"] == OWN else -m["amount"] for m in movements)
    journal = db.q_raw("""select disposition, reason_code, count(*) n from import_records
                            where case_id=? group by all order by disposition, reason_code""", [cid])
    return dict(net=sum(amounts, Decimal(0)), amounts=amounts, flows=stats["flows"],
                total=stats["amount_totals"], confirmed=stats["certainty"], journal=journal)


@pytest.mark.parametrize("pattern", ["copy", "copied_triple", "simple", "offset", "marked_time", "distinct_refs"])
@pytest.mark.parametrize("reverse", [False, True])
def test_signed_path(client, database, make_case, pattern, reverse):
    packet, net, count = create(pattern, reverse)
    cid = make_case("Synthetic balance conservation")
    source = register(client, cid, ("synthetic.csv", packet))
    first = observe(client, database, cid)
    assert sum(x["n"] for x in first["journal"]) == count
    cold_reopen(database)
    reopened = observe(client, database, cid)
    _, other = export_import(client, cid)
    restored = observe(client, database, other)
    assert withdraw(client, cid, source) == 200
    remaining = observe(client, database, cid)
    assert first == reopened == restored
    assert remaining["flows"] == 0 and remaining["net"] == 0 and not remaining["amounts"]
    # A balance interval can prove a net retry. It cannot identify which
    # indistinguishable copy was the original transaction.
    assert first["net"] == net
    expected = [Decimal("-3.00"), Decimal("2.00")]
    if pattern != "offset":
        expected.insert(0, Decimal("-17.23"))
    assert first["amounts"] == expected and first["flows"] == len(expected)
    assert first["total"] == [{"currency": "CNY", "amount": "5.00" if pattern == "offset" else "22.23"}]
    assert first["confirmed"]["confirmed"]["cnt"] == len(expected)
    assert first["confirmed"]["open"]["cnt"] == 0
    assert observe(client, database, other) == first
