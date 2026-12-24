"""A currency written so that nobody can read it keeps no payment out (ruling of 2026-12-24): the row counts, its
currency stays open, and one question is put for each writing of a table."""
import json

import pytest

from test_table_structure_reading import carried
from test_transaction_status_rules import OWN, PEER, _csv, _import, _records

HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额", "币种", "摘要"]


def _rows(*codes):
    return [[f"2030-04-01 09:{at:02d}:00", OWN, PEER, "进", f"{at + 1}.00", f"{(at + 1) * (at + 2) // 2}.00", code, "转账"]
            for at, code in enumerate(codes)]


def _flows(client, case_id):
    return client.get(f"/api/v1/cases/{case_id}/flows?granularity=observations").json()["items"]


@pytest.mark.parametrize("code", ["01", "XYZ", "本外币"])
def test_an_unread_currency_counts_and_is_asked_once(client, make_case, code):
    case_id = make_case(f"open {code}")
    view, _ = _import(client, case_id, "a.csv", _csv(HEAD, _rows(code, code, code)))
    records = list(_records(client, case_id, view).values())
    assert [record["disposition"] for record in records] == ["imported"] * 3
    asked = [json.loads(record["details"]["amount_sign_question"]) for record in records if "amount_sign_question" in record["details"]]
    assert len(asked) == 1 and asked[0]["field"] == "currency"
    assert all(code in record["details"]["currency_basis"] for record in records)
    assert [row["currency"] for row in _flows(client, case_id)] == [code] * 3


def test_only_the_rows_nobody_can_read_stay_open(client, make_case):
    case_id = make_case("open beside named")
    view, _ = _import(client, case_id, "a.csv", _csv(HEAD, _rows("美元", "01", "", "02", "01")))
    assert sorted((row["amount"], row["currency"] or "") for row in _flows(client, case_id)) == [
        ("1.00", "USD"), ("2.00", "01"), ("3.00", "CNY"), ("4.00", "02"), ("5.00", "01")]
    assert sum("amount_sign_question" in record["details"] for record in _records(client, case_id, view).values()) == 2


def test_a_code_its_table_proves_is_yuan_is_not_open(client, make_case):
    case_id = make_case("open proven")
    view, _ = _import(client, case_id, "a.csv", _csv(HEAD, _rows("人民币", "01", "01")))
    assert [row["currency"] for row in _flows(client, case_id)] == ["CNY"] * 3
    assert not any("amount_sign_question" in record["details"] for record in _records(client, case_id, view).values())


@pytest.mark.parametrize("cell", ["人民币万元", "CNY万", "人民币分", "千元", "元/百", "USD thousand", "x1000"])
def test_a_cell_that_states_a_scale_too_leaves_the_amount_open(client, make_case, cell):
    """人民币万元 is no currency alone: counted, 1.00 would be a ten thousandth of what moved."""
    case_id = make_case(f"scale {cell}")
    _import(client, case_id, "a.csv", _csv(HEAD, _rows(cell, cell)))
    assert not _flows(client, case_id)


def test_two_named_currencies_that_differ_still_wait(client, make_case):
    case_id = make_case("two named")
    rows = [[*row, "美元"] for row in _rows("人民币")]
    view, _ = _import(client, case_id, "a.csv", _csv([*HEAD, "交易币种"], rows))
    assert not _flows(client, case_id)


def test_the_pages_show_an_open_currency_apart(client, make_case):
    """No total adds it to a known currency, and the pages that read the account open."""
    case_id = make_case("open pages")
    _import(client, case_id, "a.csv", _csv(HEAD, _rows("美元", "01", "01")))
    profile = client.get(f"/api/accounts/{OWN}/profile", params={"case_id": case_id})
    assert profile.status_code == 200, profile.text
    assert sorted((item["currency"] or "", item["amount"]) for item in profile.json()["in_totals"]) == [
        ("01", "5.00"), ("USD", "1.00")]
    for path in ("/api/graph", "/api/account-registry"):
        assert client.get(path, params={"case_id": case_id, "with_activity": True}).status_code == 200


def test_every_carrier_counts_it_alike(client, make_case):
    import csv
    import io
    text = io.StringIO()
    csv.writer(text).writerows([HEAD, *_rows("01", "01")])
    results = carried(client, make_case, "open.csv", text.getvalue().encode())
    assert all([flow[2] for flow in result[4]] == ["1.00", "2.00"] for result in results.values()), results


@pytest.mark.parametrize("title", ["信用卡账单明细", ""])
@pytest.mark.parametrize("flag", ["进", "出"])
def test_an_unread_currency_reads_the_balances_as_a_known_one_does(client, make_case, title, flag):
    """One flag on every row and a minus: the balances settle the way, whatever the currency cell says."""
    def read(code):
        balance, rows = 90000, []
        for day, (amount, move) in enumerate([(300, -300), (-130, -130), (44, 44), (11, 11), (25, 25)], 1):
            balance += move
            rows.append([f"2030-04-{day:02d} 10:00:00", OWN, PEER, flag, f"{amount}.00", f"{balance}.00", code, "转账"])
        case_id = make_case(f"signed {code} {flag} {title}")
        _import(client, case_id, "a.csv", (f"{title}\n" if title else "").encode() + _csv(HEAD, rows))
        return sorted((row["amount"], row["payer_account"], row["payee_account"]) for row in _flows(client, case_id)
                      if not row["amount"].startswith("-"))  # 出 beside a minus waits in a plain ledger, whatever the currency
    known = read("USD")
    assert len(known) == (5 if title or flag == "进" else 4) and read("XYZ") == known


def test_an_unread_currency_between_yuan_rows_proves_nothing_by_itself(client, make_case):
    """One balance runs through both currencies: the unread rows alone would close by chance."""
    moves = [(5000, "CNY"), (-300, "外币"), (700, "CNY"), (800, "CNY"), (-750, "外币"), (-120, "外币"), (400, "CNY"), (-90, "外币")]
    balance, rows = 20000, []
    for day, (move, code) in enumerate(moves, 1):
        balance += move
        rows.append([f"2030-04-{day:02d} 10:00:00", OWN, PEER, "进" if move > 0 else "出", f"{move}.00", f"{balance}.00", code, "转账"])
    case_id = make_case("open mixed")
    _import(client, case_id, "a.csv", _csv(HEAD, rows))
    read = sorted((row["amount"], row["payer_account"] == OWN, row["currency"]) for row in _flows(client, case_id))
    assert read == sorted((f"{abs(move)}.00", move < 0, code) for move, code in moves)
