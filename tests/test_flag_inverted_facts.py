"""Synthetic own books. Check the physical row, both endpoints and the booked money through v1."""
from decimal import Decimal
import json

import pytest

from app import table_import
from test_cross_source_support import cold_reopen
from test_flag_inverted_segment import HEADING, rows
from test_signed_amount_direction import _bank39, _csv, _import, _named, _observations, _records, _xlsx


HEADER = HEADING.strip().split(",")
OWN = "SYN-BOOK"


def _rows(count=21):
    return [line.split(",") for line in rows(OWN, count=count)]


def _check(client, cid, data, expected, *, name="book.csv", database=None):
    """Expected rows are either (payer, payee, amount, currency) or the non-posting reason."""
    view, job = _import(client, cid, name, data)
    count = sum(isinstance(item, tuple) for item in expected)
    assert view["table_summary"]["accepted"] == job["result"]["ok"] == count
    if database is not None:
        cold_reopen(database)
    records = _records(client, cid, view)
    assert set(records) == set(range(2, len(expected) + 2))
    money = {flow["id"]: flow for flow in _observations(client, cid) if not flow.get("source_ledger")}
    assert len(money) == count
    for no, item in enumerate(expected, 2):
        record = records[no]
        if isinstance(item, str):
            assert (record["reason_code"], record["flow_id"]) == (item, None), no
        else:
            flow = money[record["flow_id"]]
            assert (flow["payer_account"], flow["payee_account"], flow["amount"], flow["currency"]) == item, no
    base = f"/api/v1/cases/{cid}"
    assert client.get(base + f"/sources/{view['import_id']}/file").content == data
    if database is not None:
        assert client.get(base + f"/imports/{view['import_id']}").json()["result"] == job["result"]
        client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
        cold_reopen(database)
        assert not _observations(client, cid)
    return view, records


def _payment(row, *, inverse=False, amount=None, currency="CNY"):
    own, peer = row[4:6]
    payer, payee = (own, peer) if (row[2] == "出") != inverse else (peer, own)
    return payer, payee, amount or row[1], currency


WAIT = "flag_contrary_to_balance_chain"


@pytest.mark.parametrize("reverse", [False, True])
def test_two_exact_posting_books_never_vote_as_one_transaction_currency(client, make_case, reverse):
    # EUR decreases by 1, USD increases by 1. Interleaving them would make
    # the differences look like the INR amounts, with the opposite sign.
    lines = _rows()
    for i, row in enumerate(lines):
        currency, flag, balance = ("USD", "进", 1001 + i // 2) if i % 2 else ("EUR", "出", 1200 - i // 2)
        row[1:4] = [str(200 - i), flag, str(balance)]
        row.extend(["INR", "1.00", currency])
    if reverse:
        lines.reverse()
    data = _csv(HEADER + ["交易币种", "入账金额", "入账币种"], lines)
    view, records = _check(client, make_case("SYN independent books"), data,
                           [_payment(row, amount="1.00", currency=row[-1]) for row in lines])
    assert view["table_summary"]["currency_totals"] == {"EUR": "11.00", "USD": "10.00"}
    for no, row in enumerate(lines, 2):
        details = records[no]["details"]
        assert (details["source_transaction_amount"], details["source_transaction_currency"]) == (
            row[1] + ".00", "INR")
        assert details["direction_basis"] == "explicit_direction"


def test_posting_amount_proves_both_first_entry_and_running_changes(client, database, make_case):
    # Only the booked amounts close. The first row has its own exact opening balance.
    lines = _rows()
    expected = [_payment(row, inverse=True) for row in lines]
    for i, row in enumerate(lines):
        row.extend(["USD", row[1], "CNY", "1000.00" if not i else ""])
        row[1] = "2.00"
    header = HEADER.copy()
    header[3] = "交易后账面余额"
    data = _csv(header + ["交易币种", "入账金额", "入账币种", "交易前账面余额"], lines)
    _, records = _check(client, make_case("SYN posting"), data, expected, database=database)
    for no, record in records.items():
        details = record["details"]
        assert details["direction_basis"] == ("same_entry_book_balances" if no == 2 else "source_running_balance")
        assert (details["source_transaction_amount"], details["source_transaction_currency"]) == ("2.00", "USD")
        assert details["balance_basis"] != "same_entry_breakpoint"


def test_signed_column_keeps_both_claims(client, make_case):
    lines = _rows()
    expected = [_payment(row) for row in lines]
    for row in lines:
        row[1] = ("-" if row[2] == "出" else "+") + row[1]
    header = HEADER.copy()
    header[1] = "带符号交易金额"
    _, records = _check(client, make_case("SYN signed"), _csv(header, lines), expected)
    assert all(r["details"]["direction_basis"] == "explicit_direction" for r in records.values())


def test_independent_cards_share_neither_threshold_nor_outcome(client, make_case):
    lines = _rows(22)
    for i, row in enumerate(lines):
        row.append("SYN-CARD1" if i < 11 else "SYN-CARD2")
    expected = [_payment(row) for row in lines]
    # A third card of the same account has a full, independently closed stream.
    for i, row in enumerate(_rows()):
        row.append("SYN-CARD3")
        row[5] = f"SYN-C{i}"
        lines.append(row)
        expected.append(_payment(row, inverse=True) if i else WAIT)
    _check(client, make_case("SYN cards"), _csv(HEADER + ["本方卡号"], lines), expected)


@pytest.mark.parametrize("other_card,other_amount,other_currency,paired", [
    ("SYN-CARD2", "10.00", "USD", False), ("SYN-CARD1", "8.00", "USD", False),
    ("SYN-CARD1", "10.00", "EUR", False), ("SYN-CARD1", "10.00", "USD", True),
])
def test_booked_pair_also_requires_same_card_and_original_money(
        client, make_case, other_card, other_amount, other_currency, paired):
    # A repeated reference and equal CNY postings do not erase the other evidence.
    header = HEADER + ["本方卡号", "交易币种", "入账金额", "入账币种", "交易流水号"]
    lines = [
        ["2026-01-01 10:00:00", "10.00", "出", "930.00", OWN, "SYN-P", "SYN-CARD1", "USD", "70.00", "CNY", "SYN-N"],
        ["2026-01-01 10:01:00", other_amount, "进", "1000.00", OWN, "SYN-P", other_card, other_currency,
         "70.00", "CNY", "SYN-N"],
    ]
    expected = ["reversal_pair"] * 2 if paired else [_payment(row, amount="70.00") for row in lines]
    _check(client, make_case("SYN currency pair"), _csv(header, lines), expected)


@pytest.mark.parametrize("index,extra", [(0, "0"), (10, "0.01"), (24, "0")])
def test_same_entry_refutes_inversion_even_at_a_boundary(client, make_case, index, extra):
    lines = _rows(26)
    header = HEADER.copy()
    header[3] = "交易后账面余额"
    for row in lines:
        row.append("")
    if index == 24:
        lines[23][3] = ""
    row = lines[index]
    row[-1] = str(Decimal(row[3]) + Decimal(row[1]) + Decimal(extra))  # written 出
    _, records = _check(client, make_case("SYN contradiction"), _csv(header + ["交易前账面余额"], lines),
                        [_payment(line) for line in lines])
    details = records[index + 2]["details"]
    assert details["direction_basis"] == "explicit_direction"
    assert details["balance_basis"] == ("same_entry_exact" if extra == "0" else "same_entry_breakpoint")


@pytest.mark.parametrize("wide,reverse", [(False, True), (True, False)])
def test_unlocated_width_error_blocks_the_region(client, make_case, wide, reverse):
    lines = _rows(26)
    expected = [_payment(row) for row in lines]
    extra = ["2026-01-01 10:09:30", "1.00", "进", "1020.00", OWN]
    lines.insert(10, extra + (["SYN-X", "unexpected"] if wide else []))
    expected.insert(10, "row_width")
    if reverse:
        lines.reverse()
        expected.reverse()
    _check(client, make_case("SYN width"), _csv(HEADER, lines), expected)


@pytest.mark.parametrize("precision", ["offset", "minute", "second"])
def test_overlapping_source_times_are_not_endpoints(client, make_case, precision):
    lines = _rows(26)
    if precision == "offset":
        for row in lines:
            row[0] += "+08:00"
        lines[11][0] = "2026-01-01 11:10:00+09:00"  # same instant as 10:10 +08
    else:
        lines[11][0] = "2026-01-01 10:10:15"
        lines[12][0] = "2026-01-01 10:10:45"
        if precision == "minute":
            lines[10][0] = "2026-01-01 10:10"
    waits = {"offset": {0, 10, 11, 12}, "minute": {0, 10, 11, 12, 13}, "second": {0}}[precision]
    expected = [WAIT if i in waits else _payment(row, inverse=True) for i, row in enumerate(lines)]
    _check(client, make_case("SYN clocks"), _csv(HEADER, lines[::-1]), expected[::-1])


@pytest.mark.parametrize("label,unproved", [("待处理", "unknown_status"), ("冻结", "limit_change"), ("冲正", WAIT)])
@pytest.mark.parametrize("proved", [False, True])
def test_barrier_can_prove_only_its_own_movement(client, make_case, label, unproved, proved):
    lines = _rows(26)
    status = label == "待处理"
    for i, row in enumerate(lines):
        row.append(label if i == 10 else "成功" if status else "转账")
    # The next flag has no admissible predecessor, even if row 10 itself closes.
    expected = [WAIT if i in {0, 11} else _payment(row, inverse=True) for i, row in enumerate(lines)]
    if not proved:
        lines[10][3] = ""
        expected[10] = unproved
    data = _csv(HEADER + ["交易状态" if status else "摘要"], lines)
    _, records = _check(client, make_case("SYN status"), data, expected)
    details = records[12]["details"]
    if status:
        assert details["reported_status"] == "unknown"  # A proven movement does not change the source's words.
    if proved:
        assert details["direction_basis"] == "source_running_balance"
    elif label != "冻结":
        assert json.loads(details["amount_sign_question"])["field"] == ("status" if status else "direction")
    if label == "冲正":
        assert details["reversal_role"] == "reversal"


@pytest.mark.parametrize("missing", [None, "交易账号", "交易对手账卡号"])
def test_workbook_validates_both_account_literals_in_the_resolved_order(client, make_case, missing):
    header = sorted(table_import.BANK_FEEDBACK_39_COLUMNS)
    lines, expected = [], []
    for i, (stamp, amount, flag, balance, *_) in enumerate(_rows()):
        row = _bank39(交易时间="2030-03-04 " + stamp[-8:], 交易金额=amount, 收付标志=flag, 交易余额=balance,
                      交易流水号=f"SYN-T{i}", 日志号=f"SYN-L{i}", 摘要说明="本行ATM取款 1A2 3" if not i else "转账")
        own, peer = row["交易账号"], row["交易对手账卡号"]
        if missing and i == 10:
            row[missing] = ""
            expected.append("missing_identity")
        else:
            payer, payee = (peer, own) if (flag == "出") != bool(missing) else (own, peer)
            expected.append(WAIT if not missing and not i else (payer, payee, amount, "CNY"))
        lines.append(row)
    data = _xlsx(header, _named(header, lines), text=True)
    view, _ = _check(client, make_case("SYN workbook"), data, expected, name="bank.xlsx")
    assert view["table_summary"]["profile"] == "funds-trace-table-v181"
