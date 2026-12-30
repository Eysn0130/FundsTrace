"""Necessary conditions on whole accounts, checked against both product readings."""
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from random import Random

import pytest

from app import booking_clocks as clocks, db, native, same_side_pairs, statement_questions as questions
from app.services import import_posting_overlap as overlap
from test_booking_clocks import EPOCH, _id, _post, _settled, _source
from test_cross_source_support import cold_reopen, register, withdraw
from test_statement_questions import _ref, _support

requires_scan = pytest.mark.skipif(native.core is None, reason="build the native ledger")


def _scan():
    return native.core.StatementScan(clocks.ISSUER_DIGITS, questions._SHORT)


@requires_scan
def test_page_boundaries_do_not_confer_authority():
    values = [("A", "CNY", f"AA-{i}", i + 10) for i in range(8192)]
    scan = _scan()
    scan.extend(values)
    scan.extend([("A", "CNY", "no.aA-0", 3), ("B", "CNY", "AAA1", 0), ("B", "CNY", "AAA2", 0),
                 ("B", "USD", "AAA1", 0), ("C", "CNY", "X1", -17), ("C", "CNY", "X2", -17),
                 ("C", "USD", "X3", None), ("D", "USD", "1", None),
                 ("E", "CNY", "N/A", None), ("F", "CNY", "７００１", None)])
    assert scan.finish() == (["D", "E", "F"], ["A", "C", "E", "F"])
    with pytest.raises(native.core.Declined):
        scan.finish()
    for first, extra in (([], values + values[:1]), (values, [("0", "", "N9", None)]),
                         (values, [("A", "AAA", "N9", None)])):
        scan = _scan()
        scan.extend(first)
        with pytest.raises(native.core.Declined):
            scan.extend(extra)
        with pytest.raises(native.core.Declined):
            scan.finish()


@requires_scan
def test_omission_implies_the_independent_rules_reject_every_row_or_pair():
    rng = Random(92807)
    special = ["", "N/A", "No.", "无编号", "-", "No:0", "ＮＯ．１７", "1*2", "X9", "001", "0000",
               "1234567", "A12345678", "1" * 20, "0" * 126 + "X1", "X" * 128 + "1"]
    sample = [*special, *("".join(rng.choices("noAB19.0_- /", k=rng.randrange(1, 17))) for _ in range(1000))]
    rows = {}
    scan = _scan()
    for i, ref in enumerate(sample):
        own = str(i).zfill(6)
        b = rng.choice([None, 0, -1, 1, 2, 999_999_999_999_999_999])
        choices = [ref, ref.swapcase(), "No." + ref, "A123", rng.choice(sample)]
        values = [(own, "CNY", ref, b), (own, "CNY", rng.choice(choices), rng.choice([None, b, 1, 3]))]
        scan.extend(values)
        rows[own] = values
    weak, shifted = scan.finish()
    assert weak and shifted and len(weak) < len(rows) and len(shifted) < len(rows)
    for own, pair in rows.items():
        if own not in weak:
            assert not any(questions._support({"serial": v, "moment": EPOCH}) for _, _, v, _ in pair)
        if own not in shifted:
            a, b = [overlap._number_reading(v) for _, _, v, _ in pair]
            assert a and b and a != b
            assert not (pair[0][-1] and pair[0][-1] == pair[1][-1])


def test_registered_clocks_and_partial_numbers_keep_whole_accounts(client, make_case, database, monkeypatch):
    case = int(make_case("SYN book selection"))
    monkeypatch.setattr(questions, "_SCAN_ROWS", 1)
    calls = []
    original = questions.scopes

    def counted(cid):
        value = original(cid)
        if int(cid) == case:
            calls.append(value)
        return value

    monkeypatch.setattr(questions, "scopes", counted)
    # One irrelevant owner. An equal balance, blank numbers, a counter and
    # a common issued number across different owners each leave a question.
    sheets = [[], []]
    for i, (a, b, x, y) in enumerate((("X1", "X2", 1, 2), ("A3", "A4", 379, 379), ("", "", None, None),
                                      (_ref(31, 0), "17", None, None), (_ref(32, 0), _ref(32, 0), None, None))):
        for side, (serial, end) in enumerate(((a, x), (b, y))):
            at = EPOCH + timedelta(seconds=41*side if i < 3 else 0)
            who = _id(760 + i + (side if i == 4 else 0))
            sheets[side].append(_post(at, who, _id(200+i), (-1)**i * (300+i), serial, end,
                                      "CNY" if i % 2 else "USD"))
    uploads = [register(client, case, _source(f"mix-{i}", sheet)) for i, sheet in enumerate(sheets)]

    def check():
        _settled(case)
        posted = _support(case, sheets)
        pairs = db.q_raw("""select left_id,right_id from same_side_group_pairs
                             where case_id=? and judged is null""", [case])
        assert Counter(frozenset((posted[p["left_id"]], posted[p["right_id"]])) for p in pairs) == Counter(
            frozenset(pair) for pair in list(zip(*sheets))[1:])
        view = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        assert view["flows"] == view["funds"]["observation_count"] == 10
        assert {r["currency"]: Decimal(r["amount"]) for r in view["amount_totals"]} == {
            "CNY": Decimal("12.08"), "USD": Decimal("18.12")}
        with db._lock:
            actual = same_side_pairs._groups(case)
            with monkeypatch.context() as plain:
                plain.setattr(native, "core", None)
                assert same_side_pairs._groups(case) == actual

    check()
    if native.core:
        assert ([_id(i) for i in range(762, 766)], [_id(761), _id(762)]) in calls
        assert original(case) == (None, None)
        with db._lock, monkeypatch.context() as future:
            future.setattr(overlap, "_PLACEHOLDERS", overlap._PLACEHOLDERS | {"x1"})
            assert original(case) == (None, None)
    cold_reopen(database)
    check()
    assert withdraw(client, case, uploads[0]) == 200
    assert withdraw(client, case, uploads[0]) == 404
    _settled(case)
    assert len(_support(case, sheets[1:])) == 5
    assert not same_side_pairs.undecided_count(case)
