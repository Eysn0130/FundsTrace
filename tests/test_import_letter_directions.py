"""J is 借 in pinyin and D beside it is 贷: read as that pair, or no row is where the balances say otherwise. Synthetic only."""
import io

import pytest

from app import table_import

MOVES = (("in", "100.00"), ("out", "40.00"), ("in", "12.50"), ("out", "7.25"), ("in", "33.00"), ("out", "3.10"))


def read(moves=MOVES, *, ways=("D", "J"), balances=True, owed=False, skip=()):
    """[(amount, direction read)] and how many rows wait, of a small ledger that writes ``ways`` for in and out."""
    balance, lines = 1000, ["账号,交易日期,交易金额,借贷标志,对方账号,对方户名" + (",账户余额" if balances else "")]
    for n, (way, amount) in enumerate(moves):
        balance += float(amount) if (way == "in") != owed else -float(amount)
        if n not in skip:
            lines.append(f"6200990000000000001,2024-03-0{n + 1},{amount},{ways[way == 'out']},600099000000000001{n},虚构{n}"
                         + (f",{balance:.2f}" if balances else ""))
    plan = table_import.parse(io.BytesIO(("\n".join(lines) + "\n").encode()), suffix=".csv", _structure_reading=True, _amount_sign=True,
                              _source_name="letters.csv")
    totals = (plan["stats"].get("currency_direction_totals") or {}).get("CNY", {})
    return plan["stats"]["accepted"], totals.get("in", "0.00"), totals.get("out", "0.00"), plan["stats"]["unresolved"]


def test_the_balances_read_d_as_received_beside_j():
    assert read() == (6, "145.50", "50.35", 0)


def test_a_row_left_out_does_not_turn_the_others():
    assert read(skip=(2,)) == (5, "133.00", "50.35", 0)


@pytest.mark.parametrize("ways", [("D", "J"), ("d", "j")])
def test_without_balances_the_pair_itself_says_which_is_which(ways):
    assert read(ways=ways, balances=False) == (6, "145.50", "50.35", 0)


def test_a_j_beside_a_word_or_beside_c_is_no_such_pair():
    assert read(ways=("C", "J"), balances=False) == (3, "145.50", "0.00", 3)


@pytest.mark.parametrize("ways, owed", [(("J", "D"), False), (("D", "J"), True)])
def test_balances_that_move_against_the_letters_may_be_a_debt_and_turn_no_row(ways, owed):
    assert read(ways=ways, owed=owed) == (0, "0.00", "0.00", 6)


@pytest.mark.parametrize("ways", [("C", "D"), ("CR", "DR"), ("贷", "借"), ("收", "付")])
@pytest.mark.parametrize("balances", [True, False])
def test_letters_and_words_of_one_language_read_as_before(ways, balances):
    assert read(ways=ways, balances=balances) == (6, "145.50", "50.35", 0)


def flagged(flags, *, balances=True, head=True, start=1000, serial=0):
    """The lines of a ledger with these flags; D and 贷 and 2 take money in, amounts 10, 20, 30 …"""
    lines, balance = ["账号,交易日期,交易金额,借贷标志,对方账号,对方户名" + (",账户余额" if balances else "")] * head, start
    for n, flag in enumerate(flags, 1):
        balance += 10 * n if flag in ("D", "贷", "2") else -10 * n
        lines.append(f"6200990000000000001,2024-03-{serial + n:02d},{10 * n}.00,{flag},600099000000000001{n},虚构{n}" + (f",{balance}.00" if balances else ""))
    return lines


def sides(lines, name="letters.csv"):
    plan = table_import.parse(io.BytesIO(("\n".join(lines) + "\n").encode()), suffix=".csv", _structure_reading=True, _amount_sign=True,
                              _source_name=name)
    return _sides(plan)


def _sides(plan):
    totals = (plan["stats"].get("currency_direction_totals") or {}).get("CNY", {})
    return totals.get("in", "0.00"), totals.get("out", "0.00"), plan["stats"]["unresolved"]


@pytest.mark.parametrize("other", ["X", "-", "/", "无", "冲", "1", "NULL"])
def test_another_sign_in_the_column_leaves_d_beside_j_received(other):
    """Of a column that writes D and J, D is never debit, whatever else stands in it; the other sign waits by itself."""
    assert sides(flagged(["D", "J", "D", other], balances=False)) == ("40.00", "20.00", 1)
    into, out, _ = sides(flagged(["D", "J", "D", "J", "D", "J", "D", other]))
    assert (into, out) in {("160.00", "120.00"), ("160.00", "200.00")}


@pytest.mark.parametrize("other", ["0", "1", "9"])
def test_a_number_beside_d_and_j_takes_no_meaning_from_another_row(other):
    """Its second row is read by its own balances; the first, which has none before it, waits."""
    lines = flagged([other, "D", "J", "D", "J", other, "D"])
    lines[1] = lines[1].replace(",990.00", ",1010.00")
    lines[2:] = [line.rsplit(",", 1)[0] + f",{int(line.rsplit(',', 1)[1][:-3]) + 20}.00" for line in lines[2:]]
    assert sides(lines) == ("130.00", "140.00", 1)
    assert sides(flagged(["D", "J", "D", "J", "D", "J", "D", other], balances=False)) == ("160.00", "120.00", 1)


@pytest.mark.parametrize("flags, second", [(["贷", "借", "贷"], ("40.00", "20.00")), (["2", "1", "2"], ("40.00", "20.00"))])
def test_a_second_table_in_other_signs_turns_no_letter(flags, second):
    into, out, waiting = sides(flagged(["D", "J"] * 3) + flagged(flags, serial=6, start=970))
    assert waiting == 0 and (into, out) == ("130.00", "140.00")


@pytest.mark.parametrize("balances", [True, False])
def test_a_table_with_d_alone_is_read_by_its_own_balances_or_else_as_in_the_pair_and_asks(balances):
    import openpyxl

    for order in (1, -1):
        book = openpyxl.Workbook()
        book.remove(book.active)
        for name, flags in [("甲", ["D", "J"] * 3), ("乙", ["D", "D", "D"])][::order]:
            sheet = book.create_sheet(name)
            for line in flagged(flags, balances=balances):
                sheet.append(line.split(","))
        raw = io.BytesIO()
        book.save(raw)
        plan = table_import.parse(io.BytesIO(raw.getvalue()), suffix=".xlsx", _structure_reading=True, _amount_sign=True, _source_name="letters.xlsx")
        # Ruling of 2026-12-29: what no balance proves counts as the pair of the file has it, and the table asks once.
        assert _sides(plan) == ("150.00", "120.00", 0) and _lone_questions(plan) == (0 if balances else 1)


def _lone_questions(plan):
    return sum(table_import.table_amount_sign.LONE_REASON in record["details"].get("amount_sign_question", "").encode().decode("unicode_escape", "ignore")
               or table_import.table_amount_sign.LONE_REASON in record["details"].get("amount_sign_question", "") for record in plan["records"])


def test_d_and_j_beside_c_wait_and_d_beside_c_alone_is_debit():
    assert sides(flagged(["D", "J", "C", "D"], balances=False)) == ("30.00", "0.00", 3)
    assert sides(flagged(["D", "C", "D"], balances=False)) == ("20.00", "40.00", 0)


def test_the_letters_are_the_written_direction_of_their_row():
    plan = table_import.parse(io.BytesIO(("\n".join(flagged(["D", "J"], balances=False)) + "\n").encode()), suffix=".csv",
                              _structure_reading=True, _amount_sign=True, _source_name="letters.csv")
    assert {record["details"]["direction_basis"] for record in plan["records"] if record["disposition"] == "accepted"} == {"explicit_direction"}


@pytest.mark.parametrize("lone, moved", [(["D", "D", "D"], ("150.00", "120.00")), (["J", "J", "J"], ("90.00", "180.00"))])
@pytest.mark.parametrize("order", [1, -1])
def test_a_member_with_one_letter_counts_as_in_the_pair_of_its_archive(client, make_case, lone, moved, order):
    import zipfile

    from test_automatic_table_import import preview

    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as bundle:
        for name, flags in [("a.csv", ["D", "J"] * 3), ("b.csv", lone)][::order]:
            bundle.writestr(name, "\n".join(flagged(flags, balances=False)) + "\n")
    view = preview(client, make_case(), raw.getvalue(), "letters.zip")
    assert view["table_summary"]["currency_direction_totals"] == {"CNY": dict(zip(("in", "out"), moved))}
    assert view["table_summary"]["unresolved"] == 0


def test_two_batches_of_one_archive_tell_each_other_the_letters(client, make_case, monkeypatch):
    from app import table_archive

    raw = io.BytesIO()
    import zipfile
    with zipfile.ZipFile(raw, "w") as bundle:
        bundle.writestr("b.csv", "\n".join(flagged(["D", "D", "D"], balances=False)) + "\n")
    told = {"structure_reading": True, "amount_sign": True}
    alone = table_archive.parse(io.BytesIO(raw.getvalue()), upload_notes=[], **told)
    both = table_archive.parse(io.BytesIO(raw.getvalue()), upload_notes=list(table_archive.LETTER_NOTES.values()), **told)
    assert _sides(both) == ("0.00", "0.00", 3)
    beside = table_archive.parse(io.BytesIO(raw.getvalue()), upload_notes=[table_archive.LETTER_NOTES["pair"]], **told)
    assert alone[table_archive.UPLOAD_NOTES_KEY]["lone"] == ["b.csv"]
    assert (_sides(alone), _sides(beside)) == (("0.00", "60.00", 0), ("60.00", "0.00", 0))


@pytest.mark.parametrize("beside", ["现转标志", "冲正标志"])
@pytest.mark.parametrize("balances", [True, False])
def test_another_flag_column_with_d_and_j_turns_no_direction(beside, balances):
    lines = [line.replace(",对方账号", f",{beside},对方账号", 1) if n == 0 else line.replace(",D,", f",D,{'DJ'[n % 2]},", 1)
             for n, line in enumerate(flagged(["D", "D", "D", "D"], balances=balances))]
    if balances:  # The balances say paid as well.
        lines = lines[:1] + [line.rsplit(",", 1)[0] + f",{left}.00" for line, left in zip(lines[1:], (990, 970, 940, 900))]
    assert sides(lines) == ("0.00", "100.00", 0)


def test_a_table_with_d_alone_waits_in_a_file_that_uses_d_both_ways(client, make_case):
    import zipfile

    from test_automatic_table_import import preview

    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as bundle:
        for name, flags in [("a.csv", ["D", "J"] * 2), ("b.csv", ["D", "C"] * 2), ("c.csv", ["D", "D"])]:
            bundle.writestr(name, "\n".join(flagged(flags, balances=False)) + "\n")
    view = preview(client, make_case(), raw.getvalue(), "letters.zip")
    assert view["table_summary"]["currency_direction_totals"] == {"CNY": {"in": "100.00", "out": "100.00"}}
    assert (view["table_summary"]["unresolved"], view["automatic"]) == (2, False)


HEADINGS = ["借贷方向", "借贷标识", "收付方向", "收支类型", "借贷标记", "进出标志", "存取标志", "D/C", "借/贷", "资金流向"]


@pytest.mark.parametrize("heading", HEADINGS)
def test_a_lone_d_counts_as_in_the_pair_under_every_heading_that_names_the_direction(client, make_case, heading):
    import zipfile

    from test_automatic_table_import import preview

    def named(flags):
        return "\n".join(line.replace("借贷标志", heading) for line in flagged(flags, balances=False)) + "\n"
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as bundle:
        bundle.writestr("a.csv", named(["D", "J"] * 2))
        bundle.writestr("b.csv", named(["D"] * 3))
    view = preview(client, make_case(), raw.getvalue(), "letters.zip")
    if heading in ("D/C", "借/贷"):  # An archive does not know these headings: every row waits, none is turned.
        assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (0, 7)
    else:
        assert view["table_summary"]["currency_direction_totals"] == {"CNY": {"in": "100.00", "out": "60.00"}}
    book = io.BytesIO()
    from openpyxl import Workbook
    sheets = Workbook()
    for sheet, flags in ((sheets.active, ["D", "J"] * 2), (sheets.create_sheet(), ["D"] * 3)):
        for line in named(flags).splitlines():
            sheet.append(line.split(","))
    sheets.save(book)
    plan = table_import.parse(io.BytesIO(book.getvalue()), suffix=".xlsx", _structure_reading=True, _amount_sign=True, _source_name="a.xlsx")
    # D/C itself says that D is debit.
    assert _sides(plan) == (("40.00", "120.00", 0) if heading == "D/C" else ("100.00", "60.00", 0))


@pytest.mark.parametrize("beside", ["-", "无", "期初", "(D/J)", "收付", "方向不明"])
@pytest.mark.parametrize("heading", ["借贷标志", "借贷方向", "D/C"])
def test_a_text_between_the_heading_and_its_letters_hides_no_pair(client, make_case, heading, beside):
    from openpyxl import Workbook

    from test_automatic_table_import import preview

    sheets = Workbook()
    for sheet, flags in ((sheets.active, ["D", "J"] * 2), (sheets.create_sheet(), ["D"] * 3)):
        lines = [line.replace("借贷标志", heading) for line in flagged(flags, balances=False)]
        if len(flags) == 4:
            lines.insert(1, f"6200990000000000001,2024-03-01,0.00,{beside},,")
        for line in lines:
            sheet.append(line.split(","))
    book = io.BytesIO()
    sheets.save(book)
    view = preview(client, make_case(), book.getvalue(), "letters.xlsx")
    assert view["table_summary"]["currency_direction_totals"] == {"CNY": {"in": "40.00", "out": "120.00"} if heading == "D/C" else {"in": "100.00", "out": "60.00"}}


def test_a_batch_tells_the_others_its_pair_below_an_opening_row():
    import zipfile

    from app import table_archive

    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as bundle:
        lines = flagged(["D", "J"] * 2, balances=False)
        bundle.writestr("a.csv", "\n".join([lines[0], "6200990000000000001,2024-03-01,0.00,-,,", *lines[1:]]) + "\n")
    told = table_archive.parse(io.BytesIO(raw.getvalue()), upload_notes=[], structure_reading=True, amount_sign=True)
    assert told[table_archive.UPLOAD_NOTES_KEY]["notes"] == [table_archive.LETTER_NOTES["pair"]]


@pytest.mark.parametrize("later, cells", [
    ("账号,交易日期,交易金额,渠道,对方账号,对方户名,借贷标志", ["6200990000000000001,2024-03-05,5.00,D,6200990000000000003,合成乙,借",
                                                "6200990000000000001,2024-03-06,5.00,J,6200990000000000003,合成乙,借"]),
    ("账号,姓名,开户日期,渠道", ["6200990000000000001,合成甲,2020-01-01,D", "6200990000000000002,合成乙,2020-01-02,J"])])
def test_letters_of_another_column_below_an_older_table_are_no_pair(client, make_case, later, cells):
    """They stand under 渠道 of the second table, not under the 借贷标志 of the first."""
    from openpyxl import Workbook

    from test_automatic_table_import import preview

    sheets, ledger = Workbook(), later.endswith("借贷标志")
    first = flagged(["借", "贷"], balances=False)
    if first[0].split(",").index("借贷标志") != 3:
        first = ["账号,交易日期,交易金额,借贷标志,对方账号", "6200990000000000001,2024-03-01,10.00,借,6200990000000000003",
                 "6200990000000000001,2024-03-02,20.00,贷,6200990000000000003"]
    for sheet, lines in ((sheets.active, [*first, "", later, *cells]), (sheets.create_sheet(), flagged(["D"] * 3, balances=False))):
        for line in lines:
            sheet.append(line.split(","))
    book = io.BytesIO()
    sheets.save(book)
    summary = preview(client, make_case(), book.getvalue(), "letters.xlsx")["table_summary"]
    assert summary["currency_direction_totals"] == {"CNY": {"in": "20.00", "out": "80.00" if ledger else "70.00"}}  # The lone D is debit, and asks.


@pytest.mark.parametrize("second", [",,,(D/J),账号", "Account No,Date,Amount,D/J,Counterparty Account", "Account No,Date,Amount,Type,Counterparty Account",
                                    "Account No,Date,Amount,DC Flag,Counterparty Account", "必填,交易日期,交易金额,填D或J,账号", "上期余额,,,-,"])
def test_a_second_heading_row_hides_no_pair(client, make_case, second):
    from openpyxl import Workbook

    from test_automatic_table_import import preview

    sheets = Workbook()
    for sheet, flags in ((sheets.active, ["D", "J"] * 2), (sheets.create_sheet(), ["D"] * 3)):
        lines = flagged(flags, balances=False)
        for line in [lines[0], *([second] if len(flags) == 4 else []), *lines[1:]]:
            sheet.append(line.split(","))
    book = io.BytesIO()
    sheets.save(book)
    summary = preview(client, make_case(), book.getvalue(), "letters.xlsx")["table_summary"]
    totals = (summary.get("currency_direction_totals") or {}).get("CNY", {})
    # The pair of the first sheet is read, or waits below a heading nobody knows; the lone D of the second counts as beside J.
    assert (totals.get("in", "0.00"), totals.get("out", "0.00")) in (("100.00", "60.00"), ("60.00", "0.00")), totals


@pytest.mark.parametrize("heads", ["账号,交易日期,交易金额,,对方账号,借贷标志", "甲,乙,丙,类别,丁,戊"])
def test_a_later_table_closes_every_column_above_it(heads):
    # D and J under no heading, or under one nobody knows, are not the letters of the ledger above.
    above = flagged(["借", "贷"], balances=False)
    below = [f"6200990000000000001,2024-03-0{n},5.00,{letter},6000990000000000011,借" for n, letter in enumerate("DJDJ", 1)]
    rows = [line.split(",") for line in [*above, heads, *below]]
    facts = table_import.table_amount_sign.pinyin_facts(
        [rows], lambda heading: table_import._names_the_direction(heading, table_import.IDENTITY_PROFILE),
        lambda row: table_import._heads_a_table(row, table_import.IDENTITY_PROFILE))
    assert "pair" not in facts


@pytest.mark.parametrize("ways", [["收", "支"], ["贷", "借"], ["1", "0"], ["+", "-"], ["C", "D"]], ids="/".join)
@pytest.mark.parametrize("placed", ["sheet", "archive", "below"])
def test_a_table_with_d_alone_is_judged_by_itself_beside_other_words(client, make_case, ways, placed):
    """Words, codes, signs and letters elsewhere say nothing of a D: it counts as debit and its table asks."""
    import zipfile

    import openpyxl

    from test_automatic_table_import import preview

    def result(*tables):
        raw = io.BytesIO()
        if placed == "archive":
            with zipfile.ZipFile(raw, "w") as bundle:
                for n, lines in enumerate(tables):
                    bundle.writestr(f"{n}.csv", "\n".join(lines) + "\n")
        else:
            book = openpyxl.Workbook()
            for n, lines in enumerate(tables):
                sheet = book.active if placed == "below" or n == 0 else book.create_sheet(f"表{n}")
                for line in lines:
                    sheet.append(line.split(","))
            book.save(raw)
        found = preview(client, make_case(f"Synthetic {len(tables)}"), raw.getvalue(), "tables.zip" if placed == "archive" else "tables.xlsx")["table_summary"]
        return found["accepted"], found["unresolved"], float(found.get("currency_direction_totals", {}).get("CNY", {}).get("out", 0))

    first, d_alone = flagged(ways * 2, balances=False), flagged(["D"] * 3, balances=False)
    before, both = result(first), result(first, d_alone)
    assert tuple(after - was for was, after in zip(before, both)) == (3, 0, 60.0)


FOOTS = ["本页小计,无,无,无,无", "制表人,张三,复核人,李四", "以下,空白,制表,复核", "制表人,张三,复核人,李四,经办人,王五"]
SMALL = [[",,项目,等级", ",,丙,D", ",,丙,J"], [",,,等级", ",,,D", ",,,J"], ["姓名,客户级别2,网点1,等级", "虚构甲,一,二,D", "虚构甲,一,二,J"],
         ["项目1,说明,值,等级", "甲,乙,丙,D", "甲,乙,丙,J"]]


@pytest.mark.parametrize("foot", FOOTS)
def test_a_foot_within_a_ledger_hides_no_letter_below_it(client, make_case, foot):
    ledger = flagged(["D", "D", "J", "J"], balances=False)
    assert _two_sheets(client, make_case, [*ledger[:3], foot, *ledger[3:]]) == {"in": "90.00", "out": "70.00"}


@pytest.mark.parametrize("small", SMALL)
def test_a_small_list_below_a_ledger_says_nothing_of_the_letters_elsewhere(client, make_case, small):
    ledger = flagged(["借", "贷"], balances=False)
    assert _two_sheets(client, make_case, [*ledger, "", *small]) == {"in": "20.00", "out": "70.00"}


@pytest.mark.parametrize("above, summed", [(["借", "贷"], {"in": "20.00", "out": "70.00"}), (["D", "D"], {"in": "0.00", "out": "60.00"}), (["D", "J"], {"in": "110.00", "out": "70.00"})])
def test_a_row_that_may_head_another_table_or_be_a_foot_lends_no_letter_either_way(client, make_case, above, summed):
    """甲, 乙, blank, 类别: D and J below it are no pair with a D above it, nor letters of 借 and 贷. They wait, and turn no other sheet."""
    below = ["甲,乙,,类别", "虚构,2024-03-05,40.00,D", "虚构,2024-03-06,50.00,J"]
    assert _two_sheets(client, make_case, [*flagged(above, balances=False), "", *below]) == summed


def _two_sheets(client, make_case, first):
    """The totals of ``first`` and a second sheet that writes only D and no balance: its three rows count and ask."""
    from openpyxl import Workbook

    from test_automatic_table_import import preview

    sheets = Workbook()
    for sheet, lines in ((sheets.active, first), (sheets.create_sheet(), flagged(["D"] * 3, balances=False))):
        for line in lines:
            sheet.append(line.split(","))
    book = io.BytesIO()
    sheets.save(book)
    summary = preview(client, make_case(), book.getvalue(), "letters.xlsx")["table_summary"]
    return (summary.get("currency_direction_totals") or {}).get("CNY", {})


# --- one letter alone is proved by the balances of its own table and by nothing else ----------------------

LONE = ["D", "d", "Ｄ", "J", "j", "Ｊ"]


@pytest.mark.parametrize("letter", LONE)
def test_a_letter_that_stands_alone_without_balances(letter):
    """D counts as debit and asks once (ruling of 2026-12-29); J alone in its file waits, as it always did."""
    assert sides(flagged([letter] * 3, balances=False)) == (("0.00", "60.00", 0) if letter in LONE[:3] else ("0.00", "0.00", 3))


def _alone(letter, moved, rows):
    """A ledger with one letter whose balances rise ("in") or fall ("out"); an opening balance is not written."""
    balance, lines = 1000, ["账号,交易日期,交易金额,借贷标志,对方账号,对方户名,账户余额"]
    for n in range(rows):
        balance += (n + 1) * (10 if moved == "in" else -10)
        lines.append(f"6200990000000000001,2024-03-{n + 1:02},{(n + 1) * 10}.00,{letter},600099000000000001{n},虚构{n},{balance}.00")
    return lines


@pytest.mark.parametrize("letter", LONE)
@pytest.mark.parametrize("moved", ["in", "out"])
def test_the_balances_of_its_own_table_prove_a_letter_that_stands_alone(letter, moved):
    assert sides(_alone(letter, moved, 4)) == (("100.00", "0.00", 0) if moved == "in" else ("0.00", "100.00", 0))


@pytest.mark.parametrize("letter", LONE)
def test_one_payment_with_a_balance_proves_no_letter(letter):
    assert sides(_alone(letter, "out", 1)) == (("0.00", "10.00", 0) if letter in LONE[:3] else ("0.00", "0.00", 1))


def test_a_d_beside_cr_in_its_own_column_is_debit():
    assert sides(flagged(["D", "CR", "D"], balances=False)) == ("20.00", "40.00", 0)


@pytest.mark.parametrize("letter", ["D", "J"])
@pytest.mark.parametrize("others", [["D", "J"] * 2, ["C", "D"] * 2, ["借", "贷"] * 2], ids="/".join)
@pytest.mark.parametrize("placed", ["below", "sheet", "archive", "below without its own sheet line"])
def test_a_lone_letter_counts_as_beside_its_pair_and_only_d_without_one(client, make_case, letter, others, placed):
    """Below another table, in another sheet, in another file of the archive, and right below a table with both letters."""
    import zipfile

    import openpyxl

    from test_automatic_table_import import preview

    def result(*tables):
        raw = io.BytesIO()
        if placed == "archive":
            with zipfile.ZipFile(raw, "w") as bundle:
                for n, lines in enumerate(tables):
                    bundle.writestr(f"{n}.csv", "\n".join(lines) + "\n")
        else:
            book = openpyxl.Workbook()
            for n, lines in enumerate(tables):
                sheet = book.active if placed.startswith("below") or n == 0 else book.create_sheet(f"表{n}")
                for line in ["", *lines] if placed == "below" and n else lines:
                    sheet.append(line.split(","))
            book.save(raw)
        found = preview(client, make_case(f"Synthetic {len(tables)}"), raw.getvalue(),
                        "tables.zip" if placed == "archive" else "tables.xlsx")["table_summary"]
        return found["accepted"], found["unresolved"], found["currency_direction_totals"]["CNY"]

    first, alone = flagged(others, balances=False), flagged([letter] * 3, balances=False)
    accepted, waiting, totals = result(first)
    way = {"D": "in" if others[:2] == ["D", "J"] else "out", "J": "out" if others[:2] == ["D", "J"] else None}[letter]
    if way is None:
        assert result(first, alone) == (accepted, waiting + 3, totals)
    else:
        assert result(first, alone) == (accepted + 3, waiting, {**totals, way: f"{float(totals[way]) + 60:.2f}"})


@pytest.mark.parametrize("remark", ["见附件", "备注续行"])
def test_one_remark_under_the_direction_heading_parts_no_letters(client, make_case, remark):
    ledger = flagged(["D", "D", "J", "J"], balances=False)
    assert _two_sheets(client, make_case, [*ledger[:3], f",,,{remark},,", *ledger[3:]]) == {"in": "90.00", "out": "70.00"}


def _lone(letter, rows):
    """``rows``: (written time, amount as written, balance) of one account under one letter."""
    text = "账号,交易时间,交易金额,借贷标志,对方账号,对方户名,账户余额\n" + "".join(
        f"6200990000000000001,{at},{amount},{letter},600099000000000{n:04d},虚构{n},{balance}\n" for n, (at, amount, balance) in enumerate(rows))
    return table_import.parse(io.BytesIO(text.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)


def _ways(plan):
    return ["out" if row["payer_account"] == "6200990000000000001" else "in" for row in plan["rows"]]


@pytest.mark.parametrize("letter", ["D", "J"])
def test_a_minus_beside_an_unproved_letter_proves_no_direction(letter):
    """D 100, D 50, D -70: the third waits whatever the others do."""
    assert _ways(_lone(letter, [("2024-03-01", "100.00", ""), ("2024-03-02", "50.00", ""), ("2024-03-03", "-70.00", "")])) == (["out"] * 2 if letter == "D" else [])
    assert _ways(_lone(letter, [("2024-03-01", "-100.00", ""), ("2024-03-02", "-50.00", "")])) == []


@pytest.mark.parametrize("letter", ["D", "J"])
def test_a_minus_that_the_balances_move_like_the_plain_amounts_leaves_the_table_open(letter):
    """Money out with the balance before each row, and a return among it: its minus looks like one more payment out."""
    assert _ways(_lone(letter, [("2024-03-05 09:14:07", "-100.00", "49600.00"), *((f"2024-03-05 09:1{n}:07", "100.00", f"{50000 - 100 * n}.00") for n in (3, 2, 1, 0))])) == []


@pytest.mark.parametrize("clock", ["", " 00:00:00"])
@pytest.mark.parametrize("letter", ["D", "J"])
def test_balances_of_one_day_without_a_clock_prove_no_letter(letter, clock):
    """Money out, oldest first, the balance printed before each payment; as well money in, newest first, printed after it."""
    amounts, before = ("100.00", "140.00", "175.00", "210.00"), ("5000.00", "4900.00", "4760.00", "4585.00")
    assert _ways(_lone(letter, [(f"2024-03-05{clock}", *row) for row in zip(amounts, before)])) == (["out"] * 4 if letter == "D" else [])
    # The same figures with days, or clocks, that show their order are read.
    after = ("4900.00", "4760.00", "4585.00", "4375.00")
    for at in ("2024-03-0{}", "2024-03-05 09:1{}:07"):
        assert _ways(_lone(letter, [(at.format(n + 1), *row) for n, row in enumerate(zip(amounts, after))])) == ["out"] * 4
