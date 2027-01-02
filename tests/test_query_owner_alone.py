"""The query account is the own one whatever the counterparty column is called (F85). Synthetic."""
import io

import pytest

from app import db, table_import
from test_automatic_table_import import preview
from test_identity_complement import BANK_QUERY_HEAD, ENTERPRISE, _bank_query_row, enterprise_row, lines
from test_folder_evidence import complete

OWN, CARD = "6222000099990001", "6222000099990088"


def account(i):
    return f"62220000{i % 6:08d}"


def feedback(kind, name, *, peer=account, own=lambda i: OWN, extra=None, rows=8, shop=lambda i: ""):
    head = list(BANK_QUERY_HEAD if kind == "branch" else ENTERPRISE)
    known = "交易对方账号" if kind == "branch" else "交易对方账卡号"
    query = "查询账号" if kind == "branch" else "查询帐号"
    out, balance = [], 1000
    for i in range(rows):
        flag, amount = ("贷", 100) if i % 2 == 0 else ("借", 20)
        balance += amount if flag == "贷" else -amount
        row = (_bank_query_row if kind == "branch" else enterprise_row)(i % 9 + 1, flag, f"{amount}.00", f"{balance}.00")
        for column, value in ((query, own(i)), ("查询卡号", CARD), (known, peer(i)), ("交易对方名称", f"合成乙{i % 6}"),
                              ("交易流水号", f"SYN-{i}"), ("商户名称", shop(i))):
            row[head.index(column)] = value
        out.append(row + ([extra[1](i)] if extra else []))
    head[head.index(known)] = name
    if kind == "branch":
        # Its separate card column would still name the other party.
        place = head.index("交易对方卡号")
        head, out = [n for i, n in enumerate(head) if i != place], [[v for i, v in enumerate(r) if i != place] for r in out]
    return lines(head + ([extra[0]] if extra else []), *out)


def book(client, make_case, content):
    case = make_case()
    view = preview(client, case, content)
    return case, view


@pytest.mark.parametrize("kind", ["template", "branch"])
@pytest.mark.parametrize("name", ["列七", "标识", "对方编码", "往来标识"])
def test_an_unknown_counterparty_heading_leaves_the_owner_known(client, make_case, kind, name):
    raw = feedback(kind, name)
    # v27 could use the values beside a party word. F84 and the expanded
    # headings in v28 leave a code or identifier open unless it names an account.
    old = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=27, _source_name="synthetic.csv",
                             _auto_event_profile=True, _ordinary_source_posting=True, _amount_sign=True)
    inferred = name in ("对方编码", "往来标识")
    assert old["mapping"].get("counter_account") == (name if inferred else None)
    assert [item["basis"] for item in old["mapping_evidence"] if item["field"] == "counter_account"] == (
        ["party_word_and_values"] if inferred else [])
    assert len(old["rows"]) == 8
    assert [row["payer_account" if i % 2 == 0 else "payee_account"] for i, row in enumerate(old["rows"])] == [
        account(i) if inferred else "" for i in range(8)]

    case, view = book(client, make_case, raw)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 8}, view["table_summary"]["reason_counts"]
    assert view["mapping"]["self_account"] == ("查询账号" if kind == "branch" else "查询帐号")
    assert "counter_account" not in view["mapping"]
    assert not any(item["field"] == "counter_account" for item in view["table_summary"]["mapping_evidence"])
    job = complete(client, case, view, ready=True, timeout=60)
    assert job["result"]["ok"] == 8
    rows = db.q_raw("select payer_account a, payee_account b, self_account own, amount, currency from flows "
                    "where case_id=? order by trade_time", [case])
    assert len(rows) == 8 and sum(row["amount"] for row in rows) == 480
    assert all(OWN in (row["a"], row["b"]) for row in rows)
    assert all((row["b"] if row["amount"] == 100 else row["a"]) == OWN for row in rows)
    assert [(row["a"], row["b"], row["own"], row["amount"], row["currency"]) for row in rows] == [
        ("", OWN, OWN, 100, "CNY"), (OWN, "", OWN, 20, "CNY")] * 4
    base = f"/api/v1/cases/{case}"
    assert client.get(base + f"/sources/{view['import_id']}/file").content == raw
    assert client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": case}).status_code == 200
    assert client.get(base + "/flows").json()["total"] == 0


@pytest.mark.parametrize("kind", ["template", "branch"])
def test_an_explicit_counterparty_account_keeps_its_side(client, make_case, kind):
    case, view = book(client, make_case, feedback(kind, "对方账号"))
    assert view["mapping"]["counter_account"] == "对方账号"
    assert [item["basis"] for item in view["table_summary"]["mapping_evidence"]
            if item["field"] == "counter_account"] == ["exact_header_alias"]
    assert complete(client, case, view, ready=True, timeout=60)["result"]["ok"] == 8
    rows = db.q_raw("select payer_account a, payee_account b, self_account own, amount, currency from flows "
                    "where case_id=? order by trade_time", [case])
    assert [(r["a"], r["b"], r["own"], r["amount"], r["currency"]) for r in rows] == [
        (account(i), OWN, OWN, 100, "CNY") if i % 2 == 0 else (OWN, account(i), OWN, 20, "CNY") for i in range(8)]


# The heading alone says whose account a column holds (F84, user ruling of 2026-12-24): no value of a column whose
# heading nobody knows, and no further column, takes the owner back or keeps a row out. That column names no party.

def booked(client, make_case, content, rows=8):
    case, view = book(client, make_case, content)
    assert view["table_summary"]["accepted"] == rows and not view["mapping"].get("counter_account")
    assert complete(client, case, view, ready=bool(view.get("ready_evidence")), timeout=60)["stage"] == "done"
    flows = db.q_raw("select payer_account a, payee_account b, self_account own, amount from flows where case_id=? order by trade_time, id", [case])
    assert all((row["b"], row["a"]) == (row["own"], "") if row["amount"] >= 100 else (row["a"], row["b"]) == (row["own"], "")
               for row in flows)
    return view, [row["own"] for row in flows]


@pytest.mark.parametrize("peer, own", [
    (lambda i: OWN, lambda i: OWN),
    (lambda i: [OWN, account(1)][i % 2], lambda i: [account(1), OWN][i % 2])], ids=["same", "trading places"])
def test_a_query_account_repeated_or_swapped_is_the_own_one_still(client, make_case, peer, own):
    _view, owners = booked(client, make_case, feedback("template", "列七", peer=peer, own=own))
    assert sorted(owners) == sorted(own(i) for i in range(8))


@pytest.mark.parametrize("extra, owner", [(("支付账号", account), "支付账号"), (("账号", account), "查询帐号"), (("用户号", account), None)])
def test_another_account_beside_it(client, make_case, extra, owner):
    """The query account goes before a bare 账号 (_IDENTITY_TIERS); a payment account before both."""
    raw = feedback("template", "列七", extra=extra)
    _case, view = book(client, make_case, raw)
    if extra[0] == "支付账号":
        from app import table_structure_reading

        # One balance runs through six different numbers in eight rows. Keep
        # v27's choice, but require the ownership question now (2026-12-29).
        old = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=27, _source_name="synthetic.csv",
                                 _auto_event_profile=True, _ordinary_source_posting=True, _amount_sign=True)
        assert old["mapping"].get("self_account") == owner
        assert [row["self_account"] for row in old["rows"]] == [account(i) for i in range(8)]
        assert "self_account" not in view["mapping"] and "self_card" not in view["mapping"]
        assert view["preview"] == [] and view["table_summary"]["reason_counts"] == {"unknown_table": 8}
        [pending] = view["table_summary"]["documents"][0]["pending_mapping"]
        assert (pending["field"], pending["reason"]) == ("self_account", table_structure_reading.ONE_BOOK_ACROSS)
        assert pending["cells"] == [{"row": i + 2, "column": 37, "value": account(i)} for i in range(3)]

        # With a single wallet the query card is only the linked card.
        wallet = feedback("template", "列七", extra=("支付账号", lambda i: "SYN-WALLET"))
        view = preview(client, make_case("Synthetic fixed wallet"), wallet)
        assert "self_card" not in view["mapping"]
        assert view["table_summary"]["reason_counts"] == {"transaction_valid": 8}
        assert [row["self_account"] for row in view["preview"]] == ["SYN-WALLET"] * 8
    assert view["mapping"].get("self_account") == owner


def test_a_row_of_a_merchant_counts_like_the_others(client, make_case):
    booked(client, make_case, feedback("template", "列七", shop=lambda i: "合成商户" if i == 3 else ""))


def test_a_payment_statement_with_an_unknown_counterparty_counts(client, make_case):
    head = ["查询账号", "交易时间", "交易金额", "收付标志", "列七", "商户名称", "交易状态"]
    row = [OWN, "2025-01-03 10:12:13", "100.10", "收", account(1), "合成商户", "成功"]
    assert booked(client, make_case, lines(head, row), rows=1)[1] == [OWN]


@pytest.mark.parametrize("write", [
    lambda text: f"{text[:4]} {text[4:8]} {text[8:12]} {text[12:]}", lambda text: f"{text}-01", lambda text: f"{text[:6]}******{text[12:]}"],
    ids=["spaced", "sub-account", "masked"])
def test_one_account_under_both_headings_however_written(client, make_case, write):
    """The query account in one row stands under the unknown heading in another."""
    _view, owners = booked(client, make_case, feedback(
        "template", "列七", peer=lambda i: write(OWN) if i == 5 else account(i), own=lambda i: account(3) if i == 5 else OWN))
    assert owners.count(OWN) == 7 and account(3) in owners
