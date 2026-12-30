"""A transfer to an account whose payer's book is printed under two numbers stays one transfer, matched once.

Whichever of the files comes first, and though the second number arrives after the match was made or after the user
answered. Synthetic rows only.
"""
from datetime import timedelta
from decimal import Decimal
from itertools import permutations

import pytest

from app import account_identity, db, mirror_pairs, number_proof
from app.same_side_pairs import undecided_count
from test_card_account_alias import _answer
from test_cross_source_support import register, withdraw
from test_ledger_identity import ACCOUNT, THIRD, COUNTERS, START, _busy
from test_ledger_identity_readers import _canvas, _totals

PAYEE, ELSEWHERE = "6217000000000777", "6222000099998888"
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,币种,交易流水号"
PLACE = 11  # A payment out of the book.


def _file(name, *books):
    """One table of ``(own number, holder, rows)``; a row may name its counterparty's holder last."""
    lines = [f"{stamp:%Y-%m-%d %H:%M:%S},{own},{holder},{counter},{party[0] if party else '王五'},{side},{amount:.2f},{balance:.2f},CNY,{serial}"
             for own, holder, rows in books for stamp, counter, side, amount, balance, serial, *party in rows]
    return f"{name}.csv", "\n".join([HEAD, *lines, ""]).encode()


def _transfer(named, *, sure):
    """The payer's book with one payment to the payee, and the payee's with its receipt, which names the payer by
    ``named``. ``sure``: by the payee's account and one serial; else by a card of the payee no book explains."""
    rows = _busy()
    stamp, _, side, amount, balance, serial = rows[PLACE]
    assert side == "借"
    rows[PLACE] = stamp, PAYEE if sure else ELSEWHERE, side, amount, balance, serial, "赵六"
    receipt = stamp + timedelta(seconds=0 if sure else 20), named, "贷", amount, Decimal(900) + amount, serial if sure else "SYN-R-1", "钱七"
    other = stamp + timedelta(days=1), "SYN-SHOP", "借", Decimal("4.00"), Decimal(896) + amount, "SYN-R-2"
    return rows, [receipt, other]


def _files(named, sure, together, short=False):
    """``short``: the second number lacks a row amid the others, so that the numbers stay two accounts."""
    ours, theirs = _transfer(named, sure=sure)
    payee = _file("payee", (PAYEE, "赵六", theirs))
    if together:
        return {"both": _file("both", (ACCOUNT, "钱七", ours), (THIRD, "钱七", ours[:30] + ours[31:] if short else ours)), "payee": payee}
    return {"one": _file("one", (ACCOUNT, "钱七", ours)), "two": _file("two", (THIRD, "钱七", ours)), "payee": payee}


def _reads(client, cid):
    """What the canvas and the totals make of the case once its books are read."""
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(cid) is None
    canvas = _canvas(client, cid)
    into = sum(count for source, target, count, _ in canvas["edges"] if target in (PAYEE, ELSEWHERE))
    pending = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    counted = _totals(client, cid)[0]
    return into, len(pending), counted if isinstance(counted, int) else counted["upper"], len({ACCOUNT, THIRD} & set(canvas["nodes"]))


@pytest.mark.parametrize("named", [ACCOUNT, THIRD], ids=["names the first number", "names the second"])
@pytest.mark.parametrize("together,order", [(False, order) for order in permutations(("one", "two", "payee"))]
                         + [(True, order) for order in permutations(("both", "payee"))], ids=str)
def test_a_transfer_is_matched_once_whichever_file_comes_first(client, make_case, named, together, order):
    cid, files = make_case(), _files(named, True, together)
    sources = {name: register(client, cid, files[name]) for name in order}
    assert _reads(client, cid) == (1, 0, 61, 1)
    if not together:
        # The book under either number alone holds the same payment, matched with the same receipt.
        for gone in ("one", "two"):
            assert withdraw(client, cid, sources[gone]) == 200
            # Without the file of the number the receipt names only the serial ties it to the book that stays: that is asked.
            told = named == (THIRD if gone == "one" else ACCOUNT)
            assert _reads(client, cid)[1:3] == ((0, 61) if told else (1, 62)), gone
            sources[gone] = register(client, cid, files[gone])
            assert _reads(client, cid) == (1, 0, 61, 1)


@pytest.mark.parametrize("order", [("both", "payee"), ("payee", "both")], ids=str)
@pytest.mark.parametrize("named", [ACCOUNT, THIRD], ids=["names the first number", "names the second"])
def test_a_transfer_is_matched_once_though_the_two_numbers_stay_two_accounts(client, make_case, named, order):
    cid, files = make_case(), _files(named, True, True, True)
    for name in order:
        register(client, cid, files[name])
    into, asked, counted, _ = _reads(client, cid)
    assert (into, asked, counted) == (1, 0, 61)
    assert not db.q("select 1 from ledger_identities where case_id=?", [cid])


@pytest.mark.parametrize("order", [("both", "payee"), ("payee", "both")], ids=str)
@pytest.mark.parametrize("verdict,after", [("same", (1, 0, 61)), ("separate", (2, 0, 62))])
@pytest.mark.parametrize("named", [ACCOUNT, THIRD], ids=["names the first number", "names the second"])
def test_the_users_answer_goes_with_a_row_two_accounts_print(client, make_case, named, order, verdict, after):
    """And holds when a file of the first number alone arrives after it."""
    cid, files = make_case(), _files(named, False, True, True)
    for name in order:
        register(client, cid, files[name])
    assert _reads(client, cid)[1] == 1
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, verdict, group).status_code == 200
    assert _reads(client, cid)[:3] == after
    register(client, cid, _file("one", (ACCOUNT, "钱七", _transfer(named, sure=False)[0])))
    assert _reads(client, cid)[:3] == after


@pytest.mark.parametrize("verdict,after", [("same", (1, 0, 61, 1)), ("separate", (2, 0, 62, 1))])
@pytest.mark.parametrize("order,answered", [
    (("one", "payee", "two"), 2), (("two", "payee", "one"), 3), (("payee", "one", "two"), 2), (("one", "two", "payee"), 3), (("payee", "two", "one"), 3)], ids=str)
def test_the_users_answer_stands_when_the_second_number_arrives(client, make_case, verdict, after, order, answered):
    """And once either file has left and come back. The answered payment is the one in the file of the number the receipt
    names. While that file is out the answer rests, and the same payment as the other file prints it is asked about, as in
    a case that never had the file: the receipt names its payer beside a number nothing explains. The answer holds again
    with the file."""
    cid, files, sources = make_case(), _files(ACCOUNT, False, False), {}
    for number, name in enumerate(order, 1):
        sources[name] = register(client, cid, files[name])
        if number == answered:
            assert _reads(client, cid)[1] == 1
            [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
            response = _answer(client, cid, verdict, group)
            assert response.status_code == 200, response.text
            assert _reads(client, cid) == after
    assert _reads(client, cid) == after
    for gone in ("one", "two"):
        assert withdraw(client, cid, sources[gone]) == 200
        left = _reads(client, cid)
        assert left[1:3] == ((1, 62) if gone == "one" else after[1:3]), gone
        if gone == "one":
            [asked] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
            assert _printed(cid, asked) == {sources[name]["source_id"] for name in ("two", "payee")}
            # The case reads as if the file had never been in it.
            never = make_case("never")
            for name in order:
                if name != gone:
                    register(client, never, files[name])
            assert left == _reads(client, never)
        sources[gone] = register(client, cid, files[gone])
        assert _reads(client, cid) == after, gone


@pytest.mark.parametrize("spelled,books", [("6222 0000 9999 8888", 1), ("6222-0000-9999-8888", 1), ("6222\u00a00000\u00a099998888", 1),
                                           ("6222 0000 9999 8889", 2)], ids=["spaces", "hyphens", "no-break spaces", "another number"])
@pytest.mark.parametrize("together", [False, True], ids=["two files", "one table"])
def test_a_number_split_otherwise_is_the_same_number_to_two_prints_of_a_book(client, make_case, spelled, books, together):
    """One payment names its other end in groups in one of the two prints: they are one book, and it counts once. A number
    with another digit is another account: that payment counts on both."""
    cid, (rows, _) = make_case(), _transfer(ACCOUNT, sure=False)
    others = [*rows[:PLACE], (*rows[PLACE][:1], spelled, *rows[PLACE][2:]), *rows[PLACE + 1:]]
    for file in ([_file("both", (ACCOUNT, "钱七", rows), (THIRD, "钱七", others))] if together
                 else [_file("one", (ACCOUNT, "钱七", rows)), _file("two", (THIRD, "钱七", others))]):
        register(client, cid, file)
    counted = _reads(client, cid)[2]
    assert counted == len(rows) if books == 1 else counted > len(rows)


def _printed(cid, group):
    """The files that print the rows of a question."""
    return {row["source_id"] for row in db.q("""select s.source_id from mirror_group_members m join flow_sources s
        on s.case_id=m.case_id and s.flow_id=m.flow_id where m.case_id=? and m.group_key=?""", [cid, group["group_key"]])}


@pytest.mark.parametrize("verdict,after", [("same", (1, 0, 61, 1)), ("separate", (2, 0, 62, 1))])
@pytest.mark.parametrize("order", [("two", "payee", "one"), ("payee", "two", "one")], ids=str)
@pytest.mark.parametrize("named,spelled", [(ACCOUNT, ELSEWHERE), (THIRD, ELSEWHERE), (ACCOUNT, "6222 0000 9999 8888")],
                         ids=["names the first number", "names the second", "spelled with spaces"])
def test_the_users_answer_holds_for_another_print_of_the_payment(client, make_case, named, spelled, verdict, after, order):
    """The user answers before the first number arrives. Its file prints the answered payment again and is the print kept:
    the same payment is not asked about twice, nor when that file leaves, for both answered rows stay in the case."""
    cid, files, sources = make_case(), _files(named, False, False), {}
    files["one"] = files["one"][0], files["one"][1].replace(ELSEWHERE.encode(), spelled.encode())
    for name in order[:2]:
        sources[name] = register(client, cid, files[name])
    assert _reads(client, cid)[1] == 1
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, verdict, group).status_code == 200
    alone = _reads(client, cid)
    assert alone[1:3] == after[1:3]
    for _ in range(2):
        sources["one"] = register(client, cid, files["one"])
        assert _reads(client, cid) == after
        assert withdraw(client, cid, sources["one"]) == 200
        assert _reads(client, cid) == alone
    # Without the answered row the case reads as if its file had never been in it.
    register(client, cid, files["one"])
    assert withdraw(client, cid, sources["two"]) == 200
    never = make_case("never")
    for name in ("payee", "one"):
        register(client, never, files[name])
    assert _reads(client, cid) == _reads(client, never)


@pytest.mark.parametrize("actor", ["user", "model"])
@pytest.mark.parametrize("named,first,late", [(ACCOUNT, "two", "one"), (THIRD, "one", "two")], ids=["the first number late", "the second late"])
def test_what_a_models_answer_read_explains_no_print_to_the_number_rule(client, make_case, monkeypatch, named, first, late, actor):
    """The rule that folds without asking hears a person's answer, on every print of the payment, and never a model's."""
    cid, files, heard = make_case(), _files(named, False, False), []
    for name in (first, "payee"):
        register(client, cid, files[name])
    assert _reads(client, cid)[1] == 1
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, "same", group).status_code == 200
    register(client, cid, files[late])
    assert _reads(client, cid) == (1, 0, 61, 1)
    decisions, unmodelled = mirror_pairs._decisions, number_proof._unmodelled
    monkeypatch.setattr(mirror_pairs, "_decisions", lambda *given, **more: {
        key: {**item, "actor": actor} for key, item in decisions(*given, **more).items()})
    monkeypatch.setattr(number_proof, "_unmodelled", lambda *given: heard.append((given[0], unmodelled(*given))) or heard[-1][1])
    with db.transaction():
        mirror_pairs.rebuild(cid)
    ends, explaining = heard[-1]
    # The unexplained number is read as the payee's account on both prints of the payment.
    assert len({flow_id for flow_id, role in ends if role == "payee"}) == 2
    assert explaining == (ends if actor == "user" else {})


def _through(holder, party, count=40, plain=0):
    """Two accounts of one holder: each receipt of the first goes on to the second in the same second, under the serial it
    came in with, and leaves the same balance on both. ``party``: what the second account's book names as the payer.
    ``plain``: rows both books state alike in everything, in days before; the holder pays each of four."""
    alike = [(START - timedelta(days=30) + timedelta(hours=5 * n), COUNTERS[(n + n // 4) % 4], "贷" if n % 2 else "借", Decimal(11 + n), Decimal(5000 + n * 13),
              f"SYN-A-{20301001 + 7919 * n}", "商户") for n in range(plain)]
    first, second = list(alike), list(alike)
    for n in range(count):
        at, amount = START + timedelta(hours=7 * n, seconds=n), Decimal(100 + 7 * n)
        first += [(at, "SYN-PAYSERVICE", "贷", amount, amount, f"SYN-P-{n:03d}", "支付公司"),
                  (at, THIRD, "借", amount, Decimal(0), f"SYN-Q-{n:03d}", holder)]
        second += [(at, *party[:1], "贷", amount, amount, f"SYN-P-{n:03d}", *party[1:]),
                   (at + timedelta(minutes=9), COUNTERS[n % 4], "借", amount, Decimal(0), f"SYN-R-{n:03d}", "商户")]
    return first, second


def _standing(case):
    """The records of the case that are not counted as another."""
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    folded = {row["flow_id"] for row in db.q("select flow_id from same_side_folds where case_id=? and flow_id<>kept_id", [case])}
    return {row["id"] for row in db.q("select id from flows where case_id=?", [case])} - folded


@pytest.mark.parametrize("holder", ["钱七", ""], ids=["holder written", "no holder"])
@pytest.mark.parametrize("one_table", [True, False], ids=["one table", "two files"])
@pytest.mark.parametrize("party", ["names the first", "blank"])
def test_money_that_passes_through_two_accounts_in_one_second_counts_on_both(client, make_case, holder, one_table, party):
    case = make_case()
    first, second = _through(holder, (ACCOUNT, holder) if party == "names the first" else ("", ""))
    files = ([_file("both", (ACCOUNT, holder, first), (THIRD, holder, second))] if one_table
             else [_file("one", (ACCOUNT, holder, first)), _file("two", (THIRD, holder, second))])
    for file in files:
        register(client, case, file)
    assert len(_standing(case)) == 160
    assert not db.q("select 1 from ledger_identities where case_id=?", [case])


@pytest.mark.parametrize("party,twice,asked", [("names the first", 60, 60), ("blank", 0, 40)])
def test_rows_alike_beside_a_pass_through_do_not_hide_it(client, make_case, party, twice, asked):
    """Nine of ten rows of the shorter book lie in the other, the money that passes through among them."""
    case = make_case()
    first, second = _through("钱七", (ACCOUNT, "钱七") if party == "names the first" else ("", ""), plain=60)
    second = [row for row in second if not row[5].startswith("SYN-R")]
    register(client, case, _file("both", (ACCOUNT, "钱七", first), (THIRD, "钱七", second)))
    # Of the money passed on, each receipt and each payment stands. The sixty rows alike count once unless forty others
    # name two parties: two accounts that pay each other do not prove one book, so each counts and is asked about.
    assert len(_standing(case)) == 60 + twice + 40 * 3
    assert not db.q("select 1 from ledger_identities where case_id=?", [case])
    assert undecided_count(case) == asked


@pytest.mark.parametrize("one_table", [True, False], ids=["one table", "two files"])
@pytest.mark.parametrize("plain,count", [(12, 100), (60, 40)], ids=["nearly all of it passes through", "less than half does"])
def test_no_share_of_rows_alike_folds_money_that_passed_through(client, make_case, one_table, plain, count):
    """More than 88 of 100 rows of the second book lie in the first but for the counterparty."""
    case = make_case()
    first, second = _through("钱七", (ACCOUNT, "钱七"), count=count, plain=plain)
    second = [row for row in second if not row[5].startswith("SYN-R")]
    for file in ([_file("both", (ACCOUNT, "钱七", first), (THIRD, "钱七", second))] if one_table
                 else [_file("one", (ACCOUNT, "钱七", first)), _file("two", (THIRD, "钱七", second))]):
        register(client, case, file)
    standing = _standing(case)
    passed = {row["id"] for row in db.q("select id from flows where case_id=? and (trade_no like 'SYN-P%' or trade_no like 'SYN-Q%')", [case])}
    assert len(passed) == 3 * count and passed <= standing
    assert not db.q("select 1 from ledger_identities where case_id=?", [case])


def test_two_complete_counterparties_are_two_postings_though_the_balances_run_through_one(client, make_case):
    """One table, no serial and no seconds: only the counterparty tells the two rows."""
    rows = lambda *listed: [(START + timedelta(minutes=minute), counter, side, Decimal(amount), Decimal(balance), "", "王五")
                            for minute, counter, side, amount, balance in listed]
    case = make_case()
    register(client, case, _file("one", (ACCOUNT, "钱七", rows(
        (0, "6222000033334444", "贷", 100, 100), (9, "6222000055556666", "借", 20, 80), (9, "6222000055556666", "贷", 20, 100),
        (9, "6222000077778888", "借", 20, 80), (20, "6222000033334444", "贷", 5, 105)))))
    folded = db.q("select 1 from same_side_folds where case_id=? and flow_id<>kept_id", [case])
    assert not folded and len({row["payee_account"] for row in db.q(
        "select payee_account from effective_flows where case_id=? and amount=20 and payer_account=?", [case, ACCOUNT])}) == 2
