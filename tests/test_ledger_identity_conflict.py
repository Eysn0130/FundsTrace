"""Synthetic statement copies through preview, commit and the ordinary case readers."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import account_identity, db
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, CARD, COUNTERS, THIRD, _book, _busy
from test_ledger_identity_export import _sheets
from test_ledger_identity_readers import _exported
from test_ledger_identity_transition import _export, graph


@pytest.mark.parametrize("difference,reverse", [
    ("none", False), ("none", True), ("payer_clock", True), ("peer", False), ("serial", True),
    ("serial_and_peer", False), ("serial_and_peer", True),
])
def test_a_sparse_middle_export_cannot_erase_a_conflict(client, database, make_case, tmp_path, difference, reverse):
    cid = make_case()
    # The left and right books overlap only at the 89.00 debit. The full
    # statement writes that debit to the minute and omits both numbers.
    rows = _busy(121)
    stamp, peer, side, amount, balance, serial = rows[59]
    left, right = rows[:60], rows[59:]
    rows[59] = stamp, "", side, amount, balance, ""
    other = COUNTERS[2] if "peer" in difference else peer
    number = "SYN-OPPOSE" if "serial" in difference else serial
    right[0] = stamp + timedelta(seconds=int(difference == "payer_clock")), other, side, amount, balance, number
    name, data = _book("middle.csv", "本方账号", CARD, rows)
    middle = name, data.replace(str(stamp).encode(), str(stamp)[:-3].encode())
    books = [_book("left.csv", "本方账号", ACCOUNT, left), _book("right.csv", "本方账号", THIRD, right), middle]
    for book in books[::-1] if reverse else books:
        source = register(client, cid, book)
        if book == middle:
            bridge = source

    def check():
        joined = difference == "none"
        count, total = (121, "12497.00") if joined else (243, "25083.00")
        view = _check(client, cid, count, 243, total)
        assert len({ACCOUNT, THIRD, CARD} & set(view["nodes"])) == (1 if joined else 3)
        snapshot = graph(client, cid)
        sheets = _sheets(_export(client, cid, snapshot), tmp_path / f"{snapshot['analysis_revision']}.xlsx")
        assert len(sheets["原始账簿观察"]) == 244
        header, *exported = sheets["追踪流水"]
        assert (len(exported), sum(Decimal(row[header.index("交易金额")]) for row in exported)) == (count, Decimal(total))
        if not joined:
            assert {ACCOUNT, THIRD, CARD} <= view["marks"].keys()
            columns = [header.index(key) for key in ("交易流水号", "付款账号", "收款账号")]
            assert {(serial, ACCOUNT, peer), (number, THIRD, other)} <= {
                tuple(row[index] for index in columns) for row in exported}

    check()
    cold_reopen(database)
    account_identity.ensure_all()
    check()
    assert withdraw(client, cid, bridge) == 200
    _check(client, cid, 122, 122, "12586.00")
    register(client, cid, middle)
    check()


@pytest.mark.parametrize("conflict", [True, False])
def test_two_different_partial_prints_can_connect_the_same_movement(client, make_case, conflict):
    # Two pairs of books share only one debit. Each pair has a partial
    # print, one without either number, one without the serial. A fifth
    # book connects the pairs elsewhere, without that debit.
    cid = make_case()
    rows = _busy(180)
    stamp, peer, side, amount, balance, serial = rows[59]
    other = COUNTERS[2] if conflict else peer
    left = stamp, "", side, amount, balance, ""
    right = stamp, other, side, amount, balance, ""
    full = stamp, other, side, amount, balance, "SYN-OPPOSE" if conflict else serial
    for own, entries in ((ACCOUNT, rows[:60]), (CARD, [*rows[:59], left, *rows[60:120]]),
                         ("6222000099990012", [right, *rows[120:]]), (THIRD, [full, *rows[120:]])):
        register(client, cid, _book(own + ".csv", "本方账号", own, entries))
    before = _check(client, cid, 181, 302, "18492.00")
    bridge = register(client, cid, _book("bridge.csv", "本方账号", "6222000099990011", rows[60:]))
    _check(client, cid, 422 if conflict else 180, 422, "43062.00" if conflict else "18403.00")
    assert withdraw(client, cid, bridge) == 200
    assert _check(client, cid, 181, 302, "18492.00") == before


@pytest.mark.parametrize("first,second,index,replacement,joined", [
    ("交易流水号", "交易流水号", 1, "DIFFERENT-999", False),
    ("交易流水号", "交易流水号", 2, "DIFFERENT-999", False),
    ("交易流水号", "交易流水号", 1, "syn-l001", True),
    ("凭证号", "凭证号", 1, "VOUCHER-999", True),
    ("交易流水号", "凭证号", 1, "VOUCHER-999", True),
])
def test_one_number_in_a_hundred(client, database, make_case, first, second, index, replacement, joined):
    cid = make_case()
    # Both sides bracket the 50.00 debit and the 63.00 credit with exact
    # balance links. Neither explains away two different transaction IDs.
    original = f"SYN-L-{index:03d}"
    disputed = []
    for key, heading in ((ACCOUNT, first), (THIRD, second)):
        name, data = _book(key + ".csv", "本方账号", key, _busy(100))
        data = data.replace("交易流水号".encode(), heading.encode())
        if key == THIRD:
            data = data.replace(original.encode(), replacement.encode())
        last = register(client, cid, (name, data))
        disputed.append([str(last["rows"][index + 2]["flow_id"])])
    count, amount = (100, "10260.00") if joined else (200, "20520.00")
    before = _check(client, cid, count, 200, amount)
    [pair] = db.q_raw("select verdict,shared,detail from standing_ledger_identity_pairs where case_id=?", [cid])
    assert (pair["verdict"], pair["shared"]) == ("same" if joined else "number_differs", 99)
    if joined:
        assert "rows=99" in pair["detail"].split()
    else:
        assert {ACCOUNT, THIRD} <= before["marks"].keys()
        review = client.get("/api/graph/possible-repeats", params={
            "case_id": cid, "account": ACCOUNT, "other": THIRD}).raise_for_status().json()
        assert review["total"] == 100 and disputed in review["pairs"]
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, count, 200, amount) == before
    exported = _exported(client, cid)
    assert (len(exported), sum(Decimal(row[4]) for row in exported)) == (count, Decimal(amount))
    if not joined:
        assert {row[1] for row in exported} >= {original, replacement}
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 100, 100, "10260.00")


def test_independent_account_spelling_does_not_fold_disputed_debit(client, database, make_case):
    cid = make_case()
    ids = set()
    for key in (ACCOUNT, "6230-0000-0000-0101"):
        name, data = _book(key + ".csv", "本方账号", key, _busy(100))
        if key != ACCOUNT:
            data = data.replace(b"SYN-L-001", b"DIFFERENT-999")
        last = register(client, cid, (name, data))
        ids.add(str(last["rows"][3]["flow_id"]))
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
            account_identity.ensure_all()
        # One known account, 99 proven duplicates and two disputed 50.00 debits.
        canvas = _check(client, cid, 101, 200, "10310.00")
        assert ACCOUNT in canvas["nodes"] and "6230-0000-0000-0101" not in canvas["nodes"]
        review = client.get("/api/graph/possible-repeats", params={
            "case_id": cid, "account": ACCOUNT}).raise_for_status().json()
        assert any(set(group["ids"]) == ids for group in review["groups"])
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 100, 100, "10260.00")


def test_a_voucher_difference_needs_independent_balance_links(client, make_case):
    cid = make_case()
    rows = _busy(100)
    # Both print the same impossible balance on the 50.00 debit. There
    # are still 98 consecutive matching rows after it.
    rows[1] = (*rows[1][:4], Decimal("19000.00"), rows[1][5])
    for key in (ACCOUNT, THIRD):
        name, data = _book(key + ".csv", "本方账号", key, rows)
        data = data.replace("交易流水号".encode(), "凭证号".encode())
        if key == THIRD:
            data = data.replace(b"SYN-L-001", b"VOUCHER-999")
        register(client, cid, (name, data))
    _check(client, cid, 200, 200, "20520.00")


def test_a_repeated_bank_number_in_two_spellings_is_not_two_unique_debits(client, make_case):
    cid = make_case()
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, _busy(6))
        register(client, cid, (name, data.replace(b"SYN-L-003", b"syn-l001")))
    _check(client, cid, 12, 12, "854.00")


@pytest.mark.parametrize("reverse", [False, True])
def test_a_spelling_alias_must_not_fold_conflicting_holders(client, database, make_case, reverse):
    cid = make_case()
    alias = "6230-0000-0000-0101"
    first = _book("a.csv", "本方账号", ACCOUNT, _busy(6), holder="合成甲")
    name, data = _book("b.csv", "本方账号", alias, _busy(6), holder="合成甲")
    second = (name, data.replace("合成甲".encode(), "合成乙".encode(), 5))
    for book in ((second, first) if reverse else (first, second)):
        last = register(client, cid, book)
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
            account_identity.ensure_all()
        canvas = _check(client, cid, 12, 12, "854.00")
        assert {ACCOUNT, alias} <= set(canvas["nodes"])
        assert set(canvas["marks"]) == {ACCOUNT, alias}
        assert not db.q_raw("select raw from account_spellings where case_id=?", [cid])
        assert {(row["raw"], row["account"]) for row in db.q_raw(
            "select raw, account from account_spelling_matches where case_id=?", [cid])} == {
                (ACCOUNT, alias), (alias, ACCOUNT)}
    assert withdraw(client, cid, last) == 200
    remaining = _check(client, cid, 6, 6, "427.00")
    assert set(remaining["nodes"]) & {ACCOUNT, alias} == {alias if reverse else ACCOUNT}
    assert not db.q_raw("select raw from account_spelling_matches where case_id=?", [cid])


@pytest.mark.parametrize("first,other,last_name,joined", [
    ("合成甲", "合成乙", "合成甲", False),
    ("合成*", "合成乙", "合成甲", False),
    ("合成甲（上海）", "合成甲（北京）", "合成甲", False),
    ("ＡＢ 商贸", "ab商贸（借记卡）", "AB商贸", True),
    ("李四", "李*", "李 四", True),
])
def test_one_compatible_name_does_not_cancel_a_holder_conflict(
        client, database, make_case, first, other, last_name, joined):
    cid = make_case()
    register(client, cid, _book("a.csv", "本方账号", ACCOUNT, _busy(6), holder=first))
    name, data = _book("b.csv", "本方账号", THIRD, _busy(6), holder=last_name)
    last = register(client, cid, (name, data.replace(last_name.encode(), other.encode(), 5)))
    count, amount = (6, "427.00") if joined else (12, "854.00")
    before = _check(client, cid, count, 12, amount)
    assert db.q_raw("select verdict from standing_ledger_identity_pairs where case_id=?", [cid]) == [
        {"verdict": "same" if joined else "names_differ"}]
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, count, 12, amount) == before
    assert withdraw(client, cid, last) == 200
    _check(client, cid, 6, 6, "427.00")


def test_a_late_holder_conflict_retracts_only_the_unsupported_spelling(client, database, make_case):
    cid = make_case()
    alias = "6230-0000-0000-0101"
    for number in (ACCOUNT, alias):
        register(client, cid, _book(number + ".csv", "本方账号", number, _busy(6), holder="合成甲"))
    before = _check(client, cid, 6, 12, "427.00")
    assert ACCOUNT in before["nodes"] and alias not in before["nodes"]
    # An extra 115.00 credit on the decorated number names another holder.
    last = register(client, cid, _book("late.csv", "本方账号", alias, _busy(7)[6:], holder="合成乙"))
    split = _check(client, cid, 13, 13, "969.00")
    assert {ACCOUNT, alias} <= split["marks"].keys()
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, 13, 13, "969.00") == split
    assert withdraw(client, cid, last) == 200
    assert _check(client, cid, 6, 12, "427.00") == before


def test_a_stored_conflicting_spelling_is_retired_before_first_read(client, database, make_case, monkeypatch):
    from app import account_keys

    cid = make_case()
    alias = "6230-0000-0000-0101"
    # Seed the prior spelling rule, including its downstream projections.
    # The ledger policy itself is current and cannot trigger a replay.
    with monkeypatch.context() as old:
        old.setattr(account_keys, "_clusters", lambda names: [sorted(names)])
        register(client, cid, _book("a.csv", "本方账号", ACCOUNT, _busy(6), holder="合成甲"))
        name, data = _book("b.csv", "本方账号", alias, _busy(6), holder="合成甲")
        register(client, cid, (name, data.replace("合成甲".encode(), "合成乙".encode(), 5)))
        assert alias not in _check(client, cid, 12, 12, "854.00")["nodes"]
        assert account_keys.mapping(cid) == {alias: ACCOUNT}

    def graph(case_id=cid):
        return client.get("/api/graph", params={"case_id": case_id}).raise_for_status().json()

    other = make_case("same spellings, compatible holders")
    for number in (ACCOUNT, alias):
        register(client, other, _book(number + ".csv", "本方账号", number, _busy(6), holder="合成甲"))
    intact = _check(client, other, 6, 12, "427.00")
    assert alias not in intact["nodes"]
    intact_revision = graph(other)["analysis_revision"]
    old_revision = graph()["analysis_revision"]
    cold_reopen(database)
    first = graph()
    assert first["analysis_revision"] != old_revision
    assert {ACCOUNT, alias} <= {node["account"] for node in first["nodes"]}
    assert not db.q_raw("select raw from account_spellings where case_id=?", [cid])
    account_identity.ensure_all()
    after = _check(client, cid, 12, 12, "854.00")
    assert {ACCOUNT, alias} <= after["marks"].keys()
    revision = graph()["analysis_revision"]
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, 12, 12, "854.00") == after
    assert graph()["analysis_revision"] == revision
    assert _check(client, other, 6, 12, "427.00") == intact
    assert graph(other)["analysis_revision"] == intact_revision


@pytest.mark.parametrize("minute_first,style", [
    (True, "colon"), (False, "colon"), (True, "dotted"), (False, "split"),
    (True, "compact_date"), (False, "compact_date"), (True, "dmy_dot"), (False, "dmy_split"),
])
def test_source_precision_follows_all_remaining_supports(client, database, make_case, minute_first, style):
    from test_cross_source_support import supports

    cid = make_case()
    rows = _busy(121)
    stamp, peer, side, amount, balance, number = rows[59]
    assert stamp.second == 0
    full = _book("second.csv", "本方账号", ACCOUNT, rows[:60])
    prefix = str(stamp)[:-3].encode()
    minute = "minute.csv", full[1].replace(str(stamp).encode(), prefix)
    if style in ("dotted", "dmy_dot"):
        fmt = "%Y-%m-%d %H.%M.%S" if style == "dotted" else "%d/%m/%Y %H.%M.%S"
        full = full[0], full[1].replace(str(stamp).encode(), stamp.strftime(fmt).encode())
    elif style == "compact_date":
        head, *lines = full[1].decode().splitlines()
        output = ["交易日期," + head, *(line[:10] + "," + line for line in lines)]
        full = full[0], "\n".join([*output, ""]).replace(str(stamp), stamp.strftime("%Y%m%d%H%M%S")).encode()
    elif style in ("split", "dmy_split"):
        head, *lines = full[1].decode().splitlines()
        split = ["交易日期(YYYYMMDD),交易时分秒[HHMMSS]," + head.split(",", 1)[1]]
        for line in lines:
            clock, fields = line.split(",", 1)
            split.append(datetime.fromisoformat(clock).strftime("%Y%m%d,%H%M%S,") + fields)
        if style == "dmy_split":
            split[0] = split[0].replace("(YYYYMMDD)", "")
            split[-1] = split[-1].replace(stamp.strftime("%Y%m%d"), stamp.strftime("%d/%m/%Y"))
        full = full[0], "\n".join([*split, ""]).encode()
    right = [(stamp + timedelta(seconds=1), peer, side, amount, balance, number), *rows[60:]]
    rows[59] = stamp, "", side, amount, balance, ""
    name, middle = _book("middle.csv", "本方账号", CARD, rows)
    sources = {book[0]: register(client, cid, book) for book in ((minute, full) if minute_first else (full, minute))}
    register(client, cid, _book("right.csv", "本方账号", THIRD, right))
    register(client, cid, (name, middle.replace(str(stamp).encode(), prefix)))
    key = sources[full[0]]["rows"][61]["flow_id"]
    assert key == sources[minute[0]]["rows"][61]["flow_id"] and supports(client, cid, key) == 2
    before = _check(client, cid, 243, 243, "25083.00")
    cold_reopen(database)
    account_identity.ensure_all()
    assert _check(client, cid, 243, 243, "25083.00") == before
    package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
    restored = client.post("/api/cases/import", files={"file": ("clock.fundcase", package)}).raise_for_status()
    _check(client, restored.json()["case_id"], 243, 243, "25083.00")
    assert withdraw(client, cid, sources[full[0]]) == 200
    assert supports(client, cid, key) == 1
    _check(client, cid, 121, 243, "12497.00")
    register(client, cid, full)
    assert _check(client, cid, 243, 243, "25083.00") == before
    assert withdraw(client, cid, sources[minute[0]]) == 200
    _check(client, cid, 243, 243, "25083.00")


@pytest.mark.parametrize("usd,reverse", [("different", False), ("different", True), ("same", False), (None, False)])
def test_currency_proof_cannot_cross_a_book_without_that_currency(client, database, make_case, tmp_path, usd, reverse):
    from test_ledger_identity import START
    from test_ledger_identity_readers import _canvas

    cid = make_case()
    entries = [(START + timedelta(days=i // 6, minutes=i), *row[1:]) for i, row in enumerate(_busy(12))]
    books = [(ACCOUNT, entries[:6]), (THIRD, entries[6:]), (CARD, entries)]
    for own, rows in books[::-1] if reverse else books:
        other = COUNTERS[4] if own == THIRD and usd == "different" else COUNTERS[3]
        extra = [(START + timedelta(days=3), other, "借", 100, 900, "SYN-USD-999")] if usd and own != CARD else []
        name, data = _book(own + ".csv", "本方账号", own, [*rows, *extra])
        head, *lines = data.decode().splitlines()
        output = [head + ",交易币种", *(line + (",USD" if i >= len(rows) else ",CNY") for i, line in enumerate(lines))]
        source = register(client, cid, (name, "\n".join([*output, ""]).encode()))
        if own == CARD:
            bridge = source
    for stage in ("import", "cold", "withdraw"):
        if stage == "cold":
            cold_reopen(database)
            account_identity.ensure_all()
        if stage == "withdraw":
            assert withdraw(client, cid, bridge) == 200
        assert account_identity.wait_idle(30)
        both = stage != "withdraw"
        expected = (26 if both else 14) if usd else 12
        totals = {"CNY": "2348.00" if usd and both else "1174.00"}
        if usd:
            totals["USD"] = "200.00"
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert stats["flows"] == expected and stats["funds"]["observation_count"] == (24 if both else 12) + (2 if usd else 0)
        assert {r["currency"]: r["amount"] for r in stats["amount_totals"]} == totals
        assert sum(edge[2] for edge in _canvas(client, cid)["edges"]) == expected
        sheets = _sheets(_export(client, cid, graph(client, cid)), tmp_path / (stage + ".xlsx"))
        header, *posted = sheets["追踪流水"]
        assert len(posted) == expected
        if usd:
            assert sorted(row[header.index("收款账号")] for row in posted if row[header.index("币种")] == "USD") == [
                COUNTERS[3], COUNTERS[4 if usd == "different" else 3]]


@pytest.mark.parametrize("right,delay,same", [
    (COUNTERS[4], 0, False), (COUNTERS[3], 0, True), ("6217-0000-0000-0033", 0, True),
    (COUNTERS[4], 1, False), ("6217-0000-0000-0033", 1, False),
])
def test_indirect_movement_uses_only_independently_resolved_payees(client, make_case, right, delay, same):
    cid = make_case()
    rows = _busy(120)
    stamp = rows[-1][0] + timedelta(days=1)
    # Each half independently meets the balance bar against the middle.
    # The last debit is outside its dates, and shares no full leg across
    # the two outer books. The serial and holder alone cannot name its payee.
    for own, half, peer in ((ACCOUNT, rows[:60], COUNTERS[3]), (THIRD, rows[60:], right)):
        clock = stamp + timedelta(seconds=delay if own == THIRD else 0)
        debit = clock, peer, "借", Decimal("100"), rows[-1][4] - 100, "SYN-SAME-999"
        register(client, cid, _book(own + ".csv", "本方账号", own, [*half, debit]))
    register(client, cid, _book("middle.csv", "本方账号", CARD, rows))
    total = sum(row[3] for row in rows) * 2 + 200
    if same:
        _check(client, cid, 121, 242, f"{total / 2:.2f}")
        assert [row[3] for row in _exported(client, cid) if row[1] == "SYN-SAME-999"] == [COUNTERS[3]]
        return
    _check(client, cid, 242, 242, f"{total:.2f}")
    reason = "class_copy_serial_differs" if delay else "class_counterparty_differs"
    assert {r["verdict"] for r in db.q_raw(
        "select verdict from standing_ledger_identity_pairs where case_id=?", [cid])} == {reason}
    assert sorted(row[3] for row in _exported(client, cid) if row[1] == "SYN-SAME-999") == [
        COUNTERS[3], COUNTERS[4] if right == COUNTERS[4] else COUNTERS[3]]
