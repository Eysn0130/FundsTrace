"""The query account is the own one whatever the counterparty column is called (F85). Synthetic."""
import pytest

from app import db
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
    case, view = book(client, make_case, feedback(kind, name))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 8}, view["table_summary"]["reason_counts"]
    assert view["mapping"].get("counter_account") == (name if name in ("对方编码", "往来标识") else None)
    assert complete(client, case, view, ready=True, timeout=60)["result"]["ok"] == 8
    rows = db.q_raw("select payer_account a, payee_account b, amount from flows where case_id=? order by amount", [case])
    assert len(rows) == 8 and sum(row["amount"] for row in rows) == 480
    assert all(OWN in (row["a"], row["b"]) for row in rows)
    assert all((row["b"] if row["amount"] == 100 else row["a"]) == OWN for row in rows)


@pytest.mark.parametrize("peer, own", [
    (lambda i: OWN, lambda i: OWN),
    (lambda i: [OWN, account(1)][i % 2], lambda i: [account(1), OWN][i % 2])], ids=["same", "trading places"])
def test_a_query_account_repeated_or_swapped_names_no_owner(client, make_case, peer, own):
    _case, view = book(client, make_case, feedback("template", "列七", peer=peer, own=own))
    assert view["table_summary"]["accepted"] == 0


@pytest.mark.parametrize("extra, owner", [(("支付账号", account), "支付账号"), (("账号", account), "账号"), (("用户号", account), None)])
def test_another_account_beside_it_keeps_the_former_reading(client, make_case, extra, owner):
    _case, view = book(client, make_case, feedback("template", "列七", extra=extra))
    assert view["mapping"].get("self_account") == owner


def test_a_row_of_a_merchant_is_not_filled_from_the_query_account(client, make_case):
    _case, view = book(client, make_case, feedback("template", "列七", shop=lambda i: "合成商户" if i == 3 else ""))
    assert view["table_summary"]["accepted"] == 7


def test_a_payment_statement_with_an_unknown_counterparty_keeps_its_guard(client, make_case):
    head = ["查询账号", "交易时间", "交易金额", "收付标志", "列七", "商户名称", "交易状态"]
    row = [OWN, "2025-01-03 10:12:13", "100.10", "收", account(1), "合成商户", "成功"]
    _case, view = book(client, make_case, lines(head, row))
    assert view["table_summary"]["accepted"] == 0


@pytest.mark.parametrize("write", [
    lambda text: f"{text[:4]} {text[4:8]} {text[8:12]} {text[12:]}", lambda text: f"{text}-01", lambda text: f"{text[:6]}******{text[12:]}"],
    ids=["spaced", "sub-account", "masked"])
def test_one_account_on_both_sides_however_written_names_no_owner(client, make_case, write):
    """The query account in one row stands under the unknown heading in another."""
    _case, view = book(client, make_case, feedback(
        "template", "列七", peer=lambda i: write(OWN) if i == 5 else account(i), own=lambda i: account(3) if i == 5 else OWN))
    assert view["table_summary"]["accepted"] == 0
