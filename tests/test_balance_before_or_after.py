"""A table without a direction whose balances fit as well when each stands before its payment counts and asks once."""
import io
import json

import pytest

from app import db, table_amount_sign, table_import
from test_import_balance_rule import _booked, _ways

HEAD = "交易时间,交易金额,账号,余额,对方账号"
OWN, OTHER = "6200990000000000001", "6000990000000000011"
DAY = "2024-03-01"
ONE_DAY = [(DAY, "100", "5000"), (DAY, "140", "4900"), (DAY, "175", "4760")]


HELD = "活期存款账户明细"


def table(lines, head=HEAD, more=(), title=""):
    """``title`` HELD: the table shows that its balance is money held, and does not ask whether it is a debt."""
    return ("\n".join([*filter(None, [title]), head, *(",".join((stamp, amount, OWN, balance, OTHER, *more)) for stamp, amount, balance in lines)]) + "\n").encode()


def read(raw):
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    ways = ["" if row["disposition"] != "accepted" else None for row in plan["records"]]
    counted = iter("out" if row["payer_account"] == OWN else "in" for row in plan["rows"])
    asked = [number for number, record in enumerate(plan["records"], 2)
             if (question := record["details"].get("amount_sign_question"))
             and json.loads(question)["reason"].startswith(table_amount_sign.EITHER_WAY_REASON)]
    return [next(counted) if way is None else way for way in ways], asked


@pytest.mark.parametrize("lines, ways", [
    (ONE_DAY, ["in", "in", ""]),
    ([(DAY, "100", "5000"), (DAY, "140", "5140"), (DAY, "175", "5315")], ["", "in", "in"]),
    ([("2024-03-01", "100", "5000"), ("2024-03-02", "100", "4900"), ("2024-03-03", "100", "5000"), ("2024-03-04", "100", "4900")],
     ["", "out", "in", "out"])],
    ids=["one day, falling", "one day, rising", "equal sums on several days"])
def test_balances_that_fit_both_ways_count_and_ask_once(lines, ways):
    found, asked = read(table(lines))
    assert found == ways and len(asked) == 1


@pytest.mark.parametrize("raw", [
    table([("2024-03-01", "100", "5000"), ("2024-03-02", "140", "4860"), ("2024-03-03", "175", "4685"), ("2024-03-04", "20", "4705")]),
    table([(f"{DAY} 09:0{n}:00", amount, balance) for n, (_, amount, balance) in enumerate(((0, "100", "5000"), (0, "140", "4860"), (0, "175", "4685")))]),
    table([(DAY, "-100", "5000"), (DAY, "-140", "4860"), (DAY, "175", "5035")]),
    table(ONE_DAY, head=HEAD + ",收付标志", more=("付",))],
    ids=["days", "clocks", "signs", "a direction column"])
def test_what_tells_the_order_or_the_direction_asks_nothing(raw):
    assert read(raw)[1] == []


def test_the_answer_turns_the_whole_table_and_can_be_taken_back(client, make_case):
    from test_row_direction_answer import settle
    case = _booked(client, make_case("SYN before or after"), table(ONE_DAY))["case_id"]
    before = _ways(case)
    settle(client, db, case, "out", row=2)
    after = _ways(case)
    assert (before, after) == ({2: "in", 3: "in"}, {2: "out", 3: "out"})
    settle(client, db, case, None, row=2)
    assert _ways(case) == before


@pytest.mark.parametrize("title", ["", "其他应付款明细账", "信用卡交易明细", "虚构甲公司与虚构乙公司往来明细账"])
def test_a_ledger_that_may_be_a_debt_and_writes_no_direction_asks_once(title):
    """The row no balance reaches waits for its own direction; the rows that count put one question between them."""
    raw = (title and title + "\n").encode() + table(ONE_DAY)
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    counted = [record["details"] for record in plan["records"] if record["disposition"] == "accepted"]
    asked = [details for details in counted if details.get("amount_sign_question")]
    hangs_on = [details.get("direction_asked_by") for details in counted]
    assert len(asked) == 1 and hangs_on == [None, "3" if title else "2"]


def days(*rows):
    return [(f"2026-{day}", amount, balance) for day, amount, balance in rows]


ONE_CODE = [(DAY, "100.00", "50000"), (DAY, "138.00", "49900"), (DAY, "182.00", "49762")]


@pytest.mark.parametrize("raw, ways", [
    (table(days(("03-06", "100", "4585"), ("03-06", "140", "4485"), ("03-06", "75", "4345"), ("03-05", "175", "5000"), ("03-05", "240", "4825"))),
     ["in", "in", "", "in", ""]),
    (table(days(("03-05", "240", "4825"), ("03-05", "175", "5000"), ("03-06", "75", "4345"), ("03-06", "140", "4485"), ("03-06", "100", "4585"))),
     ["", "in", "", "in", "in"]),
    (table([(DAY, "100", "5000"), (DAY, "0.00", "4900"), (DAY, "140", "4900"), (DAY, "175", "4760")]), ["in", "", "in", ""]),
    (table([(DAY, "0.00", "5000"), (DAY, "100", "5000"), (DAY, "140", "4900"), (DAY, "175", "4760")]), ["", "in", "in", ""]),
    *((table(ONE_CODE, head=HEAD + ",收付标志", more=(code,)), ["in", "in", "" if code == "转账" else "in"]) for code in ("2", "0", "1", "转账"))],
    ids=["days fall, rows rise", "days rise, rows fall", "0.00 between", "0.00 first", "code 2", "code 0", "code 1", "an unread word"])
def test_what_does_not_tell_the_order_asks_once(raw, ways):
    """Truly all money out with the balance before each payment; read as money in, but never without the question."""
    found, asked = read(raw)
    assert found == ways and len(asked) == 1


def coded(codes, words):
    """One day of 100, 140, 175, 60 and 35, out where the code is 0 and in where it is 1, each balance before its payment."""
    balance, lines = 5000, [HEAD + ",收付标志"]
    for amount, code in zip((100, 140, 175, 60, 35), codes):
        lines.append(f"{DAY},{amount},{OWN},{balance},{OTHER},{words[code]}")
        balance += amount if code else -amount
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("words", [("2", "1"), ("甲类", "乙类"), ("X", "Y")])
def test_two_codes_nobody_reads_tell_the_order_no_better(words):
    """Turned round, the same balances fit the same codes with the opposite meaning."""
    assert len(read(coded((0, 0, 1, 0, 1), words))[1]) == 1


def test_a_code_another_book_of_the_file_explains_asks_nothing():
    second, balance, more = "6200990000000000002", 9000, []
    for day, (amount, code) in enumerate(((110, "2"), (130, "1"), (170, "2"), (90, "1")), 1):
        balance += amount if code == "1" else -amount
        more.append(f"2024-04-0{day},{amount},{second},{balance},{OTHER},{code}")
    # Balances after the payments, oldest first: 2 is money out and 1 money in, and so they are in the first book.
    one_day = [f"{DAY},{amount},{OWN},{held},{OTHER},{code}" for amount, held, code in ((100, 4900, "2"), (140, 4760, "2"), (175, 4935, "1"))]
    assert read(("\n".join([HEAD + ",收付标志", *one_day, *more]) + "\n").encode())[1] == []


@pytest.mark.parametrize("lines, edge", [
    (days(("03-04", "100", "5000"), ("03-05", "100", "4900"), ("03-06", "100", "4800")), 4),
    (days(("03-06", "100", "4800"), ("03-05", "100", "4900"), ("03-04", "100", "5000")), 2)], ids=["oldest first", "newest first"])
def test_equal_sums_in_a_shown_order_ask_about_the_row_at_the_edge(lines, edge):
    plan = table_import.parse(io.BytesIO(table(lines, title=HELD)), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    asked = {number: json.loads(question)["reason"] for number, record in enumerate(plan["records"], 2)
             if record["disposition"] == "accepted" and (question := record["details"].get("amount_sign_question"))}
    edge += 1  # the title
    assert list(asked) == [edge] and asked[edge].startswith(table_amount_sign.EDGE_REASON) and len(plan["rows"]) == 2


@pytest.mark.parametrize("lines", [
    days(("03-04", "100", "4900"), ("03-05", "140", "4760"), ("03-06", "175", "4585")),
    [(f"{DAY} 09:0{n}:00", amount, balance) for n, (amount, balance) in enumerate((("100", "4900"), ("140", "4760"), ("175", "4585")))]],
    ids=["days", "clocks"])
def test_different_sums_in_a_shown_order_ask_nothing(lines):
    plan = table_import.parse(io.BytesIO(table(lines, title=HELD)), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert not any(record["details"].get("amount_sign_question") for record in plan["records"] if record["disposition"] == "accepted")


def test_the_answer_for_the_row_at_the_edge_turns_it_alone(client, make_case):
    from test_row_direction_answer import settle
    case = _booked(client, make_case("SYN edge"), table(days(("03-04", "100", "5000"), ("03-05", "100", "4900"), ("03-06", "100", "4800"))))["case_id"]
    before = _ways(case)
    settle(client, db, case, "in", row=4)
    after = _ways(case)
    assert (before, after) == ({3: "out", 4: "out"}, {3: "out", 4: "in"})
    settle(client, db, case, None, row=4)
    assert _ways(case) == before


def test_the_answer_for_a_code_turns_the_rows_the_balances_tell(client, make_case):
    from test_row_direction_answer import settle
    case = _booked(client, make_case("SYN code"), table(ONE_CODE, head=HEAD + ",收付标志", more=("2",)))["case_id"]
    before = _ways(case)
    settle(client, db, case, "out", row=2)
    # Read so, no balance reaches the last row: it turns with the others and asks (ruling of 2026-12-29).
    assert (before, _ways(case)) == ({2: "in", 3: "in", 4: "in"}, {2: "out", 3: "out", 4: "out"})
    settle(client, db, case, None, row=2)
    assert _ways(case) == before


@pytest.mark.parametrize("lines, asked", [
    # Truly out, out, in, each balance before its payment: the last row is told by no balance.
    (days(("03-04", "100", "5000"), ("03-05", "100", "4900"), ("03-06", "100", "4800")), [4]),
    # Unequal sums, each balance after its payment: the first row is told by its code alone.
    (days(("03-04", "100", "4900"), ("03-05", "140", "4760"), ("03-06", "175", "4585")), [2])], ids=["equal sums", "the first row"])
def test_one_code_on_every_row_tells_no_row_the_balances_do_not_reach(lines, asked):
    plan = table_import.parse(io.BytesIO(table(lines, head=HEAD + ",收付标志", more=("2",), title=HELD)), suffix=".csv",
                              _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    found = {number: json.loads(question)["reason"] for number, record in enumerate(plan["records"], 2)
             if (question := record["details"].get("amount_sign_question"))}
    assert len(plan["rows"]) == 3 and {row + 1 for row in asked} <= set(found) and all(why.startswith(table_amount_sign.EDGE_REASON) for why in found.values())


@pytest.mark.parametrize("words", [("0", "1"), ("3", "4")])
@pytest.mark.parametrize("title, asks", [("贷款账户明细", 2), ("信用卡交易明细", 1)])
def test_codes_settle_nothing_where_the_table_may_be_a_debt(title, words, asks):
    """On one day the order asks, whatever the codes: 1 on what raised the balance and 0 on what lowered it name the
    direction only of money held. A table that names a loan asks about the debt as well."""
    lines = [HEAD + ",收付标志"] + [f"{DAY},{amount},{OWN},{balance},{OTHER},{words[code]}" for amount, balance, code in (
        (100, 5100, 1), (140, 4960, 0), (175, 4785, 0), (60, 4845, 1))]
    plan = table_import.parse(io.BytesIO(("\n".join([title, *lines]) + "\n").encode()), suffix=".csv", _structure_reading=True, _amount_sign=True,
                              _source_name="a.csv")
    counted = [record["details"] for record in plan["records"] if record["disposition"] == "accepted"]
    assert sum(bool(details.get("amount_sign_question")) for details in counted) == asks


MOVES = ((8000, 1, "工资"), (120, 0, "餐饮消费"), (300, 0, "超市消费"), (45, 0, "交通"), (950, 1, "转账"), (60, 0, "话费"))


def statement(title, words, texts, debt=False):
    balance, lines = 20000, [title] if title else []
    lines.append(f"交易时间,交易金额,账号,余额,对方账号,收付标志{',摘要' * texts}")
    for day, (amount, into, text) in enumerate(MOVES, 1):
        balance += amount if bool(into) != debt else -amount
        lines.append(f"2024-03-{day:02d} 09:30:05,{amount},{OWN},{balance},6000990000000000{day:03d},{words[into]}{',' + text if texts else ''}")
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("words", [("0", "1"), ("1", "0"), ("1", "2"), ("3", "4")], ids="/".join)
@pytest.mark.parametrize("title, texts, debt, asks", [
    ("", False, False, 1), ("活期存款账户明细", False, False, 0), ("", True, False, 0), ("", True, True, 1), ("往来明细账", False, False, 1), ("贷款账户明细", False, True, 1)],
    ids=["shows nothing", "a savings account", "wages and spending", "a debt by its words", "dealings", "a loan"])
def test_what_codes_mean_only_the_balance_says(title, texts, debt, asks, words):
    """One rule for all codes (2026-12-29): money held counts without a question, a table that shows nothing asks once,
    a debt is treated as one. 1 for received and 0 for paid settle it where nothing names a debt."""
    plan = table_import.parse(io.BytesIO(statement(title, words, texts, debt)), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    ways = ["out" if row["payer_account"] == OWN else "in" for row in plan["rows"]]
    assert ways == [("in" if bool(into) != debt else "out") for _, into, _ in MOVES]
    settled = words == ("0", "1") and not (title or debt)
    assert sum(bool(record["details"].get("amount_sign_question")) for record in plan["records"]) == (0 if settled else asks)
