"""Comparable instants govern one-file and case reversals. Keep original clocks as written."""
from datetime import datetime, timezone
from decimal import Decimal
import json

import pytest

from app import account_identity, table_amount_sign as sign
from test_cross_source_support import cold_reopen, funds, register, withdraw
from test_mirror_pending_groups import export_import
from test_reversal_rivals import HEAD, OWN, PEER, posted, read
from test_signed_amount_direction import _csv


def _three(when):
    return [posted("09:10:01+08:00", "成功", number="SYN-CLOCK-101"),
            posted(when, "处理中", number="SYN-CLOCK-102"),
            posted("09:20:01+08:00", "", flag="进", mark="冲正", number="SYN-CLOCK-103")]


def _instant(row):
    return datetime.fromisoformat(row[0]).astimezone(timezone.utc).replace(tzinfo=None)


@pytest.mark.parametrize("clock", ["09:15:01+08:00", "09:25:01+08:00", "09:15:01+07:00",
                                   "10:15:01+09:00", "01:15:01Z", "01:20:00.999999Z", "01:20:01.000001Z"])
@pytest.mark.parametrize("reverse", [False, True])
def test_an_original_cannot_be_selected_by_wall_order_when_offsets_differ(clock, reverse):
    success, pending, back = rows = _three(clock)
    disputed = _instant(pending) < _instant(back)
    if reverse:
        rows.reverse()
    booked, details = read(rows)
    live = {rows[k - 2][8] for k in booked}
    expected = rows if disputed else [pending]
    assert live == {row[8] for row in expected}
    assert sum(flow["amount"] for flow in booked.values()) == (Decimal("21.57") if disputed else Decimal("7.19"))
    for i, row in enumerate(rows, 2):
        assert sign.reversal_marks(details[i])[2] is (not disputed and row != pending)
        if i in booked:
            assert booked[i]["currency"] == "CNY" and booked[i]["trade_time_utc"] == _instant(row)
            assert booked[i]["trade_time"] == datetime.fromisoformat(row[0]).replace(tzinfo=None)
            assert (booked[i]["payer_account"], booked[i]["payee_account"]) == ((PEER, OWN) if row == back else (OWN, PEER))
        else:
            assert json.loads(details[i][sign.POSTING_FIELD])["time"] == row[0].split("+")[0]


@pytest.mark.parametrize("first,last,take", [
    ("2026-08-12 00:10:00+08:00", "2026-08-11 16:20:00Z", True),
    ("2026-08-11 16:30:00Z", "2026-08-12 00:20:00+08:00", False),
    ("2026-08-12 00:10:00", "2026-08-12 00:20:00+08:00", False),
    ("2026-08-12 00:10:00+08:00", "2026-08-12 00:20:00", False),
    ("2026-08-12 00:10:00Z", "2026-08-12 00:10:00.000001+00:00", True),
    ("2026-08-12 00:10:00.000001Z", "2026-08-12 00:10:00+00:00", False),
])
def test_utc_order_across_dates_and_undeclared_clocks(first, last, take):
    original, _, back = _three("01:15:01Z")
    original[0], back[0] = first, last
    booked, details = read([original, back])
    assert set(booked) == (set() if take else {2, 3})
    assert sign.reversal_marks(details[3])[2] is take


@pytest.mark.parametrize("when", ["09:15:01+07:00", "10:15:01+09:00"])
def test_a_held_utc_return_reopens_on_the_same_positions_after_package_and_readd(when, client, database, make_case):
    cid = make_case()
    rows = _three(when)
    raw = _csv(HEAD, rows)
    disputed = _instant(rows[1]) < _instant(rows[2])
    expected = rows if disputed else [rows[1]]

    def verify(case):
        assert account_identity.wait_idle(60)
        cold_reopen(database)
        assert funds(client, case) == (len(expected), [
            {"currency": "CNY", "amount": "21.57" if disputed else "7.19"}])
        active = database.q_raw("""select trade_no,trade_time,trade_time_utc,self_account=payer_account paid,
            amount,currency from effective_flows where case_id=? order by trade_no""", [case])
        assert active == [
            dict(trade_no=row[8], trade_time=datetime.fromisoformat(row[0]).replace(tzinfo=None),
                 trade_time_utc=_instant(row), paid=row[3] == "出", amount=Decimal("7.19"), currency="CNY")
            for row in expected]

    original = register(client, cid, ("clock.csv", raw))
    verify(cid)
    sid = original["source_id"]
    assert client.get(f"/api/v1/cases/{cid}/sources/{sid}/file").raise_for_status().content == raw
    _, copy = export_import(client, cid)
    verify(copy)
    assert withdraw(client, cid, original) == 200 and funds(client, cid)[0] == 0
    fresh = register(client, cid, ("clock.csv", raw))
    assert fresh["batch_id"] != original["batch_id"]
    verify(cid)
    verify(copy)


@pytest.mark.parametrize("structure,signs", [(36, 32), (36, True), (True, 32)])
@pytest.mark.parametrize("clock,prior", [("09:15:01+07:00", {2, 3, 4}), ("10:15:01+09:00", {3})])
def test_only_the_current_interpretation_changes_the_frozen_clock_order(structure, signs, clock, prior):
    rows = _three(clock)
    saved, _ = read(rows, structure, signs)
    assert set(saved) == prior
    current, _ = read(rows)
    assert set(current) == ({2, 3, 4} if _instant(rows[1]) < _instant(rows[2]) else {3})
    again, _ = read(rows, structure, signs)
    assert again == saved


def _different_clocks(zoned_pair):
    s, p, r = _three("09:15:01")
    if not zoned_pair:
        for row in (s, r):
            row[0] = row[0].removesuffix("+08:00")
        p[0] += "+08:00"
    return s, p, r


@pytest.mark.parametrize("zoned_pair", [False, True])
@pytest.mark.parametrize("reason", ["open", "future", "past", "account", "party", "same_payment", "number", "balance",
                                    "currency", "credit"])
def test_a_pending_rival_can_block_but_never_select_a_payment_across_clocks(zoned_pair, reason):
    s, p, r = _different_clocks(zoned_pair)
    if reason == "future":
        p[0] = p[0].replace("-12 ", "-15 ")
    if reason == "past":
        p[0] = p[0].replace("-12 ", "-01 ")
    if reason == "account":
        p[1] = "6200123400000044"
    if reason == "party":
        p[2] = "6200123400000055"
    if reason == "same_payment":
        p[8] = s[8]
    if reason == "number":
        r[8] = s[8]
    if reason == "balance":
        s[9], r[9] = "92.81", "100.00"
    if reason == "currency":
        p[7] = "USD"
    if reason == "credit":
        p[3] = "进"
    for rows in ([s, p, r], [r, p, s]):
        booked, details = read(rows)
        assert set(booked) == ({2, 3, 4} if reason == "open" else {3})
        assert sign.reversal_marks(details[2])[2] is (reason != "open")
        assert sign.reversal_marks(details[4])[2] is (reason != "open")
        assert sum(v["amount"] for v in booked.values()) == (Decimal("21.57") if reason == "open" else Decimal("7.19"))
        assert booked[3]["currency"] == p[7]


@pytest.mark.parametrize("zoned_pair", [False, True])
@pytest.mark.parametrize("files", ["SR-P", "P-SR", "S-P-R"])
def test_the_other_clock_can_reopen_a_pair_across_sources(client, database, make_case, zoned_pair, files):
    from test_reversal_active_support import upload

    rows = dict(zip("SPR", _different_clocks(zoned_pair)))
    case = make_case()
    documents = {}

    def inspect(cid):
        assert account_identity.wait_idle(60)
        cold_reopen(database)
        assert funds(client, cid) == (3, [{"currency": "CNY", "amount": "21.57"}])
        seen = database.q_raw("""select trade_no,trade_time,trade_time_utc,amount,currency,self_account=payer_account paid
                                 from effective_flows where case_id=? order by trade_no""", [cid])
        assert seen == [dict(trade_no=row[8], trade_time=datetime.fromisoformat(row[0]).replace(tzinfo=None),
                             trade_time_utc=_instant(row) if datetime.fromisoformat(row[0]).tzinfo else None,
                             amount=Decimal("7.19"), currency="CNY", paid=row[3] == "出") for row in rows.values()]

    for name in files.split("-"):
        documents[name] = upload(client, case, rows, name)
    inspect(case)
    if files == "SR-P":
        _, copy = export_import(client, case)
        inspect(copy)
        assert withdraw(client, case, documents["P"]) == 200
        assert funds(client, case)[0] == 0
        fresh = upload(client, case, rows, "P")
        assert fresh["batch_id"] != documents["P"]["batch_id"]
        inspect(case)
        inspect(copy)


@pytest.mark.parametrize("zoned_pair,edge", [(True, "15:20:01"), (False, "21:20:01")])
def test_an_unknown_zone_only_vetoes_within_the_possible_range(zoned_pair, edge):
    # At the extreme offset the rival could be simultaneous. One
    # microsecond later no civil offset can place it before the return.
    for fraction, live in [("", {2, 3, 4}), (".000001", {3})]:
        s, p, r = _different_clocks(zoned_pair)
        p[0] = f"2026-08-12 {edge}{fraction}" + ("" if zoned_pair else "Z")
        booked, _ = read([s, p, r])
        assert set(booked) == live


@pytest.mark.parametrize("zoned_pair", [True, False])
@pytest.mark.parametrize("debit", ["出", "进"])
def test_a_named_return_spends_only_its_own_pending_candidate(zoned_pair, debit):
    original, pending, back = _different_clocks(zoned_pair)
    original[3] = pending[3] = debit
    back[3] = "进" if debit == "出" else "出"
    second = posted("09:16:01" + ("" if zoned_pair else "+08:00"), "", flag=back[3],
                    mark="冲正", number=pending[8])
    for rows in ([original, pending, second, back], [back, second, pending, original]):
        booked, details = read(rows)
        assert not booked
        for index, line in enumerate(rows, 2):
            mate = rows.index({original[8]: back, back[8]: original}.get(line[8], second if line == pending else pending))
            assert sign.reversal_marks(details[index])[1:] == (mate + 2, True)


@pytest.mark.parametrize("clock,possible", [("15时", True), ("16时", False), ("23时", False),
                                             ("15:20:00", True), ("15:20:00.000001", False)])
def test_a_printed_hour_is_not_a_day_and_a_zero_second_is_not_a_minute(clock, possible):
    original, pending, back = _three(clock)
    back[0] = "2026-08-12 09:20:00+08:00"
    booked, _ = read([original, pending, back])
    assert set(booked) == ({2, 3, 4} if possible else {3})


@pytest.mark.parametrize("numbers", ((), ("K20260812000101", "K20260812000102", "K20260812000103"),
                                     ("20260812091001K7731904", "20260812091501Q4028816", "20260812092001X9913057")), ids=["counters", "running", "spread"])
def test_an_exact_return_stays_distinct_when_its_rows_arrive_separately(client, database, make_case, numbers):
    from test_reversal_active_support import upload

    rows = dict(zip("SPR", _different_clocks(True)))
    # The rows' own short counters, numbers that run on, and numbers a bank spreads.
    for row, number in zip(rows.values(), numbers):
        row[8] = number
    rows["T"] = posted("09:16:01", "", flag="进", mark="冲正", number=rows["P"][8])
    case = make_case()
    docs = {k: upload(client, case, rows, k) for k in "SRPT"}
    cold_reopen(database)
    assert funds(client, case) == (0, [])

    # A later, unrelated pair in the same clock domain as P/T must not
    # revive S/R. Check it together with an additional print of P.
    rows["U"] = posted("12:01:17", "成功", day=25, number="SYN-NEIGHBOR-800")
    rows["V"] = posted("12:03:17", "", day=25, flag="进", mark="冲正", number="SYN-NEIGHBOR-800")
    rows["U"][4] = rows["V"][4] = "9.63"
    extra = upload(client, case, rows, "PUV")
    from test_shared_reversal_support import rebuild
    rebuild(database, case)
    assert funds(client, case) == (0, [])
    _, copy = export_import(client, case)
    assert funds(client, copy) == (0, [])
    assert withdraw(client, case, extra) == 200
    assert funds(client, case) == (0, [])
    assert withdraw(client, case, docs["T"]) == 200
    assert funds(client, case) == (3, [{"currency": "CNY", "amount": "21.57"}])
    upload(client, case, rows, "T")
    assert funds(client, case) == (0, [])


def test_a_later_assignment_rechecks_the_other_clock_on_the_shared_return(client, database, make_case):
    from test_reversal_active_support import upload
    from test_shared_reversal_support import ledger

    rows = ledger()
    rows["T"] = posted("09:16:01", "", flag="进", mark="冲正", number=rows["P"][8])
    for row in rows.values():
        row[0] += "+08:00"
    rows["Q"] = posted("09:18:01", "处理中", number="SYN-OTHER-1017")
    case = make_case()
    for k in ("SR", "PR", "T"):
        upload(client, case, rows, k)
    assert funds(client, case) == (0, [])
    doc = upload(client, case, rows, "Q")
    cold_reopen(database)
    # The two extracts contest R. A second return cannot make an unqualified
    # competing debit disappear. Keep the whole disputed group for review.
    assert funds(client, case) == (5, [{"currency": "CNY", "amount": "35.95"}])
    live = database.q_raw("""select trade_no, amount, self_account=payer_account debit
                             from effective_flows where case_id=?""", [case])
    assert {(v["trade_no"], v["amount"], v["debit"]) for v in live} == {
        (row[8], Decimal("7.19"), row[3] == "出") for row in rows.values()}
    assert withdraw(client, case, doc) == 200
    assert funds(client, case) == (0, [])


@pytest.mark.parametrize("clock,minute", [("00:00:00+08:00", False), ("01:00:00+09:00", False),
                                          ("00:00+08:00", True)])
@pytest.mark.parametrize("difference", [-1, 0, 1])
def test_explicit_midnight_keeps_the_printed_precision_after_utc_rollover(clock, minute, difference):
    from datetime import timedelta

    paid = posted("23:53:11+08:00", "成功", day=11, number="SYN-MID-1201")
    back = posted(clock, "", flag="进", mark="冲正", number="SYN-MID-1202")
    edge = datetime(2026, 8, 12, 6)
    assert _instant(back) + timedelta(hours=14) == edge
    pending = posted("06:00:00", "处理中", number="SYN-MID-1203")
    pending[0] = (edge + timedelta(microseconds=difference)).isoformat(sep=" ")
    booked, _ = read([paid, pending, back])
    assert set(booked) == ({2, 3, 4} if minute or difference <= 0 else {3})


@pytest.mark.parametrize("zoned_pair,currency", [(True, "CNY"), (False, "USD")])
def test_another_print_of_a_held_original_is_not_an_unspent_rival(client, database, make_case, zoned_pair, currency):
    from test_reversal_active_support import upload
    from test_shared_reversal_support import rebuild

    case = make_case()
    rows = dict(zip("SPR", _different_clocks(zoned_pair)))
    suffix = "" if zoned_pair else "+08:00"
    rows["T"] = posted("09:16:01" + suffix, "", flag="进", mark="冲正", number=rows["P"][8])
    rows["Q"] = posted("09:17:01" + suffix, "处理中", number="SYN-OPEN-222")
    for row in rows.values():
        row[7] = currency
    for group in (("SR", "PT") if zoned_pair else ("PT", "SR")):
        upload(client, case, rows, group)
    assert funds(client, case) == (0, [])
    copy = upload(client, case, rows, "P")
    assert funds(client, case) == (0, [])
    rebuild(database, case)
    assert funds(client, case) == (0, [])
    def inspect(live, total):
        assert account_identity.wait_idle(60)
        cold_reopen(database)
        assert funds(client, case) == (len(live), [{"currency": currency, "amount": total}])
        active = database.q_raw("""select trade_no,amount,currency,self_account=payer_account paid
                                   from effective_flows where case_id=?""", [case])
        assert len(active) == len(live)
        assert {(v["trade_no"], v["amount"], v["currency"], v["paid"]) for v in active} == {
            (rows[k][8], Decimal("7.19"), currency, k != "R") for k in live}

    # P and Q have an independent unresolved same-side question. This
    # holds the live P copy until the two observations are judged apart.
    rival = upload(client, case, rows, "Q")
    base = f"/api/v1/cases/{case}"
    inspect("SPQR", "28.76")
    for decision, prior in (("separate", None), ("open", "separate")):
        [pair] = database.q_raw("""select group_key,left_id,right_id,judged
                                   from same_side_group_pairs where case_id=?""", [case])
        assert pair["judged"] == prior
        ids = [pair["left_id"], pair["right_id"]]
        assert {r["trade_no"] for r in database.q_raw(
            "select trade_no from flows where case_id=? and id in (?,?)", [case, *ids])} == {rows[k][8] for k in "PQ"}
        response = client.post(base + "/same-side-decisions", json={
            "group_key": pair["group_key"], "member_ids": [str(i) for i in ids], "verdict": decision,
            "analysis_revision": client.get(base + "/stats").raise_for_status().json()["analysis_revision"]})
        assert response.status_code == 200
        if decision == "separate":
            inspect("SRQ", "21.57")
        else:
            inspect("SPQR", "28.76")
    assert withdraw(client, case, rival) == 200
    assert funds(client, case) == (0, [])

    # One microsecond past the 15-minute same-side window the independent
    # rival still contests R, but the proven P/T pairing stands immediately.
    rows["Q"][0] = "2026-08-12 09:30:01.000001" + suffix
    farther = upload(client, case, rows, "Q")
    assert not database.q_raw("select 1 from same_side_group_pairs where case_id=? and judged is null", [case])
    inspect("SRQ", "21.57")
    assert withdraw(client, case, farther) == 200
    assert funds(client, case) == (0, [])
    assert withdraw(client, case, copy) == 200
    assert funds(client, case) == (0, [])
