"""Two closing balances can contradict one another even with a single mapped balance."""
from decimal import Decimal

import pytest

from app import table_amount_sign, table_import
from app.services import imports, upgrade_reread
from test_amount_sign_preview_history import _preview_as
from test_cross_source_support import cold_reopen
from test_flag_inverted_facts import HEADER, WAIT, _check, _payment
from test_flag_order_precision import _book
from test_folder_evidence import archive, complete, preview as directory_preview
from test_import_all_regions import stop
from test_import_balance_rule import frozen, preview
from test_signed_amount_direction import _csv, _observations, _xlsx
from test_upgrade_reread import facts, status


HEAD = [*HEADER, "交易币种", "交易卡号"]


def _books(heading="本次余额", *, shape="opposite", count=21, scale=1):
    # The selected column starts at 1000 and moves against the flag.
    # The second starts at 1000 and moves with it, or at 1200 and moves
    # against it. A one-cent error breaks the latter as a whole-column rival.
    rows = _book(count)
    for i, row in enumerate(rows):
        balance = Decimal(row[3])
        if shape == "opposite":
            balance = 2000 - balance
        elif shape in {"offset", "broken"}:
            balance += 200
            if shape == "broken" and i == 10:
                balance += Decimal("0.01")
        else:
            assert shape == "same"
        row.append(str(balance * scale))
    return [*HEAD, heading], rows


def _parse(header, rows, *, reading=True):
    return table_import.parse(_csv(header, rows), suffix=".csv", profile="funds-trace-table-v69",
                              _amount_sign=reading, _structure_reading=True, _ordinary_source_posting=True,
                              _bank_endpoints=2)


def _directions(plan):
    results = {r["_source_row"]: (r["payer_account"], r["payee_account"], str(r["amount"]), r["currency"])
               for r in plan["rows"]}
    return [results.get(r["record_no"], r["reason_code"]) for r in plan["records"] if r["source_row"] > 1]


@pytest.mark.parametrize("zipped", [False, True])
def test_conflicting_post_books_keep_written_flags_through_cold_reopen(client, make_case, database, zipped):
    header, rows = _books()
    assert (rows[0][3], rows[1][3]) == ("1001.00", "1002.01")
    assert (rows[0][8], rows[1][8]) == ("999.00", "997.99")
    data = _csv(header, rows)
    if zipped:
        data = archive([("statement.csv", data)])
    view, records = _check(client, make_case(), data, [_payment(row) for row in rows],
                           name="statement.zip" if zipped else "statement.csv", database=database)
    assert view["table_summary"]["currency_totals"] == {"CNY": "23.10"}
    assert all(r["details"]["direction_basis"] == "explicit_direction" for r in records.values())


@pytest.mark.parametrize("heading,scale", [
    ("本次余额/分", 100), ("本笔余额角", 10), ("账面余额", 1),
    ("当前余额", 1), ("Ledger Balance", 1), ("账后结余", 1),
])
def test_other_headings_and_reverse_order_are_checked_by_physical_column(heading, scale):
    header, rows = _books(heading, scale=scale)
    rows.reverse()
    assert _directions(_parse(header, rows)) == [_payment(row) for row in rows]


@pytest.mark.parametrize("heading,shape", [
    ("本次余额", "same"), ("本次余额", "broken"), ("可用余额", "opposite"),
    ("对手交易余额", "opposite"), ("授信余额", "opposite"), ("交易前余额", "opposite"),
    ("本次余额(美元)", "opposite"), ("本次余额/GBP", "opposite"),
])
def test_non_competing_columns_preserve_the_selected_balance_and_inversion(heading, shape):
    header, rows = _books(heading, shape=shape)
    plan = _parse(header, rows)
    assert _directions(plan) == [WAIT, *(_payment(row, inverse=True) for row in rows[1:])]
    assert [r["balance"] for r in plan["rows"]] == [Decimal(row[3]) for row in rows[1:]]


@pytest.mark.parametrize("shape", ["opposite", "offset"])
def test_v8_replays_selected_column_while_v9_keeps_all_readings(shape):
    header, rows = _books(shape=shape)
    old = [WAIT, *(_payment(row, inverse=True) for row in rows[1:])]
    assert _directions(_parse(header, rows, reading=8)) == old
    plan = _parse(header, rows)
    assert _directions(plan) == [_payment(row) for row in rows]
    assert plan["mapping"]["balance"] == "交易余额"
    assert all(row["balance"] is None for row in plan["rows"])
    assert _directions(_parse(header, rows, reading=8)) == old


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("precision,other,expected", [
    (False, "108.00", "missing_direction"), (True, "91.99", "amount_precision"),
    (False, "108.01", "8.00"), (True, "91.98", "8.00"),
])
def test_one_link_cannot_decide_between_two_possible_movements(reverse, precision, other, expected):
    rows = [
        ["2026-03-01 10:00:00", "18.00", "进", "100.00", "SYN-A", "SYN-P", "CNY", "SYN-C1", "100.00"],
        ["2026-03-01 10:01:00", "8.005" if precision else "8.00", "出" if precision else "",
         "92.00", "SYN-A", "SYN-Q", "CNY", "SYN-C1", other],
    ]
    wanted = [_payment(rows[0]), ("SYN-A", "SYN-Q", "8.00", "CNY") if expected == "8.00" else expected]
    order = -1 if reverse else 1
    assert _directions(_parse([*HEAD, "本次余额"], rows[::order])) == wanted[::order]


@pytest.mark.parametrize("code,unit,conflict", [
    ("USD", "分", True), ("CNY", "分", False), ("USD", "厘", True), ("未知", "分", True),
])
def test_each_rival_uses_its_own_units_and_the_actual_posting_currency(code, unit, conflict):
    header, rows = _books("本筆餘額", scale=100)
    header.extend(["本筆餘額單位", "本筆餘額幣別", "入帳金額/分", "入帳幣別"])
    expected = []
    for i, row in enumerate(rows):
        expected.append(WAIT if not conflict and i == 0 else _payment(row, inverse=not conflict, currency="USD"))
        row.extend([unit, code, str(Decimal(row[1]) * 100), "USD"])
        row[1] = "7.00"  # The original CNY amount closes neither USD book.
    plan = _parse(header, rows)
    assert _directions(plan) == expected
    assert [r["balance"] for r in plan["rows"]] == (
        [None] * 21 if conflict else [Decimal(row[3]) for row in rows[1:]])


@pytest.mark.parametrize("separate", ["card", "currency", "region"])
def test_disputes_do_not_spread_to_another_book_or_header(separate):
    header, disputed = _books()
    _, independent = _books(shape="broken")
    for row in independent:
        row[5] += "-B"
        if separate == "card":
            row[7] = "SYN-CARD-2"
        elif separate == "currency":
            row[6] = "USD"
    disputed[9][7] = "SYN CARD 1"
    kept = [_payment(row) for row in disputed]
    changed = [WAIT, *(_payment(row, inverse=True, currency=row[6]) for row in independent[1:])]
    if separate == "region":
        lines = [*disputed, header, *independent]
        expected = [*kept, "repeated_header", *changed]
    else:
        lines = [row for pair in zip(disputed, independent) for row in pair]
        expected = [item for pair in zip(kept, changed) for item in pair]
    assert _directions(_parse(header, lines)) == expected


@pytest.mark.parametrize("heading", ["本次余额", "交易后余额"])
def test_a_sparse_dissent_is_not_a_blank_row_that_can_be_stepped_around(heading):
    header, rows = _books(heading, count=26)
    for i, row in enumerate(rows):
        if i not in (9, 10):
            row[-1] = ""
    plan = _parse(header, rows)
    assert _directions(plan) == [_payment(row) for row in rows]
    assert [r["balance"] for r in plan["rows"]] == [
        None if i in (9, 10) else Decimal(row[3]) for i, row in enumerate(rows)]


@pytest.mark.parametrize("other,expected", [
    ("99.00", "missing_direction"), ("101.00", "in"), ("108.00", "in"),
])
def test_only_a_possible_second_closing_can_refute_the_same_entry_witness(other, expected):
    header = [*HEAD, "交易前账面余额", "本次余额"]
    header[3] = "交易后账面余额"
    row = ["2026-03-01 10:01:00", "1.00", "", "101.00", "SYN-A", "SYN-Q", "CNY", "SYN-C1", "100.00", other]
    plan = _parse(header, [row])
    assert _directions(plan) == [("SYN-Q", "SYN-A", "1.00", "CNY") if expected == "in" else expected]


@pytest.mark.parametrize("broken", [False, True])
def test_a_rule_direction_needs_the_same_unique_book_as_the_final_reader(client, make_case, broken):
    header, rows = _books(shape="broken" if broken else "opposite")
    header[2] = "标记"
    for row in rows:
        row[2] = "收" if row[2] == "出" else "付"
    case = make_case()
    view = preview(client, case, _csv(header, rows))
    assert frozen(view) == ([("direction", 3, "rule_verified", "rule")] if broken else [])
    assert view["table_summary"]["accepted"] == (21 if broken else 0)
    if broken:
        assert complete(client, case, view, ready=True)["result"]["ok"] == 21
        assert len(_observations(client, case)) == 21


def test_the_last_of_three_rivals_must_be_seen_even_before_the_mapped_column():
    header, rows = _books(shape="broken")
    header = ["结存余额", "本笔余额/分", *header]
    for row in rows:
        row[:0] = [row[3], str((2000 - Decimal(row[3])) * 100)]
    plan = _parse(header, rows)
    assert _directions(plan) == [_payment(row[2:]) for row in rows]
    assert all(row["balance"] is None for row in plan["rows"])


def test_manual_available_balance_keeps_its_value_and_cannot_certify_postings():
    header, rows = _books()
    header[3] = "可用余额"
    plan = table_import.parse(_csv(header, rows), suffix=".csv", _amount_sign=True, _structure_reading=True,
                              mode="B", mapping={"balance": "可用余额"})
    assert _directions(plan) == [_payment(row) for row in rows]
    assert [row["balance"] for row in plan["rows"]] == [Decimal(row[3]) for row in rows]


@pytest.mark.parametrize("gap", ["card", "clock", "blank"])
def test_no_impossible_step_can_be_claimed_across_an_uncertain_interval(gap):
    header, rows = _books(count=26)
    # The two surrounding balances alone look incompatible with the amount
    # of the later row. The intervening posting cannot simply be discarded.
    if gap == "card":
        rows[10][7] = ""
    elif gap == "clock":
        rows[10][0] = "2026-03-01 10:09:00.500"
    else:
        rows[10][-1] = ""
    assert _directions(_parse(header, rows[::-1])) == [_payment(row) for row in rows[::-1]]


@pytest.mark.parametrize("unit", ["余额单位", "Balance Unit"])
def test_shared_balance_scale_reaches_each_physical_balance(unit):
    header, rows = _books(scale=100)
    for row in rows:
        row[3] = str(Decimal(row[3]) * 100)
        row.append("分")
    assert _directions(_parse([*header, unit], rows)) == [_payment(row) for row in rows]


@pytest.mark.parametrize("agree", [False, True])
def test_a_rival_can_refute_but_never_extend_a_chain_at_a_blank_endpoint(agree):
    header, rows = _books(shape="same", count=26)
    # The twenty-fifth step is visible only on the second balance.
    # An exact debit agrees with 出. A credit, on its own, cannot
    # supply the missing selected balance or decide the last posting.
    rows[-1][3] = ""
    if agree:
        rows[-1][-1] = str(Decimal(rows[-2][3]) - Decimal("1.25"))
    plan = _parse(header, rows)
    expected = [_payment(r) for r in rows] if agree else [
        WAIT, *(_payment(r, inverse=True) for r in rows[1:-1]), WAIT]
    assert _directions(plan) == expected
    assert [r["balance"] for r in plan["rows"]] == (
        [*(Decimal(row[3]) for row in rows[:-1]), None] if agree else [Decimal(row[3]) for row in rows[1:-1]])


def test_documentary_unit_for_a_rival_is_not_the_selected_balance_unit():
    header, rows = _books(scale=100)
    raw = _csv(["本表本次余额单位：分"] + [""] * (len(header) - 1), [header, *rows])
    plan = table_import.parse(raw, suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert [(r["payer_account"], r["payee_account"], str(r["amount"]), r["currency"])
            for r in plan["rows"]] == [_payment(row) for row in rows]
    assert all(row["balance"] is None for row in plan["rows"])


def test_workbook_and_directory_use_the_same_original_columns(client, make_case, database):
    header, rows = _books("本次余额/分", scale=100)
    _check(client, make_case("XLSX"), _xlsx(header, rows), [_payment(row) for row in rows],
           name="books.xlsx", database=database)
    case = make_case("directory")
    view = directory_preview(client, case, [("syn/books.csv", _csv(header, rows))], scope_bank=None)
    assert view["table_summary"]["currency_totals"] == {"CNY": "23.10"}
    done = complete(client, case, view, ready=True)
    assert done["result"]["ok"] == 21
    cold_reopen(database)
    # A directory projects the two raw accounts onto case-scoped entity IDs.
    assert [(r["raw_payer_account"], r["raw_payee_account"], r["amount"], r["currency"])
            for r in sorted(_observations(client, case), key=lambda r: r["trade_time"])] == [_payment(r) for r in rows]
    client.delete(f"/api/batches/{done['result']['batch_id']}", params={"case_id": case}).raise_for_status()
    cold_reopen(database)
    assert not _observations(client, case)


def test_old_ready_preview_cannot_silently_switch_the_postings(client, make_case, monkeypatch):
    case = make_case()
    raw = _csv(*_books())
    old = _preview_as(client, case, raw, 8, monkeypatch)
    assert old["table_summary"]["accepted"] == 20
    job = complete(client, case, old, ready=True)
    assert (job["stage"], job["error_code"]) == ("error", "amount_sign_repreview")
    assert not _observations(client, case)
    fresh = preview(client, case, raw)
    assert fresh["mapping"] == old["mapping"]
    assert fresh["table_summary"]["accepted"] == 21


@pytest.mark.parametrize("interrupted", [False, True], ids=["reread", "resume"])
def test_frozen_generation_32_reopens_once_with_the_original_flags(
        client, make_case, database, monkeypatch, interrupted):
    case = make_case()
    base = f"/api/v1/cases/{case}"
    header, rows = _books()
    raw = _csv(header, rows)
    with monkeypatch.context() as prior:
        prior.setattr(upgrade_reread, "REREAD_GENERATION", 32)
        prior.setattr(imports, "AMOUNT_SIGN_READING", 8)
        prior.setitem(imports._READING_GATES, "amount_sign", (8, table_amount_sign.REPREVIEW))
        prior.setattr(table_amount_sign, "READING", "amount-sign-reading-v8")
        prior.setattr(imports, "code_identity", lambda: "0" * 32)
        old = preview(client, case, raw)
        key = old["import_id"]
        assert old["automatic"] and old["table_summary"]["accepted"] == 20
        if interrupted:
            stop(client, case, old, monkeypatch)
        else:
            receipt = complete(client, case, old, ready=True)["result"]
            assert receipt["ok"] == 20 and receipt["readings"]["amount_sign"] == "amount-sign-reading-v8"
    before = facts(database, case)
    if interrupted:
        assert not before["flows"]
        database.x("update import_sessions set owner_token='prior-process' where import_id=?", [key])
        assert imports.recover_interrupted()["resumed"] == 1
        imports.wait_resumed(30)
    else:
        assert len(before["flows"]) == 20
        assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    for _ in range(2):
        cold_reopen(database)
        found = sorted(_observations(client, case), key=lambda r: r["trade_time"])
        assert [(r["payer_account"], r["payee_account"], r["amount"], r["currency"]) for r in found] == [
            _payment(row) for row in rows]
        assert all(r["balance"] is None for r in found)
        assert client.get(base + f"/sources/{key}/file").raise_for_status().content == raw
        current = client.get(base + f"/imports/{key}").raise_for_status().json()["result"]
        if interrupted:
            assert current["ok"] == 21 and current["readings"]["amount_sign"] == "amount-sign-reading-v18"
            assert imports.recover_interrupted()["resumed"] == 0
        else:
            assert current == receipt
            assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    if interrupted:
        client.delete(base + f"/sources/{key}/operation",
                      params={"expected_batch_id": current["batch_id"]}).raise_for_status()
        cold_reopen(database)
        assert not _observations(client, case)
    else:
        assert status(client, case)["revert_available"]
        from test_upgrade_reread import revert_current
        assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
        cold_reopen(database)
        assert facts(database, case) == before
