"""Where two printed rows may be one payment and nothing proves otherwise, both count and the user is asked: equal rows of two
own numbers in every form, a number on one row beside a counterparty on the other, and an original that cannot be read.
Each case is a couple of accounts of its own. Synthetic files only."""
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from itertools import combinations, product
from pathlib import Path

import pytest

from app import account_identity, db, same_side_pairs
import test_folder_evidence as folder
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
    """One table lists a book under two numbers with few balances, which only its cells show to be one. Without them the earlier
    answer stands; where there is none, each row counts and is asked."""
    case, rows = make_case("cells"), book(1, [DAY + timedelta(hours=9 * turn, seconds=7 * turn) for turn in range(120)])
    # The bank's number stands on fifteen rows, which leave five balances; the other rows bear none, and balances of their own.
    # The last states no balance, so that the rule for two files finds no one book either.
    rows = [{**row, "peer": f"60009900000000{100 + turn % 7:05}", **({"balance": 50000 + 100 * (turn // 8 % 5)} if turn % 8 == 0 else
             {"balance": 60000 + 7 * turn, "number": ""})} for turn, row in enumerate(rows)]
    one, other = account(0), twin(0)
    brought(client, case, {one: HEAD + (lines(one, rows) + lines(other, rows)).replace(",60833.00", ",")})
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


def test_five_equal_facts_alone_never_lose_a_payment(client, make_case):
    """One run of a bank pays two new accounts of a holder alike, under one number: second, amount, direction, balance and
    number are one, and the payments are two. Each counts and is asked, unless two rows name two payers."""
    case, couples, said = make_case("five facts"), {}, []
    for index, (days, balance, payer) in enumerate(product((1, 6), ("the amount", "running up"), ("one", "none", "two"))):
        one, other = account(index), twin(index)
        rows = [payment(DAY + timedelta(days=30 * turn, seconds=11 * turn), 1500 + index, (1500 + index) * (1 if balance == "the amount" else turn + 1),
                        str(815_000_000_000_000_000 + 7_919_000_033 * (100 * index + turn)), "" if payer == "none" else PEER, "贷") for turn in range(days)]
        again = [{**row, "peer": "6000990000000999"} if payer == "two" else row for row in rows]
        listed = (lines(one, rows) + lines(other, again)).split("\n")[1:]
        couples[one] = "\n".join([HEAD + ",本方户名", *(f"{line},合成户{index}" for line in listed)])
        said += [(one, (days, 0 if payer == "two" else days)), (other, (days, 0))]
    brought(client, case, couples)
    assert counted(case) == dict(said)
    # Ten rows of 1507.00 resemble a balance but were not shown to be one.
    # Five of the 28 candidate pairs have both rows subject to this question.
    from test_confirmed_totals import shown
    from app import source_ledger
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert (stats["flows"], stats["amount_totals"]) == (84, [{"currency": "CNY", "amount": "126642.00"}])
    assert shown(stats["certainty"]) == (51, "76907.00", 33, "49735.00")
    assert len(questions(case)) == 28
    status = [row for row in source_ledger.open_questions(int(case)) if row["field"] == "status" and row["state"] == "counted"]
    assert len(status) == 10
    expected = db.q_raw("""select id from flows where case_id=? and amount=1507
        qualify row_number() over (partition by self_account order by trade_time)>1""", [case])
    assert {int(row["flow_id"]) for row in status} == {row["id"] for row in expected}


def dealings(kind, count, index, number=lambda index, turn: 815_000_000_000_000_000 + 7_919_000_033 * (1000 * index + turn)):
    """The rows two numbers of one table share, for ``test_only_the_holders_own_dealings_prove_one_book``."""
    kind, once_a_day, alone = kind.removesuffix(" at one hour").removesuffix(" with one"), not kind.endswith(OWN) and not kind.endswith("with one"), kind.endswith("with one")
    held, rows = {"opening": 70123 + index, "both ways": 70123 + index, "swept": 0}.get(kind, 0), []
    for turn in range(count):
        out = kind in ("both ways", "own payments", "swept", "one party paid") and turn % 2 == 1
        amount = rows[-1]["amount"] if out and kind == "swept" else 5000 + index + (turn if kind == "the amount" else 0) if kind in ("wages", "the amount", "still") else 1500 + index + 13 * turn - 700 * out
        held += -amount if out else amount
        peer = f"60009900000000{400 + (turn if kind == 'own payments' else 1 + (turn // 2 % 4 if kind == 'both ways' and not alone else 0) if out else 0) % 13:05}"
        rows.append(payment(DAY + (timedelta(days=turn, seconds=11 * turn) if once_a_day else timedelta(hours=5 * turn)), amount, amount if kind == "the amount" else 5000 if kind == "still" else held,
                            str(number(index, turn)), peer, "借" if out else "贷"))
    return rows


# A batch may do all of these to two accounts of one holder, or a standing order once a day; what is paid at many hours it cannot.
BATCHES = ("the amount", "wages", "other amounts", "opening", "swept", "still", "one party paid", "own payments at one hour", "both ways at one hour", "both ways with one")
OWN = ("own payments", "both ways")


# What the bank issued, a few digits, a counter, and one number for a whole batch.
NUMBERED = {"issued": lambda index, turn: 815_000_000_000_000_000 + 7_919_000_033 * (1000 * index + turn), "short": lambda index, turn: 20011 + 97 * turn,
            "a counter": lambda index, turn: 12 + turn, "one batch": lambda index, turn: 70211 + index}


@pytest.mark.parametrize("number", NUMBERED)
def test_only_the_holders_own_dealings_prove_one_book(client, make_case, number):
    """What one table lists under two numbers of one holder, alike in every cell. Two accounts one batch pays alike look so,
    however many rows there are: each counts, and is asked (rulings of 2026-12-29). So does what one party alone is paid, at whatever
    hours. Payments at many hours of the day to many parties, or to four beside balances that do not follow from the amounts, prove one book, whatever number the rows bear. The list of accounts and that of transactions say the same."""
    case, text, said, couples = make_case("batches"), {}, {}, []
    for index, (kind, count) in enumerate(product(BATCHES + OWN, (12, 40, 110))):
        one, other, rows = account(index), twin(index), dealings(kind, count, index, NUMBERED[number])
        listed = "".join(lines(own, rows) for own in (one, other)).split("\n")[1:]
        text[one] = "\n".join([HEAD + ",本方户名", *(f"{line},合成户{index}" for line in listed)])
        once = kind in OWN and (count > 12 or kind == "both ways")  # Twelve rows hold too few payments to tell their parties.
        said[one] = count, 0 if once else count
        couples.append((one, other, count, once))
        if not once:
            said[other] = count, 0
    brought(client, case, text)
    told = counted(case)
    assert {own: told[own] for own in said} == said
    lists_agree(client, case, [own for couple in couples for own in couple])


def lists_agree(client, case, accounts):
    """The list of accounts gives for each number what its rows in the list of transactions sum to: a row folded into another
    row of the same number is left out, and one folded into a row of another number stands there with the row it counts as."""
    items = {}
    while len(items) < client.get("/api/account-registry", params={"case_id": case}).json()["total"]:
        items |= {item["account"]: item for item in client.get("/api/account-registry", params={
            "case_id": case, "with_activity": True, "page": len(items) // 100 + 1, "page_size": 100}).json()["items"]}
    for own in accounts:
        rows, page = {}, 0
        while not page or len(rows) < found["total"]:
            found = client.get(f"/api/v1/cases/{case}/flows", params={"account": own, "page": (page := page + 1), "page_size": 200}).json()
            rows |= {row["id"]: row for row in found["items"]}
        folded = [row for row in rows.values() if row["same_side_role"] == "folded"]
        assert all(row["same_side_kept_id"] in rows for row in folded), own
        mine = [row for row in rows.values() if row["self_account"] == own and not (
            row in folded and rows[row["same_side_kept_id"]]["self_account"] == own)]
        # A number that is one account with another is listed under that one.
        told = items.get(own, {"cnt": 0, "in_totals": [], "out_totals": []})
        sums = [sum(Decimal(row["amount"]) for row in mine if row[side] == own) for side in ("payee_account", "payer_account")]
        assert told["cnt"] == len(mine), own
        assert [sum(Decimal(total["amount"]) for total in told[side]) for side in ("in_totals", "out_totals")] == sums, own


@pytest.mark.parametrize("last", [False, True], ids=["account table first", "account table last"])
def test_a_card_and_its_account_are_one_book_by_the_account_table(client, make_case, last):
    """The account table writes the two numbers as card and account: five equal facts are one payment, few or many."""
    for kind, count in (("the amount", 1), ("the amount", 3), ("wages", 24), ("own payments", 40)):
        case, own, card, rows = make_case(f"{kind} {count}"), account(1), "6222021001116245702", dealings(kind, count, 1)
        def table_of_accounts():
            stated = folder.table("account", [folder.account(own, card)])
            sent = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("accounts.zip", folder.archive([
                ("SYN-R1/Synthetic bank账户信息.csv", stated),
                ("scope.csv", folder.table("task", [{"请求单号": "SYN-R1", "银行名称": "Synthetic bank"}]))]))})
            assert folder.complete(client, case, sent.json())["stage"] == "done"
        if not last:
            table_of_accounts()
        text = [line for number in (own, card) for line in lines(number, rows).split("\n")[1:]]
        brought(client, case, {own: "\n".join([HEAD + ",本方户名", *(line + ",合成户" for line in text)])})
        if last:
            table_of_accounts()
            assert account_identity.wait_idle(60)
        assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == count, (kind, count)
        assert same_side_pairs.undecided_count(int(case)) == 0, (kind, count)
        lists_agree(client, case, (own, card))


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


@pytest.mark.parametrize("form", ["one table", "two files"])
@pytest.mark.parametrize("balance", ["none", "still", "zero", "two accounts", "funded alike"])
def test_a_payroll_split_in_halves_over_two_accounts_is_asked(client, make_case, balance, form):
    """A company pays its people half from each of two accounts: party, amount, second and number are alike, and only the balances
    could tell the two apart (decision of 2026-12-29). Where they don't, each half counts and is asked. No payment is lost.
    ``funded alike``: half of the money came to each as well, so that the balances agree in every row."""
    case, rows, held = make_case("halves"), [], 900_000
    for month, person in product(range(4), range(5)):
        if balance == "funded alike" and not person:
            held += (amount := 25_000 + 1000 * month)
            rows.append(payment(DAY + timedelta(days=30 * month, hours=-3), amount, held, str(816_000_000_000_000_000 + 7_919_000_033 * month), "600099900000000977"))
        held -= (amount := 4000 + 317 * person + 53 * month)
        rows.append(payment(DAY + timedelta(days=30 * month, seconds=person), amount, held, str(815_000_000_000_000_000 + 7_919_000_033 * len(rows)),
                            f"6000990000000{400 + person:04}", "借"))
    half = [{**row, "balance": row["balance"] + 1700} for row in rows] if balance == "two accounts" else rows
    written = balance if balance in ("none", "still", "zero") else "moving"
    one, other = lines(account(0), rows, written), lines(twin(0), half, written)
    if form == "one table":
        brought(client, case, {account(0): HEAD + one + other})
    else:
        brought(client, case, {account(0): HEAD + one}, {twin(0): HEAD + other})
    assert [paid for paid, _ in counted(case).values()] == [len(rows)] * 2
    if balance != "two accounts":
        assert len(questions(case)) == len(rows)


# When the people of one payroll are paid, how many there are and how many months it goes on, and whether rows bear a number and a name.
PAYROLLS = [(pace, 15, 1, number, True) for pace in ("one second", "seconds", "minutes", "days alone") for number in (True, False)]
PAYROLLS += [("all day", 40, 4, False, True), ("seconds", 15, 4, False, True), ("seconds", 20, 6, True, True), ("days alone", 20, 6, False, True), ("minutes", 20, 6, True, False)]
# Three paydays at three hours, and six at six: the run takes its hour with it.
PAYROLLS += [("another hour", 15, 3, True, True), ("another hour", 15, 6, False, True), ("another hour, to the minute", 15, 6, False, True)]
# A firm of two or three people: no run (review of 2026-12-29).
PAYROLLS += [("another hour", 2, 6, False, True), ("another hour", 2, 12, True, True), ("another hour", 3, 12, False, True)]
PACE = {"another hour": timedelta(seconds=1), "another hour, to the minute": timedelta(), "one second": timedelta(), "seconds": timedelta(seconds=1), "minutes": timedelta(minutes=4), "all day": timedelta(minutes=9), "days alone": timedelta()}


def payroll(index, pace, people, months, number, named):
    """One of two accounts a company funds alike and pays its people half from: the other is the same in every cell."""
    rows, held = [], 70_123 + index
    for month in range(months):
        start = DAY + timedelta(days=30 * month, hours=2 + (month if pace.startswith("another hour") else 0))
        start = start.replace(second=0) if pace.endswith("minute") else start
        paid = [3000 + 317 * person + 53 * month + index for person in range(people)]
        for amount, peer, way in [(sum(paid) + 211 * month, f"6000990000000{970 + month % 2}", "贷"), *(
                (amount, f"6000990000000{400 + person}" if named else "", "借") for person, amount in enumerate(paid))]:
            held += amount if way == "贷" else -amount
            at = start - timedelta(hours=1) if way == "贷" else start + len(rows) * PACE[pace]
            rows.append(payment(at.date() if pace == "days alone" else at, amount, held,
                                str(815_000_000_000_000_000 + 7_919_000_033 * (1000 * index + len(rows))) if number else "", peer, way))
    return rows


def daily(index):
    """One holder's dealings, who on three days also pays three parties within a minute."""
    rows, held = [], 90_123 + index
    for turn in range(70):
        burst = turn // 10 if turn % 10 in (1, 2, 3) and turn < 30 else None
        at = DAY + (timedelta(days=100 + burst, seconds=20 * (turn % 10)) if burst is not None else timedelta(hours=7 * turn))
        rows.append((at, 40 + 13 * turn + index, "贷" if burst is None and turn % 2 else "借", f"6000990000000{300 + turn % 9}"))
    told = []
    for turn, (at, amount, way, peer) in enumerate(sorted(rows)):
        held += amount if way == "贷" else -amount
        told.append(payment(at, amount, held, str(815_000_000_000_000_000 + 7_919_000_033 * (1000 * index + turn)), peer, way))
    return told


def private(index, kind):
    """What one holder pays once a day, never twice, to nine parties: ``passes on`` leaves nothing each time, ``three currencies``
    keeps a balance in each."""
    rows, held = [], Counter({unit: 0 if kind == "passes on" else 70_123 + index for unit in ("CNY", "USD", "EUR")})
    for turn in range(90):
        unit = ("CNY", "USD", "EUR")[turn // 2 % 3] if kind == "three currencies" else "CNY"
        at, out = DAY + timedelta(days=turn // 2, hours=turn // 2 * 5 % 13 + 3 * (turn % 2), seconds=7 * turn), turn % 2 == 1
        amount = held[unit] if out and kind == "passes on" else 900 + 13 * turn + index
        held[unit] += -amount if out else amount
        rows.append((payment(at, amount, held[unit], str(20011 + turn), f"6000990000000{300 + turn // 2 % 9}", "借" if out else "贷"), unit))
    return rows


def test_a_holder_who_pays_once_a_day_has_one_book(client, make_case):
    """Hours of the day tell the holder over all days together, and a balance of 0 is a balance (rulings of 2026-12-29)."""
    case, text = make_case("private"), {}
    for index, kind in enumerate(("once a day", "passes on", "three currencies")):
        text[account(index)] = HEAD + ",币种,本方户名" + "".join(
            f"{lines(own, [row])},{unit},合成户{index}" for own in (account(index), twin(index)) for row, unit in private(index, kind))
    brought(client, case, text)
    counted(case)
    assert not questions(case) and client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 3 * 90


def paid_daily(index, parties=5, batch=1, payer="合成付款人甲"):
    """Payments of one hour, every second day to another party, beside a balance that never moves; every ninth row bears no number.
    One row in the middle is what ``payer`` pays the holder."""
    return [payment(DAY + timedelta(days=turn // batch, seconds=turn), 700 + 13 * turn + index, 0,
                    "" if turn % 9 == 8 else str(815_000_000_000_000_000 + 7_919_000_033 * (1000 * index + turn // batch)),
                    f"6000990000000{500 + (9 if turn == 20 and payer else turn % parties)}", "贷" if turn == 20 and payer else "借")
            | {"name": payer if turn == 20 and payer else "合成收款人乙"} for turn in range(48)]


# What the column of the numbers is called, the rows, and whether they are one book.
NUMBER_FORMS = {"the bank's": ("交易流水号", {}, True), "a voucher's": ("凭证号", {}, False), "unnamed": ("流水号", {}, False),
                "a batch's": ("交易流水号", {"batch": 2}, False), "one party": ("交易流水号", {"parties": 1}, False),
                "blank in one": ("交易流水号", {}, False), "another in one": ("交易流水号", {}, False),
                "no receipt": ("交易流水号", {"payer": ""}, False), "the holder's transfer": ("交易流水号", {"payer": "own"}, False),
                "a row more": ("交易流水号", {}, False)}


@pytest.mark.parametrize("forms", [("the bank's", "a batch's", "one party", "blank in one", "another in one", "no receipt", "the holder's transfer", "a row more"), ("a voucher's",), ("unnamed",)],
                         ids=lambda forms: forms[0])
def test_the_banks_own_numbers_prove_one_book(client, make_case, forms):
    """Beside a balance that says nothing, and at one hour of the day. The bank gives two payments two numbers; what a company's
    program writes, or a batch, stands on both halves of what it pays from two accounts. So may the bank's own number of one
    instruction: either list holds every row of the other, and what another party pays the holder (rulings of 2026-12-29)."""
    case, text, said, asked = make_case("numbers"), {}, {}, 0
    for index, form in enumerate(forms):
        column, how, once = NUMBER_FORMS[form]
        rows, one, other = paid_daily(index, **how | ({"payer": f"合成户{index}"} if "payer" in how and how["payer"] else {})), account(index), twin(index)
        second = [{**row, "number": {"blank in one": "", "another in one": row["number"][::-1]}[form]} if turn == 5 and form.endswith("in one") else row for turn, row in enumerate(rows)][:47 if form == "a row more" else 48]
        text[one] = "\n".join([HEAD.replace("交易流水号", column) + ",本方户名,对方户名", *(
            f"{line},合成户{index},{row['name']}" for line, row in zip((lines(one, rows) + lines(other, second)).split("\n")[1:], rows + second))])
        said[form] = one, other, once, len(second)
    brought(client, case, text)
    told = counted(case)
    waiting = Counter(questions(case))
    # Only a heading that names the bank's own number counts, however the column was mapped.
    headed = {name: account_identity._bank_serial([{"field": "trade_no", "raw": "8150079190", "column": name}], "8150079190")
              for name in ("交易流水号", "核心流水号", "流水号", "凭证号", "凭证号码", "业务流水号", "订单号")}
    assert [name for name, own in headed.items() if own] == ["交易流水号", "核心流水号"]
    for form, (one, other, once, held) in said.items():
        assert (told[one][0], told[other][0]) == (48, 48 if once else held) and (waiting[tuple(sorted((one, other)))] == 0) == once, form


@pytest.mark.parametrize("column", ["凭证号", "凭证号码", "订单号", "交易流水号"])
def test_a_payroll_in_halves_under_one_number_loses_no_half(client, make_case, column):
    """The voucher or the order a company writes stands on both halves of a wage, and what is paid in one run proves nothing
    under the bank's own number either: people paid from two accounts funded alike, 15 in a run and four an hour apart. The same
    four under the bank's own numbers are one book."""
    case, text, whole = make_case("halves"), {}, {}
    for index, pace in enumerate(("another hour", "hours apart")):
        rows = payroll(index, "another hour", 15 if pace == "another hour" else 4, 6, True, True)
        if pace == "hours apart":  # No run, and the balance never moves: the number alone is left to tell.
            rows = [{**row, "at": row["at"] + timedelta(hours=turn % 5), "balance": 0} for turn, row in enumerate(rows)]
        head, *told = listed([(account(index), rows), (twin(index), rows)]).split("\n")
        text[account(index)] = "\n".join([head.replace("交易流水号", column) + ",本方户名,对方户名", *(
            f"{line},合成户{index},{'合成拨款人甲' if row['side'] == '贷' else '合成收款人乙'}" for line, row in zip(told, rows + rows))])
        whole[index] = len(rows)
    brought(client, case, text)
    asked = Counter(questions(case))
    # The bank gives two payments two numbers: its own on every row, outside runs, tells one book.
    found = [asked[tuple(sorted((account(index), twin(index))))] for index in range(2)]
    once = column == "交易流水号"
    assert found == [whole[0], 0 if once else whole[1]]
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 2 * whole[0] + (1 if once else 2) * whole[1]


@pytest.mark.parametrize("column", ["凭证号", "订单号", "交易流水号"])
def test_two_files_need_the_banks_own_number_where_few_are_paid(client, make_case, column):
    """Three suppliers paid in halves from two accounts funded alike, at many hours: a voucher's or an order's number stands on both
    halves and proves nothing. The bank's own number, where both files write it, shows one book."""
    case, rows, held = make_case("suppliers"), [], 400_123
    for turn in range(48):
        out = turn % 4 != 0
        amount = 9000 + 17 * turn if not out else 1500 + 13 * turn
        held += -amount if out else amount
        rows.append(payment(DAY + timedelta(hours=5 * turn, seconds=7 * turn), amount, held, str(815_000_000_000_000_000 + 7_919_000_033 * turn),
                            f"6000990000000{600 + turn % 4}", "借" if out else "贷"))
    brought(client, case, *({own: (HEAD + lines(own, rows)).replace("交易流水号", column)} for own in (account(0), twin(0))))
    once = column == "交易流水号"
    assert (len(questions(case)), client.get(f"/api/v1/cases/{case}/stats").json()["flows"]) == ((0, 48) if once else (48, 96))


def answer(client, case, verdict, own, other, row=0):
    """One answer about one of the questions between the rows of two numbers, and what the question says it decides."""
    pairs = db.q_raw("""select p.group_key,p.left_id,p.right_id from same_side_group_pairs p join flows f on f.case_id=p.case_id and f.id=p.left_id
        join flows g on g.case_id=p.case_id and g.id=p.right_id where p.case_id=? and f.self_account in (?,?) and g.self_account in (?,?)
        order by f.trade_time,p.left_id""", [case, own, other, own, other])
    pair = pairs[row]
    [shown] = [item for item in client.get(f"/api/v1/cases/{case}/same-side-groups/{pair['group_key']}/pairs").json()["items"]
               if {item["left"]["id"], item["right"]["id"]} == {str(pair["left_id"]), str(pair["right_id"])}]
    told = client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
        "group_key": pair["group_key"], "member_ids": [str(pair["left_id"]), str(pair["right_id"])], "verdict": verdict,
        "analysis_revision": client.get(f"/api/v1/cases/{case}/stats").json()["analysis_revision"]})
    assert account_identity.wait_idle(60)
    return told.status_code, shown["covers_rows"], shown["covers_accounts"] and set(shown["covers_accounts"]) == {own, other}


def listed(books):
    """One table that states each ``(own number, rows)`` below the other."""
    return "\n".join([HEAD, *(line for own, rows in books for line in lines(own, rows).split("\n")[1:])])


def test_one_answer_holds_for_the_rows_one_table_lists_alike_under_two_numbers(client, make_case):
    """The user is asked once for the couple, is told how many rows that decides, and takes it back on any of them. Rows that only one
    of the two has, or has twice, stay as they are; a couple with less than nine rows of ten alike, or with one payment under two
    numbers of the bank, keeps every question (rulings of 2026-12-29)."""
    case, text = make_case("answers"), {}
    for index, form in enumerate(("alike", "a row less", "three rows less", "another number")):
        rows = payroll(index, "seconds", 15, 1, True, True)
        second = {"a row less": rows[:-1], "three rows less": rows[:-3],
                  "another number": [*rows[:-1], {**rows[-1], "number": rows[-1]["number"][::-1]}]}.get(form, rows)
        text[account(index)] = listed([(account(index), rows), (twin(index), second)])
    brought(client, case, text)

    def state():
        found = Counter(questions(case))
        return client.get(f"/api/v1/cases/{case}/stats").json()["flows"], *(found[tuple(sorted((account(index), twin(index))))] for index in range(4))

    def told(verdict, index, row):
        return answer(client, case, verdict, account(index), twin(index), row)
    count, *asked = before = state()
    assert asked[:3] == [16, 15, 13]
    assert told("same", 0, 3) == (200, 16, True) and state() == (count - 16, 0, *asked[1:])
    assert told("separate", 0, 8) == (409, 16, True)  # Another row's answer says they are one: that is taken back first.
    assert told("open", 0, 8) == (200, 16, True) and state() == before
    assert told("separate", 0, 2) == (200, 16, True) and state() == (count, 0, *asked[1:])
    assert told("open", 0, 5) == (200, 16, True) and state() == before
    assert told("same", 1, 14) == (200, 15, True) and state() == (count - 15, 16, 0, *asked[2:])
    assert told("open", 1, 0) == (200, 15, True) and state() == before
    for index in (2, 3):
        assert told("same", index, 0) == (200, None, None) and state()[index + 1] == asked[index] - 1
        assert told("open", index, 0)[0] == 200 and state() == before


@pytest.mark.parametrize("second", [2, 1], ids=["twice in both", "twice in one"])
def test_rows_that_stand_twice_go_with_the_couple_where_both_lists_have_them_twice(client, make_case, second):
    """Whether the two equal rows of one list are one payment is a question of its own, and stays; the answer about the couple says
    that the second list's rows are the first's. Where one list has the row once, it may be either: that stays asked whole."""
    case = make_case("twice")
    rows = [payment(DAY + timedelta(days=min(turn, 10), seconds=min(turn, 10)), 700 + 13 * min(turn, 10), 0, "", PEER, "借") for turn in range(12)]
    brought(client, case, {account(0): HEAD + lines(account(0), rows, "none") + lines(twin(0), rows[:10 + second], "none")})

    def state():
        return client.get(f"/api/v1/cases/{case}/stats").json()["flows"], Counter(questions(case))[tuple(sorted((account(0), twin(0))))]
    count, before = state()
    assert count == 22 + second and before > 10
    covered = 12 if second == 2 else 10
    assert answer(client, case, "same", account(0), twin(0), 1) == (200, covered, True)
    assert state()[0] == count - covered and (state()[1] == 0) == (second == 2)
    assert answer(client, case, "open", account(0), twin(0), 4)[0] == 200 and state() == (count, before)
    assert answer(client, case, "separate", account(0), twin(0), 3) == (200, covered, True)
    assert state()[0] == count and (state()[1] == 0) == (second == 2)


def test_one_answer_holds_for_rows_one_day_apart(client, make_case):
    """One list gives the day of a payment late in the evening, the other the day it was booked (ruling of 2026-12-29)."""
    case, text = make_case("booked together"), {}
    for index in range(2):
        rows = payroll(index, "seconds", 15, 1, True, True)
        rows = [{**row, "at": row["at"] + timedelta(days=turn)} for turn, row in enumerate(rows)]
        second = [{**row, "at": row["at"] + timedelta(days=1), "balance": row["balance"] + 7 * index} if turn % 3 == 1 else row for turn, row in enumerate(rows)]
        text[account(index)] = listed([(account(index), rows), (twin(index), second)])
    brought(client, case, text)
    assert Counter(questions(case))[tuple(sorted((account(0), twin(0))))] == 16
    count = client.get(f"/api/v1/cases/{case}/stats").json()["flows"]
    assert answer(client, case, "same", account(0), twin(0), 4) == (200, 16, True)
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == count - 16
    # Another balance: no such rows, and two thirds of the list are too few for one answer.
    assert answer(client, case, "same", account(1), twin(1), 0) == (200, None, None)


def test_two_answers_settle_three_numbers_one_table_lists_alike(client, make_case):
    """What is one with the first is one with the other: the third couple needs no answer of its own, and each answer that is taken
    back takes its own rows along and no others."""
    case, rows = make_case("three"), payroll(0, "seconds", 15, 1, True, True)
    owns = account(0), twin(0), twin(1)
    brought(client, case, {owns[0]: listed([(own, rows) for own in owns])})

    def state():
        found = Counter(questions(case))
        return client.get(f"/api/v1/cases/{case}/stats").json()["flows"], *(found[tuple(sorted(pair))] for pair in combinations(owns, 2))
    assert state() == (48, 16, 16, 16)
    assert answer(client, case, "same", owns[0], owns[1], 2) == (200, 16, True) and state()[:2] == (32, 0)
    assert answer(client, case, "same", owns[0], owns[2], 7) == (200, 16, True) and state() == (16, 0, 0, 0)
    assert answer(client, case, "separate", owns[1], owns[2], 4)[0] == 409
    assert answer(client, case, "open", owns[0], owns[1], 9) == (200, 16, True) and state()[0] == 32 and state()[2] == 0
    assert answer(client, case, "open", owns[0], owns[2], 1) == (200, 16, True) and state() == (48, 16, 16, 16)


def test_the_holders_name_may_stand_in_the_account_table_alone(client, make_case):
    """The statement prints no name of its own: whether another party paid the holder is told by the name the account table gives."""
    case, text, entries = make_case("declared"), {}, []
    for index, payer in enumerate(("合成付款人甲", "合成户1")):
        rows = paid_daily(index, payer=payer)
        text[account(index)] = "\n".join([HEAD + ",对方户名", *(f"{line},{row['name']}" for line, row in zip(
            listed([(account(index), rows), (twin(index), rows)]).split("\n")[1:], rows + rows))])
        entries += [{**folder.account(own, own), "账户开户名称": f"合成户{index}"} for own in (account(index), twin(index))]
    sent = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("accounts.zip", folder.archive([
        ("SYN-R1/Synthetic bank账户信息.csv", folder.table("account", entries)),
        ("scope.csv", folder.table("task", [{"请求单号": "SYN-R1", "银行名称": "Synthetic bank"}]))]))})
    assert folder.complete(client, case, sent.json())["stage"] == "done"
    brought(client, case, text)
    asked = Counter(questions(case))
    assert [asked[tuple(sorted((account(index), twin(index))))] for index in range(2)] == [0, 48]


@pytest.mark.parametrize("form", ["one table", "two files"])
def test_a_payroll_run_from_two_accounts_funded_alike_loses_no_half(client, make_case, form):
    """Every row of the two is alike, the balance included, and yet each account paid its half: what is paid in one run proves no
    one book, however many rows and months there are (decision of 2026-12-29). A holder who once pays three parties in a minute
    still has one book."""
    case, first, second, said, asked = make_case("runs"), {}, {}, {}, 0
    for index, rows in enumerate([*(payroll(index, *how) for index, how in enumerate(PAYROLLS)), daily(len(PAYROLLS))]):
        one, other = account(index), twin(index)
        if form == "one table":
            first[one] = HEAD + lines(one, rows) + lines(other, rows)
        else:
            first[one], second[other] = HEAD + lines(one, rows), HEAD + lines(other, rows)
        said[one] = len(rows)
        if index < len(PAYROLLS):
            said[other], asked = said[one], asked + len(rows)
    brought(client, case, first, *([second] if second else []))
    told = counted(case)
    assert {own: told[own][0] for own in said} == said
    assert len(questions(case)) == asked  # And none about the holder's own book, which counts once.
    [joined] = db.q_raw("select count(*) n from standing_ledger_identities where case_id=?", [case])
    assert joined["n"] > 0


@pytest.mark.parametrize("numbers", [True, False], ids=["numbers", "no numbers"])
def test_rows_one_day_apart_in_two_listings_of_one_book_are_asked(client, make_case, numbers):
    """One listing gives the day a payment late in the evening was made, the other the day it was booked: alike in all else, the
    balance included, they are asked as the other rows are (ruling of 2026-12-29). What is paid every day at one time
    leaves another balance, or none is written: that is no such row."""
    case, text, said = make_case("booked"), {}, {}
    for index, form in enumerate(("booked a day later", "paid every day", "paid every day, no balance")):
        rows = []
        for turn in range(30):
            late = turn % 3 == 2
            at = DAY + timedelta(days=turn, hours=(23 if late else 9 + turn % 8) - DAY.hour, minutes=7 if late else turn)
            rows.append(payment(at, 500 if index and late else 700 + 13 * turn, 400_123 - 811 * turn - index, str(815_000_000_000_000_000 + 7_919_000_033 * (100 * index + turn)) if numbers else "",
                                f"6000990000000{700 + turn % 2}", "借"))
        second = [{**row, "at": row["at"] + timedelta(days=1)} if row["at"].hour == 23 and not index else row for row in rows]
        if index:  # The second book has a payment of the next day in place of the first one's.
            second = [{**row, "at": row["at"] + timedelta(days=1), "balance": row["balance"] - 97, "number": row["number"][::-1]} if row["at"].hour == 23 else row for row in rows]
        one, other, balance = account(index), twin(index), "none" if index == 2 else "moving"
        text[one] = HEAD + lines(one, rows, balance) + lines(other, second, balance)
        said[form] = one, other
    brought(client, case, text)
    found, asked = counted(case), Counter(questions(case))
    waiting = [asked[tuple(sorted(pair))] for pair in said.values()]
    assert all(found[own][0] == 30 for pair in said.values() for own in pair)
    # Rows without a number or a balance are asked where a whole stretch of them runs alike, and every third row here does not.
    assert waiting == [30, 20, 20 if numbers else 0]
