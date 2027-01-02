"""Literal statement facts, T5 equivalence and refusal boundaries for the optional batch reader."""
import csv
import datetime as dt
import io
import json
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, localcontext
from unittest.mock import patch
import zipfile

import pytest

from app import evidence_resolution, native, statement_field_plan as plan, table_contracts
from app import table_import as table, table_movement_units, table_structure_reading as structure


HEADERS = ["交易流水号", "交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "对方开户行",
           "收支标志", "交易金额", "交易后余额", "币种", "摘要", "交易渠道", "交易是否成功", "附加列"]
PROFILE = table.BANK_SOURCE_EVIDENCE_ARCHIVE_PROFILE
needs_native = pytest.mark.skipif(native.module is None, reason="build the enabled module with scripts/build_native.py")


def line(i=0, **values):
    cells = ["SYN-%05d" % (i + 1), f"2032-02-29 02:03:04.{i:06d}", "000-001", "合成甲", "000-002", "合成乙",
             "合成银行", "出" if i % 2 == 0 else "入", "9007199254740991.13", "-0", "USD", "合成用途", "转账",
             "交易成功", "原格不变"]
    return [values.get(h, cell) for h, cell in zip(HEADERS, cells)]


def exact(value):
    if isinstance(value, dict):
        return type(value), [(exact(k), exact(v)) for k, v in value.items()]
    if isinstance(value, (tuple, list)):
        return type(value), [exact(v) for v in value]
    if isinstance(value, Decimal):
        return Decimal, value.as_tuple()
    return type(value), value


@contextmanager
def window(lines, headers=HEADERS, profile=PROFILE):
    rows = [*lines, *(lines[0][:] for _ in range(len(lines), 64))]
    with structure.reading(True), table._token_window(), localcontext() as ctx:
        ctx.prec = 50
        candidates = table._region(headers, None, None, strict=True, profile=profile)[0]
        table._prime_window(rows, 0, candidates)
        yield rows, candidates, plan.prepare(rows, 0, candidates, headers, profile)


def call(reader, row, columns, number, *, overrides=None, headers=HEADERS, profile=PROFILE, **kwargs):
    states, reports = table._status_columns(headers)
    sign = dict(off=False, book=dict(names=str(headers), type="", kinds=[], table=2), used=set(), balances=True,
                status_columns=states, report_columns=reports, status_unexplained=True)
    sign.update(overrides or {})
    return (reader or table._interpret_table_row)(
        row, columns, "B", profile, None, table_contracts.compile_contract(columns), None,
        source_row=number, amount_sign=sign, **kwargs)


def python_result(*args, **kwargs):
    with patch.object(native, "module", None):
        return call(None, *args, **kwargs)


@pytest.mark.parametrize("reverse", [False, True])
def test_exact_amount_role_clock_and_typed_citations(reverse):
    examples = [
        ("2032-02-29", dt.datetime(2032, 2, 29), "1.", "1.00", "", None),
        ("2032/02/29T09:06", dt.datetime(2032, 2, 29, 9, 6), "000.1", "0.10", "-0", "-0.00"),
        ("2032-02-29 00:00:00", dt.datetime(2032, 2, 29), "9999999999999999.99", "9999999999999999.99", "1", "1.00"),
        ("2032.02.29 01:02:03.1", dt.datetime(2032, 2, 29, 1, 2, 3, 100000), "01", "1.00", "-0.01", "-0.01"),
        ("2032-02-29 23:59:59.999999", dt.datetime(2032, 2, 29, 23, 59, 59, 999999),
         "9007199254740991.13", "9007199254740991.13", "-0.00", "-0.00"),
    ]
    order = slice(None, None, -1 if reverse else 1)
    headers = HEADERS[order]
    lines = [line(i, 交易时间=time, 交易金额=raw, 交易后余额=after, 摘要='含"引号"与逗号,合成')[order]
             for i, (time, _, raw, _, after, _) in enumerate(examples)]
    before = [r[:] for r in lines]
    with window(lines, headers) as (rows, columns, reader):
        assert (reader is not None) == (native.module is not None)
        for i, (_, stamp, _, fixed, _, balance) in enumerate(examples):
            row = rows[i]
            got = call(reader, row, columns, i + 1, headers=headers)
            assert exact(got) == exact(python_result(row, columns, i + 1, headers=headers))
            (flow, disposition, reason, details), _, _, _, _ = got
            assert (disposition, reason) == ("accepted", "transaction_valid")
            assert flow["trade_time"] == stamp
            assert flow["amount"].as_tuple() == Decimal(fixed).as_tuple()
            assert (str(flow["balance"]) if balance is not None else flow["balance"]) == balance
            own, other = ("payee", "payer") if i % 2 else ("payer", "payee")
            assert (flow[own + "_account"], flow[other + "_account"]) == ("000-001", "000-002")
            assert (flow[own + "_name"], flow[other + "_bank"]) == ("合成甲", "合成银行")
            assert details["_resolved_own_side"] == own
            assert json.loads(details["identity_cells"])["self"]["account"] == {
                "column": headers.index("本方账号") + 1, "value": "000-001"}
            ledger = json.loads(details["source_ledger_evidence"])
            assert (ledger["signed_amount"], ledger["row"]["balance"], ledger["source_currency"]) == (fixed, balance, "USD")
            args = headers, row[:], columns, flow, table._identity_pair
            expected = evidence_resolution.transaction_evidence(*args, own_side=own)
            if reader:
                assert reader.accepted is not None
                assert reader.transaction_evidence(*args, own_side=own) == expected
            assert json.loads(expected)["endpoints"][other]["identifier_type"] == "account"
        assert rows[:len(lines)] == before
    assert table._WINDOW.get() is None


def test_one_declined_line_is_replayed_in_place_including_the_first_error():
    exceptions = [
        {"交易时间": "2031-02-29", "交易金额": "1.001"}, {"交易时间": "2032-01-01T00:01:02-04:00"},
        {"交易时间": "2032-01-01 10:00:00.0000001"}, {"交易金额": "-0.00"}, {"交易金额": "-12.01"},
        {"交易金额": "0"}, {"交易金额": "1.001"}, {"交易金额": "10000000000000000"}, {"交易金额": "￥1.20"},
        {"交易金额": "1e2"}, {"交易后余额": "不可读"}, {"收支标志": "01"}, {"币种": "XYZ"}, {"币种": ""},
        {"本方账号": "000-000"}, {"本方账号": "000002"}, {"本方账号": "123XX45"}, {"对方账号": "同上"},
        {"对方账号": "00000009.0"}, {"本方户名": "一\n二"}, {"交易流水号": "—"}, {"交易是否成功": "交易失败"},
        {"摘要": "预授权冻结"}, {"附加列": "交易失败"}, {"交易金额": table._WorkbookValue("=", formula=True)},
        {"交易时间": dt.date(2032, 2, 1)}, {"交易流水号": table._XlsxError("#N/A")},
    ]
    lines = [line(), *(line(i, **change) for i, change in enumerate(exceptions)), line(51)]
    with window(lines) as (rows, columns, reader):
        for index, row in enumerate(lines):
            actual = call(reader, row, columns, index + 1)
            assert exact(actual) == exact(python_result(row, columns, index + 1)), index
            if reader:
                assert (reader.accepted is not None) == (index in (0, len(lines) - 1)), index
            if index == 1:
                assert actual[0][2] == "invalid_time"
                assert actual[0][3]["validation_issues"].split(",")[:2] == ["invalid_time", "amount_precision"]


@needs_native
def test_no_reuse_after_rebinding_or_a_new_window():
    with window([line()]) as (rows, columns, reader):
        assert reader is not None
        row = rows[0]

        def replay(**kw):
            got = call(reader, row, columns, 1, **kw)
            assert reader.accepted is None
            assert exact(got) == exact(call(None, row, columns, 1, **kw))

        for extra in ({"overrides": {"opened": "out"}}, {"overrides": {"numbered": True}},
                      {"overrides": {"legend": ({"A": "交易失败"}, {}, {}, {}, {}, False)}},
                      {"overrides": {"legend": ({}, {}, {}, {}, {}, True)}},
                      {"chain_direction": "in"}, {"overrides": {"status_override": "failed"}},
                      {"overrides": {"role": {"role": "reversal"}}},
                      {"overrides": {"override": ("direction", "in", "explicit_direction")}}):
            replay(**extra)
            reader = plan.prepare(rows, 0, columns, HEADERS, PROFILE)
            assert reader.projected[0] is not None
        with patch.dict(columns["amount"][0], factor=Decimal("1.00")):
            replay()
        with patch.dict(columns["amount"][0], factor=Decimal(10000)):
            replay()
        with patch.dict(columns["trade_time"][0], time_role="posting"):
            replay()
        with patch.object(native, "module", None):
            replay()
        with table.historical_cell_reading(), table.historical_balance_reading():
            replay()
        with structure.reading(24):
            replay()
        with table._token_window():
            replay()
        with localcontext() as ctx:
            ctx.prec = 6
            with pytest.raises(InvalidOperation) as original_error:
                call(None, row, columns, 1)
            with pytest.raises(InvalidOperation) as error:
                call(reader, row, columns, 1)
            assert reader.accepted is None
            assert (error.type, error.value.args) == (original_error.type, original_error.value.args)
        original = row[8]
        row[8] = "0.02"
        replay()
        row[8] = original
        assert reader.projected[0] is not None
        table._prime_window(rows, 0, columns)
        replay()
        reader = plan.prepare(rows, 0, columns, HEADERS, PROFILE)
        assert reader.projected[0] is not None
    replay()


@needs_native
def test_different_mappings_typed_cells_and_unavailable_accelerator_stay_in_python():
    with window([line()]) as (rows, candidates, reader):
        assert reader is not None

        def prepare():
            return plan.prepare(rows, 0, candidates, HEADERS, PROFILE)

        for extra in ({"factor": Decimal("1.0")}, {"factor": Decimal(10000)}, {"factor": None},
                      {"signed": True}, {"source_component": "1.00"}, {"index": True},
                      {"ordinary_direction_checks": ((2, "借贷标志"),)}, {"unit_currency": "CNY"}):
            with patch.dict(candidates["amount"][0], **extra):
                assert prepare() is None
        with patch.dict(candidates, amount=candidates["amount"] * 2):
            assert prepare() is None
        with patch.dict(candidates, self_card=[candidates["self_account"][0]]):
            assert prepare() is None
        with patch.dict(candidates["trade_time"][0], time_note_indices=(11,)):
            assert prepare() is None
        with patch.object(native, "module", object()):
            assert prepare() is None
        for error in (native.module.Declined(), MemoryError()):
            with patch.object(native.module, "statement_fields", side_effect=error):
                assert prepare() is None
        assert plan.prepare((), 0, candidates, HEADERS, PROFILE) is None
        assert plan.prepare(rows, 0, candidates, HEADERS, table.IDENTITY_PROFILE) is None


@needs_native
def test_bounds_and_plain_lexical_objects():
    rust = native.module
    with window([line()]) as (rows, candidates, reader):
        clocks, amounts = table._WINDOW.get()
        columns = plan._layout(HEADERS, candidates)
        row = rows[0]
        args = len(row), clocks, amounts
        for bad in (dict(columns, amount=0), dict(columns, direction=-1), dict(columns, amount=True),
                    dict(columns, self_card=14), dict(columns, amount=256), {}):
            with pytest.raises(rust.Declined):
                rust.statement_fields([row], bad, *args)
        for batch in ([row] * 257, (row,), None):
            with pytest.raises(rust.Declined):
                rust.statement_fields(batch, columns, *args)
        projected = rust.statement_fields([None, row, row[:-1], [*row, ""], line(附加列=42),
                                           line(摘要="x" * 513), line(摘要="\ud800"), row], columns, *args)
        assert [i for i, value in enumerate(projected) if value is not None] == [1, 7]
        for i in (1, 7):
            raw, fields, direction, _ = projected[i]
            assert raw == tuple(row) and direction == "out"
            assert fields["amount"] is amounts[row[8]] and fields["trade_time"] is clocks[row[1]]
            assert fields["balance"] is amounts["-0"]
        assert projected[1][1] is not projected[7][1]


def test_spelling_sets_never_authorize_a_claim_or_read_past_a_selection():
    rows = [HEADERS, *(line(i) for i in range(258))]
    with structure.reading(True):
        columns = table._region(HEADERS, None, None, strict=True, profile=PROFILE)[0]
        assert plan.no_sign_notes(rows, PROFILE, None) is (native.module is not None)
        rows[-1][-1] = "收付符号按对方视角"
        assert not plan.no_sign_notes(rows, PROFILE, None)
        rows[-1][-1] = "这是一张回执"
        assert not plan.no_sign_notes(rows, PROFILE, None)
        rows[-1][-1] = ""
        sentinel = object()
        with patch.object(table_movement_units, "collect", return_value=sentinel) as collect:
            def units(included=None, *, names=()):
                return plan.movement_units(rows, 0, columns, PROFILE, {}, included,
                                           single_sheet=True, signed_contract=None, endpoint_notes={}, names=names)

            # Current readings check even "000" as a possible scale, so
            # these real-looking serials need the full position-aware scan.
            assert units() is sentinel
            rows[1:] = [[s.replace("000", "123") for s in row] for row in rows[1:]]
            assert units() == ({} if native.module is not None else sentinel)
            names = (("文件名称", ("ask", "万元")),)
            assert units(names=names) is sentinel
            assert collect.call_args.kwargs["names"] is names
            rows[-1][-1] = "000"
            assert units() is sentinel
            rows[-1][-1] = ""
            for clue in ("交易金额单位为万元", "金额", "amounts in millions", "本表币种为USD", "*100"):
                rows[-1][-1] = clue
                assert units() is sentinel
            assert collect.call_args.args[0] is rows
            if native.module is not None:
                with patch.object(native.module, "statement_spellings", side_effect=AssertionError):
                    assert units({1}) is sentinel
                    assert not plan.no_sign_notes(rows, PROFILE, {1})
                with patch.object(native.module, "statement_spellings", side_effect=native.module.Declined()):
                    assert units() is sentinel
                    assert not plan.no_sign_notes(rows, PROFILE, None)


def test_csv_reader_retains_order_and_all_details_across_a_declined_middle_window(monkeypatch):
    # Exercise the production entry, including pass two and source details.
    # Observe the reader without installing any caller or making it accept rows.
    monkeypatch.delenv("FUNDS_TRACE_STATEMENT_FIELDS", raising=False)
    raw = io.StringIO(newline="")
    writer = csv.writer(raw)
    writer.writerow(HEADERS)
    lines = [line(i, 交易金额=f"{i + 1}.03", 交易后余额="", 币种="CNY") for i in range(516)]
    lines[18][1] = "2031-02-29 00:00:00"
    lines[255][13] = "交易失败"
    lines[512][8] = "0.00"
    writer.writerows(lines)
    data = raw.getvalue().encode("utf-8-sig")

    def run():
        return table.parse(data, suffix=".csv", _structure_reading=True, _amount_sign=True)

    with monkeypatch.context() as ref:
        ref.setattr(native, "module", None)
        expected = run()
    project_row = plan._Window.__call__
    batches, taken = [], []

    def read(window, *args, **kwargs):
        value = project_row(window, *args, **kwargs)
        if window.accepted is not None:
            taken.append(kwargs["source_row"])
        return value

    if native.module is not None:
        project = native.module.statement_fields

        def observed(rows, *args):
            batches.append(len(rows))
            values = project(rows, *args)
            if len(batches) == 2:
                raise native.module.Declined()
            return values

        monkeypatch.setattr(native.module, "statement_fields", observed)
    monkeypatch.setattr(plan._Window, "__call__", read)
    got = run()
    assert exact(got) == exact(expected)
    assert [item["source_row"] for item in got["records"]] == list(range(2, 518))
    assert [(r["source_row"], r["reason_code"]) for r in got["records"] if r["disposition"] != "accepted"] == [
        (20, "invalid_time"), (257, "failed_transaction"), (514, "zero_amount")]
    if native.module is not None:
        assert batches == [256, 256, 5]
        assert taken == [number for number in (*range(2, 257), *range(513, 518)) if number not in (20, 514)]
    assert table._WINDOW.get() is None


@needs_native
def test_an_uploaded_ordinary_ledger_keeps_the_fast_reader_for_every_row(client, make_case, monkeypatch):
    """A new option of the row reading that the fast reader does not know would send every row back unnoticed."""
    raw = io.StringIO(newline="")
    writer = csv.writer(raw)
    writer.writerow(HEADERS)
    writer.writerows(line(i, 交易金额=f"{i + 1}.03", 交易后余额="", 币种="CNY") for i in range(300))
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("合成.csv", raw.getvalue().encode("utf-8-sig"))
    read_row, taken, unknown = plan._Window.__call__, [], set()

    def read(window, *args, **options):
        value = read_row(window, *args, **options)
        unknown.update(options.keys() - plan._ROW_OPTIONS, options["amount_sign"].keys() - plan._SIGN_OPTIONS)
        taken.append(window.accepted is not None)
        return value

    monkeypatch.setattr(plan._Window, "__call__", read)
    for name, data in (("SYN.csv", raw.getvalue().encode("utf-8-sig")), ("SYN.zip", packed.getvalue())):
        taken.clear()
        response = client.post("/api/import/preview", params={"case_id": make_case("SYN " + name)}, files={"file": (name, data)})
        assert response.status_code == 200, response.text
        assert not unknown, "decide for each option whether the fast reader may take the row"
        assert taken == [True] * 300


@needs_native
def test_a_card_side_reading_leaves_only_a_cards_rows_to_the_full_reader():
    for card, book in ((False, {}), (True, {}), (True, {"card": "SYN card"}), (False, {"card": "SYN card"})):
        with window([line(0, 摘要="消费")]) as (rows, columns, reader):
            sign = dict(card_side=True, card=card, book=dict(names=str(HEADERS), type="", kinds=[], table=2, **book))
            got = call(reader, rows[0], columns, 1, overrides=sign)
            assert (reader.accepted is not None) == (not card and not book)
            assert exact(got) == exact(python_result(rows[0], columns, 1, overrides=sign))


def test_minimal_ledger_all_supported_flags_and_no_synthetic_currency():
    headers = ["收付标志", "本方账号", "交易币种", "对方账号", "交易金额", "交易时间"]
    flags = [(f, True) for f in ("收入", "入", "进", "收", "贷", "转入")]
    flags += [(f, False) for f in ("支出", "出", "付", "借", "转出")]
    rows = [[flag, "000-017", "HKD", "000-029", "0.01", "2032-02-29T00:00:00.000001"] for flag, _ in flags]
    with window(rows, headers, table.PROFILE) as (_, columns, reader):
        for i, (row, (flag, incoming)) in enumerate(zip(rows, flags)):
            args = row, columns, i + 1
            options = dict(headers=headers, profile=table.PROFILE)
            actual = call(reader, *args, **options)
            assert exact(actual) == exact(python_result(*args, **options))
            if reader:
                assert reader.accepted is not None
            flow, _, _, notes = actual[0]
            assert (flow["currency"], flow["amount"], flow["balance"]) == ("HKD", Decimal("0.01"), None)
            assert flow["trade_time"].microsecond == 1
            assert flow["payer_account"] == ("000-029" if incoming else "000-017")
            assert json.loads(notes["source_ledger_evidence"])["source_direction"] == flag


@needs_native
def test_an_accepted_binding_is_consumed_and_does_not_override_later_evidence():
    with window([line(), line(1)]) as (rows, candidates, reader):
        outcome = call(reader, rows[0], candidates, 1)[0]
        assert reader.accepted is not None
        result = outcome[0]
        # A different physical row and an in-place change each lose the
        # original projection, even when the amount spelling is unchanged.
        other = rows[0][:]
        other[4] = "000-003"
        args = HEADERS, other, candidates, result, table._identity_pair
        assert reader.transaction_evidence(*args, own_side="payer") == evidence_resolution.transaction_evidence(
            *args, own_side="payer")
        assert call(reader, rows[0], candidates, 1)[0] == outcome and reader.accepted is None
        assert call(reader, rows[1], candidates, 1)[0] == call(None, rows[1], candidates, 1)[0]
        assert reader.accepted is None
        assert call(reader, rows[1], candidates, 2)[0][1] == "accepted" and reader.accepted is not None


@needs_native
def test_csv_projection_has_an_independent_off_switch_and_preserves_exact_cells(monkeypatch):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(HEADERS)
    writer.writerows(line(i, 交易金额="12.34" if i % 2 else "8.93", 币种="CNY", 交易后余额="") for i in range(65))
    data = stream.getvalue().encode("utf-8-sig")

    def run():
        return table.parse(data, suffix=".csv", _structure_reading=True, _amount_sign=True)

    with monkeypatch.context() as ref:
        ref.setattr(native, "module", None)
        plain = run()
    assert all(r["disposition"] == "accepted" for r in plain["records"])
    assert len(plain["rows"]) == len(plain["records"]) == 65
    for i, (row, record) in enumerate(zip(plain["rows"], plain["records"])):
        assert record["source_row"] == i + 2 and record["record_key"] == row["_record_key"]
        assert row["currency"] == "CNY" and row["amount"] == Decimal("12.34" if i % 2 else "8.93")
        assert (row["payer_account"], row["payee_account"]) == (
            ("000-002", "000-001") if i % 2 else ("000-001", "000-002"))
        assert row["trade_time"].microsecond == i
    for value in ("0", "invalid"):
        monkeypatch.setenv("FUNDS_TRACE_STATEMENT_FIELDS", value)
        with patch.object(native.module, "statement_fields", side_effect=AssertionError("disabled")):
            assert exact(run()) == exact(plain)
    monkeypatch.setenv("FUNDS_TRACE_STATEMENT_FIELDS", "1")
    with patch.object(native.module, "statement_fields", wraps=native.module.statement_fields) as project:
        assert exact(run()) == exact(plain)
        assert project.call_count == 1
    with patch.object(native.module, "statement_fields", side_effect=MemoryError()):
        assert exact(run()) == exact(plain)
    assert table._WINDOW.get() is None


@needs_native
def test_current_book_flags_require_consistent_plain_posted_balance_evidence():
    book = dict(names=str(HEADERS), type="", kinds=[], table=2, separate_books=True, posted_balance=True)
    flags = dict(book=book, separate_books=True, posted_balance=True)
    with window([line(0)]) as (rows, columns, reader):
        assert reader is not None
        expected = python_result(rows[0], columns, 1, overrides=flags)
        actual = call(reader, rows[0], columns, 1, overrides=flags)
        assert reader.accepted is not None
        assert exact(actual[:2]) == exact(expected[:2])
        for change in (dict(separate_books=1), dict(posted_balance=1), dict(posted_balance=False),
                       dict(book={**book, "titled": "card"}), dict(book={**book, "posted_balance": False}),
                       dict(book={**book, "credit": True}), dict(book={**book, "owed": True})):
            call(reader, rows[0], columns, 1, overrides={**flags, **change})
            assert reader.accepted is None
