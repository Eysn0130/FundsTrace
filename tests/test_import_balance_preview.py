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
            "import-balance-proof-v8", "reverse" if reverse else "forward", 22, 20)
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


@pytest.mark.parametrize("heading", ["交易前余额", "可用余额", "授信余额", "对手方余额", "对方余额", "冻结余额",
                                     "积分余额", "日终余额", "收款账户余额"])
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


@pytest.mark.parametrize("version", ["import-balance-proof-v1", "import-balance-proof-v2", "import-balance-proof-v3",
                                     "import-balance-proof-v4", "import-balance-proof-v5", "import-balance-proof-v6",
                                     "import-balance-proof-v7"])
def test_old_proof_cannot_freeze_a_new_mapping(client, make_case, monkeypatch, version):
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
    assert decision["proof"]["version"] == "import-balance-proof-v8"
    decision["proof"]["version"] = version
    db.x("update import_column_decisions set decision_json=? where import_id=? and position=?",
         [json.dumps(decision), view["import_id"], item["position"]])
    refused = repreview(client, case, view, column_decisions=[{"receipt_id": item["position"]}])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"
    assert not frozen(view)


@pytest.mark.parametrize("version", ["import-balance-proof-v2", "import-balance-proof-v3",
                                     "import-balance-proof-v4", "import-balance-proof-v5", "import-balance-proof-v6",
                                     "import-balance-proof-v7"])
def test_frozen_rule_needs_a_fresh_proof_before_commit(client, make_case, monkeypatch, version):
    from app import import_balance_proof
    from test_rule_column_upgrade import _request, _stored
    from test_signed_amount_direction import _observations

    case = make_case()
    with monkeypatch.context() as previous:
        previous.setattr(import_balance_proof, "POLICY", version)
        view = preview(client, case, ledger(OPEN_BALANCE))
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]
    task = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    refused = client.post(task + "/commit", json=_request(view))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "preview_changed"
    assert not _observations(client, case)
    fresh = client.post(task + "/preview", json=_request(view)).raise_for_status().json()
    proof = _stored(fresh)["_column_decision_v1"]
    [old], [new] = proof["superseded"], proof["decisions"]
    assert old["decision"]["proof"]["version"] == version
    assert new["decision"]["proof"]["version"] == "import-balance-proof-v8"
    assert fresh["ready_evidence"]["revision"] != view["ready_evidence"]["revision"]
    assert complete(client, case, fresh, ready=True)["result"]["ok"] == 24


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


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("cards", ["交易卡号", "本方卡号"])
def test_interleaved_cards_cannot_certify_a_pooled_flag(client, make_case, cards, reverse):
    # Reading these as one book would debit A 50 and credit B 25. On the
    # separate cards, 1000 -> 1050 and 1100 -> 1075 prove the opposite.
    header = f"交易时间,交易金额,标记,本方账号,对方账号,本次余额,{cards}"
    entries = [("A", 10, 1000), ("B", 100, 1100), ("A", -50, 1050), ("B", 25, 1075)]
    for change in postings():
        entries.append(("B", change, entries[-1][2] + change))
    lines = [f"2026-01-01 10:{i:02}:00,{abs(d)},{'收' if d > 0 else '付'},SYN-A,SYN-X,{b},SYN-CARD-{card}"
             for i, (card, d, b) in enumerate(entries)]
    view = preview(client, make_case(), statement(header, lines, reverse))
    assert not frozen(view)
    assert not evidence(view, "direction") and not evidence(view, "balance")


@pytest.mark.parametrize("second", ["SYN-CARD-B", "", "****"])
def test_a_missing_card_is_not_an_independent_book(client, make_case, second):
    header = "交易时间,交易金额,收付标志,本方账号,对方账号,本次余额,本方卡号"
    lines, totals = [], [1000, 5000]
    for i, move in enumerate(postings()):
        for j, card in enumerate(("SYN-CARD-A", second)):
            totals[j] += move
            lines.append(f"2026-01-01 10:{i:02}:0{j},{abs(move)},{'收' if move > 0 else '付'},"
                         f"SYN-A,SYN-X,{totals[j]},{card}")
    view = preview(client, make_case(), statement(header, lines, False))
    assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if second == "SYN-CARD-B" else [])


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("count", [1, 2])
@pytest.mark.parametrize("flag", ["收付标志", "标记"])
def test_card_balances_survive_commit_and_cold_open(client, make_case, database, reverse, count, flag):
    check_card_book(client, make_case(), database, reverse, count, "本次余额" if count == 1 else "本笔余额", flag=flag)


def check_card_book(client, case, database, reverse, count, heading, scale=1, flag="收付标志"):
    from test_cross_source_support import cold_reopen
    from test_signed_amount_direction import _observations

    header = f"交易时间,交易金额,{flag},本方账号,对方账号,{heading},交易卡号"
    if count == 2:
        header += ",本次余额"
    lines, expected = [], {}
    totals = [1000, 5000]
    for i, move in enumerate(postings() * count):
        card = i % count
        totals[card] += move
        stamp = f"2026-01-01 10:{i:02}:00"
        expected[stamp] = (f"{totals[card]}.00", f"{abs(move)}.00", move > 0)
        lines.append(f"{stamp},{abs(move)},{'收' if move > 0 else '付'},SYN-A,SYN-X,{totals[card] * scale},SYN-CARD-{card}"
                     + (f",{sum(totals)}" if count == 2 else ""))
    raw = statement(header, lines, reverse)
    view = preview(client, case, raw)
    chosen = [("balance", 6, "rule_verified", "rule")]
    if flag == "标记":
        chosen.append(("direction", 3, "rule_verified", "rule"))
    assert frozen(view) == chosen
    assert view["automatic"]
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == len(expected)
    cold_reopen(database)
    flows = _observations(client, case)
    assert len(flows) == len(expected)
    assert {row["trade_time"]: (row["balance"], row["amount"], row["payee_account"] == "SYN-A")
            for row in flows} == expected
    assert client.get(f"/api/v1/cases/{case}/sources/{view['import_id']}/file").raise_for_status().content == raw
    client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": case}).raise_for_status()
    assert not _observations(client, case)


@pytest.mark.parametrize("heading", ["日终余额", "积分余额", "收款账户余额", "交易余额（对户）", "核对值"])
def test_a_numerical_match_alone_is_not_a_posting_balance(client, make_case, heading):
    from test_signed_amount_direction import _observations

    raw = ledger(OPEN_BALANCE.replace("本次余额", heading) + ",本次余额",
                 extra=lambda n, amount, side, b: [str(b + n + 1)])
    case = make_case()
    view = preview(client, case, raw)
    assert not frozen(view)
    if heading != "交易余额（对户）":
        assert not evidence(view, "balance")
    # The ordinary alias reader can recognise 交易余额 with an unreadable unit.
    # No such cell may supply a posted balance or a rule decision.
    assert complete(client, case, view, ready=True)["result"]["ok"] == 24
    flows = _observations(client, case)
    assert len(flows) == 24 and all(row["balance"] is None for row in flows)


@pytest.mark.parametrize("contradiction", [False, True])
def test_even_the_first_row_must_agree_with_its_own_book_balances(client, make_case, contradiction):
    # No preceding link can detect a contrary direction on the first posting.
    def before(i, amount, side, balance):
        movement = amount if side == "收" else -amount
        return [str(balance + movement if i == 0 and contradiction else balance - movement)]

    content = ledger(OPEN_BALANCE + ",交易前账面余额", extra=before)
    view = preview(client, make_case(), content)
    assert frozen(view) == ([] if contradiction else [("balance", 6, "rule_verified", "rule")])


@pytest.mark.parametrize("heading,scale,gap", [
    ("账后结余", 1, None), ("账后结余(分)", 100, None), ("核对值", 1, None), ("核对值(分)", 100, None),
    ("账后结余", 1, 3)])
def test_a_parallel_book_cannot_disappear_because_its_cells_are_large_integers(client, make_case, heading, scale, gap):
    lines, balance = [], 20000000
    for i, move in enumerate(postings()):
        balance += move
        lines.append(f"2026-01-01 10:{i:02}:00,{abs(move)},{'收' if move > 0 else '付'},SYN-A,SYN-X,"
                     f"{balance}.00,{'--' if i == gap else balance * scale}")
    view = preview(client, make_case(), statement(OPEN_BALANCE + "," + heading, lines, False))
    assert not frozen(view) and not evidence(view, "balance")


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("replacement,valid", [
    ("09:11:00+07:00", True), ("10:11:00+09:00", False), ("11:10:00+09:00", False), ("10:11:00", False)])
def test_chain_order_uses_posting_instants_with_one_time_basis(client, make_case, reverse, replacement, valid):
    header, *lines = ledger(OPEN_BALANCE).decode().splitlines()
    lines = [line.replace(":00,", ":00+08:00,", 1) for line in lines]
    lines[11] = lines[11].replace("10:11:00+08:00", replacement)
    view = preview(client, make_case(), statement(header, lines, reverse))
    assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if valid else [])


@pytest.mark.parametrize("earlier,valid", [
    ("2026-01-01 10:10:00", True), ("2026-01-01 10:10", False), ("2026-01-01", False)])
def test_whole_minute_or_day_cannot_prove_order_inside_it(client, make_case, earlier, valid):
    raw = ledger(OPEN_BALANCE).decode().replace("2026-01-01 10:10:00", earlier).replace("10:11:00", "10:10:35")
    view = preview(client, make_case(), raw.encode())
    assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if valid else [])


@pytest.mark.parametrize("copies,conflict", [(1, True), (2, True), (2, False)])
def test_holder_veto_precedes_the_choice_of_a_direction(client, make_case, copies, conflict):
    case = make_case()
    header = "交易时间,交易金额,标记,本方账号,交易对方账号,余额" + ",本人户名" * copies
    raw = ledger(header, rows=26, account="00334455",
                 extra=lambda n, *_: ["合成乙" if conflict and n > 1 and n % 2 else "合成甲"] * copies)
    lines = raw.decode().splitlines()
    lines[2::2] = [line.replace("00334455", "0033-4455") for line in lines[2::2]]
    view = preview(client, case, ("\n".join(lines) + "\n").encode())
    assert frozen(view) == ([] if conflict else [("direction", 3, "rule_verified", "rule")])
    result = complete(client, case, view, ready=True)["result"]
    assert result["ok"] == (0 if conflict else 26)
    if conflict:
        assert result["table_summary"]["reason_counts"] == {"missing_direction": 26}
    else:
        assert result["table_summary"]["currency_totals"] == {"CNY": "1494.34"}
