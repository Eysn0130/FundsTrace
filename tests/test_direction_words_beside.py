"""A column of direction words under a heading nobody knows, beside balances that alone tell the direction."""
import io

import pytest

from app import table_amount_sign, table_import

OWN = "6200990000000000001"


def read(heading, words, *, debt=True, falls=False, change=None):
    """Twelve payments, every third one money in, with ``words`` for (in, out)."""
    balance, lines = 80000, []
    for number in range(12):
        into = number % 3 == 0
        amount = 100 + number * 7
        balance += amount if into != debt else -amount
        lines.append([f"2024-03-{number + 1:02d} 09:30:05", f"{amount}.00", words[0] if into else words[1], OWN,
                      f"60009900000000000{number % 4 + 11}", f"{balance}.00"])
    if change:
        change(lines)
    if falls:
        lines.reverse()
    text = f"交易时间,交易金额,{heading},账号,对方账号,余额\n" + "\n".join(map(",".join, lines)) + "\n"
    return table_import.parse(io.BytesIO(text.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")


def counts(plan):
    assert plan["stats"]["accepted"] + plan["stats"]["unresolved"] == 12
    return plan["stats"]["accepted"]


WORDS = [("收", "付"), ("进", "出"), ("贷", "借"), ("来账", "往账"), ("I", "O"), ("D", "J"), ("C", "D"), ("+", "-")]


@pytest.mark.parametrize("falls", [False, True])
@pytest.mark.parametrize("words", WORDS)
def test_words_that_deny_every_balance_make_the_rows_wait(words, falls):
    assert counts(read("标记", words, falls=falls)) == 0


@pytest.mark.parametrize("words", WORDS)
def test_words_that_bear_the_balances_out_change_nothing(words):
    assert counts(read("标记", words, debt=False)) >= 11


@pytest.mark.parametrize("words", [("1", "0"), ("1", "2"), ("甲", "乙"), ("柜面", "网银"), ("D", "D"), ("1", "1"), ("+", "+")])
def test_a_column_that_states_no_direction_is_not_heard(words):
    assert counts(read("标记", words)) >= 11


def test_one_other_cell_makes_it_no_column_of_directions():
    assert counts(read("标记", ("收", "付"), change=lambda lines: lines[5].__setitem__(2, "手续费"))) >= 11


def test_words_that_agree_as_often_do_not_deny():
    def half(lines):
        for line in lines[:7]:
            line[2] = {"收": "付", "付": "收"}[line[2]]
    assert counts(read("标记", ("收", "付"), change=half)) >= 11


def test_a_remark_is_never_heard():
    assert counts(read("摘要", ("收", "付"))) >= 11


def test_codes_count_by_the_balances_and_ask_once_whatever_they_mean_elsewhere():
    """Ruling of 2026-12-29: 1 and 0 against their usual sense may be other codes or a debt; one question tells. In their
    usual sense they settle the direction."""
    for heading in ("借贷标志", "标记"):
        plan = read(heading, ("1", "0"))
        assert counts(plan) >= 11 and sum("没有写明余额是本账户自己的存款" in (record["details"].get("amount_sign_question") or "") for record in plan["records"]) == 1
    plan = read("借贷标志", ("1", "0"), debt=False)
    assert counts(plan) == 12 and not any(record["details"].get("amount_sign_question") for record in plan["records"])


def test_only_the_book_whose_balance_is_denied_waits():
    def other(lines):
        balance = 5000
        for line in lines[6:]:
            line[3] = "6200990000000000002"
            balance += int(line[1][:-3]) * (1 if line[2] == "收" else -1)
            line[5] = f"{balance}.00"
    plan = read("标记", ("收", "付"), change=other)
    assert {row["self_account"] for row in plan["rows"]} == {"6200990000000000002"}


def test_a_file_that_writes_only_d_counts_it_as_debit_or_as_beside_its_j(client, make_case):
    """Ruling of 2026-12-29: counted, with one question for the table, instead of waiting."""
    import zipfile

    from test_automatic_table_import import preview
    from test_import_letter_directions import flagged, sides

    assert sides(flagged(["D", "D", "D"], balances=False)) == ("0.00", "60.00", 0)
    paid = flagged(["D", "D", "D"])
    paid = paid[:1] + [line.rsplit(",", 1)[0] + f",{left}.00" for line, left in zip(paid[1:], (990, 970, 940))]
    assert sides(paid) == ("0.00", "60.00", 0)
    empty = [paid[0], *(line.rsplit(",", 1)[0] + "," for line in paid[1:])]
    assert sides(empty) == ("0.00", "60.00", 0)
    for other, sums in ((["D", "J"] * 2, {"in": "100.00", "out": "60.00"}), (["D", "C"] * 2, {"in": "60.00", "out": "100.00"}),
                        (["借", "贷"] * 2, {"in": "60.00", "out": "100.00"})):
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as bundle:
            bundle.writestr("a.csv", "\n".join(flagged(["D", "D", "D"], balances=False)) + "\n")
            bundle.writestr("b.csv", "\n".join(flagged(other, balances=False)) + "\n")
        summary = preview(client, make_case("".join(other)), raw.getvalue(), "letters.zip")["table_summary"]
        assert (summary["currency_direction_totals"], summary["unresolved"]) == ({"CNY": sums}, 0), other


def test_the_code_of_cash_or_transfer_denies_no_direction():
    def beside(lines):
        for line in lines:
            line[2] = f"{line[2]},{1 - int(line[2])}"
    assert counts(read("借贷标志,现转标志", ("1", "0"), debt=False, change=beside)) == 12
    assert counts(read("借贷标志,某标志", ("1", "0"), debt=False, change=beside)) == 12
    assert counts(read("现转标志", ("0", "1"), debt=False)) >= 11


@pytest.mark.parametrize("heading", ["余额方向", "标记"])
def test_one_word_on_receipts_and_payments_alike_is_the_side_of_the_balance(heading):
    """贷 beside every balance of an ordinary account, with more payments than receipts (found with PR 914's tests)."""
    assert counts(read(heading, ("贷", "贷"))) >= 11 and counts(read(heading, ("贷", "贷"), debt=False)) >= 11


def test_a_flag_a_balance_contradicts_leaves_the_words_of_another_table_heard():
    """One table's row in doubt took the place of the words beside the other: the whole file was refused (2026-12-30)."""
    def lines(own, flags):
        balance = 50000
        for number, flag in enumerate(flags):
            into, amount = number % 3 == 0, 200 + number * 7
            balance += amount if into else -amount
            yield f"2024-03-{number + 1:02d} 09:30:05,{amount}.00,{flag or ('收' if into else '付')},{own},60009900000000000{number % 4 + 11},{balance}.00"
    # The seventh row says 付 and its balance rises.
    flagged = "\n".join(["交易时间,交易金额,收付标志,账号,对方账号,余额", *lines("6200990000000000027", [*[None] * 6, "付", *[None] * 5])])
    denied, balance = ["交易时间,交易金额,标记,账号,对方账号,余额"], 80000
    for number in range(12):
        into, amount = number % 3 == 0, 100 + number * 7
        balance += -amount if into else amount
        denied.append(f"2024-04-{number + 1:02d} 09:30:05,{amount}.00,{'收' if into else '付'},{OWN},60009900000000000{number % 4 + 11},{balance}.00")
    for text in (flagged + "\n\n" + "\n".join(denied), "\n".join(denied) + "\n\n" + flagged):
        plan = table_import.parse(io.BytesIO((text + "\n").encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
        doubted = [record for record in plan["records"] if table_amount_sign.ROW_DOUBT_REASON in str(record["details"])]
        assert len(doubted) == 1 and doubted[0]["disposition"] == "accepted"
        assert {row["self_account"] for row in plan["rows"]} == {"6200990000000000027"} and len(plan["rows"]) == 12
