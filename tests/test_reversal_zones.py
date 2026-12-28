"""Reversal ordering follows the instants of an explicit-offset statement, retaining its original cells."""
import json

import pytest

from app import db
from test_case_reversals import A, B, AFTER, BACK, BEFORE, HEAD, PAID, _csv, _import, _load
from test_reversal_unsure import ENDED


_CLOCKS = [
    # Although printed after 10:00, this is 02:06 UTC.
    ("2026-01-10T10:00:00Z", "2026-01-10T10:06:00+08:00", False),
    ("2026-01-10 10:00:00", "2026-01-10T10:06:00+08:00", False),
    ("2026-01-10T10:00:00Z", "2026-01-10 10:06:00", False),
    # Although printed in the opposite order, this payment is at 02:00 UTC.
    ("2026-01-10T10:00:00+08:00", "2026-01-10T02:06:00Z", True),
    ("2026-01-10T10:00:00+08:00", "2026-01-10T10:06:00+08:00", True),
]


def _count(client, cid):
    return client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"]


@pytest.mark.parametrize("paid,back,pair", _CLOCKS)
@pytest.mark.parametrize("split", [False, True])
def test_a_reversal_needs_a_comparable_payment_no_later_than_it(client, make_case, split, paid, back, pair):
    cid = make_case()
    payment, reversal = [paid, *PAID[1:]], [back, *BACK[1:]]
    if split:
        _load(client, cid, a=[*BEFORE, payment], b=[reversal, *AFTER])
    else:
        _load(client, cid, a=[*BEFORE, payment, reversal, *AFTER])
    assert _count(client, cid) == (3 if pair else 5)
    records = db.q_raw("select details_json from import_records where case_id=?", [cid])
    raw = [json.loads(json.loads(r["details_json"])["source_time_evidence"])["values"][0]["raw"] for r in records]
    assert paid in raw and back in raw


@pytest.mark.parametrize("paid,back,pair", _CLOCKS)
def test_a_table_of_both_ends_keeps_the_same_time_boundary(client, make_case, paid, back, pair):
    cid = make_case()
    rows = [[paid, A, B, "20.00", "CNY", "SYN-LONG-1", "转账", "成功"],
            [back, B, A, "20.00", "CNY", "SYN-LONG-2", "冲正", "成功"]]
    _import(client, cid, "ends.csv", _csv(ENDED, rows))
    assert _count(client, cid) == (0 if pair else 2)


@pytest.mark.parametrize("copy_stamp,remaining", [
    ("2026-01-10T02:00:00Z", 3),  # The same payment in another offset.
    ("2026-01-10 10:00:00", 4),   # This clock cannot be compared with either instant.
])
def test_a_saved_pair_matches_only_a_comparable_print_after_reopen_and_restore(client, make_case, copy_stamp, remaining):
    cid = make_case()
    paid = ["2026-01-10T10:00:00+08:00", *PAID[1:]]
    back = ["2026-01-10T10:06:00+08:00", *BACK[1:]]
    _load(client, cid, original=[*BEFORE, paid, back, *AFTER])
    assert _count(client, cid) == 3
    with db._lock:
        db._con.close()
        db._con = None
    _load(client, cid, copy=[[copy_stamp, *PAID[1:]]])
    assert _count(client, cid) == remaining
    package = client.get(f"/api/cases/{cid}/export").raise_for_status()
    restored = client.post("/api/cases/import", files={"file": ("clock.fundcase", package.content)}).raise_for_status()
    assert _count(client, restored.json()["case_id"]) == remaining
    [batch] = db.q_raw("select id from batches where case_id=? and filename='original.csv'", [cid])
    client.delete(f"/api/batches/{batch['id']}", params={"case_id": cid}).raise_for_status()
    assert _count(client, cid) == 1
    [row] = db.q_raw("select amount,trade_time_original from effective_flows where case_id=?", [cid])
    assert str(row["amount"]) == "300.00"
    assert row["trade_time_original"] == (copy_stamp if copy_stamp.endswith("Z") else None)


@pytest.mark.parametrize("zoned", [True, False])
@pytest.mark.parametrize("rival,expected", [("20.00", 3), ("21.00", 1)])
def test_fallback_match_keeps_incomparable_successful_rivals(client, make_case, zoned, rival, expected):
    cid = make_case()
    suffix, other = ("Z", "") if zoned else ("", "Z")
    rows = [[f"2026-01-10T10:00:00{suffix}", A, B, "20.00", "CNY", "SYN-LONG-1", "转账", "成功"],
            [f"2026-01-10T10:03:00{other}", B, A, rival, "CNY", "SYN-LONG-2", "转账", "成功"],
            [f"2026-01-10T10:06:00{suffix}", B, A, "20.00", "CNY", "SYN-LONG-3", "冲正", "成功"]]
    _import(client, cid, "rival.csv", _csv(ENDED, rows))
    assert _count(client, cid) == expected


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("status,proof,paired", [
    ("失败", "", False),
    ("处理中", "", False),
    ("成功", "", False),
    ("失败", "number", True),
    ("处理中", "balance", True),
    ("成功", "other party", True),
])
def test_an_unordered_rival_is_not_ruled_out_by_its_clock(client, make_case, split, status, proof, paired):
    from test_reversal_unsure import C, HEADERS, _row

    cid = make_case()
    number = "SYN-LONG-8" if proof == "number" else ""
    first = _row("08:00:00Z", "5.00", "进", "105.00" if proof == "balance" else "", party=C)
    paid = _row("09:00:00Z", "20.00", "出", "85.00" if proof == "balance" else "", number)
    rival = _row("09:01:00", "20.00", number="SYN-LONG-7" if number else "", status=status,
                 party=C if proof == "other party" else B)
    back = _row("09:02:00Z", "20.00", "进", "105.00" if proof == "balance" else "", number, "冲正")
    last = _row("23:00:00Z", "1.00", "出", "104.00" if proof == "balance" else "", party=C)
    files = [[first, paid], [rival, back, last]] if split else [[first, paid, rival, back, last]]
    for i, rows in enumerate(files):
        _import(client, cid, f"ledger-{i}.csv", _csv(HEADERS, rows))
    payments = db.q_raw("""select payer_account, payee_account from effective_flows
        where case_id=? and trade_time_utc is not null and amount=20 order by payer_account""", [cid])
    assert [(row["payer_account"], row["payee_account"]) for row in payments] == ([] if paired else [(A, B), (B, A)])


@pytest.mark.parametrize("explicit", [False, True])
def test_business_clock_cannot_change_a_saved_payments_time_basis(client, make_case, explicit):
    from app import account_identity
    from test_case_reversals import WHOLE

    cid = make_case()
    primary, secondary = ("+08:00", "+06:00") if explicit else ("", "+08:00")
    rows = [[r[0].replace(" ", "T") + primary, *r[1:], r[0].replace(" ", "T") + secondary] for r in WHOLE]
    _import(client, cid, "origin.csv", _csv([*HEAD, "业务时间"], rows))
    assert _count(client, cid) == 3
    _load(client, cid, copy=[["2026-01-10T02:00:00Z", *PAID[1:]]])
    assert _count(client, cid) == (3 if explicit else 4)
    assert account_identity.wait_idle(60)
    assert {leg.clock[0] for leg in account_identity._taken_back(cid)[A]} == {"utc" if explicit else "wall"}
