"""A bank number's spelling is not a partition of the book used to prove a column."""
import csv
from decimal import Decimal

import pytest

from app import import_preview_cache
from test_cross_source_support import cold_reopen
from test_folder_evidence import complete
from test_import_balance_rule import OPEN_BALANCE, OPEN_DIRECTION, frozen, ledger, preview
from test_signed_amount_direction import _csv, _observations, _records


def _numbered(head, *, card, split, distinct=False, reverse=False, holder=False):
    fields, *rows = csv.reader(ledger(head, rows=26).decode().splitlines())
    if card:
        fields.append("交易卡号")
    if holder:
        fields.append("本方户名")
    balances = [Decimal(1000), Decimal(1300)]
    for i, values in enumerate(rows):
        variant = i % 2
        spelling = ("00334456" if distinct else "0033-4455") if variant else "00334455"
        values[3] = "000100" if card else spelling
        if card:
            values.append(spelling)
        if holder:
            values.append("合成乙" if variant else "合成甲")
        if split:
            balances[variant] += _movement(values)
            values[5] = str(balances[variant])
    if split:
        # No two consecutive postings close, but skipping every other one
        # would manufacture 24 closing steps on just two interleaved runs.
        assert not any(_closes(a, b) for a, b in zip(rows, rows[1:]))
        assert all(_closes(a, b) for a, b in zip(rows, rows[2:]))
    else:
        assert all(_closes(a, b) for a, b in zip(rows, rows[1:]))
    return _csv(fields, rows[::-1] if reverse else rows)


def _movement(row):
    return Decimal(row[1]) * (1 if row[2] == "收" else -1)


def _closes(left, right):
    return Decimal(right[5]) - Decimal(left[5]) == _movement(right)


@pytest.mark.parametrize("head", [OPEN_BALANCE, OPEN_DIRECTION])
@pytest.mark.parametrize("card", [False, True])
def test_alternating_spelling_cannot_prove_a_column(client, make_case, database, head, card):
    cid = make_case()
    v = preview(client, cid, _numbered(head, card=card, split=True))
    assert not frozen(v)
    if v["automatic"]:
        import_preview_cache.discard(v["import_id"])
        result = complete(client, cid, v, ready=True)
        assert result["stage"] == "done"
        cold_reopen(database)
        actual = _observations(client, cid)
        if head == OPEN_DIRECTION:
            assert actual == []
            assert len(_records(client, cid, v)) == 26
        else:
            assert len(actual) == 26 and all(row["balance"] is None for row in actual)
        client.delete(f"/api/v1/cases/{cid}/sources/{v['import_id']}/operation",
                      params={"expected_batch_id": result["result"]["batch_id"]}).raise_for_status()
        assert not _observations(client, cid)


@pytest.mark.parametrize("card", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_one_real_chain_across_spellings_stays_provable(client, make_case, database, card, reverse):
    cid = make_case()
    v = preview(client, cid, _numbered(OPEN_DIRECTION, card=card, split=False, reverse=reverse))
    assert frozen(v) == [("direction", 3, "rule_verified", "rule")]
    assert complete(client, cid, v, ready=True)["result"]["ok"] == 26
    cold_reopen(database)
    rows = _observations(client, cid)
    assert len(rows) == 26
    assert sum(Decimal(row["amount"]) for row in rows) == Decimal("1494.34")
    assert {row["raw_self_account"] for row in rows} == ({"000100"} if card else {"00334455", "0033-4455"})


@pytest.mark.parametrize("card", [False, True])
def test_two_different_numbers_keep_their_own_closed_books(client, make_case, card):
    v = preview(client, make_case(), _numbered(OPEN_BALANCE, card=card, split=True, distinct=True))
    assert frozen(v) == [("balance", 6, "rule_verified", "rule")]


def test_an_inconsistent_holder_cannot_complete_a_shared_chain(client, make_case):
    v = preview(client, make_case(), _numbered(OPEN_DIRECTION, card=False, split=False, holder=True))
    assert not frozen(v)


@pytest.mark.parametrize("same_spelling", [False, True])
def test_one_matching_holder_does_not_cancel_the_other_names(client, make_case, database, same_spelling):
    head, *rows = csv.reader(_numbered(OPEN_DIRECTION, card=False, split=False, holder=True).decode().splitlines())
    rows[1][-1] = "合成甲"
    if same_spelling:
        for row in rows:
            row[3] = "00334455"
    case = make_case()
    view = preview(client, case, _csv(head, rows))
    assert not frozen(view) and view["table_summary"]["reason_counts"] == {"missing_direction": 26}
    assert complete(client, case, view, ready=True)["result"]["ok"] == 0
    cold_reopen(database)
    assert _observations(client, case) == []
