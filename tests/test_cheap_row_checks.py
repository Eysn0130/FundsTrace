"""Checks that hardly any row meets answer early: each early answer equals the whole check, written out again here."""
import datetime as dt
import random
import re
import unicodedata
import unittest
from contextlib import nullcontext
from decimal import Decimal

from app import table_import as ti
from app import table_structure_reading as sr
from app import native, table_unseen_headings, unit_captions, unit_statement_reading

WORDS = ["", " ", "合计", "本页合计", " 小計：", "总计", "累计金额", "转账合计", "7月份货款合计", "计算机", "会计费", "对方信息", "對方", "对手方", "交易对方 账户",
         "客户", "本人", "户名", "账号", "帐号", " 帐 户 ", "卡号/账号", "行号", "开户行", "对方-帐户_号", "ＡＢＣ 帐号", "Amount (CNY)", "万元", "人民币元",
         "（万元）", "单位：万元", "USD 000s", "'000", "BOB000", "SYN-000000012", "千元", "K", "百万", "￥", "1,234.50", "-5.00", "2026-01-02",
         "2026-01-02 03:04:05", "2026-02-30 03:04:05", "2026年1月2日", "20260102", "合成对手", "x" * 70, "对方" + "户" * 70, "\u3000户名\u3000", "⾔计", "計"]


def words(seed=0, count=4000):
    chance = random.Random(seed)
    letters = "合计計小总累对方手端账帐户号名行单位万千元人民币 　-_:：()（）0123456789.,aUSDk"
    yield from WORDS
    for _ in range(count):
        yield "".join(chance.choice(letters) for _ in range(chance.randint(0, 9)))


def rows(seed=1, count=3000):
    chance, texts = random.Random(seed), list(words(seed, 400))
    odd = [None, 5, 1.5, True, dt.datetime(2026, 1, 2), ti._WorkbookValue("合计"), ti._WorkbookValue("户名", formula=True, stored="1"),
           ti._WorkbookValue("", invalid_type=True)]
    for _ in range(count):
        yield [chance.choice(odd) if chance.random() < .05 else chance.choice(texts) for _ in range(chance.randint(0, 6))]


class EarlyAnswers(unittest.TestCase):
    def versions(self):
        yield sr.reading(True)
        yield sr.reading(5)
        yield nullcontext()

    def test_headings_are_compared_as_before(self):
        def whole(value):
            value = re.sub(r"[\s_\-]+", "", unicodedata.normalize("NFKC", str(value)).strip().lower())
            return value.replace("帐", "账") if "帐" in value and sr.exported_codes() else value
        class Other(str):
            def __str__(self):
                return "another"
        for version in self.versions():
            with version:
                for text in [*words(), None, 5, 5.0, True, Other("户名")]:
                    self.assertEqual(ti._norm(text), whole(text))

    def test_total_words_are_found_as_before(self):
        fields = {"trade_time": [{"index": 0}], "amount": [{"index": 2}]}
        def whole(row, says):
            return next((ti._text(cell) for index, cell in enumerate(row) if index not in {0, 2} and says(ti._text(cell))), None)
        for version in self.versions():
            with version:
                for row in rows():
                    for says in (sr.total_cell, sr.running_total_cell, sr.kind_total_cell, sr.plain_total_cell):
                        self.assertEqual(ti._total_word_cell(row, fields, says), whole(row, says), row)

    def test_party_headings_are_found_as_before(self):
        self.assertFalse([label for label in (*sr._KNOWN_GROUPS, *sr._PARTY_LEAVES) if label.isascii()])
        for version in self.versions():
            with version:
                lines = list(rows())
                for row, lower in zip(lines, lines[1:]):
                    self.assertIs(sr.party_upper_row(row, lower, ti._text), any(
                        sr._names_party(sr.plain(ti._text(cell))) for cell in row) and any(sr.plain(ti._text(cell)) in sr._PARTY_LEAVES for cell in lower), row)

    def test_a_kept_party_answer_belongs_to_its_reading(self):
        answers = []
        for label in ("往来单位", "往来方", "交易对象", "对方信息"):
            for version in (True, 5, True):
                with sr.reading(version):
                    said = sr.party_upper_row([label], ["户名"], ti._text)
                    self.assertIs(said, sr._names_party(sr.plain(label)) and sr.plain("户名") in sr._PARTY_LEAVES, (label, version))
                    answers.append((label, version, said))
        self.assertTrue(any((label, 5, not said) in answers for label, version, said in answers if version is True))

    def test_a_kept_unit_belongs_to_its_reading(self):
        whole, told = unit_captions._word.__wrapped__, set()
        for text in ("千", "萬圆", "人民币万", "USD desk", "万元"):
            for version in (11, 8, 2, 11):
                token = unit_statement_reading._VERSION.set(version)
                try:
                    said = unit_captions.word(text)
                    self.assertEqual(said, whole(text, False, None, None), (text, version))
                    told.add((text, version, said))
                finally:
                    unit_statement_reading._VERSION.reset(token)
        for one, other in ((11, 8), (11, 2)):
            self.assertTrue(any(version == one and not {(text, other, said)} & told for text, version, said in told), (one, other))

    def test_a_carried_balance_and_a_named_day_are_notes_as_before(self):
        candidates = {"trade_time": [{"index": 0}], "amount": [{"index": 1, "factor": Decimal(1)}],
                      "balance": [{"index": 2, "factor": Decimal(1)}], "summary": [{"index": 3}]}
        previous, notes = ["2025-02-06 10:00:00", "5.00", "2292.91", "货款"], 0
        lines = [["接上页", "", "2292.91", ""], ["接上页", " ", "2,292.91", "\u3000"], ["", "承前页", "2292.91", "\t"], ["接上页", "", "2292.90", ""],
                 ["接上页", "", "2292.91", "货款"], ["接上页", "5.00", "2292.91", ""], ["以上为 2025-02-06 交易", "", "", ""],
                 ["以上为 2025-02-06 交易", " ", "", None], ["以上为 2025-02-06 交易", "", "", "货款"], ["以上为 2025-02-06 交易", "5.00", "2292.91", ""], ["", "", "", ""]]
        with sr.reading(True):
            for row in lines:
                whole = bool(table_unseen_headings.carried_page(ti, row, candidates, previous) or table_unseen_headings.names_the_day_above(ti, row))
                said = ti._footer_line(row, 1, candidates, [previous, row], 0, {}, ti._PageSums(), previous)
                self.assertEqual(said == "note", whole or ti._says_nothing(row), row)
                notes += whole
        self.assertEqual(notes, 5)

    def test_units_are_read_as_before(self):
        whole = unit_captions._word.__wrapped__
        for version in (unit_statement_reading.VERSION, 2, 8):
            token = unit_statement_reading._VERSION.set(version)
            try:
                for off in (False, True):
                    with ti.historical_cell_reading(off):
                        for text in words():
                            for stated in (False, True):
                                self.assertEqual(unit_captions.word(text, stated), whole(text, stated, None, None), text)
            finally:
                unit_statement_reading._VERSION.reset(token)

    def test_currencies_are_read_as_before(self):
        cells = [*words(3, 1500), "CNY", "cny", "RMB", "人民币", "人民幣", "￥", "156", "840", "036", "本币", "CNH", "USD", "usd", "美元现汇", "港纸", "瑞郎",
                 "CNY钞", "156-人民币", "USDT", "外币", "多币种", "01", "001", "", "x" * 40]
        for version in (True, 5, 12, 16):
            for units in (unit_statement_reading.VERSION, 7):
                for off in (False, True):
                    token = unit_statement_reading._VERSION.set(units)
                    try:
                        with sr.reading(version), ti.historical_cell_reading(off):
                            for text in cells:
                                self.assertEqual(ti._source_currency(text), ti._read_currency(text), text)
                    finally:
                        unit_statement_reading._VERSION.reset(token)

    def test_a_kept_currency_belongs_to_its_reading(self):
        readings, told = [(version, units, off) for version in (True, 5, 12, 16, 28) for units in (11, 7) for off in (False, True)], {}
        for text in (" CNY", "\u3000美元", "124", "036", "CNH", "人民币户", "瑞郎"):
            for version, units, off in (*readings, *reversed(readings)):
                token = unit_statement_reading._VERSION.set(units)
                try:
                    with sr.reading(version), ti.historical_cell_reading(off):
                        told[text, version, units, off] = said = ti._source_currency(text)
                        self.assertEqual(said, ti._read_currency(text), (text, version, units, off))
                finally:
                    unit_statement_reading._VERSION.reset(token)
        for part in (1, 2, 3):  # Each part of a reading changes some answer, so a key without it fails above.
            self.assertTrue(any(said != other and all(one == two for at, (one, two) in enumerate(zip(key, beside)) if at != part)
                                for key, said in told.items() for beside, other in told.items()), part)

    def test_present_cells_are_told_as_before(self):
        for row in rows():
            for cell in row:
                typed = isinstance(cell, ti._WorkbookValue) and (cell.formula or cell.invalid_type)
                self.assertEqual(bool(ti._cell_present(cell)), bool(typed or ti._text(cell)))

    @unittest.skipIf(native.module is None, "only the Rust module fills the window")
    def test_a_clock_of_the_window_is_the_clock_of_the_cell(self):
        stamps = [f"{2000 + number}{mark}{number % 12 + 1:02}{mark}{number % 28 + 1:02}{clock}" for number in range(40)
                  for mark, clock in (("-", ""), ("/", " 03:04:05"), ("-", " 23:59"), (".", ""), ("", ""))]
        texts = [*stamps, "2026-02-30 03:04:05", "2026-13-01", "01/02/2026", *[text for text in words() if text][:200]]
        ways = [{}, {"compact_dated_clock": True}, {"day_month": "dmy"}, {"day_month": "mdy"}]
        for version in (True, 5, 12):
            with sr.reading(version):
                alone = [[ti._time(text, **way) for text in texts] for way in ways]
                token = ti._WINDOW.set([{}, {}])
                try:
                    ti._prime_window([[text] for text in texts], 0, {"trade_time": [{"index": 0}]})
                    self.assertGreater(len(ti._WINDOW.get()[0]), 50)
                    self.assertEqual([[ti._time(text, **way) for text in texts] for way in ways], alone)
                finally:
                    ti._WINDOW.reset(token)


if __name__ == "__main__":
    unittest.main()
