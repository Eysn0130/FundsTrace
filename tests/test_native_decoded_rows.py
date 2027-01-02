"""The reader still owns decoding, including quoted newlines and malformed input."""
from array import array
from contextlib import contextmanager
from io import BytesIO
from types import SimpleNamespace

import pytest

from app import native
from app.services import original_table as sheet
from test_native_original_sheet import source


@contextmanager
def opened(blob, labels, *, encoding="utf-8-sig", entries=None, typed=None, defer=None):
    place = dict(member_path="synthetic.csv", suffix=".csv", encoding=encoding,
                 parser_version="funds-trace-table-v69")
    document = dict(header_row=1, header_rows=[1], columns=labels)
    if entries is None:
        entries = [dict(header_row=1, field="trade_time", column_index=2, column=labels[1])]
    with sheet._from_stream(BytesIO(blob), place, document, entries, {1}, None, typed or {}, defer) as view:
        yield view


def snapshot(view):
    n = len(view.physical)
    pages = [view.page(at, SimpleNamespace(center=None, query=query, hit=0))
             for at in {2, min(n + 1, 194), min(n + 1, 707), n + 1}
             for query in ("", "7.77", "换行", "ALPHA", "失配")]
    return (view._read(0, n), view.physical, view.offsets, view.order, view.rank,
            view.widths, view.headers, view.ordered, view.clocks, pages)


def data(n):
    clocks = ("2000-02-29 10:00:00.000001", "2028-01-02T22:00:03Z",
              "2028-01-03 06:00:03+08:00", "2028-01-02 20:30:03-01:30",
              "", "1999-12-31", "2099-07-04 23:59:59.9")
    return [[str(i).zfill(10), clocks[i % len(clocks)], '简体,换行\n"Alpha" \x00', "7.77"]
            for i in range(n)]


def instrument(monkeypatch):
    pages = []
    if native.module is not None:
        pack = native.module.original_decoded_rows

        def observe(rows, column, start):
            pages.append((len(rows), column, start))
            return pack(rows, column, start)

        monkeypatch.setattr(native.module, "original_decoded_rows", observe)
    return pages


@pytest.mark.parametrize("n", [192, 193, 704, 705, 1220])
@pytest.mark.parametrize("encoding", ["utf-8-sig", "gb18030"])
def test_already_decoded_pages_preserve_all_physical_bytes_and_positions(monkeypatch, n, encoding):
    rows = data(n)
    if n >= 705:
        rows[500] = []
        rows[600] = ["空"]
        rows[700].extend([""] * 251 + ["末列"])
    blob, headers = source(rows, encoding=encoding)
    seen = instrument(monkeypatch)
    monkeypatch.setenv("FUNDS_TRACE_SOURCE_SHEET", "0")
    with opened(blob, headers, encoding=encoding) as view:
        expected = snapshot(view)
    assert not seen
    monkeypatch.delenv("FUNDS_TRACE_SOURCE_SHEET")
    with opened(blob, headers, encoding=encoding) as view:
        assert snapshot(view) == expected
        assert view.physical == array("I", range(2, n + 2))
        assert view._row(0)[2] == '简体,换行\n"Alpha" \x00'
        assert not view.accelerated  # Still uses the registered CSV reader.
        if n >= 705:
            assert view._row(700)[255] == "末列"
    if native.module is not None:
        assert sum(length for length, _, _ in seen) == n - 192
        assert all(0 < length <= 512 and col == 1 and position for length, col, position in seen)


@pytest.mark.parametrize("slot", [9, 199, 807])
def test_deferred_recording_and_late_refusal_preserve_the_whole_suffix(monkeypatch, slot):
    rows = data(1300)
    rows[slot][1] = "06/07/2031"
    rows[slot + 1][1] = "2001-01-01"
    blob, headers = source(rows)
    calls = []

    def registered():
        calls.append(True)
        return {slot + 2: 7, slot + 3: 8}

    pages = instrument(monkeypatch)
    monkeypatch.setenv("FUNDS_TRACE_SOURCE_SHEET", "0")
    with opened(blob, headers, defer=registered) as view:
        expected = snapshot(view)
    monkeypatch.delenv("FUNDS_TRACE_SOURCE_SHEET")
    with opened(blob, headers, defer=registered) as view:
        assert snapshot(view) == expected
        assert len(view.physical) == len(rows)
        assert view.order[:2] == array("I", [slot, slot + 1])
    assert calls == [True, True]
    if native.module is not None:
        assert len(pages) == (0 if slot < 192 else 1 if slot < 704 else 2)


def test_typed_rows_multiple_time_columns_and_rollback_keep_the_reader(monkeypatch):
    blob, headers = source(data(256))
    pages = instrument(monkeypatch)
    monkeypatch.delenv("FUNDS_TRACE_SOURCE_SHEET", raising=False)
    with opened(blob, headers, typed={210: 11}) as view:
        assert view.order[0] == 208
    with opened(blob, headers, entries=[]) as view:
        assert not view.ordered
    with opened(blob, headers, entries=[dict(field="trade_date", column_index=2),
                                       dict(field="time_part", column_index=3)]) as view:
        assert len(view.order) == 256
    monkeypatch.setenv("FUNDS_TRACE_SOURCE_SHEET", "unknown")
    with opened(blob, headers) as view:
        assert len(view.physical) == 256
    assert pages == []


def test_native_block_declines_without_a_partial_prefix():
    if native.module is None:
        assert sheet._kernel("original_decoded_rows") is None
        return
    pack = native.module.original_decoded_rows
    good = [["2020-02-29", "001.00"]]
    for tail in (["2021-02-29"], ["2001-01-03T01:02:03-00:00"], ["2001-01-01", "\ud800"],
                 ["2001-01-01", None], ["2001-01-01"] * 257, ["2001-01-01", "x" * 1048577]):
        with pytest.raises(native.module.Declined):
            pack([*good, tail], 0, 88)
    for page, col, offset in ((good, 256, 1), (good, 0, 2 ** 64 - 1), (good * 513, 0, 1), ([], 0, 0)):
        with pytest.raises(native.module.Declined):
            pack(page, col, offset)


@pytest.mark.parametrize("seed", [3, 59, 1337])
def test_sparse_dense_and_skewed_search_match_every_original_column(seed):
    if native.module is None:
        assert sheet._kernel("original_hits") is None
        return
    import random
    rng = random.Random(seed)
    tokens = ["", "\x00", "SYN-PAY", "alpha,ALPHA", "交易额", "1.00", "1a", "A", "Z", "“\n”",
              "æ", "Æ", "￥", "ß", "00", "a1A", "表尾", "🔎"]
    def expected(rows, needle):
        pairs = array("I")
        for line, cells in enumerate(rows):
            for column, val in enumerate(cells):
                if needle.lower() in val.lower():
                    pairs.extend((line, column))
                    break
        return pairs.tobytes()

    fixed = [["original", "1.00", "0"]] * 300
    early = [["", "XXrAre", "rare"]] + fixed
    late = [[], ["a", "1A"], ["0", "rare"], ["SYN-PAY", "🔎", "rArE", "rare"]]
    for block in [early + late, fixed + [["rare"] * 64] * 250 + late,
                  [["row", "1.00", "x"]] * 11000 + late,
                  [[rng.choice(tokens) for _ in range(rng.randrange(16))] for _ in range(1170)]]:
        rows = [[v.encode() for v in cells] for cells in block]
        batch = b"".join(b"".join(x + b"\xfe" for x in row) + b"\xff" for row in rows)
        assert len(batch) >= 4096
        for item in [*tokens[1:], "missing", "RARE", "alpha", "OrigiNAL", "0row", "a1A", "1.000", "0" * 65]:
            key = item.encode()
            assert native.module.original_hits(batch, key) == expected(rows, key)


def test_malformed_batches_and_row_count_limit_cannot_yield_a_partial_hit():
    if native.module is None:
        return
    for batch, query in [(b"ok\xfe", b"o"), (b"\xff", b"\xfe"), (b"\xff", b""), (b"X\xff", b"\xff"),
                         (b"\xff" * (sheet._MAX_ROWS + 1), b"missing")]:
        with pytest.raises(native.module.Declined):
            native.module.original_hits(batch, query)


def test_decoded_year_first_clocks_exact_values_and_offsets():
    accepted = [" 2024/2/29 1:00 ", "2024/02/29 01:02:03", "2024-2-29T3:04:05.000006",
                "2024/01/01", "\t2024-02-29 03:04\t", "2024/02/29 0:00", "2024-2-29",
                "2024-02-29 12:13:14.000001Z", "2024-02-29T09:07:22-03:00", "   "]
    rejected = ["2023/2/29", "2024/02/30 03:02", "2024-02-29 1:02", "2024-02-29T1:02:03",
                "2024-1-112:05", "2024/2/29 1:2", "2024/01/01 03:03:03+08:00", "01/02/2024",
                "2024-01-01T01:02:03-00:00", "2024/02/29 01:02:03.1234567", "2024/2/29 25:04"]
    if native.module is None:
        assert sheet._kernel("original_decoded_rows") is None
        return
    pack = native.module.original_decoded_rows
    raw = [[x, str(i)] for i, x in enumerate(accepted)]
    packed, ends, stamps, width, keys = pack(raw, 0, 313)
    assert packed == b"".join((x.encode() + b"\xfe" + str(i).encode() + b"\xfe\xff")
                              for i, x in enumerate(accepted))
    assert list(array("Q", stamps)) == [sheet._clock(row, (0,)) for row in raw]
    assert array("Q", ends)[-1] == 313 + len(packed)
    assert (width, keys) == (2, 7)
    for spelling in rejected:
        with pytest.raises(native.module.Declined):
            pack([*raw, [spelling]], 0, 313)


def test_year_first_exported_clocks_use_the_registered_order_and_original_text(monkeypatch):
    rows = data(1893)
    for i, row in enumerate(rows):
        row[1] = (" " if i % 2 else "") + f"{2030 + i % 4}/{1 + i % 12}/{1 + i % 27} {i % 24}:{i % 60:02d}"
    blob, labels = source(rows)
    pages = instrument(monkeypatch)
    monkeypatch.setenv("FUNDS_TRACE_SOURCE_SHEET", "0")
    with opened(blob, labels) as view:
        expected = snapshot(view)
    monkeypatch.delenv("FUNDS_TRACE_SOURCE_SHEET")
    with opened(blob, labels) as view:
        assert snapshot(view) == expected
        assert view._row(1001) == rows[1001]
    if native.module is not None:
        assert sum(length for length, _, _ in pages) == len(rows) - 192
