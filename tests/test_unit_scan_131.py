"""The bounded CSV unit scan may prove silence, never decide a scale or its scope."""
import csv
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

import pytest

from app import native, statement_evidence, statement_field_plan, table_import as table
from app import table_movement_units as units, table_structure_reading as structure
from app import unit_captions as captions, unit_statement_reading


HEAD = ["交易时间", "本方账号", "交易金额", "收付标志", "余额", "对方账号", "对方户名", "摘要", "币种"]
NATIVE = pytest.mark.skipif(native.module is None, reason="requires the enabled native spelling reader")


def payment(i):
    return [f"2032-02-29 08:{i // 60:02d}:{i % 60:02d}", "8700000000000001", "12.50", "出", "",
            f"9500000000{i:06d}", "合成乙", f"FT-{i:012d}", "CNY"]


def ledger(*above, count=64):
    return [*above, HEAD[:], *(payment(i) for i in range(count))]


def collect(rows, first=0, *, reader=units.collect, names=(), included=None, single=True,
            version=True, reading=True, explicit=True, **options):
    with (structure.reading(version), unit_statement_reading.reading(reading),
          statement_evidence.reading(explicit), statement_evidence.recording() as used):
        columns = table._candidates(rows[first], table.PROFILE)
        claims = reader(rows, first, columns, table.PROFILE, (), included, single_sheet=single,
                        signed_contract=None, endpoint_notes={}, names=names, **options)
        # Tuple equality alone discards the original wording attached to _Claim.
        observed = [(key, [(tuple(c), c.text) for c in values]) for key, values in claims.items()]
        resolved, issue, citation = units.apply(claims, first + 1, first + 2, rows[first + 1], columns)
        return type(claims), observed, used[0], resolved["amount"][0]["factor"], issue, citation


def compared(rows, first=0, **options):
    with patch.object(native, "module", None):
        reference = collect(rows, first, **options)
    assert collect(rows, first, **options) == reference
    return reference[1:]


@NATIVE
def test_padded_ids_do_not_reparse_every_cell_or_disable_the_sheet_gate():
    rows = ledger(count=257)
    with (patch.object(native.module, "statement_spellings", wraps=native.module.statement_spellings) as batches,
          patch.object(units, "_statement", wraps=units._statement) as statements,
          patch.object(captions, "of_row", wraps=captions.of_row) as parsed,
          patch.object(captions, "collect", wraps=captions.collect) as scoped):
        assert collect(rows)[1:] == ([], False, Decimal(1), None, "")
    assert batches.called and all(0 < len(c.args[0]) <= table._TOKEN_LIMIT for c in batches.call_args_list)
    assert statements.call_count < len(rows)
    scoped.assert_called_once()
    parsed.assert_not_called()


@pytest.mark.parametrize("line,text,column", [
    (["'000"], "000", 1), (["USD 000s"], "000usd", 1), (["x1000"], "x1000", 1),
    (["x1000000"], "x1000000", 1), (["CNY1000000"], "cny1000000", 1),
    (["USD1000"], "usd1000", 1), (["*100"], "*100", 1), (["单位", "1000"], "1000", 2),
    (["unit", "0 00s"], "000", 2), (["省略000"], "省略000", 1), (["000省略"], "000省略", 1),
    (["尾数三位省略"], "尾数三位省略", 1), (["Amounts in millions"], "amountsinmillions", 1),
    (["单位", "万元", "单位", "元"], "万元", 2),
])
def test_possible_scale_keeps_its_question_and_physical_cell(line, text, column):
    claims, _, _, issue, citation = compared(ledger(line), 1)
    assert claims == [((2, 0), [((1, column, "", "", "", False), text)])]
    assert issue == "unknown_unit" and citation.startswith(f"R1C{column} ")


def test_split_amount_and_flattened_label_keep_distinct_witnesses():
    claims, used, _, issue, citation = compared(ledger(["交易金额", "", "（万元）"]), 1)
    assert claims == [((2, 0), [((1, 1, "", "", "", False), "交易金额（万元）"),
                              ((1, 3, "", "", "", False), "万元")])]
    assert used and issue == "unknown_unit" and citation.startswith("R1C1 ")
    for line in (["单（精确到分）位：万元"], ["单位；萬元"]):
        assert compared(ledger(line), 1)[1:] == (True, Decimal(10000), None, "R1C1→R3C3")


def test_round_figures_and_serials_cannot_hide_a_note_or_change_its_scope():
    rows = ledger()
    for i, text in enumerate(("1000", "000", "1,000.00", "-0.000", "USD10000000", "x10000000",
                              "000SYN-0001", "K-1000", "000s-000"), 1):
        rows[i][7] = text
    rows[-1][7] = "本表币种为USD"
    assert compared(rows) == ([], False, Decimal(1), None, "")
    rows[0][7] = "单位说明"
    assert compared(rows)[0] == [((1, 0), [((65, 8, "", "", "", False), "本表币种为USD")])]
    rows[-1][7] = "本行金额以分列示"
    assert compared(rows)[0] == [((1, 65), [((65, 8, "本行", "金额", "分", False), "本行金额以分列示")])]
    rows[-1][7] = "本表金额以分列示"
    assert compared(rows)[2:] == (Decimal("0.01"), None, "R65C8→R2C3")


def test_lookahead_crosses_a_batch_and_a_repeated_heading_can_return_to_yuan():
    rows = ledger(*([[]] * 255), ["单位"], [], ["千元"], count=2)
    rows += [["单位", "元"], HEAD[:], payment(3)]
    claims, used, factor, issue, citation = compared(rows, 258)
    assert claims == [((259, 0), [((256, 1, "本表", "*", "千元", False), "千元")])]
    assert (used, factor, issue, citation) == (True, Decimal(1000), None, "R256C1→R260C3")


def test_names_are_weighed_even_when_no_payment_can_speak():
    names = (("文件名称", captions.of_name("收入_万元.csv")),)
    for reader in (units.collect, statement_field_plan.movement_units):
        claims, used, _, issue, citation = compared(ledger(), names=names, reader=reader)
        assert claims == [((1, 0), [(("", "文件名称", "", "", "", False), "万元")])]
        assert used and issue == "unknown_unit" and citation.startswith("文件名称 ")
        assert compared(ledger(["单位：元"]), 1, names=names, reader=reader) == ([], True, Decimal(1), None, "")


def test_the_raw_physical_heading_can_open_the_normalized_caption_scan():
    row = ["2032-02-29 11:12:13", "123456", "12.50", "出", "", "998877", "合成乙", "合成转账", "CNY", ""]
    rows = [["ＵＮＩＴ", "１０００"], [*HEAD, "附加列"], *[row[:] for _ in range(64)]]
    assert compared(rows, 1) == ([], False, Decimal(1), None, "")
    # The only raw _MAY match is the physical heading. Full-width text
    # above it matches only after normalization in the second pass.
    rows[1][-1] = "单位说明"
    assert compared(rows, 1)[0] == [((2, 0), [((1, 2, "", "", "", False), "1000")])]


def test_unread_text_beside_a_label_checks_below_and_keeps_the_first_location():
    rows = [*ledger(count=254), ["单位", "", "含其他折算"], [], ["CNY"], ["单位：万元", "另行说明"]]
    with structure.reading(True):
        for module in (None, native.module):
            with patch.object(native, "module", module):
                assert captions.unread_lines(rows) == (256, "元", "含其他折算")
                assert captions.unread_lines(rows, {256}) == (259, "万元", "另行说明")


def test_a_row_edit_or_a_different_generation_cannot_borrow_silence():
    rows = ledger(["000"])
    assert compared(rows, 1) == ([], False, Decimal(1), None, "")
    rows[0][0] = "金额：万元"
    assert compared(rows, 1)[2:] == (Decimal(10000), None, "R1C1→R3C3")
    assert compared(rows, 1, version=28)[3] == "unknown_unit"
    assert compared(rows, 1, version=27) == ([], False, Decimal(1), None, "")
    assert compared(rows, 1, explicit=False) == ([], False, Decimal(1), None, "")
    assert compared(rows, 1, included=set(range(2, len(rows) + 1))) == ([], False, Decimal(1), None, "")
    rows[0][0] = "本文件交易金额以分列示"
    for reading in (False, *unit_statement_reading.POLICIES):
        assert compared(rows, 1, reading=reading)[2:] == (Decimal("0.01"), None, "R1C1→R3C3")
    for module in (None, native.module):
        with (patch.object(native, "module", module),
              pytest.raises(table.TableImportError, match="^原第 1 行第 1 列声明跨表，适用范围待核$")):
            collect(rows, 1, single=False)


def test_mixed_and_unsupported_cells_use_the_original_interpreter():
    class Text(str):
        pass

    for cell in (None, 1000, True, Decimal("-0"), "\ud800", "A" * 513, Text("单位：万元"),
                 table._WorkbookValue("单位：万元")):
        rows = ledger([cell])
        assert compared(rows, 1)[1] is (isinstance(cell, (Text, table._WorkbookValue)))


@NATIVE
def test_missing_or_failed_spelling_reader_cannot_silence_the_only_claim():
    for line, citation in ((["单位", "千元"], "R1C2→R3C3"), (["本表金额以万元列示"], "R1C1→R3C3")):
        rows = ledger(line)
        with patch.object(native.module, "statement_spellings", None):
            assert compared(rows, 1)[-1] == citation
        for failure in (native.module.Declined(), MemoryError()):
            with patch.object(native.module, "statement_spellings", side_effect=failure):
                assert compared(rows, 1)[-1] == citation


@NATIVE
def test_replaced_cell_does_not_borrow_a_negative_from_the_same_position():
    rows = ledger()
    spellings = native.module.statement_spellings

    def replace_after_read(batch):
        result = spellings(batch)
        rows[-1][:] = ["*100"]
        return result

    with patch.object(native.module, "statement_spellings", replace_after_read):
        assert collect(rows)[1] == [((1, 0), [((65, 1, "", "", "", False), "*100")])]


@NATIVE
def test_declining_a_middle_batch_keeps_the_last_claim_and_calendar():
    rows = ledger(count=514)
    rows[255][0] = "2031-02-29 12:00:00"
    rows[256][0] = "2032-02-29 12:00:00"
    rows[257][0] = "2032-02-29 25:00:00"
    rows.append(["省略000"])
    out = StringIO(newline="")
    csv.writer(out).writerows(rows)
    data = out.getvalue().encode("utf-8-sig")

    def read():
        return table.parse(data, suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="合成.csv")

    with patch.object(native, "module", None):
        expected = read()
    spellings = native.module.statement_spellings
    declined = []

    def sometimes(batch):
        if any(line and line[0] == "2032-02-29 25:00:00" for line in batch):
            declined.append(len(batch))
            raise native.module.Declined()
        return spellings(batch)

    with patch.object(native.module, "statement_spellings", sometimes):
        actual = read()
    assert actual == expected
    assert declined and not actual["rows"]
    assert "unknown_unit" in {r["reason_code"] for r in actual["records"]}


def test_a_long_serial_number_is_silent_only_where_no_test_finds_a_unit_in_it():
    """Serial numbers are passed over unread, whatever noughts they write; a unit's word or a round factor never is."""
    import random
    chance = random.Random(131)
    parts = ("usd", "cny", "rmb", "k", "mm", "mn", "in", "x", "1000", "000", "1000000", "unit", "amount", "currency", "scaled", "denominat",
             "thousand", "million", "cents", "fee", "balance", "SYN", "B", "2031", "100000000", "3w")
    taken = 0
    with structure.reading(True), unit_statement_reading.reading(True), statement_evidence.reading(True):
        for _ in range(12000):
            code = "".join(chance.choice(parts) + chance.choice(("", "", "-")) for _ in range(chance.randint(1, 4))) + "".join(
                chance.choice("0000123") for _ in range(chance.choice((0, 3, 8, 12))))
            code = code.upper() if chance.random() < .3 else code
            if captions._SERIAL.fullmatch(code):
                taken += 1
                assert not captions._caption_cue(code) and not units.declaration_cue(code) and not captions.unread_beside((code,), ()), code
    assert taken > 1000
    for text in ("x1000000", "USD1000", "CNY1000000", "SYN-USD10,000", "unit-100000000", "AMOUNT-00000000", "金额00000000", "SYN-1000"):
        assert not captions._SERIAL.fullmatch(text), text
    assert captions._SERIAL.fullmatch("SYN-B-000000767") and captions._SERIAL.fullmatch("ABCD0000000001")


def test_a_column_beside_the_table_is_found_in_rows_shorter_and_longer_than_the_heading(monkeypatch):
    """_beside asks whether a column writes anything: once it does, later rows are not looked through again."""
    looked = []
    present = table._cell_present
    monkeypatch.setattr(table, "_cell_present", lambda cell: looked.append(cell) or present(cell))
    heading = ["交易时间", "本方账号", "交易金额"]
    full = ["2032-02-29 08:00:00", "8700000000000001", "12.50"]
    asked = lambda rows: table._beside(list(enumerate(rows, 2)), heading, {0, 1, 2}, {0, 1, 2}, {1})
    assert asked([full[:2], full, full[:1]]) == {} and not looked
    assert asked([full[:2], [*full, ""], [*full, "", ""]]) == {}
    looked.clear()
    assert asked([full[:2], [*full, "甲", "乙"], *([*full, "丙", "丁"] for _ in range(50))]) == {}
    assert looked == ["甲", "乙"]
    # A second payment beside the first, in rows longer than the heading, with a short and a plain row among them.
    beside = ["2032-02-29 09:00:00", "8700000000000002", "13.50"]
    rows = [full[:2], *([*full, "", *beside] for _ in range(6)), full]
    assert asked(rows) == {line: (4, 6) for line in range(3, 9)}
