"""Property regressions: the direction rules never give a row two answers.

Every combination of flag x sign x column x balance x wording below ends in
exactly one outcome: a direction by a named rule, a reversal pair, or the
decision channel (2+1, then the yellow dot). The outcome follows the
precedence D4 fixes (an independent oracle below states it), and it does not
depend on the order of the rows or on the carrier (CSV, XLSX, a ZIP member
or a directory upload; review B3).

Each combination is its own own-ledger account: an anchor posting of the same
account (balance 1000.00) precedes it, so the only balance chain a row has is
the difference from its anchor. All values are synthetic.
"""
import itertools
import json
import random

import pytest

from app import table_contracts
from test_review_direction_fixes import _directory, _zip
from test_signed_amount_direction import _csv, _import, _observations, _records, _xlsx

COUNTER = "0000CPTY"
FLAGS = {"none": "", "out": "出", "in": "进"}
WORDINGS = {"none": "转账", "reversal": "冲正", "refund": "退款", "interest": "利息", "purchase": "消费"}
BALANCES = ("none", "in", "out")


def _combos(layout):
    if layout == "split":
        return list(itertools.product(("income", "expense"), ("+", "-"), WORDINGS, BALANCES))
    flags = ("none",) if layout == "unflagged" else tuple(FLAGS)
    return list(itertools.product(flags, ("+", "-"), WORDINGS, BALANCES))


def _table(layout):
    """(headers, rows, combos by own account) for one layout."""
    if layout == "split":
        headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "余额", "交易币种", "摘要"]
    elif layout == "unflagged":
        headers = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种", "摘要"]
    else:
        headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "摘要"]
    rows, combos = [], {}
    for index, combo in enumerate(_combos(layout)):
        own = f"0000P{index:03d}"
        amount = f"{index + 1}.25"
        signed = ("-" if combo[1] == "-" else "") + amount
        balance = {"none": "", "in": format(1000 + float(amount), ".2f"),
                   "out": format(1000 - float(amount), ".2f")}[combo[3]]
        wording = WORDINGS[combo[2]]
        if layout == "split":
            column = combo[0]
            anchor = [own, COUNTER, "100.00" if column == "income" else "", "" if column == "income" else "100.00",
                      "1000.00", "CNY", "转账"]
            row = [own, COUNTER, signed if column == "income" else "", "" if column == "income" else signed,
                   balance, "CNY", wording]
        elif layout == "unflagged":
            anchor = [own, COUNTER, "100.00", "1000.00", "CNY", "转账"]
            row = [own, COUNTER, signed, balance, "CNY", wording]
        else:
            anchor = [own, COUNTER, "100.00", "进", "1000.00", "CNY", "转账"]
            row = [own, COUNTER, signed, FLAGS[combo[0]], balance, "CNY", wording]
        rows.append(["2030-03-01 09:00:00", *anchor])
        rows.append(["2030-03-01 10:00:00", *row])
        combos[own] = (combo, amount)
    return headers, rows, combos


def _oracle(layout, combo):
    """D4 for one combination: ('in'|'out', rule) or ('question', None)."""
    first, sign, wording, balance = combo
    chain = None if balance == "none" else balance
    if layout == "split":
        # The heading over a positive states the direction (user ruling of
        # 2026-12-24). Anchors make every column's majority positive: a
        # negative is that column's reversal, and its balances come first.
        written = "in" if first == "income" else "out"
        if sign == "+":
            # A reversal without its original moves as its balance says, as beside a flag below.
            return (chain, "chain") if chain and wording == "reversal" else (written, "column")
        return (chain, "chain") if chain else ("out" if written == "in" else "in", "column")
    flag = None if first == "none" else first
    # Card action words (利息, 消费) never make a debit ledger a card ledger
    # (review B1); only a reversal's name holds a negative. Refund wording is
    # a remark and says nothing against the sign (2026-12-24).
    held = sign == "-" and wording == "reversal"
    if wording == "reversal" and flag:
        # Its original is not in the table: it moves as its balance says, else by its flag, which a minus turns.
        return (chain, "chain") if chain else (flag if sign == "+" else "in" if flag == "out" else "out", "flag")
    if wording == "refund" and sign == "-" and flag == "out" and not chain:
        # 退款 in a summary decides no direction (ruling of 2026-12-24): 出 and its minus agree (maintainer, 2026-12-04).
        return "out", "flag"
    if sign == "+" and flag:
        # A written direction stands (step 2, item 6): a row left out explains the one balance against it.
        return flag, "flag"
    if sign == "-" and not held and flag is None:
        # The balances of this table deny as many signs as they bear out, so
        # none is notation: a row's own balance against it comes first (2026-12-24).
        return ("in", "denied") if chain == "in" else ("out", "sign")
    if sign == "-" and not held and flag == "in" and chain == "in":
        return "question", None  # 进 with a minus that adds money: nothing but one balance says so.
    if sign == "-" and not held and flag == "out":
        # A ledger whose only 出 is negative and whose 进 is positive: the minus is notation. One balance
        # that reads it as received decides, and asks: a row may be left out (ruling of 2026-12-25).
        return ("in", "asked") if chain == "in" else ("out", "chain" if chain else "sign")
    if held:
        return (chain, "chain") if chain else ("out", "sign")  # No original and no flag: the sign counts it.
    # A conflict or an unwritten positive (each region holds a contradicted
    # sign reading, so no plus sign counts as written).
    return (chain, "chain") if chain else ("question", None)


def _outcomes(client, case_id, view, rows):
    """{own account: [outcome of each non-anchor row]} from the public records and flows."""
    flows = {row["id"]: row for row in _observations(client, case_id)}
    result = {}
    for record in _records(client, case_id, view).values():
        time, own = rows[record["source_row"] - 2][:2]
        if time.endswith("09:00:00"):
            continue  # The anchor posting.
        if record["disposition"] == "imported":
            flow = flows[record["flow_id"]]
            payer = flow.get("raw_payer_account") or flow["payer_account"]
            outcome = ("out" if payer == own else "in", flow["amount"],
                       record["details"].get("direction_basis"), "amount_sign_question" in record["details"])
        elif record["disposition"] == "unresolved":
            question = json.loads(record["details"]["amount_sign_question"])
            outcome = ("question", sorted(question["candidates"]), record["reason_code"])
        else:
            outcome = (record["disposition"], record["reason_code"])
        result.setdefault(own, []).append(outcome)
    return result


@pytest.mark.parametrize("layout", ["flagged", "unflagged", "split"])
def test_every_combination_has_one_outcome_by_the_d4_order_in_any_order_and_carrier(client, make_case, layout):
    headers, rows, combos = _table(layout)
    seen = []
    shuffled = rows[:]
    random.Random(20261204).shuffle(shuffled)
    for name, table in (("csv", rows), ("xlsx", rows), ("csv", shuffled), ("zip", rows), ("directory", rows)):
        body = _xlsx(headers, table, text=True) if name == "xlsx" else _csv(headers, table)
        case_id = make_case(f"Property {layout} {name} {len(seen)}")
        if name == "directory":
            view, job = _directory(client, case_id, [("synthetic/property.csv", body)])
        elif name == "zip":
            view, job = _import(client, case_id, "property.zip", _zip("property.csv", body))
        else:
            view, job = _import(client, case_id, f"property.{name}", body)
        assert job["stage"] == "done"
        outcomes = _outcomes(client, case_id, view, table)
        for own, (combo, amount) in combos.items():
            results = outcomes.get(own, [])
            assert len(results) == 1, (combo, results)
            [result] = results
            expected, rule = _oracle(layout, combo)
            if expected == "question":
                assert result[:2] == ("question", ["in", "out"]), (combo, result)
            else:
                assert result[:2] == (expected, amount), (combo, result)
                # A direction is always by a named rule.
                assert result[2] in table_contracts.DIRECTION_BASES - {"undetermined"}, (combo, result)
                if rule == "chain":
                    assert result[2] in {"same_entry_book_balances", "source_running_balance"}, (combo, result)
                if rule == "asked":
                    assert result[2:] == ("source_running_balance", True), (combo, result)
                if rule == "denied":
                    assert result[2:] in {("same_entry_book_balances", True), ("source_running_balance", True)}, (combo, result)
        seen.append({own: sorted(map(str, items)) for own, items in outcomes.items()})
    assert all(item == seen[0] for item in seen)


def test_a_region_without_a_contradiction_reads_a_plus_sign_as_written(client, make_case):
    """Ruling 1: an unflagged positive is written once its region holds a
    negative read by its sign and no row contradicts its sign; then the
    balance chain does not decide it."""
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种"]
    rows = [["2030-03-01 09:00:00", "0000Q1", COUNTER, "-10.00", "", "CNY"],
            ["2030-03-01 10:00:00", "0000Q2", COUNTER, "15.00", "", "CNY"]]
    for index, (name, body) in enumerate((("csv", _csv(headers, rows)), ("xlsx", _xlsx(headers, rows, text=True)),
                                          ("csv", _csv(headers, rows[::-1])))):
        case_id = make_case(f"Ruling 1 {name} {index}")
        view, job = _import(client, case_id, "region." + name, body)
        flows = sorted((row["payer_account"], row["payee_account"], row["amount"]) for row in _observations(client, case_id))
        assert flows == sorted([("0000Q1", COUNTER, "10.00"), (COUNTER, "0000Q2", "15.00")])
