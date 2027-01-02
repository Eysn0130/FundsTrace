"""Two payments to two payees under one number, second, amount and balance (ruling of 2027-01-02): where a balance before them leaves room for
one payment alone, one is counted; at the head of a file, or behind a gap, both count and the row asks."""
from itertools import permutations
import json

import pytest

from app import db
from test_reversal_ruling_all import _commit, preview

OWN, FIRST, SECOND, OTHER = "100000000017", "6222000000000000077", "6222000000000000099", "6222000000000000011"
HEADS = "本方账号,对方账号,对方户名,交易时间,交易金额,收付标志,余额,交易币种,摘要,交易流水号"
TWO = [f"{OWN},{account},{name},2024-03-01 09:00:00,50.00,出,950.00,CNY,货款,S202503100701" for account, name in ((FIRST, "虚构丙"), (SECOND, "虚构丁"))]
BEFORE = [f"{OWN},{OTHER},虚构戊,2024-02-28 09:00:00,1000.00,进,1000.00,CNY,工资,S202503100700"]
GAP = [f"{OWN},{OTHER},虚构戊,2024-02-28 09:00:00,1000.00,进,1300.00,CNY,工资,S202503100700"]
AFTER = [f"{OWN},{OTHER},虚构戊,2024-03-03 09:00:00,100.00,出,850.00,CNY,房租,S202503100702",
         f"{OWN},{OTHER},虚构戊,2024-03-04 09:00:00,10.00,出,840.00,CNY,水费,S202503100703"]
FILES = {"head": TWO + AFTER, "alone": TWO, "closed": BEFORE + TWO + AFTER, "closed end": BEFORE + TWO, "gap": GAP + TWO + AFTER}


def _paid(client, make_case, *files, name="Synthetic case"):
    case = make_case(name)
    for at, rows in enumerate(files):
        _commit(client, case, preview(client, case, ("\n".join([HEADS, *rows, ""]) + "\n" * at).encode()))
    paid = db.q_raw("select count(*) n from effective_flows where case_id=? and amount=50", [case])[0]["n"]
    notes = [json.loads(row["details_json"]) for row in db.q_raw("select details_json from import_records where case_id=? and disposition='imported'", [case])]
    return paid, [note["reason"] for note in notes if note.get("shared_number_question")]


@pytest.mark.parametrize("swapped", (False, True))
@pytest.mark.parametrize("name", FILES)
def test_one_file(client, make_case, name, swapped):
    rows = [*FILES[name]]
    at = rows.index(TWO[0])
    if swapped:
        rows[at:at + 2] = rows[at:at + 2][::-1]
    paid, asked = _paid(client, make_case, rows)
    assert (paid, len(asked)) == ((1, 0) if name.startswith("closed") else (2, 1))
    assert all("对方不同" in reason for reason in asked)


@pytest.mark.parametrize("names", (("head", "head"), ("head", "closed"), ("alone", "closed end")))
def test_several_files_in_any_order(client, make_case, names):
    """What a file counts does not depend on the order; the same rows printed again add nothing."""
    totals = {_paid(client, make_case, *(FILES[name] for name in order), name=f"order {at}")[0] for at, order in enumerate(permutations(names))}
    assert totals == {2}


def test_one_payee_written_by_two_numbers_stays_one(client, make_case):
    rows = [row.replace("虚构丁", "虚构丙") for row in TWO] + AFTER
    assert _paid(client, make_case, rows) == (1, [])
