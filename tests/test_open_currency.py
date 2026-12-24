"""A currency written so that nobody can read it keeps no payment out (ruling of 2026-12-24): the row counts, its
currency stays open, and one question is put for each writing of a table. 01 and 001 are the yuan's where nothing
denies it (tests/test_exported_codes.py)."""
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


@pytest.mark.parametrize("code", ["02", "XYZ", "本外币"])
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
    view, _ = _import(client, case_id, "a.csv", _csv(HEAD, _rows("美元", "03", "", "02", "03")))
    assert sorted((row["amount"], row["currency"] or "") for row in _flows(client, case_id)) == [
        ("1.00", "USD"), ("2.00", "03"), ("3.00", "CNY"), ("4.00", "02"), ("5.00", "03")]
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
    _import(client, case_id, "a.csv", _csv(HEAD, _rows("美元", "02", "02")))
    profile = client.get(f"/api/accounts/{OWN}/profile", params={"case_id": case_id})
    assert profile.status_code == 200, profile.text
    assert sorted((item["currency"] or "", item["amount"]) for item in profile.json()["in_totals"]) == [
        ("02", "5.00"), ("USD", "1.00")]
    for path in ("/api/graph", "/api/account-registry"):
        assert client.get(path, params={"case_id": case_id, "with_activity": True}).status_code == 200


def test_every_carrier_counts_it_alike(client, make_case):
    import csv
    import io
    text = io.StringIO()
    csv.writer(text).writerows([HEAD, *_rows("02", "02")])
    results = carried(client, make_case, "open.csv", text.getvalue().encode())
    assert all([flow[2] for flow in result[4]] == ["1.00", "2.00"] for result in results.values()), results
