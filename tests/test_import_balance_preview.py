"""Synthetic transactions with independently specified post-balances, exercised via v1."""
from decimal import Decimal
import json

import pytest

from test_import_balance_rule import OPEN_BALANCE, complete, evidence, frozen, ledger, preview


def statement(header, rows, reverse):
    return "\n".join([header, *(reversed(rows) if reverse else rows), ""]).encode()


def postings(*, second=-10):
    return [10, second, 5, *(n if n % 2 else -n for n in range(6, 25))]


def read_back(client, case, view, moves, *, start, blank=None):
    assert view["automatic"]
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == len(moves)
    base = f"/api/v1/cases/{case}"
    flows = client.get(base + "/flows?granularity=observations").raise_for_status().json()["items"]
    assert len(flows) == len(moves)
    expected = []
    balance = start
    for i, move in enumerate(moves):
        balance += move
        expected.append((f"10:{i:02}:00", f"{abs(move):.2f}", None if i == blank else f"{balance:.2f}",
                         move < 0, move > 0))
    assert sorted((row["trade_time"][-8:], row["amount"], row["balance"],
                   row["payer_account"] == "SYN-A", row["payee_account"] == "SYN-A") for row in flows) == expected


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("wrong", [False, True])
def test_flag_must_explain_the_whole_gap(client, make_case, reverse, wrong):
    # Between 1010 and 1005 the two postings are -10 and +5, never -10 and -5.
    case, lines, balance = make_case(), [], 1000
    for i, move in enumerate(postings()):
        balance += move
        flag = "付" if move < 0 or (wrong and i == 2) else "收"
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(move)},{flag},SYN-A,SYN-X,{'' if i == 1 else balance}")
    view = preview(client, case, statement("交易时间,交易金额,自定义码,账号,对方,余额", lines, reverse))
    assert frozen(view) == ([] if wrong else [("direction", 3, "rule_verified", "rule")])
    if not wrong:
        read_back(client, case, view, postings(), start=1000, blank=1)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("error", [0, 3])
def test_gap_belongs_to_the_next_posted_balance(client, make_case, reverse, error):
    # The balance after -3, +5 must be 1012. All subsequent links close even in the bad file.
    case, lines, balance = make_case(), [], 1000
    moves = postings(second=-3)
    for i, move in enumerate(moves):
        balance += move
        value = "" if i == 1 else balance + (error if i >= 2 else 0)
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(move)},{'收' if move > 0 else '付'},SYN-A,SYN-X,{value}")
    view = preview(client, case, statement(OPEN_BALANCE, lines, reverse))
    assert evidence(view, "balance") == ([] if error else [(6, "rule_verified")])
    assert frozen(view) == ([] if error else [("balance", 6, "rule_verified", "rule")])
    if not error:
        url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
        decisions = client.get(url, params={"revision": view["ready_evidence"]["revision"]}).raise_for_status().json()
        [decision] = [item for item in decisions["decisions"] if item["status"] == "frozen"]
        proof = decision["proof"]
        assert (proof["version"], proof["order"], proof["rows"], proof["steps"]) == (
            "import-balance-proof-v2", "reverse" if reverse else "forward", 22, 20)
        read_back(client, case, view, moves, start=1000, blank=1)


@pytest.mark.parametrize("heading", ["可用余额", "对方余额", "授信余额"])
def test_other_balance_cannot_win_when_the_book_does_not_close(client, make_case, heading):
    raw = ledger(f"交易时间,交易金额,收付标志,账号,对方,{heading},本次余额",
                 extra=lambda n, amount, side, balance: [str(balance + Decimal(n + 1))])
    view = preview(client, make_case(), raw)
    assert not evidence(view, "balance") and not frozen(view)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("factor", [1, 100])
def test_amount_in_fen_must_close_in_yuan(client, make_case, reverse, factor):
    case, lines, balance = make_case(), [], 10000
    for i, move in enumerate(postings()):
        balance += factor * move
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(move)*100},{'收' if move > 0 else '付'},SYN-A,SYN-X,{balance}")
    view = preview(client, case, statement(OPEN_BALANCE.replace("交易金额", "交易金额(分)"), lines, reverse))
    assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if factor == 1 else [])
    if factor == 1:
        read_back(client, case, view, postings(), start=10000)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("source", ["amount", "balance", "preamble"])
def test_scoped_units_follow_the_actual_transaction_reading(client, make_case, reverse, source):
    # Alternating yuan/fen in one column. At 10:02 the movement is 5 yuan, not 500.
    lines, balance, case = [], 10000, make_case()
    field = {"amount": ",交易金额单位", "balance": ",余额单位", "preamble": ""}[source]
    for i, move in enumerate(postings()):
        balance += move
        factor = 100 if i % 2 == 0 or source == "preamble" else 1
        amount = abs(move) * (factor if source != "balance" else 1)
        value = balance * (factor if source == "balance" else 1)
        unit = (",分" if factor == 100 else ",元") if field else ""
        lines.append(f"2026-01-01 10:{i:02}:00,{amount},{'收' if move > 0 else '付'},SYN-A,SYN-X,{value}{unit}")
    start = "本表交易金额单位为分\n" if source == "preamble" else ""
    view = preview(client, case, statement(start + OPEN_BALANCE + field, lines, reverse))
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]
    read_back(client, case, view, postings(), start=10000)


@pytest.mark.parametrize("column", ["本方账号", "币种", "卡号"])
@pytest.mark.parametrize("separate", [False, True])
def test_interleaved_ledgers_must_close_by_the_actual_owner_and_currency(client, make_case, column, separate):
    # One popular fallback account cannot join two primary books. A card alone can key a book.
    if column == "本方账号":
        header = OPEN_BALANCE.replace("账号", "本方账号") + ",账号"
        streams = [("SYN-1", "SYN-9"), ("SYN-2", "SYN-9")]
    elif column == "币种":
        header = OPEN_BALANCE + ",币种"
        streams = [("SYN-1", "CNY"), ("SYN-1", "USD")]
    else:
        header = OPEN_BALANCE.replace("账号", "卡号") + ",币种"
        streams = [("SYN-1", "CNY"), ("SYN-2", "CNY")]
    lines, totals = [], [1000, 5000]
    for i, move in enumerate(postings()):
        for j, (owner, suffix) in enumerate(streams):
            key = j if separate else 0
            totals[key] += move
            lines.append(f"2026-01-01 10:{i:02}:0{j},{abs(move)},{'收' if move > 0 else '付'},"
                         f"{owner},SYN-X,{totals[key]},{suffix}")
    case = make_case()
    view = preview(client, case, statement(header, lines, False))
    assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if separate else [])
    if separate:
        assert complete(client, case, view, ready=True)["result"]["ok"] == len(lines)
        flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
        assert {(row["payee_account"], row["currency"], row["balance"]) for row in flows
                if row["trade_time"][-8:-3] == "10:02"} == {
            ("SYN-1", "CNY", "1005.00"),
            ("SYN-1" if column == "币种" else "SYN-2", "USD" if column == "币种" else "CNY", "5005.00")}


@pytest.mark.parametrize("split", [False, True])
def test_currency_aliases_and_defaults_share_one_book(client, make_case, split):
    lines, totals = [], [1000, 5000]
    for i, move in enumerate(postings() * 2):
        value = ("CNY", "", "人民币", "￥")[i % 4]
        key = int(split and i % 2)
        totals[key] += move
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(move)},{'收' if move > 0 else '付'},SYN-A,SYN-X,{totals[key]},{value}")
    view = preview(client, make_case(), statement(OPEN_BALANCE + ",币种", lines, False))
    assert frozen(view) == ([] if split else [("balance", 6, "rule_verified", "rule")])


@pytest.mark.parametrize("heading", ["交易前余额", "可用余额", "授信余额", "对手方余额", "对方余额", "冻结余额"])
def test_non_book_copy_does_not_displace_a_valid_book(client, make_case, heading):
    raw = ledger(OPEN_BALANCE + "," + heading, extra=lambda n, a, side, b: [str(b)])
    view = preview(client, make_case(), raw)
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]


def test_equal_flags_compete_even_if_they_differ_only_inside_a_gap(client, make_case):
    # At 10:01 and 10:02 either ordering of +7 and -7 fits. Neither flag column wins.
    lines, balance = [], 1000
    for i, move in enumerate([10, 7, -7, *postings()]):
        balance += move
        flag = "收" if move > 0 else "付"
        rival = "付" if i == 1 else "收" if i == 2 else flag
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(move)},{flag},SYN-A,SYN-X,{'' if i == 1 else balance},{rival}")
    view = preview(client, make_case(), statement("交易时间,交易金额,标记,账号,对方,余额,另一标记", lines, True))
    assert not frozen(view) and not evidence(view, "direction")


def test_v1_proof_cannot_freeze_a_new_mapping(client, make_case, monkeypatch):
    from app import db
    from app.services import imports
    from app.services.decisions import import_queue
    from test_import_column_decision import repreview

    # Leave the rule staged between its preview and the ordinary repreview entry.
    case = make_case()
    with monkeypatch.context() as patch:
        patch.setattr(import_queue, "apply_rules", lambda cid, key, value: value)
        view = preview(client, case, ledger(OPEN_BALANCE))
    with monkeypatch.context() as patch:
        patch.setattr(imports, "repreview", lambda *args: view)
        import_queue.apply_rules(case, view["import_id"], view)
    [item] = db.q_raw("select position, decision_json from import_column_decisions where import_id=?",
                      [view["import_id"]])
    decision = json.loads(item["decision_json"])
    assert decision["proof"]["version"] == "import-balance-proof-v2"
    decision["proof"]["version"] = "import-balance-proof-v1"
    db.x("update import_column_decisions set decision_json=? where import_id=? and position=?",
         [json.dumps(decision), view["import_id"], item["position"]])
    refused = repreview(client, case, view, column_decisions=[{"receipt_id": item["position"]}])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"
    assert not frozen(view)


@pytest.mark.parametrize("reverse", [False, True])
def test_a_gap_is_not_evidence_of_a_second_direction(client, make_case, reverse):
    # A first balance and the net change over the gap say nothing about a single debit.
    lines, balance = [], 1000
    for i, move in enumerate([-10, 8, -4, *range(5, 26)]):
        balance += move
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(move)},{'收' if move > 0 else '付'},SYN-A,SYN-X,"
                     f"{'' if i == 1 else balance}")
    view = preview(client, make_case(), statement("交易时间,交易金额,标记,账号,对方,余额", lines, reverse))
    assert not frozen(view) and not evidence(view, "direction")


@pytest.mark.parametrize(("heading", "extra"), [
    ("账户币种", "USD"), ("交易状态", "失败"), ("交易金额单位", "不明"), ("交易币种", "不明")])
def test_a_numerical_match_cannot_override_a_withheld_row(client, make_case, heading, extra):
    normal = "元" if heading == "交易金额单位" else "成功" if heading == "交易状态" else "CNY"
    raw = ledger(OPEN_BALANCE + "," + heading, extra=lambda i, *args: [extra if i == 21 else normal])
    view = preview(client, make_case(), raw)
    assert view["table_summary"]["accepted"] < 24
    assert not frozen(view) and not evidence(view, "balance")


def test_withdraw_only_the_proved_import_and_leave_another_book_intact(client, make_case):
    case = make_case()
    for account in ("SYN-1", "SYN-2"):
        view = preview(client, case, ledger(OPEN_BALANCE, account=account, reverse=True))
        job = complete(client, case, view, ready=True)
        [decision] = job["result"]["model_mapping"]
        assert (decision["basis"], decision["field"], decision["decided_by"]) == ("rule_verified", "balance", "rule")
    client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": case}).raise_for_status()
    flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
    assert len(flows) == 24 and all("SYN-1" in (row["payer_account"], row["payee_account"]) for row in flows)


def test_owner_stated_above_the_header_still_keys_the_book(client, make_case):
    raw = ledger(OPEN_BALANCE).decode().replace(",账号,", ",").replace(",SYN-A,", ",")
    case = make_case()
    view = preview(client, case, ("账号：0000222233334444\n" + raw).encode())
    assert frozen(view) == [("balance", 5, "rule_verified", "rule")]
    assert complete(client, case, view, ready=True)["result"]["ok"] == 24
    flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
    assert all("0000222233334444" in (row["payer_account"], row["payee_account"]) for row in flows)


def test_large_named_book_is_still_a_rival(client, make_case):
    lines, balance = [], 20000000
    for i, move in enumerate(postings()):
        balance += move
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(move)},{'收' if move > 0 else '付'},SYN-A,SYN-X,"
                     f"{balance}.00,{balance - 1000000}")
    view = preview(client, make_case(), statement(OPEN_BALANCE + ",本笔余额", lines, False))
    assert not frozen(view) and not evidence(view, "balance")


@pytest.mark.parametrize("factor", [1, 100])
def test_a_decided_balance_in_fen_checks_the_open_direction(client, make_case, factor):
    case, lines, balance = make_case(), [], 10000
    for i, move in enumerate(postings()):
        balance += move * factor
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(move)},{'收' if move > 0 else '付'},SYN-A,SYN-X,{balance}")
    view = preview(client, case, statement("交易时间,交易金额,标记,账号,对方,余额(分)", lines, True))
    assert frozen(view) == ([("direction", 3, "rule_verified", "rule")] if factor == 100 else [])
    if factor == 100:
        read_back(client, case, view, postings(), start=100)


@pytest.mark.parametrize("extra_cent", [0, 1])
def test_a_zero_posting_does_not_hide_a_balance_change(client, make_case, extra_cent):
    lines, balance = [], 100000
    for i, move in enumerate([*postings(), 0, -25]):
        balance += 100 * move + (extra_cent if not move else 0)
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(move)},{'付' if move < 0 else '收'},SYN-A,SYN-X,"
                     f"{balance // 100}.{balance % 100:02}")
    view = preview(client, make_case(), statement(OPEN_BALANCE, lines, True))
    assert frozen(view) == ([] if extra_cent else [("balance", 6, "rule_verified", "rule")])
    assert view["table_summary"]["non_monetary"] == 1


@pytest.mark.parametrize("error", [0, 1])
def test_an_explicit_scaled_rival_cannot_be_silently_excluded(client, make_case, error):
    raw = ledger(OPEN_BALANCE + ",本笔余额(分)",
                 extra=lambda i, a, side, b: [str(int(b * 100) + (error if i == 21 else 0))])
    view = preview(client, make_case(), raw)
    assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if error else [])
