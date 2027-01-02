"""A row is a repeat only where the balances close with every row in its place (ruling of 2026-12-26, combination review
of 19ba4e955): beside a reversal, beside a return marked the wrong way, and against a file that marks the row otherwise."""
import csv
import io
import itertools

import pytest

from test_posting_prints import asked, load
from test_cross_source_support import withdraw

HEAD = "交易时间,本方账号,本方户名,本方卡号,对方账号,对方户名,收付标志,交易金额,余额,币种,交易流水号,摘要,交易是否成功".split(",")
OWN, OTHER, FIRST, SECOND = "6222000000000018", "6222000000000026", "6217000000000107", "6217000000000115"


def row(at, way, amount, balance, *, card=FIRST, number="", text="转账", other=OTHER, status="成功"):
    return [at, OWN, "合成甲", card, other, "合成乙", way, f"{amount}.00", "" if balance is None else f"{balance}.00", "CNY", number, text, status]


def before(level=1000):
    """24 ordinary rows that end at ``level``."""
    return [row(f"2030-05-{1 + n // 2:02d} {8 + n % 2:02d}:00:00", "进" if n % 2 else "出", 1 + n // 2, level if n % 2 else level - 1 - n // 2,
                number=f"SYNPAD{n:08d}", other="6222000000000042") for n in range(24)]


def after(level):
    return [row(f"2030-06-2{n} 08:00:00", "出", 1, level - 1 - n, number=f"SYNTAIL{n:07d}", other="6222000000000042") for n in range(3)]


def table(rows):
    out = io.StringIO()
    csv.writer(out).writerows([HEAD, *rows])
    return out.getvalue().encode()


def payments(database, client, case):
    """``[(time, way, amount)]`` counted on the first of June."""
    client.get(f"/api/v1/cases/{case}/stats").raise_for_status()
    page = client.get(f"/api/v1/cases/{case}/flows", params={"page_size": 100}).json()
    return sorted((str(one["trade_time"])[11:19], "out" if one["payer_account"] == OWN else "in", float(one["amount"]))
                  for one in page["items"] if str(one["trade_time"])[:10] == "2030-06-01" and one.get("same_side_role") != "folded")


@pytest.mark.parametrize("cards", [(FIRST, SECOND), (FIRST, FIRST)], ids=["two cards", "every cell alike"])
@pytest.mark.parametrize("reversed_", [True, False], ids=["a reversal before", "none"])
def test_a_payment_after_a_reversal_is_not_dropped(client, database, make_case, reversed_, cards):
    """The balance falls by twice the amount: both rows are payments, and the reversal between keeps its place."""
    level = 990 if reversed_ else 960
    rows = [row("2030-06-01 09:00:00", "出", 30, 970), row("2030-06-01 09:01:00", "出", 10, 960),
            *([row("2030-06-01 09:02:00", "进", 30, 990, text="冲正")] if reversed_ else []),
            *(row("2030-06-01 09:05:00", "出", 30, level - 60, card=card) for card in cards)]
    case = make_case("SYN reversal")
    load(client, case, ("a.csv", table([*before(), *rows, *after(level - 60)])))
    found = payments(database, client, case)
    assert found.count(("09:05:00", "out", 30.0)) == 2
    assert asked(client, case) == 1


def test_a_print_beside_a_reversal_still_counts_once(client, database, make_case):
    """With the reversal in its place the balance falls once: the second card's row is the print it always was."""
    rows = [row("2030-06-01 09:00:00", "出", 30, 970), row("2030-06-01 09:01:00", "出", 10, 960), row("2030-06-01 09:02:00", "进", 30, 990, text="冲正"),
            *(row("2030-06-01 09:05:00", "出", 30, 960, card=card) for card in (FIRST, SECOND))]
    case = make_case("SYN reversal and print")
    load(client, case, ("a.csv", table([*before(), *rows, *after(960)])))
    assert payments(database, client, case) == [("09:01:00", "out", 10.0), ("09:05:00", "out", 30.0)]


@pytest.mark.parametrize("mark", ["出", "进"])
@pytest.mark.parametrize("rounds", [1, 2])
def test_a_payment_made_again_after_its_return_is_not_dropped(client, database, make_case, mark, rounds):
    """Paid, returned and paid again in one second, whatever the return is marked: each row counts, and is asked."""
    rows = [row("2030-06-01 09:05:00", "出", 20, 980)]
    for turn in range(rounds):
        rows += [row("2030-06-01 09:05:00", mark, 20, 1000), row("2030-06-01 09:05:00", "出", 20, 980, card=SECOND if turn % 2 == 0 else FIRST)]
    case = make_case("SYN return")
    load(client, case, ("a.csv", table([*before(), *rows, *after(980)])))
    assert len(payments(database, client, case)) == len(rows)
    assert asked(client, case) >= 1


@pytest.mark.parametrize("proved", [True, False], ids=["a balance proves it", "nothing does"])
def test_a_return_two_files_mark_otherwise_counts_once_where_a_balance_proves_it(client, database, make_case, proved):
    steps = [("09:00:20", 7, 993), ("09:00:21", 20, 973), ("09:00:21", 20, 993), ("09:02:31", 20, 973)]
    rows = [*before(), *(row(f"2030-06-01 {at}", "出", amount, balance, number=f"SYNLONG{n:07d}") for n, (at, amount, balance) in enumerate(steps)), *after(973)]
    bare = [[*line[:8], "", *line[9:]] for line in rows]
    turned = rows if proved else [[*line[:6], "进" if line[10] == "SYNLONG0000002" else line[6], *line[7:]] for line in bare]
    found = []
    for order in itertools.permutations([("p.csv", table(turned)), ("n.csv", table(bare))]):
        case = make_case(f"SYN opposite marks {len(found)}")
        for upload in order:
            load(client, case, upload)
        found.append((payments(database, client, case), asked(client, case)))
        assert client.get(f"/api/v1/cases/{case}/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": "226.00" if proved else "246.00"}]
    once = [("09:00:20", "out", 7.0), ("09:00:21", "in", 20.0), ("09:00:21", "out", 20.0), ("09:02:31", "out", 20.0)]
    assert found == [(once, 0) if proved else (sorted([*once, ("09:00:21", "out", 20.0)]), 1)] * 2


@pytest.mark.parametrize("at,balance", [("09:00:00", 970), ("09:05:00", 970), ("09:05:00", 1000)])
def test_a_failed_row_moved_nothing_and_proves_no_repeat(client, database, make_case, at, balance):
    """The balance falls by both payments; what the failed row would have moved does not stand for one of them."""
    rows = [row(f"2030-06-01 {at}", "出", 30, balance, status="失败"), *(row("2030-06-01 09:05:00", "出", 30, 940) for _ in range(2))]
    case = make_case("SYN failed")
    load(client, case, ("a.csv", table([*before(), *rows, *after(940)])))
    assert payments(database, client, case) == [("09:05:00", "out", 30.0)] * 2 and asked(client, case) == 1


def test_a_second_with_a_blank_balance_cannot_be_shown_to_close(client, database, make_case):
    rows = [row("2030-06-01 09:05:00", "出", 20, 980), row("2030-06-01 09:05:00", "出", 20, 1000),
            row("2030-06-01 09:05:00", "出", 20, 980, card=SECOND), row("2030-06-01 09:05:00", "出", 5, None, other="6222000000000034")]
    case = make_case("SYN blank beside")
    load(client, case, ("a.csv", table([*before(), *rows, *after(975)])))
    assert len(payments(database, client, case)) == 4 and asked(client, case) >= 1


def _opposite():
    """(the file whose balances prove the return, the same rows without balances, its return marked as money out)."""
    steps = [("09:00:20", 7, 993), ("09:00:21", 20, 973), ("09:00:21", 20, 993), ("09:02:31", 20, 973)]
    rows = [*before(), *(row(f"2030-06-01 {at}", "出", amount, balance, number=f"SYNLONG{n:07d}") for n, (at, amount, balance) in enumerate(steps)), *after(973)]
    return rows, [[*line[:8], "", *line[9:]] for line in rows]


@pytest.mark.parametrize("last", [0, 1], ids=["the proof withdrawn", "the other withdrawn"])
def test_withdrawing_either_file_leaves_the_payment_counted(client, database, make_case, last):
    proof, bare = _opposite()
    case, sources = make_case("SYN withdrawn"), []
    for name, rows in (("p.csv", proof), ("n.csv", bare)):
        load(client, case, (name, table(rows)))
        sources.append(database.q_raw("""select o.batch_id from import_sources p join import_source_operations o using(case_id,source_id)
            where p.case_id=? and p.filename=?""", [case, name])[0])
    assert withdraw(client, case, sources[last]) == 200
    found = payments(database, client, case)
    assert len(found) == 4 and found.count(("09:00:21", "in", 20.0)) == last


def test_opposite_marks_with_another_counterparty_are_asked(client, database, make_case):
    proof, bare = _opposite()
    bare[26][4] = "6222********0026"
    for turn, order in enumerate(itertools.permutations([("p.csv", table(proof)), ("n.csv", table(bare))])):
        case = make_case(f"SYN masked other party {turn}")
        for upload in order:
            load(client, case, upload)
        assert len(payments(database, client, case)) == 5 and asked(client, case) == 1


def test_a_third_file_with_another_balance_leaves_it_open_in_every_order(client, database, make_case):
    proof, bare = _opposite()
    other = [bare[26][:]]
    other[0][8] = "955.00"
    files, found = {"p.csv": table(proof), "n.csv": table(bare), "x.csv": table(other)}, set()
    for turn, order in enumerate(itertools.permutations(files)):
        case = make_case(f"SYN third file {turn}")
        for name in order:
            load(client, case, (name, files[name]))
        found.add((len(payments(database, client, case)), asked(client, case)))
    assert found == {(5, 1)}


@pytest.mark.parametrize("cells,count,questions", [
    # A payment and its return, each in a file of its own: the balances follow one another.
    ([("出", 20, 973), ("进", 20, 993)], 2, 0),
    # One receipt into an empty account, and a file that marks it otherwise and writes 0.00 for a balance it does not know.
    ([("进", 500, 500), ("出", 500, 0)], 2, 1),
    # A payment, its return, and the payment once more, marked otherwise.
    ([("出", 20, 973), ("进", 20, 993), ("进", 20, 973)], 3, 1),
], ids=["a return", "zero", "both"])
@pytest.mark.parametrize("text", ["转账", "往来", "货款"])
def test_opposite_marks_of_single_rows(client, database, make_case, cells, count, questions, text):
    files = [(f"{n}.csv", table([row("2030-06-01 09:00:21", way, amount, balance, number="SYNPAID0002", text=text if n else "转账")]))
             for n, (way, amount, balance) in enumerate(cells)]
    for turn, order in enumerate((files, files[::-1])):
        case = make_case(f"SYN single rows {turn}")
        for upload in order:
            load(client, case, upload)
        assert (len(payments(database, client, case)), asked(client, case)) == (count, questions)


@pytest.mark.parametrize("listed", ["one number", "both numbers", "one number of three"])
@pytest.mark.parametrize("swapped", [False, True], ids=["", "the numbers swapped"])
def test_a_disproved_direction_does_not_come_back_through_a_second_number(client, database, make_case, listed, swapped):
    """A file whose balances prove that money came in, and one that marks it as paid and lists it under two numbers of
    the holder. In no order does it count as paid without a question, nor does the other number's ledger show it so."""
    second = "6222000000000091"
    proof, _ = _opposite()
    # Dealings at several hours with several parties: less than that proves no one book under two numbers (2026-12-29).
    for n, line in enumerate(proof[:24]):
        day = n // 2
        line[0] = f"2030-05-{1 + day:02d} {8 + day % 6 + n % 2:02d}:{7 * day % 60:02d}:00"
        line[4], line[5] = f"62220000000001{40 + 7 * (day % 5)}", "合成" + "乙丙丁戊己"[day % 5]
    # Numbers a bank issued, not a counter.
    proof = [[*line[:10], f"SYNREF{20301001 + 7919 * n:010d}", *line[11:]] for n, line in enumerate(proof)]
    # Every other row: with gaps in its balances the second file proves no direction.
    sparse = proof[:28:2]
    names = (second, OWN) if swapped else (OWN, second)
    under = lambda rows, own: [[line[0], own, *line[2:]] for line in rows]
    files = [("p.csv", table([*under(proof, names[0]), *(under(proof, names[1]) if listed == "both numbers" else [])])),
             ("n.csv", table([*under(sparse, names[0]), *under(sparse, names[1]),
                             *(under(sparse, "6222000000000075") if listed == "one number of three" else [])]))]
    from test_answered_two_stays_two import _answer
    read = lambda case: database.q_raw("""select f.id,f.self_account own,f.payer_account=f.self_account paid,s.kept_id is null or s.kept_id=f.id counted,
            exists(select 1 from same_side_own_prints o where o.case_id=f.case_id and o.flow_id=f.id) own_print
        from flows f left join same_side_folds s on s.case_id=f.case_id and s.flow_id=f.id
        where f.case_id=? and f.amount=20 and f.trade_time='2030-06-01 09:00:21' and f.trade_no=?""", [case, proof[26][10]])
    for turn, order in enumerate(itertools.permutations(files)):
        case = make_case(f"SYN second number {turn}")
        for upload in order:
            load(client, case, upload)
        questions, rows = asked(client, case), read(case)
        counted = sorted((row["own"], row["paid"]) for row in rows if row["counted"])
        if listed == "both numbers":
            assert (len(counted), counted[0][1], questions) == (1, False, 0), (turn, rows)
            assert not any(row["paid"] for row in rows if row["own_print"])
            continue
        # The other numbers have no row of it but the one that is asked about.
        assert counted == [(names[0], False)] and questions == 1, (turn, rows)
        while asked(client, case):
            _answer(client, database, case, "same")
        assert [(row["own"], row["paid"]) for row in read(case) if row["counted"]] == [(names[0], False)], turn


@pytest.mark.parametrize("cells,total,questions", [
    ([("SYNPAID0004", 700, 700)], [700], 0),
    ([("SYNPAID0004", 700, 700), ("SYNPAID0005", 50, 750)], [700, 50], 0),
    # Both files list the same payments one to one, in account, second, amount, side, party and number: 0.00 throughout tells
    # as little as an empty column, where they always counted once (commit 08881ddeb, ruling of 2027-01-02).
    ([("SYNPAID0004", 700, 700), ("SYNPAID0004", 50, 750)], [700, 50], 0),
], ids=["one row", "two rows", "a repeated number"])
def test_a_file_of_zero_balances_repeats_no_payment(client, database, make_case, cells, total, questions):
    """A table that writes 0.00 in every row states no balance: its numbers tell, as beside a blank one."""
    files = [(f"{name}.csv", table([row(f"2030-06-01 1{n}:00:00", "进", amount, balance if name == "real" else 0, number=number)
                                    for n, (number, amount, balance) in enumerate(cells)])) for name in ("real", "zeros")]
    for turn, order in enumerate((files, files[::-1])):
        case = make_case(f"SYN zeros {turn}")
        for upload in order:
            load(client, case, upload)
        assert sorted(amount for *_, amount in payments(database, client, case)) == sorted(total)
        assert asked(client, case) == questions


@pytest.mark.parametrize("empty", [0, None], ids=["zeros", "no balance"])
def test_one_number_on_two_payments_proves_none_where_the_files_list_others(client, database, make_case, empty):
    """Files that do not list the same payments one to one: what only one of them writes stays, and nothing leaves in silence."""
    def read(*files):
        case = make_case(f"SYN other lists {files}"[:90] + str(hash(str(files))))
        for n, cells in enumerate(files):
            load(client, case, (f"{n}.csv", table([row(at, "进", amount, balance, number="SYNPAID0004") for at, amount, balance in cells])))
        return sorted(amount for *_, amount in payments(database, client, case)), asked(client, case)
    # Another payment of the number in the second file.
    counted, _ = read([("2030-06-01 10:00:00", 700, 700), ("2030-06-01 11:00:00", 50, 750)], [("2030-06-01 10:30:00", 700, empty), ("2030-06-01 11:30:00", 60, empty)])
    assert counted == [50, 60, 700, 700]
    # Rows that print the day alone.
    counted, questions = read([("2030-06-01 10:00:00", 700, 700), ("2030-06-01 11:00:00", 700, 1400)], [("2030-06-01", 700, empty), ("2030-06-01", 50, empty)])
    assert sum(counted) >= 1450 and (counted == [50, 700, 700] and questions or len(counted) == 4)
    # One payment twice in one file and once in the other.
    counted, questions = read([("2030-06-01 10:00:00", 700, 700), ("2030-06-01 10:00:00", 700, 1400)], [("2030-06-01 10:00:00", 700, empty), ("2030-06-01 11:00:00", 50, empty)])
    assert counted in ([50, 700, 700], [50, 700, 700, 700]) and (questions or counted == [50, 700, 700])


def _second(*cells, credit=True, level=1000, balances=True):
    """A file: a receipt, and in one later second payments ``(number, amount, balance)`` or with a party of their own."""
    rows = [row("2030-06-01 08:00:00", "进", level, level, number="SYNCREDIT001")] if credit else []
    for number, amount, balance, *other in cells:
        rows.append(row("2030-06-01 09:00:00", "出", amount, balance if balances else None, number=number, other=other[0] if other else OTHER))
    return table(rows)


ALIKE = _second(("", 100, None), ("", 100, None), credit=False)


@pytest.mark.parametrize("cells,out", [
    ([("SYNTWICE001", 100, 900), ("SYNTWICE002", 100, 800)], [100, 100]),
    ([("SYNTWICE001", 100, 900), ("SYNBETWEEN1", 50, 850, "6222000000000042"), ("SYNTWICE002", 100, 750)], [50, 100, 100]),
    ([("", 100, 900), ("", 100, 800)], [100, 100]),
    ([("", 100, 900), ("", 50, 850, "6222000000000042"), ("", 100, 750)], [50, 100, 100]),
], ids=["one after the other", "another between", "without numbers", "another between, without numbers"])
@pytest.mark.parametrize("steps", ["table book", "table same book", "book table same"])
def test_a_table_of_the_same_layout_never_counts_below_the_book(client, database, make_case, cells, out, steps):
    """The table's rows are booked first, or answered first: the balances the book prints still prove each payment."""
    from test_alike_rows_beside_a_book import answer_all, open_questions
    case = make_case("SYN alike, same layout")
    for step in steps.split():
        if step == "same":
            answer_all(client, case, "same")
        else:
            load(client, case, (f"{step}.csv", ALIKE if step == "table" else _second(*cells)))
    found = sorted(amount for _, way, amount in payments(database, client, case) if way == "out")
    if cells[0][0] and not steps.endswith("same"):
        # Only the book writes numbers: what is not answered counts beside it, and is asked.
        assert len(found) > len(out) and open_questions(case)
    else:
        assert found == out and not open_questions(case)


@pytest.mark.parametrize("numbered", [False, True], ids=["no number", "a number in one file"])
def test_zeros_without_a_number_are_asked(client, database, make_case, numbered):
    files = [("real.csv", _second(("SYNPAID0001" if numbered else "", 100, 900))), ("zeros.csv", _second(("", 100, 0), credit=False))]
    for turn, order in enumerate((files, files[::-1])):
        case = make_case(f"SYN zeros without numbers {turn}")
        for upload in order:
            load(client, case, upload)
        assert (len(payments(database, client, case)), asked(client, case)) == (3, 1)


def test_a_payroll_beside_zeros_counts_once(client, database, make_case):
    """More rows of one second and amount than are compared each with each."""
    cells = [(f"SYNWAGE{n:04d}", 10, 1000 - 10 * n, f"62220000001{n:05d}") for n in range(1, 41)]
    case = make_case("SYN payroll")
    load(client, case, ("real.csv", _second(*cells)))
    load(client, case, ("zeros.csv", _second(*((number, amount, 0, other) for number, amount, _, other in cells), credit=False)))
    assert len(payments(database, client, case)) == 41 and asked(client, case) == 0


@pytest.mark.parametrize("clock", [" 09:00:00", ""], ids=["second", "day"])
@pytest.mark.parametrize("texts,questions", [(("转账", "转账", "费用"), 1), (("转账",) * 3, 1), (("转账", "转账", "费用", "费用"), 2)],
                         ids=["again", "alike in every cell", "both again"])
def test_a_return_between_two_rows_of_one_balance_proves_neither(client, database, make_case, clock, texts, questions):
    """Paid, returned and paid again, or one of them printed twice: the balances close either way, so it is asked."""
    rows = [row("2030-05-31 08:00:00", "进", 1000, 1000, number="SYNCREDIT001")]
    rows += [row(f"2030-06-01{clock}", "进" if n % 2 else "出", 100, 1000 if n % 2 else 900, text=text) for n, text in enumerate(texts)]
    case = make_case("SYN paid, returned, paid")
    load(client, case, ("one.csv", table(rows)))
    assert (len(payments(database, client, case)), asked(client, case)) == (len(texts), questions)


def test_zeros_beside_another_party_count_and_are_asked(client, database, make_case):
    """One second and amount beside two named counterparties: one file may name the payment company, the other the shop."""
    case = make_case("SYN zeros, another party")
    load(client, case, ("real.csv", _second(("", 100, 900))))
    load(client, case, ("zeros.csv", _second(("", 100, 0, "6222000000000042"), credit=False)))
    assert (len(payments(database, client, case)), asked(client, case)) == (3, 1)


@pytest.mark.parametrize("masked", [OTHER[:4] + "*" * (len(OTHER) - 8) + OTHER[-4:], "0" * len(OTHER)], ids=["masked", "zeros"])
def test_zeros_beside_a_number_that_names_nobody_are_asked(client, database, make_case, masked):
    case = make_case("SYN zeros, masked party")
    load(client, case, ("real.csv", _second(("", 100, 900))))
    load(client, case, ("zeros.csv", _second(("", 100, 0, masked), credit=False)))
    assert (len(payments(database, client, case)), asked(client, case)) == (3, 1)


def test_zeros_beside_one_masked_number_under_two_names_are_asked(client, database, make_case):
    masked, case = OTHER[:4] + "*" * (len(OTHER) - 8) + OTHER[-4:], make_case("SYN zeros, one masked party")
    load(client, case, ("real.csv", _second(("", 100, 900, masked))))
    load(client, case, ("zeros.csv", _second(("", 100, 0, masked), credit=False).replace("合成乙".encode(), "合成乙商行".encode())))
    assert (len(payments(database, client, case)), asked(client, case)) == (3, 1)
