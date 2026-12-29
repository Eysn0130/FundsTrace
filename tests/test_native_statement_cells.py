"""Exact statement cells at the CSV boundary and under the frozen reader."""
import datetime as dt
from decimal import Decimal, Rounded, localcontext
from itertools import product

import pytest

from app import native, table_import
from test_wallet_statement import ALI, ALI_OUT, WX, WX_OUT, raw

pytestmark = pytest.mark.skipif(native.core is None, reason="build the statement readers")


def test_both_wallet_parsers_reach_the_native_cells(monkeypatch):
    calls = set()
    for name in ("statement_amount", "statement_clock"):
        def observe(value, fn=getattr(native.core, name), key=name):
            result = fn(value)
            if result is not None:
                calls.add((key, value))
            return result
        monkeypatch.setattr(native.core, name, observe)
    for headers, row, literal in ((WX, WX_OUT, "¥108.03"), (ALI, ALI_OUT, "108.03")):
        calls.clear()
        raw(headers, row)
        assert ("statement_amount", literal) in calls
        assert ("statement_clock", row[0]) in calls


def test_ordinary_money_truth_and_versioned_fallback(monkeypatch):
    amounts = ["", "-", "--", "0", "-0", "+0000.0", "1.", ".1", "1.001", "1.000",
               "9999999999999999.99", "10000000000000000", "1,234.00", "(8.77)", "４.１",
               "0e-1001", "1e1001", "1.2.3", "＋４", "０", "0" * 257, "1\x00", "3.57"]
    values = [(mark + amount, {"factor": factor}) for mark, amount, factor in product(
        ("", "¥", "￥", "-¥"), amounts, (Decimal(1), Decimal("0.01"), Decimal("1.00"), None))]

    def results():
        return [(v.as_tuple() if v is not None else None, error)
                for value, candidate in values for v, error in [table_import._money(value, candidate)]]

    with localcontext() as ctx:
        ctx.prec = 2
        for limited in (False, True):
            ctx.traps[Rounded] = limited
            if limited:
                ctx.Emax = 3
            with monkeypatch.context() as ref:
                ref.setattr(native, "core", None)
                expected = results()
            assert results() == expected
    assert native.core.statement_amount("￥-0.0") == "-0.00"
    assert native.core.statement_amount("9999999999999999.99") == "9999999999999999.99"
    assert native.core.statement_amount("1.001") is None


def test_calendar_validation_and_precision(monkeypatch):
    times = [day + clock for day, clock in product(
        ("2040-02-29", "2041/02/29", "0000-01-01", "9999.12.31", "2040年2月3日", "20400203"),
        ("", "T10:02", " 10:02:01", " 10:02:01.001", " 24:00", " 1:02:60", " 01:01:0x"))]
    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        expected = [table_import._time(v) for v in times]
    assert [table_import._time(v) for v in times] == expected
    assert table_import._time("2040-02-29 10:02:01") == dt.datetime(2040, 2, 29, 10, 2, 1)


def test_native_issuer_identity_matches_the_closed_grammar(monkeypatch):
    from app import wallet_statement as wallet
    account = "2088000000000001"
    seen = []
    reader = native.core.alipay_holder

    def observe(text):
        seen.append(text)
        return reader(text)

    monkeypatch.setattr(native.core, "alipay_holder", observe)
    for name in ("", "合成甲", "合成甲(乙)", "😀", "\x1c甲\u2003", "2088000000000004"):
        for left, right, extra in product(("(", "（"), (")", "）"), ("", "(注)", "尾", "()()")):
            value = account + left + name + right + extra
            assert wallet._alipay_party(value) == wallet._reference_party(value)
    for value in ("", "NULL", "None", "NA", "未提供", account, account + "\n", "合成" + account,
                  account + "(" * 65 + "甲" + ")" * 65, account + "(\ud800)", "2088" + "１" * 12):
        assert wallet._alipay_party(value) == wallet._reference_party(value)
    assert account in seen
    assert wallet._alipay_party(account + "（甲(乙)）(注)") == (wallet.ALI_UID + account, "甲(乙)")


def test_literal_wallet_ids_and_account_placeholders_match_both_original_readers(monkeypatch):
    from app import wallet_statement, counterparty
    values = ["", "0", "0-00.0", "＠", "01xXx2", "a..b", "NA", "N / a", "n.a", "-NA-", "0-00x",
              "n-u.L_l", "无", "Ｎ／Ａ", "０.０", "X2", "-s", "a" * 150, "a" * 151, "0" * 2048,
              "00.3E-11", "SYN-E1", "SYN-账户", "1E2@unit", "\ud800", "00E-01-00", "1a1", "0_"]
    values.extend("".join(parts) for parts in product(
        ("", "0", "0.", "1", "1.0", "a", "n", "00.00", "xX", "SYN-", "."),
        ("", "E", "e+", "e-", "@", "x", "X", " / ", "A", "-", "na", "NONE", "nAn"),
        ("", "3", "0", "X", "a", "@a", "9.8", "E3")))
    for ordinal in range(128):
        char = chr(ordinal)
        values.extend((char, char + "N/A" + char, "0" + char + "0", "SYN" + char + "1"))

    def read():
        return [(wallet_statement._identifier(value), counterparty.is_placeholder(value),
                 counterparty.is_placeholder(value, name=True)) for value in values]

    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        expected = read()
    assert read() == expected
    assert native.core.wallet_identifier("000012345678901234567890")
    assert not native.core.wallet_identifier("12.4e-02")
    assert not counterparty.is_placeholder("N.A.", name=True)
    assert counterparty.is_placeholder(" n / A ", name=True)


def test_field_shortcut_keeps_anchoring_workbook_errors_and_normalization(monkeypatch):
    issues = []
    anchor = {"index": 0, "owner_name_anchor_indices": (1,)}
    assert table_import._field(["SYN name", ""], {"self_name": [anchor]}, "self_name", issues) == ""
    assert table_import._field([" SYN name ", "A"], {"self_name": [anchor]}, "self_name", issues) == "SYN name"
    calls = []
    assert table_import._field([" A "], {"summary": [{"index": 0}]}, "summary", issues,
                              normalize=calls.append) == "A"
    assert calls == ["A"]
    assert table_import._field(["a", "b"], {"summary": [{"index": 0}, {"index": 1}]}, "summary", issues) == "a"
    assert issues == ["conflicting_field"]
    monkeypatch.setattr(table_import.table_structure_reading, "fixed_headings", lambda: False)
    spec = {"self_account": [{"index": 0}]}
    assert table_import._field([table_import._WorkbookValue(12, "000000")], spec, "self_account", issues) == "000012"
    table_import._field([table_import._WorkbookValue(12.5)], spec, "self_account", issues)
    assert issues == ["conflicting_field", "unsafe_account_number"]


def test_payment_roles_reach_the_native_id_and_placeholder_readers(monkeypatch):
    from test_wallet_statement import ALI_ORDERS, CLOCK, INSTITUTIONAL, ORDER, PAYMENT
    calls = set()
    for name in ("wallet_identifier", "alipay_holder", "ascii_placeholder"):
        def observe(*args, key=name, fn=getattr(native.core, name)):
            result = fn(*args)
            calls.add(key)
            return result
        monkeypatch.setattr(native.core, name, observe)
    bank = [CLOCK, "财付通", "SYN-WX01", "SYN-WX01", "SYN-WX02", ORDER, "SYN-TX-1",
            "SYN-CHANNEL-1", "出账", "37.29", "CNY"]
    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        original = [raw(INSTITUTIONAL, bank), raw(ALI_ORDERS, PAYMENT)]
    assert not calls
    actual = [raw(INSTITUTIONAL, bank), raw(ALI_ORDERS, PAYMENT)]
    assert calls == {"wallet_identifier", "alipay_holder", "ascii_placeholder"}
    assert all(len(plan["rows"]) == 1 for plan in actual)
    for left, right in zip(original, actual, strict=True):
        assert (left["rows"], left["records"]) == (right["rows"], right["records"])


def test_strict_csv_errors_match_for_all_short_rows_and_every_dialect(monkeypatch):
    from app import feedback_import as feedback

    def result(reader, text, delimiter):
        try:
            reader(text, delimiter)
        except feedback.FeedbackImportError as error:
            return error.code

    monkeypatch.setattr(feedback, "MAX_FIELD_BYTES", 3)
    for delimiter in (",", ";", "\t", "|"):
        for size in range(6):
            for cells in product(('汉', '"', '\r', '\n', delimiter), repeat=size):
                text = ''.join(cells)
                assert result(feedback._validate_csv_quotes, text, delimiter) == result(
                    feedback._reference_csv_quotes, text, delimiter)
    assert result(feedback._validate_csv_quotes, '"\ud800', ',') == "invalid_csv"


def test_strict_wallet_csv_runs_native_and_checks_through_the_last_row(monkeypatch):
    from app import feedback_import as feedback

    calls = []
    core = native.core.CsvQuotes

    class Seen:
        def __init__(self, delimiter, limit):
            self.inner = core(delimiter, limit)

        def feed(self, block, end):
            calls.append((len(block), end))
            return self.inner.feed(block, end)

    monkeypatch.setattr(native.core, "CsvQuotes", Seen)
    monkeypatch.setattr(feedback, "_reference_csv_quotes", lambda *_: pytest.fail("unexpected full reread"))
    assert raw(WX, WX_OUT[:-1] + ['合成,"备注"'])["rows"]
    assert calls and calls[-1][1]
    calls.clear()
    # The first of the doubled quotes is the last character of the page.
    prefix = '"' + '合' * (256 * 1024 - 2) + '""成",ok\r\n'
    with pytest.raises(feedback.FeedbackImportError) as error:
        feedback._validate_csv_quotes(prefix + 'last,bad"quote')
    assert error.value.code == "invalid_csv"
    assert len(calls) == 2 and calls[0] == (256 * 1024, False) and calls[1][1]


def test_ordinary_rows_are_screened_before_checking_every_total(monkeypatch):
    from app import table_structure_reading
    from test_wallet_statement import csv_file

    # Written-cell counts govern closing notes and sign evidence. The
    # row that is folded into a total must still have all of its evidence.
    rows = [
        ["", None, "  ", "\x1c\x1d", "\u3000", "\t"],
        [" ", "\x1eY\x1f", "XY", "\u200b", None, ""],
        ["打印时间", "备注", "", "附属", "123"],
        ["2029-05-07", "合计：", "1.00"], ["", "本頁小計", "2.00"],
        ["", "收　入 合 计"], ["零售交易共计", "12.35"],
        ["", "累计"], ["", "總計金額："], ["合\u00a0計", "11"],
        ["", "😀"], ["\u00a0", "SYN", "2029-05-06"],
    ]
    for row in rows:
        cells = [i for i, value in enumerate(row) if table_import._cell_present(value)]
        scan = native.core.statement_row(row)
        assert scan[:2] == (len(cells), cells[0] if cells else 0)
        assert table_import._closing_note(row, scan) == table_import._closing_note(row)
        if any(says(table_import._text(value)) for value in row for says in (
                table_structure_reading.total_cell, table_structure_reading.kind_total_cell,
                table_structure_reading.running_total_cell, table_structure_reading.plain_total_cell)):
            assert scan[2]
    for unusual in (1, dt.date(2031, 1, 1), table_import._XlsxError("合计"), "\ud800"):
        assert native.core.statement_row(["X", unusual]) is None
    observed = []
    scan_row = native.core.statement_row

    def observe(row):
        scan = scan_row(row)
        if row in (WX_OUT, ALI_OUT):
            observed.append(scan)
        return scan

    monkeypatch.setattr(native.core, "statement_row", observe)
    for header, posting in ((WX, WX_OUT), (ALI, ALI_OUT)):
        raw(header, posting)
        assert observed.pop() == (len(header), 0, False)
    headers = ["交易时间", "本方账号", "收付标志", "交易金额", "摘要"]
    data = csv_file([headers, ["2042-03-01 10:00:00", "SYN-001", "出", "11.00", "消费"],
                     ["2042-03-02 10:00:00", "SYN-001", "出", "12.00", "转出"],
                     ["2042-03-02 10:00:00", "", "出", "23.00", "本页合计"],
                     ["2042-03-02 10:00:00", "SYN-001", "出", "24.00", "总计"]])

    def read():
        plan = table_import.parse(data, suffix=".csv", _structure_reading=True, _amount_sign=True)
        return plan["rows"], plan["records"]

    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        expected = read()
    assert read() == expected
    assert expected[1][2]["disposition"] == "non_transaction"


def test_sheet_language_flags_leave_every_note_and_party_to_the_reader(monkeypatch):
    from app import table_amount_sign, table_sign_declarations, table_status
    from test_wallet_statement import csv_file

    assert table_import._statement_language([WX, WX_OUT, ALI, ALI_OUT]) == (False, False, False)
    rows = [["SYN"]] * 4096
    for word in ("正值为收入", "负数表示支出", "负数  收入", "正负号口径", "相反符號", "回执", "不作为本次到账依据",
                 "負號按对方视角", "不作为" + "行" * 12 + "到账依据"):
        flags = table_import._statement_language([*rows, [word]])
        for result, expected in zip(flags, (table_sign_declarations.looks_like(word),
                                            table_amount_sign.perspective_note([word]), table_status.receipt_material([word]))):
            assert result or not expected
    for unusual in (["SYN", "\ud800"], (None,), [table_import._XlsxError("回执")], [Decimal("4.00")]):
        assert table_import._statement_language([["SYN"], unusual]) is None
    observed = []
    scan = native.core.statement_language

    def observe(page):
        observed.append(len(page))
        return scan(page)

    monkeypatch.setattr(native.core, "statement_language", observe)
    for word in ("合成回执", "负数代表支出", "视角相反，负号为支出", "不作为任何到账依据"):
        data = csv_file([WX, [*WX_OUT[:-1], word]])

        def read():
            plan = table_import.parse(data, suffix=".csv", _structure_reading=True, _amount_sign=True)
            return plan["rows"], plan["records"]

        with monkeypatch.context() as ref:
            ref.setattr(native, "core", None)
            expected = read()
        assert read() == expected
    assert observed and max(observed) <= 4096


def test_the_total_prefilter_cannot_hide_a_normalized_total():
    import unicodedata

    # Basic text, punctuation, currency and full-width characters that
    # may take the shortcut. Other Unicode is deliberately conservative.
    for start, stop in ((0, 128), (165, 166), (0x3000, 0x3040), (0x4E00, 0xA000), (0xFF01, 0xFFF0)):
        for ordinal in range(start, stop):
            value = chr(ordinal)
            present, first, possible = native.core.statement_row(["", value])
            assert present == int(bool(value.strip()))
            assert first == int(bool(present))
            if not possible:
                assert not {"计", "計"}.intersection(unicodedata.normalize("NFKC", value))
    for word in ("合计", "总计", "累計", "本頁小計", "共 计", "合\u3000計"):
        assert native.core.statement_row(["SYN", word])[2]


@pytest.mark.parametrize("sorted_keys", [True, False])
@pytest.mark.parametrize("as_bytes", [True, False])
def test_native_evidence_has_exact_python_byte_order_and_escaping(sorted_keys, as_bytes):
    import json

    raw_text = "".join(map(chr, range(128))) + "𠮷\u2028\u2029\u00a0语句＼⌘"
    values = [
        "", None, True, False, -2**63, 2**63 - 1, {}, [], (), raw_text,
        {"𠮷": [0, "1.20", "¥", None], "\ue000": ("2", False, {"合成": raw_text}), "": ""},
        {raw_text: "0.00", "é": "000002", "e\u0301": "000002", "\n": True, '"': "\\", "\0": "\t"},
        [{str(i): v} for i, v in enumerate((1, -2, 3, "004", None, False, "SYN"))],
    ]
    for value in values:
        expected = json.dumps(value, ensure_ascii=False, sort_keys=sorted_keys, separators=(",", ":"))
        if as_bytes:
            expected = expected.encode()
        assert native.core.statement_json(value, sorted_keys, as_bytes) == expected
        assert native.statement_json(value, sort_keys=sorted_keys, as_bytes=as_bytes) == expected


def test_evidence_preserves_reference_defaults_and_errors(monkeypatch):
    from app import table_structure_reading

    cycle = []
    cycle.append(cycle)
    deep = []
    for _ in range(40):
        deep = [deep]
    values = [Decimal("0.01"), 1.5, 2**65, -2**65, {"\ud800": 1}, "\ud800", {1: "a", "1": "b"},
              table_import._XlsxError("SYN"), {"v": dt.date(2042, 4, 5)}, cycle, deep]

    def run(call):
        try:
            return call()
        except (TypeError, UnicodeEncodeError, ValueError) as error:
            return type(error), str(error)

    def readings(value):
        return [run(lambda: native.statement_json(value, sort_keys=sorted_keys, as_bytes=as_bytes))
                for sorted_keys, as_bytes in product((True, False), repeat=2)]

    for value in values:
        with pytest.raises(native.core.Declined):
            native.core.statement_json(value, True, False)
        with monkeypatch.context() as ref:
            ref.setattr(native, "core", None)
            expected = readings(value)
        assert readings(value) == expected

    notes = {"positions": {1: Decimal("0.90"), "1": dt.date(2042, 3, 9), 3: (True, False)}}
    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        expected = table_structure_reading.detail(notes)
    assert table_structure_reading.detail(notes) == expected


def test_wallet_evidence_and_digest_inputs_use_the_native_writer(monkeypatch):
    written = set()
    encode = native.core.statement_json

    def record(value, sorted_keys, as_bytes):
        output = encode(value, sorted_keys, as_bytes)
        written.add((sorted_keys, as_bytes))
        return output

    monkeypatch.setattr(native.core, "statement_json", record)
    for header, posting in ((WX, WX_OUT), (ALI, ALI_OUT)):
        with monkeypatch.context() as ref:
            ref.setattr(native, "core", None)
            expected = raw(header, posting)
        written.clear()
        actual = raw(header, posting)
        assert written == set(product((True, False), repeat=2))
        for section in ("rows", "records"):
            assert actual[section] == expected[section]


def test_limited_excerpts_keep_the_last_accepted_column_and_its_bytes(monkeypatch):
    import json

    def evidence(length):
        return table_import._row_field_evidence(
            ["单号", "第二单号", "第三单号"], ["SYN", "甲" * 412 + "x" * length, '"尾\n'],
            {"trade_no": [{"index": i} for i in range(3)]}, "accepted")

    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        original = [evidence(n) for n in range(0, 900)]
    assert [evidence(n) for n in range(0, 900)] == original
    assert any(len(item["source_field_evidence"].encode()) == 2048 for item in original)
    assert all(len(item["source_field_evidence"].encode()) <= 2048 for item in original)
    assert [entry["raw"] for entry in json.loads(original[-1]["source_field_evidence"])] == ["SYN", '"尾\n']


def test_literal_screen_checks_sources_and_declines_typed_cells():
    literals = native.core.statement_literals
    error = table_import._XlsxError("123")
    typed = table_import._WorkbookValue
    row = ["3.57", None, error]
    assert literals(row, {"amount": [{"index": 0}], "summary": [{"index": 1}, {"index": 3}]})
    # The component replaces the physical error here. The converse must
    # still use the typed reader even though the physical column is clean.
    assert literals(row, {"self_account": [{"index": 2, "source_component": "SYN"}]})
    for value in (typed(None, formula=True), typed(None, formula=True, stored=typed("3.57")),
                  typed("1", invalid_type=True), error, 3, Decimal("3.57"), False):
        for field in ("summary", "trade_time", "amount", "self_account", "channel"):
            assert not literals([None, value], {field: [{"index": 0}, {"index": 1}]})
            assert not literals(row, {field: [{"index": 0, "source_component": value}]})
    for item in ({}, {"index": -1}, {"index": "2"}, {"index": 0, "owner_name_anchor_indices": [1]}):
        assert not literals(row, {"trade_no": [item]})
    assert not literals(tuple(row), {"amount": [{"index": 0}]})
    assert not literals(row, {"amount": ({"index": 0},)})


def test_literal_screen_keeps_original_formula_and_error_order(monkeypatch):
    typed = table_import._WorkbookValue
    missing, invalid = typed("", formula=True), typed(None, invalid_type=True)
    error = table_import._XlsxError("3.57")
    for row, mapping, category in (
            ([invalid, missing], {"amount": [{"index": 0}], "self_name": [{"index": 1}]}, "formula_value"),
            (["ok"], {"amount": [{"index": 0, "source_component": missing}]}, "formula_value"),
            (["ok"], {"trade_no": [{"source_component": invalid}]}, "invalid_cell_type"),
            (["ok", error], {"amount": [{"index": 1, "region_parent_row": 2}]}, "invalid_cell_type")):
        with monkeypatch.context() as ref:
            ref.setattr(native, "core", None)
            expected = table_import._interpret(row, mapping, "B")
        assert expected[1:3] == ("unresolved", category)
        assert table_import._interpret(row, mapping, "B") == expected


def test_both_statement_readers_use_only_proven_literals_for_the_shortcut(monkeypatch):
    checked = []
    inspect = native.core.statement_literals

    def observe(row, candidates):
        answer = inspect(row, candidates)
        checked.append(answer)
        return answer

    monkeypatch.setattr(native.core, "statement_literals", observe)
    for header, payment in ((WX, WX_OUT), (ALI, ALI_OUT)):
        damaged = payment.copy()
        damaged[header.index("金额" if header == ALI else "金额(元)")] = "3.571"
        with monkeypatch.context() as ref:
            ref.setattr(native, "core", None)
            expected = raw(header, payment, damaged)
        checked.clear()
        actual = raw(header, payment, damaged)
        assert checked.count(True) >= 2
        assert len(actual["rows"]) == 1 and actual["rows"][0]["amount"] == Decimal("108.03")
        for section in ("rows", "records"):
            assert actual[section] == expected[section]


def test_unit_and_upper_header_scans_defer_all_claims_and_unknown_cells():
    import unicodedata
    from app import table_movement_units as units, table_structure_reading as structure

    for label in [*structure._PARTY_GROUPS, "交易对手明细", "收付款人", "入账对端说明"]:
        assert structure._names_party(label)
        assert native.core.may_name_party(["", " \t".join(label)])
    for claim in ("币种以美分表示", "美分", "份数为千元", "数值=值/100", "金額", "餘額", "余额",
                  "①金額單位：萬元", "注：单位万元", "本表以分计", "存入按美元计价", "利息计量:元",
                  "金额为分", "交易金额（人民币分）", "扩大100倍", "减半后乘100", "×100", "* 1 0 0",
                  "表内C E N T S", "Cents", "A\u001cM o U n T in millions", "单\u3000位:元", "币额说明",
                  "currency", "denomination", "SCaled", "本笔金额", "面额", "本文件", "计数", "本行美元"):
        assert native.core.may_state_unit(["", claim])
    for label in ("金额×100", "单位:分", "usd amounts in thousands", "amounts in 1000s", "交易金额(万元)",
                  "说明:本表以角计", "SYN-scaled", "计价", "本行声明为美分", "currency", "单位万元"):
        if units._statement(label) or units._note_unit_cue(label):
            assert native.core.may_state_unit([label])
    for cell in (table_import._XlsxError("error"), "\ud800", 100, dt.datetime(2040, 1, 1), "㎏", "Ａ", "㍚"):
        assert native.core.may_state_unit([cell])
        assert native.core.may_name_party([cell])
    # No single character accepted as stable by the scanners can normalize
    # to a hidden caption, a party label or an English scale prefix.
    for start, end in ((0, 128), (165, 166), (183, 184), (0x3000, 0x3004), (0x4e00, 0xa000)):
        for ordinal in range(start, end):
            ch = chr(ordinal)
            assert unicodedata.normalize("NFKC", ch) == (" " if ordinal == 0x3000 else ch)
    for text in ("SYN-issued", "CNY", "SYN-CHANNEL", "¥108.03", "13****7001", "合成商户"):
        assert not native.core.may_state_unit([None, text])
        assert not native.core.may_name_party([None, text])


def test_complete_readers_use_the_scans_including_spanning_captions(monkeypatch):
    counts = {}
    outside = native.core.outside_placeholders

    def named(value, words):
        result = outside(value, words)
        counts["named", result] = counts.get(("named", result), 0) + 1
        return result

    monkeypatch.setattr(native.core, "outside_placeholders", named)
    for name in ("may_state_unit", "may_name_party"):
        def observed(row, fn=getattr(native.core, name), key=name):
            answer = fn(row)
            counts[key, answer] = counts.get((key, answer), 0) + 1
            return answer
        monkeypatch.setattr(native.core, name, observed)
    bank = ["交易时间", "本方账号", "收付标志", "交易金额", "摘要说明"]
    postings = [[f"2042-03-01 10:00:{i:02}", "SYN-001", "出", "11.00", "日常"] for i in range(5)]
    upper, lower = ["", "本方", "对方"], ["交易时间", "账号", "户名", "交易金额"]
    # A short repeated header must still fail before interpretation.
    with monkeypatch.context() as reference, pytest.raises(table_import._RecognizedCSVWidthMismatch) as expected_error:
        reference.setattr(native, "core", None)
        raw(bank, *postings, upper, lower)
    with pytest.raises(table_import._RecognizedCSVWidthMismatch) as actual_error:
        raw(bank, *postings, upper, lower)
    assert str(actual_error.value) == str(expected_error.value)
    for rows in ([bank, *postings], [bank, *postings, ["", "", "", "金额", "(万元)"]],
                 [bank, *postings, ["", "", "", "", "本表以角计"]],
                 [bank, *postings, [*upper, "", ""], [*lower, ""]],
                 [WX, WX_OUT, WX_OUT], [ALI, ALI_OUT, ALI_OUT]):
        with monkeypatch.context() as reference:
            reference.setattr(native, "core", None)
            expected = raw(*rows)
        actual = raw(*rows)
        for field in ("rows", "records"):
            assert actual[field] == expected[field]
    for name in ("may_state_unit", "may_name_party"):
        assert counts[name, False] >= 3 and counts[name, True] >= 1
    assert counts["named", True] >= 1


def test_unified_ideographs_outside_the_vocabulary_cannot_be_placeholders(monkeypatch):
    from app import counterparty
    letters = "".join(counterparty.WORDS)
    for codepoint in range(0x4e00, 0xa000):
        ch = chr(codepoint)
        assert ch.isalnum() and ch.casefold() == ch
        assert native.core.outside_placeholders(ch, letters) == (ch not in letters)
    cells = [*counterparty.WORDS, "  0０0  ", " N / A ", "无·无", "０-合成甲", "ＮＡ", "N.Ａ.",
             "０-无", "神", "SYN-\ud800", "\ud800甲", "\u3000", "無", "·", "?", "", None]
    with monkeypatch.context() as reference:
        reference.setattr(native, "core", None)
        expected = [counterparty.is_placeholder(value, name=name) for name in (True, False) for value in cells]
    assert [counterparty.is_placeholder(value, name=name) for name in (True, False) for value in cells] == expected
