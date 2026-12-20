"""Posting amount, scale and currency through the public import and P5 paths."""
from decimal import Decimal
import json

import pytest

from app import balance_chain, table_amount_sign
from app.services import imports, upgrade_reread
from test_amount_sign_preview_history import _preview_as
from test_cross_source_support import cold_reopen
from test_flag_inverted_facts import HEADER, OWN, WAIT, _check, _rows
from test_folder_evidence import complete
from test_signed_amount_direction import _csv, _import, _observations, _xlsx
from test_upgrade_reread import facts, status


def _books(heading, *, unit=False, reverse=False):
    # Each EUR debit and USD credit moves its book by 1.00. Subtracting
    # adjacent balances across the two books yields the opposite INR movement.
    header = HEADER + ["交易币种", heading, "入账币种"]
    if unit:
        header.append("入账金额单位")
    lines, expected = [], []
    for i in range(21):
        peer = f"SYN-P{i}"
        if i % 2:
            currency, direction, balance = "USD", "进", 1001 + i // 2
            expected.append((peer, OWN, "1.00", currency))
        else:
            currency, direction, balance = "EUR", "出", 1130 - i // 2
            expected.append((OWN, peer, "1.00", currency))
        amount = "100" if unit or "分" in heading else "1.00"
        lines.append([f"2026-02-01 10:{i:02d}:00", 130 - i, direction, balance, OWN, peer, "INR",
                      amount, currency] + (["分"] if unit else []))
    if reverse:
        lines.reverse()
        expected.reverse()
    return _csv(header, lines), expected


@pytest.mark.parametrize("heading,unit,reverse", [
    ("入账金额（分）", False, False), ("入账金额", True, True), ("记账金额(元)", False, True),
])
def test_each_book_keeps_its_money_and_direction(client, make_case, database, heading, unit, reverse):
    data, expected = _books(heading, unit=unit, reverse=reverse)
    view, records = _check(client, make_case(), data, expected, database=database)
    assert view["table_summary"]["currency_totals"] == {"EUR": "11.00", "USD": "10.00"}
    for no, record in records.items():
        i = 22 - no if reverse else no - 2
        details = record["details"]
        assert details["direction_basis"] == "explicit_direction"
        assert (details["source_transaction_amount"], details["source_transaction_currency"]) == (
            f"{130 - i}.00", "INR")


def test_posting_units_are_row_local_and_cannot_be_replaced_by_transaction_units(client, make_case, database):
    header = [*HEADER, "交易币种", "交易金额单位", "入账金额", "入账金额单位", "入账币别", "账户币种"]
    cases = [
        ("100", "分", "USD", "1.00"), ("100", "元", "USD", "100.00"),
        ("100", "美分", "EUR", "currency_unit_conflict"), ("1.003", "元", "USD", "amount_precision"),
        ("100", "", "USD", "unknown_unit"), ("100", "未知", "USD", "unknown_unit"),
        ("100", "分", "不明", "invalid_currency"), ("100", "分", "", "invalid_currency"),
        ("", "元", "USD", "missing_amount"), ("坏格", "分", "USD", "invalid_amount"),
        ("100", "分", "USD", "1.00"),
    ]
    lines, expected = [], []
    for i, (amount, unit, currency, outcome) in enumerate(cases):
        peer = f"SYN-P{i}"
        lines.append([f"2026-02-01 11:{i:02d}:00", "835", "出", "", OWN, peer, "INR", "分",
                      amount, unit, currency, "HKD"])
        expected.append((OWN, peer, outcome, "USD") if "." in outcome else outcome)
    _, records = _check(client, make_case(), _csv(header, lines), expected, database=database)
    for record in records.values():
        details = record["details"]
        if record["flow_id"]:
            assert details["source_transaction_amount"] == "8.35"
        else:
            assert record["disposition"] == "unresolved"
            assert balance_chain.PENDING_FIELD not in details


@pytest.mark.parametrize("other_book", [False, True])
def test_only_the_normalized_posting_proves_the_inversion(client, make_case, other_book):
    header = [*HEADER, "交易币种", "入账金额(分)", "入账金额单位", "入账币种", "交易前账面余额"]
    header[3] = "交易后账面余额"
    lines, expected = _rows(), []
    for i, row in enumerate(lines):
        amount, peer = row[1], row[5]
        # The original amounts are constant and cannot prove any step.
        row[1] = "2.00"
        row.extend(["USD", str(int(Decimal(amount) * 100)), "分", "CNY", "" if i else "1000.00"])
        endpoints = (OWN, peer) if i % 3 == 2 else (peer, OWN)
        expected.append((*endpoints, amount, "CNY"))
    if other_book:
        # An unreadable amount on the EUR book cannot refute 20 exact CNY steps.
        lines.append(["2026-01-01 10:09:30", "2.00", "出", "50", OWN, "SYN-E", "USD", "1.2", "分", "EUR", ""])
        expected.append("amount_precision")
    _, records = _check(client, make_case(), _csv(header, lines), expected)
    assert records[2]["details"]["direction_basis"] == "same_entry_book_balances"
    assert all(records[i]["details"]["direction_basis"] == "source_running_balance" for i in range(3, 23))


def test_bad_posting_breaks_its_book_without_proving_the_next_entry(client, make_case):
    lines, expected = _rows(26), []
    for i, row in enumerate(lines):
        amount, peer = row[1], row[5]
        row[1] = "2.00"
        row.extend(["USD", "1.003" if i == 10 else amount, "CNY"])
        endpoints = (OWN, peer) if i % 3 == 2 else (peer, OWN)
        expected.append("amount_precision" if i == 10 else WAIT if i in (0, 11) else (*endpoints, amount, "CNY"))
    data = _csv([*HEADER, "交易币种", "入账金额", "入账币种"], lines)
    _, records = _check(client, make_case(), data, expected)
    held = json.loads(records[13]["details"][balance_chain.PENDING_FIELD])
    assert (held["currency"], held["amount"]) == ("CNY", lines[11][7])


def test_only_a_posting_balance_can_fill_a_missing_direction(client, make_case):
    header = [*HEADER, "交易币种", "记账金额[分]", "账户币种"]
    data = _xlsx(header, [
        ["2026-01-01 11:00:00", "3.00", "收", "100", OWN, "SYN-A", "USD", 1800, "HKD"],
        ["2026-01-01 11:01:00", "2.00", "", "92", OWN, "SYN-B", "USD", 800, "HKD"],
        ["2026-01-01 11:02:00", "2.00", "", "94", OWN, "SYN-C", "USD", 800, "HKD"],
    ])
    # Only 100 - 8 = 92 closes. The next difference matches the USD amount alone.
    _check(client, make_case(), data, [("SYN-A", OWN, "18.00", "HKD"), (OWN, "SYN-B", "8.00", "HKD"),
                                       "missing_direction"], name="posting.xlsx")


def _register_as(client, case, data, version, monkeypatch):
    with monkeypatch.context() as old:
        old.setattr(upgrade_reread, "REREAD_GENERATION", version + 22)
        old.setattr(imports, "AMOUNT_SIGN_READING", version)
        old.setitem(imports._READING_GATES, "amount_sign", (version, table_amount_sign.REPREVIEW))
        old.setattr(table_amount_sign, "READING", f"amount-sign-reading-v{version}")
        return _import(client, case, "synthetic.csv", data)


def test_an_unreadable_currency_requires_p5_review_before_replacing_the_old_book(
        client, make_case, database, monkeypatch):
    case = make_case()
    data, _ = _books("入账金额")
    data = data.replace(b"EUR", b"???").replace(b"USD", b"???")
    view, job = _register_as(client, case, data, 6, monkeypatch)
    assert job["result"]["ok"] == 20
    before = facts(database, case)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert facts(database, case) == before
    [item] = status(client, case)["needs_review"]
    assert item["source_id"] == view["import_id"]
    base = f"/api/v1/cases/{case}"
    ready = client.post(base + f"/reread/sources/{item['source_id']}/preview").raise_for_status().json()
    assert ready["automatic"] is False
    assert ready["table_summary"]["reason_counts"] == {"invalid_currency": 21}
    assert complete(client, case, ready, ready=True)["stage"] == "done"
    cold_reopen(database)
    assert not _observations(client, case)
    assert not status(client, case)["needs_review"]
    assert client.get(base + f"/imports/{view['import_id']}").raise_for_status().json()["result"] == job["result"]
    assert client.get(base + f"/sources/{ready['import_id']}/file").raise_for_status().content == data


@pytest.mark.parametrize("heading,unit,reason", [
    ("入账金额(分)", "元", "conflicting_unit"), ("入账金额(厘)", "", "unknown_unit"),
    ("入账金额(人民币元)", "元", "currency_unit_conflict"),
])
def test_unverified_posting_cannot_fall_back_to_a_closed_transaction_chain(client, make_case, heading, unit, reason):
    lines = _rows()
    for row in lines:
        row.extend(["USD", "100", unit, "EUR"])
    header = [*HEADER, "交易币种", heading, "入账金额单位", "入账币种"]
    _, records = _check(client, make_case(), _csv(header, lines), [reason] * 21)
    assert all("direction_basis" not in record["details"] for record in records.values())


@pytest.mark.parametrize("version", [3, 4, 5, 6])
def test_old_posting_preview_must_be_rechecked_if_the_money_changed(client, make_case, monkeypatch, version):
    case = make_case()
    data, _ = _books("入账金额(分)")
    old = _preview_as(client, case, data, version, monkeypatch)
    assert old["table_summary"]["accepted"] == (21 if version == 3 else 20)
    job = complete(client, case, old, ready=True)
    assert (job["stage"], job["error_code"]) == ("error", "amount_sign_repreview")
    assert not _observations(client, case)
    fresh, done = _import(client, case, "synthetic.csv", data)
    assert fresh["mapping"] == old["mapping"]
    assert done["result"]["ok"] == 21
    assert done["result"]["readings"]["amount_sign"] == "amount-sign-reading-v12"
    assert fresh["table_summary"]["currency_totals"] == {"EUR": "11.00", "USD": "10.00"}


def test_unchanged_v6_posting_preview_is_still_usable(client, make_case, monkeypatch):
    case = make_case()
    data, _ = _books("入账金额")
    old = _preview_as(client, case, data, 6, monkeypatch)
    assert old["table_summary"]["currency_totals"] == {"EUR": "11.00", "USD": "10.00"}
    done = complete(client, case, old, ready=True)
    assert done["stage"] == "done" and done["result"]["ok"] == 21
    assert done["result"]["readings"]["amount_sign"] == "amount-sign-reading-v12"


@pytest.mark.parametrize("version", [3, 4, 5, 6])
def test_p5_requires_confirmation_to_switch_from_transaction_to_posting(
        client, make_case, database, monkeypatch, version):
    case = make_case()
    data, expected = _books("入账金额(分)")
    view, job = _register_as(client, case, data, version, monkeypatch)
    base = f"/api/v1/cases/{case}"
    key = view["import_id"]
    assert job["result"]["readings"]["amount_sign"] == f"amount-sign-reading-v{version}"
    before = facts(database, case)
    assert len(before["flows"]) == (21 if version == 3 else 20)
    assert {row["currency"] for row in before["flows"]} == {"INR"}
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    cold_reopen(database)
    # The previous reader used INR and never selected 入账金额(分).
    state = status(client, case)
    assert not state["revert_available"] and state["needs_review"][0]["source_id"] == key
    assert facts(database, case) == before
    review = client.post(base + f"/reread/sources/{key}/preview").raise_for_status().json()
    assert not review["automatic"] and facts(database, case) == before
    result = complete(client, case, review, ready=True)["result"]
    assert result["ok"] == 21
    cold_reopen(database)
    assert [(r["payer_account"], r["payee_account"], r["amount"], r["currency"])
            for r in sorted(_observations(client, case), key=lambda x: x["trade_time"])] == expected
    assert client.get(base + f"/imports/{key}").raise_for_status().json()["result"] == job["result"]
    assert client.get(base + f"/sources/{key}/file").raise_for_status().content == data
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    source = base + f"/sources/{review['import_id']}"
    assert client.get(source + "/file").raise_for_status().content == data
    client.delete(source + "/operation", params={"expected_batch_id": result["batch_id"]}).raise_for_status()
    cold_reopen(database)
    assert not _observations(client, case)
    assert client.get(base + f"/imports/{key}").raise_for_status().json()["result"] == job["result"]
    assert client.get(base + f"/sources/{key}/file").raise_for_status().content == data
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
