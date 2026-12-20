"""A possible posting can defeat a proof, but cannot supply a missing step."""
import io
from decimal import Decimal

import pytest

from app import amount_sign_history, balance_chain, table_amount_sign, table_import
from test_amount_sign_preview_history import _preview_as
from test_automatic_table_import import preview
from test_flag_inverted_facts import HEADER, WAIT, _payment
from test_flag_inverted_segment import _stream
from test_flag_order_precision import _book
from test_folder_evidence import complete
from test_signed_amount_direction import _csv, _observations


HEAD = [*HEADER, "交易币种", "交易卡号"]
ACCOUNT, CARD = "00019999", "0001222233334444"


def _read(lines, reading=True, *, header=HEAD):
    plan = table_import.parse(io.BytesIO(_csv(header, lines)), suffix=".csv", profile="funds-trace-table-v69",
                              _amount_sign=reading, _structure_reading=True, _ordinary_source_posting=True,
                              _bank_endpoints=2)
    rows = {item["_source_row"]: item for item in plan["rows"]}
    found = []
    for record in plan["records"]:
        if record["source_row"] == 1:
            continue
        row = rows.get(record["record_no"])
        found.append((row["payer_account"], row["payee_account"], str(row["amount"]), row["currency"])
                     if row else record["reason_code"])
    assert len(found) == len(lines)
    return found


def _interrupted(own, card, count=21):
    lines = _book(count)
    for row in lines:
        row[4], row[7] = ACCOUNT, CARD
    # 1004.15 + 1.00 = 1005.15 agrees with 进. The next change is
    # only +0.10. Skipping this row would invent a twentieth step of +1.10.
    lines.insert(10, ["2026-03-01 10:09:30", "1.00", "进", "1005.15", own, "SYN-Q", "CNY", card])
    return lines


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("own,card", [
    (ACCOUNT, CARD), (ACCOUNT, "0001 2222 3333 4444"), ("0001-9999", CARD),
    ("0001-9999", ""), ("", CARD), (ACCOUNT, "0001222233334445"),
])
def test_only_a_different_card_can_be_skipped(own, card, reverse):
    lines = _interrupted(own, card)
    independent = card == "0001222233334445"
    wanted = [WAIT if independent and not i else _payment(row, inverse=independent and i != 10)
              for i, row in enumerate(lines)]
    if not own:
        wanted[10] = ("SYN-Q", CARD, "1.00", "CNY")
    order = -1 if reverse else 1
    assert _read(lines[::order]) == wanted[::order]


@pytest.mark.parametrize("precision", [False, True])
@pytest.mark.parametrize("independent", [False, True])
def test_physical_chain_cannot_skip_an_account_spelling(precision, independent):
    # 100 -> 80 -> 92 cannot prove a payment of 8 or repair 8.005.
    # With another card in the middle, 100 - 8 = 92 proves both.
    lines = [
        ["2026-03-01 10:00:00", "18.00", "进", "100.00", ACCOUNT, "SYN-P", "CNY", CARD],
        ["2026-03-01 10:01:00", "20.00", "出", "80.00", "0001-9999", "SYN-Q", "CNY",
         "0001222233334445" if independent else CARD],
        ["2026-03-01 10:02:00", "8.005" if precision else "8.00", "出" if precision else "",
         "92.00", ACCOUNT, "SYN-R", "CNY", CARD],
    ]
    last = (ACCOUNT, "SYN-R", "8.00", "CNY") if independent else (
        "amount_precision" if precision else "missing_direction")
    assert _read(lines) == [_payment(lines[0]), _payment(lines[1]), last]


@pytest.mark.parametrize("reverse", [False, True])
def test_unresolved_digest_does_not_prove_a_different_account(reverse):
    # The middle row is a paired reversal. Only its account digest and
    # written card survive in the precision pass, not its raw spelling.
    card = "0001 2222 3333 4444"
    key = balance_chain.account_key(ACCOUNT), "CNY", CARD
    gap = balance_chain.account_key("0001-9999"), "CNY", card
    rows = [(key, 1, balance_chain.Entry(Decimal(100), (Decimal(18),))),
            (gap, 2, balance_chain.Entry(None)),
            (key, 3, balance_chain.Entry(Decimal(92), (Decimal("-8.00"), Decimal("-8.01"))))]
    facts = {1: {"own": ACCOUNT}, 3: {"own": ACCOUNT}}

    def movements(reading):
        streams = table_amount_sign.posting_streams(rows[::-1] if reverse else rows,
                                                    fact_for=facts.get, reading=reading)
        return {i: move for stream in streams.values()
                for (i, _), move in zip(stream, balance_chain.analyse(e for _, e in stream).movement) if move}

    assert movements(8) == {3: Decimal("-8.00")}
    assert not movements(9)
    assert not movements(True)


def test_a_v8_preview_cannot_commit_changed_directions(client, make_case, monkeypatch):
    case = make_case()
    lines = _interrupted(ACCOUNT, "0001 2222 3333 4444")
    data = _csv(HEAD, lines)
    # The literal comparison of generation 32 lost the first posting and
    # reversed twenty others. It remains reproducible for old ready sessions.
    assert amount_sign_history.saved(8, table_amount_sign.VERSION) == 8
    assert amount_sign_history.saved(9, table_amount_sign.VERSION) == 9
    assert amount_sign_history.saved(10, table_amount_sign.VERSION) == 10
    assert amount_sign_history.saved(11, table_amount_sign.VERSION) == 11
    assert amount_sign_history.saved(12, table_amount_sign.VERSION) is True
    assert _read(lines, 8) == [WAIT, *(_payment(row, inverse=i != 10) for i, row in enumerate(lines[1:], 1))]
    old = _preview_as(client, case, data, 8, monkeypatch)
    assert old["table_summary"]["currency_totals"] == {"CNY": "23.10"}
    job = complete(client, case, old, ready=True)
    assert (job["stage"], job["error_code"]) == ("error", "amount_sign_repreview")
    assert not _observations(client, case)
    fresh = preview(client, case, data)
    assert fresh["table_summary"]["currency_totals"] == {"CNY": "24.10"}
    assert fresh["table_summary"]["accepted"] == 22


@pytest.mark.parametrize("alias", ["0001 2222 3333 4444", "00012222-33334444"])
def test_only_compatible_f15_splits_can_supply_steps(alias):
    lines = _book()
    for i, row in enumerate(lines):
        row[7] = "0001-2222-3333-4444" if i < 10 else alias
    same = alias == "0001 2222 3333 4444"
    assert _read(lines) == [WAIT if same and not i else _payment(row, inverse=same)
                            for i, row in enumerate(lines)]


@pytest.mark.parametrize("own,card", [
    ("0001-9999", "0001 2222 3333 4444"), ("0001-9999", ""), ("", CARD),
])
def test_a_possible_book_cannot_hide_a_refutation_even_with_twenty_other_steps(own, card):
    lines = _interrupted(own, card, count=26)
    wanted = [_payment(row) for row in lines]
    if not own:
        wanted[10] = ("SYN-Q", CARD, "1.00", "CNY")
    assert _read(lines) == wanted


def test_card_only_witness_reaches_every_possible_owner_but_no_other_book():
    facts = []
    for index, (account, card, currency) in enumerate([
        ("SYN-A", CARD, "CNY"), ("SYN-B", CARD, "CNY"),
        ("SYN-A", CARD, "USD"), ("SYN-A", "0001222233334445", "CNY"),
    ]):
        for row in _stream():
            facts.append(dict(row, own=account, card=card, currency=currency, row=row["row"] + 30 * index))
    only_card = "0001 2222 3333 4444"
    facts.append(dict(facts[0], own=only_card, card=only_card, row=200, witness=facts[0]["flag"]))
    found = table_amount_sign.flag_inverted_segments(facts)
    assert set(found) == {("sheet", i + start) for start in (62, 92) for i in range(22)}


@pytest.mark.parametrize("reason", ["conflict", "ambiguous"])
@pytest.mark.parametrize("unplaced", [False, True])
def test_competing_balances_veto_the_book_even_without_a_usable_step(reason, unplaced):
    facts = _stream(26)
    for fact in facts:
        fact["card"] = CARD
    # A same-use rival disagrees, or the table did not find a unique
    # reading. Losing just this row still leaves 23 exact closures.
    facts[10].update(own="SYN-B", card="" if unplaced else CARD, chain_balance=False, balance=None)
    expected = {("sheet", i + 2): (None if i in (0, 11) else "out" if i % 3 == 2 else "in")
                for i in range(26) if i != 10}
    assert table_amount_sign.flag_inverted_segments(facts) == expected
    facts[10]["flag_balance_veto"] = reason
    assert not table_amount_sign.flag_inverted_segments(facts)
    assert amount_sign_history.inverted(8, facts, set(), unlocated=False) == expected


def test_a_balance_veto_is_local_to_its_card_and_posting_currency():
    facts = _stream(21)
    for fact in facts:
        fact["card"] = CARD
    others = [dict(facts[0], row=40, card="0001222233334445", flag_balance_veto="conflict"),
              dict(facts[0], row=41, currency="USD", flag_balance_veto="ambiguous")]
    # Exactly 20 opposite steps. Independent books do not veto them.
    expected = {("sheet", i + 2): (None if i == 0 else "out" if i % 3 == 2 else "in") for i in range(21)}
    assert table_amount_sign.flag_inverted_segments(facts + others) == expected
    # Even the opening row can carry a competing column. The chosen
    # column on its own would still give twenty opposite steps.
    facts[0]["flag_balance_veto"] = "conflict"
    assert not table_amount_sign.flag_inverted_segments(facts + others)
    assert amount_sign_history.inverted(8, facts + others, set(), unlocated=False) == expected


@pytest.mark.parametrize("column,alias", [(4, "0001-9999"), (7, "0001 2222 3333 4444")])
def test_spelling_with_conflicting_names_never_supplies_a_step(column, alias):
    lines = _book()
    for i, row in enumerate(lines):
        row[4], row[7] = ACCOUNT, CARD
        row.append("SYN-Other" if i == 10 else "SYN-Owner")
    lines[10][column] = alias
    assert _read(lines, header=[*HEAD, "本方户名"]) == [_payment(row) for row in lines]


def test_unchecked_names_do_not_join_possible_spellings():
    facts = _stream(21)
    for i, fact in enumerate(facts):
        fact.update(own="0001-9999" if i == 10 else ACCOUNT, own_name="SYN-Other" if i == 10 else "SYN-Owner")
    assert not table_amount_sign.flag_inverted_segments(facts)
    del facts[10]["own_name"]
    assert not table_amount_sign.flag_inverted_segments(facts)
    facts[10]["own_name"] = "SYN-Owner"
    assert len(table_amount_sign.flag_inverted_segments(facts)) == 21


@pytest.mark.parametrize("name,expected", [("SYN-Owner", [-8]), ("SYN-Other", []), ("", [-8]), (None, [])])
def test_only_verified_spelling_can_supply_a_physical_link(name, expected):
    original = (ACCOUNT, "CNY", CARD)
    alias = ("0001-9999", "CNY", CARD)
    rows = [(original, 1, balance_chain.Entry(Decimal(100), (Decimal(18),))),
            (alias, 2, balance_chain.Entry(Decimal(92), (Decimal(8), Decimal(-8))))]
    facts = {1: {"own": ACCOUNT, "own_name": "SYN-Owner"}, 2: {"own": alias[0], "own_name": name}}
    streams = table_amount_sign.posting_streams(rows, fact_for=facts.get)
    assert [move for stream in streams.values()
            for move in balance_chain.analyse(e for _, e in stream).movement if move] == expected


@pytest.mark.parametrize("variant", [ACCOUNT, "0001-9999"])
@pytest.mark.parametrize("names", [["本方户名"], ["本人户名"], ["本人户名", "本人户名"]])
def test_a_single_shared_holder_cannot_authorize_inversion(variant, names):
    lines = _book()
    for i, row in enumerate(lines):
        row[4], row[7] = variant if i % 2 else ACCOUNT, CARD
        row.extend(["合成乙" if i > 1 and i % 2 else "合成甲"] * len(names))
    header = [*HEAD, *names]
    assert _read(lines, 10, header=header) == [WAIT, *(_payment(row, inverse=True) for row in lines[1:])]
    assert _read(lines, header=header) == [_payment(row) for row in lines]
