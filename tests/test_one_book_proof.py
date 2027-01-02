"""A book listed under several own numbers joins its transfers as it does under one (``mirror_relations.one_book``).

A pays B every other day. B's statement stands in one table, once for each of its numbers, the later lists a row short.
Every number is synthetic.
"""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import analysis_snapshot, db, mirror_pairs, mirror_relations
from test_cross_source_support import register
from test_ledger_identity import _read

A, B = "6230000000000101", "6230000000000357"
NUMBERS = [B, *(f"623000000000{n}" for n in (4031, 4163, 4295, 4427))]
SHOP, SOURCE = "6222000000000007771", "6222000000000008883"
START = datetime(2026, 1, 2, 10, 0, 7)
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"


def _statement(own, holder, moves, held=90000):
    """``moves``: (time, counterparty, its name, signed amount, serial)."""
    balance, lines = Decimal(held), []
    for at, other, name, amount, serial in sorted(moves):
        balance += amount
        lines.append(f"{at:%Y-%m-%d %H:%M:%S},{own},{holder},{other},{name},{'贷' if amount > 0 else '借'},{abs(amount):.2f},{balance:.2f},{serial}\n")
    return lines


def _moves(transfers=30, paid_to=(B,)):
    """(A's moves, B's moves): B books each receipt seconds later under a serial of its own, and both spend in between.
    A writes the numbers ``paid_to`` in turn, each amount once for every one of them."""
    before = START - timedelta(days=3)
    ours, theirs = [(before, SOURCE, "合成来源", Decimal(77), "SYN-C60301")], [(before, SHOP, "合成商店", -Decimal(11), "SYN-D60301")]
    for n in range(transfers):
        at, amount = START + timedelta(days=2 * n, minutes=7 * n), Decimal(301 + 17 * (n // len(paid_to)))
        ours += [(at, paid_to[n % len(paid_to)], "李四", -amount, f"SYN-A{70301 + 7919 * n}"),
                 (at + timedelta(hours=5), SOURCE, "合成来源", Decimal(400 + n), f"SYN-C{70301 + 7919 * n}")]
        theirs += [(at + timedelta(seconds=n % 40), A, "张三", amount, f"SYN-B{80407 + 6151 * n}"),
                   (at + timedelta(hours=9), f"{SHOP[:-4]}{7001 + 31 * n}", "合成商店", -Decimal(20 + n), f"SYN-D{80407 + 6151 * n}")]
    # B buys twice on each of those days: what is paid at many hours of the day shows the holder's own book.
    evenings = [(START + timedelta(days=2 * n, hours=12, minutes=7 * n), f"{SHOP[:-4]}{7001 + 31 * (n % 7)}", "合成商店", -Decimal(60 + n), f"SYN-E{80407 + 6151 * n}")
                for n in range(transfers)]
    return ours, theirs + evenings


def _import(client, make_case, numbers, ours, theirs, *, short=True, lacking=()):
    cid = make_case(f"SYN {len(numbers)} numbers")
    register(client, cid, ("a.csv", (HEAD + "".join(_statement(A, "张三", ours))).encode()), timeout=120)
    text = HEAD
    for place, number in enumerate(numbers):
        lines = _statement(number, "李四", theirs)
        if short and place:
            del lines[3 * place + 2]  # a purchase
        lines = [line for line in lines if (number, line.split(",")[8].strip()) not in lacking]
        text += "".join(lines)
    register(client, cid, ("b.csv", text.encode()), timeout=120)
    _read(cid)
    return cid


def _found(cid):
    """({rule: pairs}, open questions, records counted)."""
    rules = Counter(row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid]))
    asked = db.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [cid])[0]["n"]
    return dict(rules), asked


@pytest.mark.parametrize("numbers", [1, 2, 5])
def test_a_book_under_several_numbers_joins_as_under_one(client, make_case, numbers):
    cid = _import(client, make_case, NUMBERS[:numbers], *_moves())
    assert _found(cid) == ({"120s": 30}, 0)


@pytest.mark.parametrize("short_first", [False, True])
def test_each_payment_joins_whichever_number_it_names(client, make_case, short_first):
    """One amount paid to two numbers meets each receipt in both lists; the list named may be the shorter one."""
    listed = NUMBERS[1::-1] if short_first else NUMBERS[:2]
    cid = _import(client, make_case, listed, *_moves(paid_to=NUMBERS[:2]))
    assert _found(cid) == ({"120s": 30}, 0)


def test_a_receipt_the_named_list_leaves_out_joins(client, make_case):
    """The balances of the named list show the row it lacks, and the other list writes it."""
    ours, theirs = _moves()
    cid = _import(client, make_case, NUMBERS[:2], ours, theirs, short=False, lacking={(B, theirs[21][4])})
    assert mirror_relations.one_book(cid) == dict.fromkeys(NUMBERS[:2], B)
    assert _found(cid) == ({"120s": 30}, 0)


def _passed_through(client, make_case, *, also=(), number=None):
    """A receipt and an equal payment stand in the other list alone, and the balances of the named list do not miss them."""
    ours, theirs = _moves()
    got = theirs[21]
    if number:
        place = next(place for place, move in enumerate(ours) if move[3] == -got[3])
        ours[place] = (got[0], *ours[place][1:4], got[4])
    spent = (got[0] + timedelta(minutes=30), SHOP, "合成商店", -got[3], "SYN-D990017")
    cid = _import(client, make_case, NUMBERS[:2], ours, [*theirs, spent], short=False,
                  lacking={(B, got[4]), (B, spent[4]), *((B, theirs[place][4]) for place in also)})
    assert mirror_relations.one_book(cid) == dict.fromkeys(NUMBERS[:2], B)
    return cid


@pytest.mark.parametrize("also,verdict", [((), "same"), ((), "separate"), ((22,), None)])
def test_a_named_list_whole_without_the_receipt_is_no_match(client, make_case, also, verdict):
    """``also``: a purchase the named list leaves out as well. The gap it makes is not the receipt's."""
    cid = _passed_through(client, make_case, also=also)
    assert _found(cid) == ({"120s": 29}, 1)
    if verdict:
        [group] = db.q_raw("""select g.group_key,list(m.flow_id) ids from mirror_groups g join mirror_group_members m
            on m.case_id=g.case_id and m.group_key=g.group_key where g.case_id=? and g.verdict is null group by 1""", [cid])
        mirror_pairs.decide(cid, group["group_key"], group["ids"], verdict, analysis_snapshot.revision(cid), scope="pair")
        _read(cid)
        assert _found(cid) == ({"120s": 29, **({"decided_same": 1} if verdict == "same" else {})}, 0)


def test_one_serial_and_second_in_both_books_is_enough(client, make_case):
    """A bank number that nothing else bears names the transfer, whichever list writes it."""
    assert _found(_passed_through(client, make_case, number=True)) == ({"120s": 29, "serial": 1}, 0)


def test_a_receipt_reversed_in_one_list_is_no_match(client, make_case, monkeypatch):
    ours, theirs = _moves()
    real, serial = mirror_pairs._reversals, theirs[21][4]

    def marked(cid):
        marks, paired = real(cid)
        return marks, paired | {row["id"] for row in db.q_raw(
            "select id from flows where case_id=? and trade_no=? and self_account=?", [cid, serial, B])}
    monkeypatch.setattr(mirror_pairs, "_reversals", marked)
    cid = _import(client, make_case, NUMBERS[:2], ours, theirs)
    assert _found(cid)[0] == {"120s": 29}


def test_a_receipt_from_the_books_own_other_number_keeps_its_way(client, make_case):
    ours, theirs = _moves()
    theirs.append((theirs[21][0] + timedelta(minutes=20), NUMBERS[1], "李四", Decimal(5000), "SYN-E990017"))
    cid = _import(client, make_case, NUMBERS[:2], ours, theirs, short=False)
    assert mirror_relations.one_book(cid) == dict.fromkeys(NUMBERS[:2], B)
    assert _found(cid) == ({"120s": 30}, 0)


def test_two_books_with_equal_rows_stay_apart(client, make_case):
    """B and C are paid the same at the same second and spend the same; only what they hold tells them apart."""
    other = NUMBERS[1]
    ours, theirs = _moves()
    ours += [(at, other, "李四", amount, f"{serial}7") for at, name, _, amount, serial in ours if name == B]
    cid = make_case("SYN two books")
    register(client, cid, ("a.csv", (HEAD + "".join(_statement(A, "张三", ours))).encode()), timeout=120)
    held = [_statement(B, "李四", theirs), _statement(other, "李四", theirs, held=81000)]
    register(client, cid, ("b.csv", (HEAD + "".join(sum(held, []))).encode()), timeout=120)
    _read(cid)
    joined = db.q_raw("""select a.self_account one,b.self_account other,a.payee_account named,b.payee_account got
        from mirror_pairs p join flows a on a.id=p.flow_id join flows b on b.id=p.kept_id where p.case_id=? and p.flow_id<>p.kept_id""", [cid])
    assert mirror_relations.one_book(cid) == {}
    assert all(row["named"] == row["got"] for row in joined)
    assert Counter(row["named"] for row in joined) == {B: 30, other: 30}
