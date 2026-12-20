"""One posting book per physical region, with the transaction retained separately."""
from decimal import Decimal

import pytest

from test_cross_source_support import cold_reopen
from test_flag_fx import _books
from test_flag_inverted_facts import HEADER, OWN, WAIT, _check, _rows
from test_import_balance_rule import OPEN_BALANCE, complete, frozen, ledger, preview
from test_signed_amount_direction import _csv, _import, _observations, _records


@pytest.mark.parametrize("extra", ["支出", "支出金额", "出账金额", "其他支出", "支出(分)"])
def test_a_spare_heading_cannot_turn_two_posting_books_into_one(client, make_case, extra):
    data, expected = _books("入账金额/分")
    header, *rows = data.decode().splitlines()
    content = ("\n".join([header + "," + extra, *(row + "," for row in rows)]) + "\n").encode()
    view, records = _check(client, make_case(), content, expected)
    assert view["table_summary"]["currency_totals"] == {"EUR": "11.00", "USD": "10.00"}
    assert all(r["details"]["direction_basis"] == "explicit_direction" for r in records.values())


@pytest.mark.parametrize("currency", ["入账币种代码", "记账币别代码", "帐户币别"])
def test_local_posting_unit_is_independent_of_the_transaction(client, make_case, database, currency):
    head = [*HEADER, "交易币种", "入账金额", "入账单位", currency]
    head[1] = "交易金额【分】"
    lines = [[f"2026-03-01 11:0{i}:00", "735", "收", "", OWN, "SYN-N", "CNY", "100", unit, "USD"]
             for i, unit in enumerate(("分", "元", "", "厘"))]
    _, records = _check(client, make_case(), _csv(head, lines), [
        ("SYN-N", OWN, "1.00", "USD"), ("SYN-N", OWN, "100.00", "USD"), "unknown_unit", "unknown_unit"],
        database=database)
    for n in (2, 3):
        details = records[n]["details"]
        assert (details["source_transaction_amount"], details["source_transaction_currency"]) == ("7.35", "CNY")


def test_each_book_balance_must_agree_with_the_posting_currency(client, make_case, database):
    head = [*HEADER, "交易币种", "入账金额(分)", "入账币种", "交易前账面余额", "交易前账面余额单位"]
    head[3] = "交易后账面余额【分】"
    rows = [
        ["2026-03-01 10:01:00", "7", "", "100100", OWN, "SYN-A", "CNY", "100", "USD", "1000", "人民币元"],
        ["2026-03-01 10:02:00", "7", "", "100100", OWN, "SYN-B", "USD", "100", "CNY", "1000", "人民币元"],
        ["2026-03-01 10:03:00", "7", "", "CNY 100200", OWN, "SYN-C", "CNY", "100", "USD", "1001", "元"],
    ]
    _, records = _check(client, make_case(), _csv(head, rows), [
        "currency_unit_conflict", ("SYN-B", OWN, "1.00", "CNY"), "currency_unit_conflict"], database=database)
    assert records[3]["details"]["direction_basis"] == "same_entry_book_balances"


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("matches", [True, False])
def test_the_inverted_segment_uses_only_its_book(client, make_case, matches, reverse):
    head = [*HEADER, "交易币种", "入账金额(分)", "入账币种"]
    head[3] = "交易余额(人民币元)"
    rows, expected = _rows(), []
    for i, row in enumerate(rows):
        amount, peer = row[1], row[5]
        row[1] = "7.00"
        row.extend(["USD" if matches else "CNY", str(int(Decimal(amount) * 100)), "CNY" if matches else "USD"])
        ends = (OWN, peer) if i % 3 == 2 else (peer, OWN)
        expected.append(((*ends, amount, "CNY") if i else WAIT) if matches else "currency_unit_conflict")
    if reverse:
        rows.reverse()
        expected.reverse()
    _check(client, make_case(), _csv(head, rows), expected)


@pytest.mark.parametrize("mode", ["same", "separate", "other", "blank", "masked", "header", "reorder"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("converted", [False, True])
def test_the_first_posting_has_no_predecessor_on_another_card_or_region(
        client, make_case, database, mode, converted, reverse):
    header = [*HEADER, "交易卡号", "交易币种", "入账金额(分)", "入账币种"]
    one = ["2026-03-01 10:10:00", "2", "收", "100", OWN, "SYN-M", "SYN-C1", "USD", "1800", "HKD"]
    card = {"blank": "", "masked": "****", "other": "SYN-C2", "separate": "SYN-C2"}.get(mode, "SYN-C1")
    two = ["2026-03-01 10:11:00", "1", "", "92", OWN, "SYN-N", card, "USD", "800", "HKD"]
    rows = [one, two]
    expected = [("SYN-M", OWN, "18.00", "HKD")]
    if mode == "same":
        expected.append((OWN, "SYN-N", "8.00", "HKD"))
    if mode == "separate":
        rows.insert(0, ["2026-03-01 10:09:00", "2", "收", "84", OWN, "SYN-Z", card, "USD", "1400", "HKD"])
        expected += [("SYN-Z", OWN, "14.00", "HKD"), ("SYN-N", OWN, "8.00", "HKD")]
    if reverse:
        rows.reverse()
    if not converted:
        header = header[:-2]
        for row in rows:
            row[1], row[7:] = str(int(row[8]) // 100), ["HKD"]
    if mode in {"header", "reorder"}:
        rows.insert(1, header.copy())
        if mode == "reorder":
            for row in rows[1:]:
                row[1], row[3] = row[3], row[1]
    case = make_case()
    raw = _csv(header, rows)
    view, job = _import(client, case, "book.csv", raw)
    assert job["result"]["ok"] == view["table_summary"]["accepted"] == len(expected)
    cold_reopen(database)
    assert sorted((r["payer_account"], r["payee_account"], r["amount"], r["currency"])
                  for r in _observations(client, case)) == sorted(expected)
    if len(expected) == 1:
        assert _records(client, case, view)[2 if reverse else len(rows) + 1]["reason_code"] == "missing_direction"
    base = f"/api/v1/cases/{case}"
    assert client.get(base + f"/sources/{view['import_id']}/file").raise_for_status().content == raw
    assert client.get(base + f"/imports/{view['import_id']}").raise_for_status().json()["result"] == job["result"]
    client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": case}).raise_for_status()
    cold_reopen(database)
    assert not _observations(client, case)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("earlier,later,ordered", [
    ("10:10", "10:10:25", False), ("10:10:00", "10:10:00", False),
    ("10:10:00", "10:10:00.500", False), ("10:10:00.125", "10:10:00.500", True),
    ("10:10:00+08:00", "11:10:00.500+09:00", False), ("10:10:00+08:00", "11:10:01.500+09:00", True)])
def test_a_conversion_needs_comparable_posting_clocks(client, make_case, earlier, later, ordered, reverse):
    header = [*HEADER, "交易币种", "入账金额(分)", "入账币种"]
    rows = [["2026-03-01 " + earlier, "2", "收", "100", OWN, "SYN-M", "USD", "1800", "HKD"],
            ["2026-03-01 " + later, "1", "", "92", OWN, "SYN-N", "USD", "800", "HKD"]]
    expected = [("SYN-M", OWN, "18.00", "HKD"), (OWN, "SYN-N", "8.00", "HKD") if ordered else "missing_direction"]
    step = -1 if reverse else 1
    _check(client, make_case(), _csv(header, rows[::step]), expected[::step])


@pytest.mark.parametrize("card,stamp,proved", [
    ("SYN-C2", "10:11:00", False), ("SYN-C1", "10:10:00.500", False), ("SYN-C1", "10:11:00", True)])
def test_a_subcent_amount_cannot_be_repaired_from_a_different_book_or_overlapping_clock(
        client, make_case, card, stamp, proved):
    rows = [["2026-03-01 10:10:00", "18", "收", "100", OWN, "SYN-M", "SYN-C1"],
            ["2026-03-01 " + stamp, "8.001", "付", "92", OWN, "SYN-N", card]]
    _check(client, make_case(), _csv([*HEADER, "交易卡号"], rows), [
        ("SYN-M", OWN, "18.00", "CNY"), (OWN, "SYN-N", "8.00", "CNY") if proved else "amount_precision"])


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("gap", ["", "****", "SYN-C1", "SYN-C2"])
def test_cent_repair_checks_the_intervening_card_and_local_balance_units(client, make_case, gap, reverse):
    # Only an independently located C2 posting leaves C1's 100.00 -> 92.00 link intact.
    rows = [["2026-03-01 10:10:00", "18", "收", "10000", OWN, "SYN-M", "SYN-C1", "分"],
            ["2026-03-01 10:11:00", "10", "收", "80", OWN, "SYN-Z", gap, "元"],
            ["2026-03-01 10:12:00", "8.001", "付", "92", OWN, "SYN-N", "SYN-C1", "元"]]
    expected = [("SYN-M", OWN, "18.00", "CNY"), ("SYN-Z", OWN, "10.00", "CNY"),
                (OWN, "SYN-N", "8.00", "CNY") if gap == "SYN-C2" else "amount_precision"]
    step = -1 if reverse else 1
    _check(client, make_case(), _csv([*HEADER, "交易卡号", "余额单位"], rows[::step]), expected[::step])


@pytest.mark.parametrize("heading,offset,reverse", [
    ("本笔余额/分", 0, False), ("本次余额/分", 100, True), ("本笔余额【分】", 100, False),
    ("核对值/分", 100, True), ("本笔余额分", 100, False)])
@pytest.mark.parametrize("one_cent", [False, True])
def test_all_physical_balances_compete_at_their_own_scale(client, make_case, heading, offset, reverse, one_cent):
    raw = ledger(OPEN_BALANCE + "," + heading, reverse=reverse,
                 extra=lambda i, a, side, b: [str(int((b + offset) * 100) + int(one_cent and i == 12))])
    case = make_case()
    view = preview(client, case, raw)
    assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if one_cent else [])
    assert complete(client, case, view, ready=True)["result"]["ok"] == 24
    balances = [r["balance"] for r in sorted(_observations(client, case), key=lambda row: row["trade_time"])]
    assert balances == ([line.split(",")[5] for line in ledger(OPEN_BALANCE).decode().splitlines()[1:]]
                        if one_cent else [None] * 24)


def test_expired_yuan_choice_is_not_reapplied_over_a_fen_rival(client, make_case, database, monkeypatch):
    from app import import_balance_proof, table_import
    from test_rule_column_upgrade import _request, _stored

    case = make_case()
    raw = ledger(OPEN_BALANCE + ",本笔余额/分", extra=lambda i, a, side, b: [str(int((b + 100) * 100))])
    with monkeypatch.context() as old:
        # v3 used the registered-header parser also for unnamed rival columns.
        old.setattr(table_import, "_proof_money_parts", table_import._header_parts)
        old.setattr(import_balance_proof, "POLICY", "import-balance-proof-v3")
        view = preview(client, case, raw)
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    refused = client.post(url + "/commit", json=_request(view))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "preview_changed"
    assert not _observations(client, case)
    fresh = client.post(url + "/preview", json=_request(view)).raise_for_status().json()
    assert not frozen(fresh) and "balance" not in fresh["mapping"]
    [old_choice] = _stored(fresh)["_column_decision_v1"]["superseded"]
    assert old_choice["decision"]["proof"]["version"] == "import-balance-proof-v3"
    assert complete(client, case, fresh, ready=True)["result"]["ok"] == 24
    cold_reopen(database)
    assert [r["balance"] for r in _observations(client, case)] == [None] * 24


@pytest.mark.parametrize("scenario", ["currency", "spare", "card", "clock", "unchanged"])
def test_v7_ready_uses_its_saved_interpretation_before_rechecking(client, make_case, monkeypatch, scenario):
    from app import table_amount_sign
    from app.services import imports
    from test_amount_sign_preview_history import _preview_as

    case = make_case()
    if scenario == "currency":
        header = [*HEADER, "交易币种", "入账金额(分)", "入账币种", "交易前账面余额(人民币元)"]
        header[3] = "交易后账面余额(人民币元)"
        data = _csv(header, [["2026-03-01 10:10:00", "7", "", "1001", OWN, "SYN-N", "CNY", "100", "USD", "1000"]])
        old_totals, current_count = {"USD": "1.00"}, 0
    elif scenario == "spare":
        original, _ = _books("入账金额(分)")
        header, *rows = original.decode().splitlines()
        data = ("\n".join([header + ",支出", *(row + "," for row in rows)]) + "\n").encode()
        old_totals, current_count = {"INR": "2390.00"}, 21
    elif scenario == "card":
        data = _csv([*HEADER, "交易卡号"], [
            ["2026-03-01 10:10:00", "18", "收", "100", OWN, "SYN-M", "SYN-C1"],
            ["2026-03-01 10:11:00", "8", "", "92", OWN, "SYN-N", "SYN-C2"]])
        old_totals, current_count = {"CNY": "26.00"}, 1
    else:
        rows = _rows()
        if scenario == "clock":
            rows[11][0] = "2026-01-01 10:10:00.500"
        data = _csv(HEADER, rows)
        old_totals = {"CNY": str(sum(Decimal(row[1]) for row in rows[1:]))}
        current_count = 21 if scenario == "clock" else 20

    old = _preview_as(client, case, data, 7, monkeypatch)
    assert old["table_summary"]["currency_totals"] == old_totals
    # The integration owner registers v8. Exercise its comparison gate in this isolated session.
    if table_amount_sign.VERSION == 7:
        monkeypatch.setattr(table_amount_sign, "VERSION", 8)
        monkeypatch.setitem(imports._READING_GATES, "amount_sign", (8, table_amount_sign.REPREVIEW))
    job = complete(client, case, old, ready=True)
    if scenario != "unchanged":
        assert (job["stage"], job["error_code"]) == ("error", "amount_sign_repreview")
        assert not _observations(client, case)
        _, job = _import(client, case, "synthetic.csv", data)
    assert job["stage"] == "done" and job["result"]["ok"] == current_count
    assert len(_observations(client, case)) == current_count


@pytest.mark.parametrize("unit,expected", [
    ("元", ("SYN-M", OWN, "18.00", "CNY")),
    ("厘", "unknown_unit"),
    ("人民币元", "currency_unit_conflict"),
])
def test_only_a_valid_balance_can_anchor_the_next_posting(client, make_case, unit, expected):
    currency = "USD" if unit == "人民币元" else "CNY"
    rows = [["2026-03-01 10:10:00", "18", "收", "100", OWN, "SYN-M", unit, currency],
            ["2026-03-01 10:11:00", "8", "", "92", OWN, "SYN-N", "元", currency]]
    _check(client, make_case(), _csv([*HEADER, "余额单位", "交易币种"], rows), [
        expected, (OWN, "SYN-N", "8.00", "CNY") if unit == "元" else "missing_direction"])


@pytest.mark.parametrize("matches", [False, True])
def test_the_original_amount_cannot_replace_the_posting_in_a_column_proof(client, make_case, matches):
    header = OPEN_BALANCE + "(人民币元),交易币种,入账金额/分,入账币种代码"
    lines = [header]
    for line in ledger(OPEN_BALANCE).decode().splitlines()[1:]:
        cells = line.split(",")
        posted = cells[1] if matches else "7.00"
        if matches:
            cells[1] = "7.00"
        lines.append(",".join([*cells, "USD", str(int(Decimal(posted) * 100)), "CNY"]))
    case = make_case()
    view = preview(client, case, ("\n".join(lines) + "\n").encode())
    assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if matches else [])
    assert complete(client, case, view, ready=True)["result"]["ok"] == 24
    flows = sorted(_observations(client, case), key=lambda f: f["trade_time"])
    assert len(flows) == 24
    for flow, source in zip(flows, lines[1:], strict=True):
        cells = source.split(",")
        assert (flow["amount"], flow["currency"], flow["balance"]) == (
            f"{Decimal(cells[7]) / 100:.2f}", "CNY", cells[5] if matches else None)


@pytest.mark.parametrize("converted", [False, True])
def test_a_separate_balance_currency_is_checked_against_the_book(client, make_case, converted):
    header = [*HEADER, "交易币种", "交易前账面余额", "余额币种代码"]
    header[3] = "交易后账面余额"
    lines = [[f"2026-03-01 10:0{i}:00", "7" if converted else "1", "", "101", OWN,
              f"SYN-P{i}", "CNY" if converted else "USD", "100", currency]
             for i, currency in enumerate(("CNY", "USD"))]
    if converted:
        header.extend(["入账金额/分", "入账币种"])
        for line in lines:
            line.extend(["100", "USD"])
    _, records = _check(client, make_case(), _csv(header, lines), [
        "currency_unit_conflict", ("SYN-P1", OWN, "1.00", "USD")])
    assert records[3]["details"]["direction_basis"] == "same_entry_book_balances"


def test_opening_currency_is_scoped_to_an_actual_opening_balance(client, make_case):
    head = [*HEADER, "交易币种", "交易前账面余额", "交易前账面余额币种", "交易后账面余额币种"]
    head[3] = "交易后账面余额"
    rows = [["2026-03-01 10:00:00", "8", "", "108", OWN, "SYN-A", "USD", "100", "CNY", "USD"],
            ["2026-03-01 10:01:00", "8", "收", "116", OWN, "SYN-B", "USD", "", "", "USD"],
            ["2026-03-01 10:02:00", "5", "", "111", OWN, "SYN-C", "USD", "116", "USD", "USD"]]
    _check(client, make_case(), _csv(head, rows), [
        "currency_unit_conflict", ("SYN-B", OWN, "8.00", "USD"), (OWN, "SYN-C", "5.00", "USD")])
