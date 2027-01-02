"""Census of same-transfer window groups the rules leave waiting (diagnostic, counts only).

Run on a disposable copy of a data root, never on a working one: opening the
database runs its migrations. Prints counts, reason codes and size buckets.
Amounts are left out unless ``--amounts`` is given; real values must not be
copied into shared logs.

    FUND_DATA_DIR=/copy/data .venv/bin/python -I scripts/mirror_pending_census.py CASE_ID [--amounts]

Per waiting group (records of one payer, payee, amount and currency whose
clocks may meet): the reason ``mirror_pairs.proved`` gave, its class (below),
the side sizes, and how many complete assignments of payments to receipts
the clocks allow. All records of a group state one amount, so the counted
total of a group only depends on how many pairs fold, never on which:
between ``max(p, q)`` (every possible pair folded) and ``p + q`` (none) times
the amount. That range is what can be shown as proved while the pairing
itself stays open.
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from decimal import Decimal

sys.path.insert(0, os.getcwd())

# Reason codes of mirror_pairs.proved, read as the classes of the census.
CLASSES = {
    "counts_unequal": "条数不等",
    "lone_nearby": "条数不等",
    "number_conflict": "号码冲突",
    "number_against_order": "号码冲突",
    "number_out_of_time": "号码冲突",
    "number_ahead": "收款早于付款",
    "number_reused": "号码在本案复用",
    "number_outside_window": "号码指向窗口外",
    "number_shared": "号码复用",
    "names_another": "文字指向别笔",
    "text_points_elsewhere": "文字指向别笔",
    "text_gate": "文字未过闸门",
    "order_open": "无互引（次序证明不足）",
    "ledger_unclosed": "余额链未闭合",
    "both_ledgers_broken": "余额链未闭合",
    "counter_records": "另有同额往来对不上",
    "reciprocal_balance_gaps": "余额链未闭合",
    "event_conflict": "事件冲突",
    "reversal": "冲正",
    "told_apart": "用户已判两笔",
    "joint_payment": "一笔跨多关系",
    "mixed_basis": "时间口径混合",
}
LIMIT = 20  # sides larger than this are not enumerated


def assignments(payers, payees, meet):
    """Complete assignments of the smaller side into the larger one along edges that may meet.

    Counted by a bitmask over the larger side; None when that side exceeds LIMIT."""
    small, large = (payers, payees) if len(payers) <= len(payees) else (payees, payers)
    if len(large) > LIMIT:
        return None
    edges = [[j for j, other in enumerate(large) if meet(row, other)] for row in small]
    ways = {0: 1}
    for options in edges:
        following = defaultdict(int)
        for mask, count in ways.items():
            for j in options:
                if not mask & (1 << j):
                    following[mask | (1 << j)] += count
        ways = following
    return sum(ways.values())


def bucket(count):
    if count is None:
        return f"未穷举（一侧超过 {LIMIT} 条）"
    if count == 0:
        return "0（时间上配不满）"
    if count == 1:
        return "1（唯一）"
    return "2–10" if count <= 10 else "11–1000" if count <= 1000 else ">1000"


def census(case_id):
    from app import mirror_pairs
    waiting = []
    mirror_pairs.proved(case_id, waiting=waiting)
    groups, seen = [], set()
    for reason, rows, dated in waiting:
        ids = frozenset(row["id"] for row in rows)
        if ids in seen:
            continue
        seen.add(ids)
        payers = [row for row in rows if row["self_account"] == row["payer_account"]]
        payees = [row for row in rows if row["self_account"] != row["payer_account"]]
        count = assignments(payers, payees, lambda a, b: mirror_pairs._may_meet(a, b, dated)) if payers and payees else 0
        amount, currency = rows[0]["amount"], rows[0]["currency"]
        groups.append({"reason": reason, "class": CLASSES.get(reason, reason), "payers": len(payers),
                       "payees": len(payees), "assignments": count, "amount": amount, "currency": currency})
    return groups


def report(groups, amounts=False):
    out = {"groups": len(groups), "records": sum(g["payers"] + g["payees"] for g in groups)}
    by_class = defaultdict(lambda: Counter())
    for group in groups:
        tally = by_class[group["class"]]
        tally["groups"] += 1
        tally["records"] += group["payers"] + group["payees"]
        tally["size " + ("1:1" if group["payers"] == group["payees"] == 1 else
                         f"{group['payers']}:{group['payees']}" if group["payers"] + group["payees"] <= 6 else "大组")] += 1
        tally["assignments " + bucket(group["assignments"])] += 1
    out["by_class"] = {name: dict(tally) for name, tally in sorted(by_class.items(), key=lambda item: -item[1]["groups"])}
    out["by_reason"] = dict(Counter(g["reason"] for g in groups).most_common())
    out["assignments"] = dict(Counter(bucket(g["assignments"]) for g in groups).most_common())
    if amounts:
        ranges = defaultdict(lambda: [Decimal(0), Decimal(0)])
        for group in groups:
            low, high = ranges[group["currency"]]
            ranges[group["currency"]] = [low + group["amount"] * max(group["payers"], group["payees"]),
                                         high + group["amount"] * (group["payers"] + group["payees"])]
        out["counted_total_range"] = {currency: [str(low), str(high)] for currency, (low, high) in ranges.items()}
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("case_id", type=int)
    parser.add_argument("--amounts", action="store_true", help="also print counted total ranges (real values)")
    args = parser.parse_args()
    print(json.dumps(report(census(args.case_id), args.amounts), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
