"""Where two printed rows may be one payment and nothing proves otherwise, both count and the user is asked: equal rows of two
own numbers in every form, a number on one row beside a counterparty on the other, and an original that cannot be read.
Each case is a couple of accounts of its own. Synthetic files only."""
from datetime import timedelta
from itertools import product
from pathlib import Path

import pytest

from app import account_identity, db, same_side_pairs
from test_near_times import DAY, PEER, account, book, brought, counted, payment

HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,交易流水号,余额"


def lines(own, rows, balance="moving"):
    return "".join("\n" + ",".join([str(row["at"]), own, row["peer"], row["side"], f"{row['amount']}.00", row["number"],
                                    {"moving": f"{row['balance']}.00", "still": "5000.00", "zero": "0.00", "none": ""}[balance]]) for row in rows)


def twin(index):
    return f"6227003{index * 6101 + 977:012}"


def verdicts(case):
    return {row["left_key"]: (row["verdict"], row["detail"]) for row in
            db.q_raw("select left_key,verdict,detail from ledger_identity_pairs where case_id=?", [case])}


def questions(case):
    return [tuple(sorted((row["one"], row["other"]))) for row in db.q_raw("""select a.self_account one,b.self_account other
        from same_side_group_pairs p join flows a on a.case_id=p.case_id and a.id=p.left_id join flows b on b.case_id=p.case_id and b.id=p.right_id
        where p.case_id=? and p.judged is null""", [case])]


FORMS = list(product(("moving", "still", "zero", "none"), ("issued", "batch", "none"), (3, 12)))


@pytest.mark.parametrize("files", [2, 1], ids=["two files", "one table"])
def test_equal_rows_of_two_own_numbers_are_asked_in_every_form(client, make_case, files):
    case, couples = make_case("copies"), []
    for index, (balance, numbers, count) in enumerate(FORMS):
        rows = book(index + 1, [DAY + timedelta(hours=9 * turn, seconds=7 * turn) for turn in range(count)], numbers="batch" if numbers == "batch" else "issued")
        rows = [{**row, "number": "" if numbers == "none" else row["number"], "peer": f"60009900000000{100 + turn % 7:05}"} for turn, row in enumerate(rows)]
        couples.append((account(index), twin(index), rows, balance))
    if files == 2:
        brought(client, case, {one: HEAD + lines(one, rows, balance) for one, _, rows, balance in couples},
                {other: HEAD + lines(other, rows, balance) for _, other, rows, balance in couples})
    else:
        brought(client, case, {one: HEAD + lines(one, rows, balance) + lines(other, rows, balance) for one, other, rows, balance in couples})
    count = lambda couple: db.q_raw("""select count(distinct coalesce(m.kept_id,f.id)) n from flows f left join fact_fold_members m
        on m.case_id=f.case_id and m.flow_id=f.id where f.case_id=? and f.self_account in (?,?)""", [case, *couple])[0]["n"]
    asked = questions(case)
    for form, (one, other, rows, _) in zip(FORMS, couples):
        # Once, or as often as printed and asked for each payment too many; never fewer than were paid.
        paid = count((one, other))
        assert len(rows) <= paid <= 2 * len(rows) and asked.count(tuple(sorted((one, other)))) == paid - len(rows), form


def test_what_one_payer_pays_two_accounts_alike_is_not_asked(client, make_case):
    """Wages of two people on one day of the month, in one second and of one amount: each has rows of its own between them."""
    case, times = make_case("wages"), [DAY + timedelta(days=30 * month) for month in range(12)]
    files = []
    for index in range(2):
        rows = [payment(at, 5000 + 100 * (month % 5), 0, side="贷") for month, at in enumerate(times)]
        rows += [payment(at + timedelta(days=2 + index, minutes=turn), 100 + 13 * turn + index, 0, peer=f"60009900000000{200 + index:05}")
                 for turn, at in enumerate(times)]
        files.append({account(index): HEAD + lines(account(index), sorted(rows, key=lambda row: row["at"]), "none")})
    brought(client, case, *files)
    assert counted(case) == {account(0): (24, 0), account(1): (24, 0)}


def test_one_payment_under_two_own_numbers_is_asked_by_its_transaction_number(client, make_case):
    """One row is no stretch: a number the bank issued tells it all the same, unless it stands under a third own number or the
    rows name two counterparties; without a number nothing tells it."""
    case, said = make_case("one row"), {"number": 1, "batch": 0, "two parties": 0, "no number": 0}
    files = [{}, {}]
    for index, kind in enumerate(said):
        [row] = book(index + 1, [DAY + timedelta(hours=index)])
        row = {**row, "number": "" if kind == "no number" else row["number"]}
        files[0][account(index)] = HEAD + lines(account(index), [row], "none")
        files[1][twin(index)] = HEAD + lines(twin(index), [{**row, "peer": "6000990000000000043"} if kind == "two parties" else row], "none")
        if kind == "batch":
            files[1][account(90)] = HEAD + lines(account(90), [{**row, "amount": row["amount"] + 5}], "none")
    brought(client, case, *files)
    found = counted(case)
    for index, (kind, asked) in enumerate(said.items()):
        assert found[account(index)][0] + found[twin(index)][0] == 2, kind
        assert questions(case).count(tuple(sorted((account(index), twin(index))))) == asked, kind


@pytest.mark.parametrize("files", [2, 3])
def test_a_number_on_one_print_and_a_counterparty_on_the_other_are_asked(client, make_case, files):
    prints = [(number, party) for number in (0, 1) for party in (0, 1)]
    case, forms = make_case("torn"), list(product(prints, repeat=files))
    texts = [{} for _ in range(files)]
    for index, form in enumerate(forms):
        [row] = book(index + 1, [DAY])
        for text, (number, party) in zip(texts, form):
            text[account(index)] = HEAD + lines(account(index), [{**row, "number": row["number"] if number else "", "peer": PEER if party else ""}], "none")
    brought(client, case, *texts)
    found = counted(case)
    for index, form in enumerate(forms):
        paid, asked = found[account(index)]
        assert paid >= 1 and asked >= paid - 1, form
        if {(0, 1), (1, 0)} == set(form):
            assert paid > 1, form


def test_two_rows_of_one_file_that_write_different_things_stay_two(client, make_case):
    case, [row] = make_case("one file"), book(1, [DAY])
    brought(client, case, {account(0): HEAD + lines(account(0), [{**row, "peer": ""}, {**row, "number": ""}], "none")})
    assert counted(case)[account(0)][0] == 2 and same_side_pairs._number_or_party(case) == (set(), {})


def without_originals():
    gone = [path for path in Path(db.DATA_DIR).rglob("*") if path.is_file() and path.open("rb").read(2) == b"PK"]
    for path in gone:
        path.unlink()
    assert gone


def compared_again(case):
    db.x("update ledger_identity_state set policy='earlier' where case_id=?", [case])
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(case) is None


def test_an_original_that_cannot_be_read_proves_no_difference(client, make_case):
    """One table lists a book without a balance under two numbers, which only its cells show. Without them the earlier answer
    stands; where there is none, each row counts and is asked."""
    case, rows = make_case("cells"), book(1, [DAY + timedelta(hours=9 * turn, seconds=7 * turn) for turn in range(120)])
    rows = [{**row, "peer": f"60009900000000{100 + turn % 7:05}"} for turn, row in enumerate(rows)]
    one, other = account(0), twin(0)
    brought(client, case, {one: HEAD + lines(one, rows, "none") + lines(other, rows, "none")})
    paid = lambda: db.q_raw("select count(distinct coalesce(m.kept_id,f.id)) n from flows f left join fact_fold_members m "
                            "on m.case_id=f.case_id and m.flow_id=f.id where f.case_id=?", [case])[0]["n"]
    assert verdicts(case)[one][1].endswith("bar=row_for_row") and (paid(), questions(case)) == (120, [])
    without_originals()
    compared_again(case)
    assert verdicts(case)[one][1].endswith("bar=row_for_row") and (paid(), questions(case)) == (120, [])
    db.x("delete from ledger_identity_pairs where case_id=?", [case])
    compared_again(case)
    assert verdicts(case)[one][0] == account_identity.UNREAD_CELLS and (paid(), len(questions(case))) == (240, 120)


@pytest.mark.parametrize("files", [2, 1], ids=["two files", "one table"])
def test_money_that_goes_on_to_the_holders_next_account_is_two_payments_nobody_asks_about(client, make_case, files):
    """It comes to one account, leaves it and comes to the next in one second: the two receipts write one number, second,
    amount and balance. The other party tells them; where the second receipt names nobody, the payment between them does."""
    case, said = make_case("goes on"), {}
    texts = [{}, {}]
    for index, (named, numbers, late, times) in enumerate(product((True, False), ("one", "counters", "none"), (0, 4), (1, 5))):
        one, other, sides = account(index), twin(index), ([], [])
        for turn in range(times):
            at, amount = DAY + timedelta(days=turn, seconds=11 * turn), 3000 + 170 * turn + index
            number = {"one": str(815_000_000_000_000_000 + 7_919_000_033 * (100 * index + turn)), "none": ""}.get(numbers)
            tell = lambda side: str(10 * side + turn) if number is None else number
            beyond = f"60009900000000{300 + turn:05}"
            sides[0].extend([payment(at, amount, amount, tell(1), beyond, "贷"), payment(at, amount, 0, tell(1), other)])
            at += timedelta(seconds=late)
            sides[1].extend([payment(at, amount, amount, tell(4), one if named else "", "贷"),
                             payment(at + timedelta(hours=1), amount, 0, "" if number == "" else f"{number or 7}9", beyond)])
        said[one] = said[other] = 2 * times, 0
        if files == 1 and not named and not late and numbers != "counters":
            # One table that names the payer on one receipt alone: asked since the ruling of 2026-12-26 (``_two_numbers``).
            said[one] = 2 * times, times
        texts[0][one] = HEAD + lines(one, sides[0]) + (lines(other, sides[1]) if files == 1 else "")
        texts[1][other] = HEAD + lines(other, sides[1])
    brought(client, case, *texts[:files])
    assert counted(case) == said


@pytest.mark.parametrize("files", [2, 1], ids=["two files", "one table"])
def test_rows_of_one_book_that_name_the_holders_other_number_are_asked(client, make_case, files):
    """Cash of the same amount with the holder's other card, on some rows or on all: no money went on, each row is printed
    twice. The import shows nobody where a row names the account itself."""
    case, couples, texts = make_case("own card"), [], [{}, {}]
    for index, (named, balance, numbers, late) in enumerate(product(("some", "beside each", "all"), ("moving", "none"), ("issued", "none"), (0, 4))):
        if (balance, numbers, late) == ("none", "none", 4):
            continue  # the named limit
        one, other, rows = account(index), twin(index), []
        for turn in range(9):
            at, amount = DAY + timedelta(days=2 * turn, seconds=11 * turn), 1000 + 37 * turn + index
            number = "" if numbers == "none" else str(615_000_000_000_000_000 + 7_919_000_033 * (100 * index + turn))
            rows.append(payment(at, amount, 90000 - turn, number, other if named == "all" else PEER, "借"))
            if named == "beside each" or named == "some" and turn % 3 == 0:
                rows.append(payment(at + timedelta(hours=1), amount, 91000 - turn, number and str(int(number) + 53_000_017), other, "贷"))
        again = [{**row, "at": row["at"] + timedelta(seconds=late)} for row in rows]
        texts[0][one] = HEAD + lines(one, rows, balance) + (lines(other, again, balance) if files == 1 else "")
        texts[1][other] = HEAD + lines(other, again, balance)
        couples.append(((named, balance, numbers, late), one, other, len(rows)))
    brought(client, case, *texts[:files])
    asked, count = questions(case), counted(case)
    assert not [(form, count[one], count[other]) for form, one, other, rows in couples
                if asked.count(tuple(sorted((one, other)))) != rows or count[one][0] != rows or count[other][0] != rows]


@pytest.mark.parametrize("late", [timedelta(seconds=41), None], ids=["41 s", "day"])
def test_one_number_of_the_banks_own_under_two_own_numbers_of_one_table_is_asked(client, make_case, late):
    case, rows = make_case("one table"), book(5, [DAY + timedelta(hours=9 * turn, seconds=7 * turn) for turn in range(5)])
    other = [{**row, "at": f"{row['at']:%Y-%m-%d}" if late is None else row["at"] + late} for row in rows]
    brought(client, case, {account(0): HEAD + lines(account(0), rows, "none") + lines(twin(0), other, "none")})
    assert len(questions(case)) == 5


def two_books(rows, clock, numbers):
    """The rows of one book as two files print them, and the heading of the second."""
    head = HEAD.replace("交易时间", "记账时间") if clock == "booked" else HEAD
    shift = {"41 s": timedelta(seconds=41), "8 h": timedelta(hours=8), "booked": timedelta(minutes=7)}.get(clock, timedelta())
    number = {"issued": lambda row, turn: row["number"], "counter": lambda row, turn: str(11 + turn), "none": lambda row, turn: ""}
    first = [{**row, "number": number[numbers[0]](row, turn)} for turn, row in enumerate(rows)]
    second = [{**row, "number": number[numbers[1]](row, turn), "at": f"{row['at'] + shift:%Y-%m-%d}" if clock == "day" else row["at"] + shift}
              for turn, row in enumerate(rows)]
    return first, second, head


CLOCKED = [form for form in product(("two", "one"), ("same", "41 s", "8 h", "day", "booked"),
                                    (("issued", "issued"), ("issued", "counter"), ("counter", "counter"), ("none", "none")), ("moving", "none"))
           # The named limit: other clocks, no number of the bank's own on both and no balance that moves.
           if form[3] == "moving" or form[2] == ("issued", "issued") or form[1] == "same" or form[0] == "one" and form[1] != "8 h"]


@pytest.mark.parametrize("part", range(2))
def test_other_clocks_and_counters_do_not_hide_that_two_files_may_print_one_book(client, make_case, part):
    """Under one own number or two unlike ones: a counter beside a number of the bank's own is no proof of two payments."""
    case, couples, texts = make_case("clocks"), [], [{}, {}]
    for index, form in enumerate(CLOCKED[part::2]):
        owns, clock, numbers, balance = form
        rows = book(index + 1, [DAY + timedelta(hours=9 * turn, seconds=7 * turn) for turn in range(5)])
        rows = [{**row, "peer": f"60009900000000{100 + turn:05}"} for turn, row in enumerate(rows)]
        one, other = account(index), twin(index) if owns == "two" else account(index)
        first, second, head = two_books(rows, clock, numbers)
        texts[0][one], texts[1][other] = HEAD + lines(one, first, balance), head + lines(other, second, balance)
        couples.append((form, one, other))
    brought(client, case, *texts)
    asked, silent = questions(case), []
    for form, one, other in couples:
        paid = db.q_raw("""select count(distinct coalesce(m.kept_id,f.id)) n from flows f left join fact_fold_members m
            on m.case_id=f.case_id and m.flow_id=f.id where f.case_id=? and f.self_account in (?,?)""", [case, one, other])[0]["n"]
        if not 5 <= paid <= 10 or asked.count(tuple(sorted((one, other)))) != paid - 5:
            silent.append((form, paid, asked.count(tuple(sorted((one, other))))))
    assert not silent


def test_a_short_counter_beside_an_eleven_digit_number_is_asked(client, make_case):
    """Two rows equal in second, amount, direction and balance among others that write one number in both files."""
    case, rows = make_case("counter"), book(3, [DAY + timedelta(hours=9 * turn) for turn in range(12)])
    rows = [{**row, "number": str(48_100_000_000 + 7_919_033 * turn * turn)} for turn, row in enumerate(rows)]
    other = [{**row, "number": str(20 + turn)} if turn in (4, 9) else row for turn, row in enumerate(rows)]
    brought(client, case, {account(0): HEAD + lines(account(0), rows)}, {twin(0): HEAD + lines(twin(0), other)})
    assert [paid for paid, _ in counted(case).values()] == [12, 12] and len(questions(case)) == 12


def test_two_numbers_of_the_banks_own_are_two_payments(client, make_case):
    case, rows = make_case("two numbers"), book(3, [DAY + timedelta(hours=9 * turn) for turn in range(5)])
    other = [{**row, "number": row["number"][::-1].replace("0", "5"), "at": row["at"] + timedelta(seconds=41)} for row in rows]
    brought(client, case, {account(0): HEAD + lines(account(0), rows)}, {twin(0): HEAD + lines(twin(0), other)})
    assert not questions(case)
