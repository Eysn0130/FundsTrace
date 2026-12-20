"""The original movement, booked movement and each balance retain their own denominations."""
from decimal import Decimal

import pytest

from test_flag_inverted_facts import HEADER, OWN, _check
from test_import_balance_rule import OPEN_BALANCE, complete, frozen, ledger, preview
from test_signed_amount_direction import _csv, _observations


@pytest.mark.parametrize("amount,currency,unit", [
    ("入账金额", "入账币种", "入帐单位"),
    ("入帳金額", "入賬幣別", "入賬金額單位"),
    ("記賬金額", "记帐币种代码", "記帳單位"),
])
def test_original_and_posting_have_independent_row_units(client, make_case, database, amount, currency, unit):
    headers = [*HEADER, "交易币种", "交易金额单位", amount, currency, unit]
    if amount == "記賬金額":
        headers[1], headers[7] = "交易金額", "交易金額單位"
    lines = [[f"2026-03-01 10:0{i}:00", "735", "收", "", OWN, "SYN-P", "CNY", "分", "100", "USD", value]
             for i, value in enumerate(("分", "角", "万元", "厘", ""))]
    _, records = _check(client, make_case(), _csv(headers, lines), [
        ("SYN-P", OWN, "1.00", "USD"), ("SYN-P", OWN, "10.00", "USD"),
        ("SYN-P", OWN, "1000000.00", "USD"), "unknown_unit", "unknown_unit"], database=database)
    for number in (2, 3, 4):
        details = records[number]["details"]
        assert (details["source_transaction_amount"], details["source_transaction_currency"]) == ("7.35", "CNY")


def test_explicit_posting_currency_precedes_account_and_never_defaults_on_conflict(client, make_case):
    headers = [*HEADER, "交易币种", "入账金额/分", "入帐币种", "入賬幣別", "帳戶幣種"]
    rows = [[f"2026-03-01 10:0{i}:00", "7", "收", "101", OWN, "SYN-P", "CNY", "100", "USD", code, "HKD"]
            for i, code in enumerate(("USD", "CNY", "XYZ", ""))]
    _check(client, make_case(), _csv(headers, rows), [
        ("SYN-P", OWN, "1.00", "USD"), "invalid_currency", "invalid_currency", "invalid_currency"])


@pytest.mark.parametrize("role", ["入账后余额", "記帳前賬面餘額"])
def test_both_sides_of_same_entry_must_be_on_the_posting_book(client, make_case, role):
    header = [*HEADER, "交易币种", "入账金额/分", "入账币种", "交易前账面余额", role + "幣種"]
    header[3] = "交易后账面余额"
    rows = [[f"2026-03-01 10:0{i}:00", "7", "", after, OWN, "SYN-P", "CNY", "100", "USD", "100", code]
            for i, (after, code) in enumerate((("101", "CNY"), ("99", "USD"), ("101", "USD")))]
    _, records = _check(client, make_case(), _csv(header, rows), [
        "currency_unit_conflict", (OWN, "SYN-P", "1.00", "USD"), ("SYN-P", OWN, "1.00", "USD")])
    assert all(records[n]["details"]["direction_basis"] == "same_entry_book_balances" for n in (3, 4))


@pytest.mark.parametrize("heading,unit,factor,reverse", [
    ("本笔余额角", "", "0.1", False), ("本笔余额万元", "", "10000", True),
    ("核对值万元", "", "10000", False), ("本笔余额萬", "", "10000", True),
    ("本笔余额", "分", "0.01", True), ("当前余额", "", "1", False),
])
def test_scaled_rival_closes_unless_one_cent_breaks_it(client, make_case, heading, unit, factor, reverse):
    for broken in (False, True):
        def other(n, amount, side, balance):
            value = balance + 200 + (Decimal("0.01") if broken and n == 12 else 0)
            return [str(value / Decimal(factor))] + ([unit] if unit else [])

        raw = ledger(OPEN_BALANCE + "," + heading + (",本笔余额单位" if unit else ""), reverse=reverse, extra=other)
        case = make_case(f"SYN offset {broken}")
        view = preview(client, case, raw)
        assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if broken else [])
        assert complete(client, case, view, ready=True)["result"]["ok"] == 24
        balances = [r["balance"] for r in sorted(_observations(client, case), key=lambda r: r["trade_time"])]
        assert balances == ([line.split(",")[5] for line in ledger(OPEN_BALANCE).decode().splitlines()[1:]]
                            if broken else [None] * 24)


def test_current_balance_is_eligible_only_after_twenty_steps(client, make_case):
    header = OPEN_BALANCE.replace("本次余额", "当前余额") + ",交易前余额,对方当前余额,授信余额"
    for count in (20, 21):
        raw = ledger(header, rows=count, extra=lambda n, a, side, b: [str(b)] * 3)
        assert frozen(preview(client, make_case(f"SYN steps {count}"), raw)) == (
            [("balance", 6, "rule_verified", "rule")] if count == 21 else [])


def test_a_missing_posting_currency_is_not_the_transaction_currency(client, make_case):
    from app import principal_ledger, table_import

    header = [*HEADER, "交易币种", "入帐金额/分"]
    row = ["2026-03-01 10:00:00", "7", "收", "", OWN, "SYN-P", "EUR", "100"]
    for account, expected in ((False, "CNY"), (True, "HKD")):
        data = _csv(header + (["賬戶幣別"] if account else []), [row + (["HKD"] if account else [])])
        case = make_case(expected)
        _, records = _check(client, case, data, [("SYN-P", OWN, "1.00", expected)])
        assert records[2]["details"]["source_transaction_currency"] == "EUR"
        assert records[2]["details"]["currency_basis"] == (
            table_import.BOOKED_CURRENCY_BASIS if account else table_import.DEFAULT_CNY_BASIS)
        assert bool(principal_ledger.source_currency_gaps(case, OWN, [records[2]["flow_id"]])) is not account


def test_named_units_must_agree_with_their_own_header(client, make_case):
    header = [*HEADER, "交易币种", "入账金额/分", "入帳單位", "入账币种", "交易前账面余额",
              "記賬前餘額單位", "入帐后余额单位"]
    header[3] = "交易后账面余额"
    rows = [[f"2026-03-01 10:0{i}:00", "7", "", "1010", OWN, "SYN-P", "CNY", "100", unit, "USD",
             "10000", "分", "角"] for i, unit in enumerate(("分", "元"))]
    _check(client, make_case(), _csv(header, rows), [("SYN-P", OWN, "1.00", "USD"), "conflicting_unit"])


def test_posting_headings_keep_the_same_entry_book_contract(client, make_case):
    header = [*HEADER, "交易币种", "入帳金額角", "入帳幣別", "入帳前帳面餘額/分"]
    header[3] = "記賬後賬面餘額(角)"
    row = ["2026-03-01 10:00:00", "7", "", "1010", OWN, "SYN-P", "CNY", "10", "USD", "10000"]
    _, records = _check(client, make_case(), _csv(header, [row]), [("SYN-P", OWN, "1.00", "USD")])
    assert records[2]["details"]["direction_basis"] == "same_entry_book_balances"


def test_a_named_scale_can_prove_the_only_closing_book(client, make_case):
    for label in ("本笔余额万元", "本笔余额,本笔余额单位"):
        head = OPEN_BALANCE.replace("本次余额", label)
        lines = [head]
        for original in ledger(OPEN_BALANCE).decode().splitlines()[1:]:
            prefix, value = original.rsplit(",", 1)
            lines.append(f"{prefix},{Decimal(value) / 10000}" + (",万元" if "单位" in label else ""))
        case = make_case(label)
        view = preview(client, case, ("\n".join(lines) + "\n").encode())
        assert frozen(view) == [("balance", 6, "rule_verified", "rule")]
        assert complete(client, case, view, ready=True)["result"]["ok"] == 24
        assert sorted(row["balance"] for row in _observations(client, case)) == sorted(
            line.split(",")[5] for line in ledger(OPEN_BALANCE).decode().splitlines()[1:])


def test_expired_v4_proof_is_history_only(client, make_case, monkeypatch):
    from app import import_balance_proof, table_import
    from test_rule_column_upgrade import _request, _stored

    case = make_case()
    raw = ledger(OPEN_BALANCE + ",本笔余额角", extra=lambda n, a, side, b: [str((b + 200) * 10)])
    parts = table_import._proof_money_parts

    def old_parts(heading, profile):
        with table_import.posting_units(8):
            return parts(heading, profile)

    with monkeypatch.context() as prior:
        prior.setattr(import_balance_proof, "POLICY", "import-balance-proof-v4")
        prior.setattr(table_import, "_proof_money_parts", old_parts)
        view = preview(client, case, raw)
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    refused = client.post(url + "/commit", json=_request(view))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "preview_changed"
    assert not _observations(client, case)
    fresh = client.post(url + "/preview", json=_request(view)).raise_for_status().json()
    [past] = _stored(fresh)["_column_decision_v1"]["superseded"]
    assert past["decision"]["proof"]["version"] == "import-balance-proof-v4"
    assert not frozen(fresh) and "balance" not in fresh["mapping"]
    assert complete(client, case, fresh, ready=True)["result"]["ok"] == 24
    assert [r["balance"] for r in _observations(client, case)] == [None] * 24


def test_frozen_eight_and_current_read_the_same_cells_differently():
    from app import table_import

    header = [*HEADER, "交易币种", "入账金额", "入账币种", "入帐单位"]
    row = ["2026-03-01 10:00:00", "7", "收", "101", OWN, "SYN-P", "CNY", "100", "USD", "分"]
    for version, amount in ((8, "100.00"), (True, "1.00"), (8, "100.00")):
        plan = table_import.parse(_csv(header, [row]), suffix=".csv", _amount_sign=version)
        [booked] = plan["rows"]
        assert (booked["amount"], booked["currency"]) == (Decimal(amount), "USD")


def test_same_role_declarations_cannot_qualify_another_physical_balance(client, make_case):
    header = OPEN_BALANCE + ",本笔余额角,本笔余额单位,本次余额币种,本笔余额币种"
    for code, stated in (("CNY", False), ("USD", False), ("CNY", True), ("USD", True)):
        raw = ledger(header + (",交易币种" if stated else ""),
                     extra=lambda n, a, side, b: [str((b + 100) * 10), "角", "CNY", code] + (["CNY"] if stated else []))
        view = preview(client, make_case(f"{code} {stated}"), raw)
        # An unbound foreign currency prevents the original movement defaulting to CNY.
        if code == "USD" and not stated:
            assert view["table_summary"]["reason_counts"] == {"invalid_currency": 24}
        else:
            assert view["table_summary"]["accepted"] == 24
        assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if code == "USD" and stated else [])


def test_balance_currency_conflict_cannot_backfill_an_amount_or_direction(client, make_case):
    header = [*HEADER, "交易币种", "入帐后余额币种"]
    rows = [["2026-03-01 10:00:00", "1", "收", "100", OWN, "SYN-P", "USD", "CNY"],
            ["2026-03-01 10:01:00", "8.001", "付", "92", OWN, "SYN-Q", "USD", "USD"],
            ["2026-03-01 10:02:00", "6", "收", "98", OWN, "SYN-R", "USD", "CNY"],
            ["2026-03-01 10:03:00", "10", "", "88", OWN, "SYN-S", "USD", "USD"]]
    _check(client, make_case(), _csv(header, rows), [
        "currency_unit_conflict", "amount_precision", "currency_unit_conflict", "missing_direction"])


def test_same_entry_currency_and_posted_money_survive_the_container(client, make_case, database):
    from test_cross_source_support import cold_reopen
    from test_folder_evidence import archive, preview as directory_preview
    from test_signed_amount_direction import _xlsx

    header = [*HEADER, "交易币种", "入账金额/分", "入帳幣種", "交易前账面余额", "入账后余额币种"]
    header[3] = "交易后账面余额"
    rows = [[f"2026-03-01 10:0{i}:00", "7", "", "101", OWN, "SYN-P", "CNY", "100", "USD", "100", currency]
            for i, currency in enumerate(("CNY", "USD"))]
    raw = _csv(header, rows)
    for name, data in (("book.csv", raw), ("book.zip", archive([("book.csv", raw)])),
                       ("book.xlsx", _xlsx(header, rows))):
        _check(client, make_case(name), data, ["currency_unit_conflict", ("SYN-P", OWN, "1.00", "USD")],
               name=name, database=database)
    case = make_case("SYN folder")
    view = directory_preview(client, case, [("syn/book.csv", raw)], scope_bank=None)
    assert view["table_summary"]["currency_totals"] == {"USD": "1.00"}
    job = complete(client, case, view, ready=True)
    assert job["result"]["ok"] == 1
    cold_reopen(database)
    [posted] = _observations(client, case)
    assert (posted["amount"], posted["currency"], posted["balance"]) == ("1.00", "USD", "101.00")
    client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": case}).raise_for_status()
    assert not _observations(client, case)


def test_pre_table_book_currency_must_not_silently_become_cny(client, make_case):
    header = [*HEADER, "交易币种", "入账金额/分"]
    row = ["2026-03-01 10:00:00", "7", "收", "101", OWN, "SYN-P", "EUR", "100"]
    for declaration in (["帳戶幣別：美元"], ["入帳幣種：USD"], ["記賬幣別", "USD"]):
        raw = _csv(declaration + [""] * (len(header) - len(declaration)), [header, row])
        view = preview(client, make_case(declaration[0]), raw)
        assert view["table_summary"]["currency_totals"] == {"USD": "1.00"}, declaration


def test_a_holding_with_unproved_timing_cannot_become_the_posting_balance(client, make_case):
    # Only the holding closes. No heading establishes whether it is a post-entry balance.
    raw = ledger(OPEN_BALANCE.replace("本次余额", "原持有余额,本次余额"),
                 extra=lambda n, amount, side, balance: [str(balance + n)])
    case = make_case()
    view = preview(client, case, raw)
    assert not frozen(view)
    assert complete(client, case, view, ready=True)["result"]["ok"] == 24
    assert [row["balance"] for row in _observations(client, case)] == [None] * 24
