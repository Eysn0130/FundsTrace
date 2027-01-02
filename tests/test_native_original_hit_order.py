"""Exact physical rows and source columns must survive the faster display order."""
from array import array
from types import SimpleNamespace
import random

import pytest

from app import native
from app.services import original_table as sheet


def _pages(monkeypatch, flag, data):
    monkeypatch.setenv("FUNDS_TRACE_SOURCE_SHEET", flag)
    monkeypatch.setattr(sheet, "_BATCH", 317)
    entries = [dict(field="trade_time", header_row=str(n), column_index="1") for n in (2, 15, 35)]
    found = []
    with sheet.Sheet(data, {2, 15, 35}, entries) as t:
        for query in ("", "hit", "HIT", "17", "重复", "未命中", "1", "A组", "🙂", "000.00", "a\0B"):
            for k in (0, 1, 7, 303):
                p = t.page(17, SimpleNamespace(center=None, query=query, hit=k))
                m = p["match"]
                if m is not None and not m["header"]:
                    value = t.value(m["rank"], m["column"])
                    assert query.encode().lower() in value["value"].encode().lower()
                    assert value["line"] not in (2, 15, 35)
                found.append((p, t.rank.tobytes(), t.order.tobytes(), t.last_hits))
        assert t.value(found[0][0]["anchor"], 1)["line"] == 17
    return found


def _regions():
    rows = [(1, ["前缀", "HIT"])]
    for number in range(2, 301):
        if number in (2, 15, 35):
            row = ["交易时间", "HIT", "重复", "重复", ""]
        elif number == 17:
            row = ["2032-01-02", "第17行", "A组", "a\0b", "🙂"] + [""] * 250 + ["hit"]
        else:
            row = [f"2032-01-{1+(300-number)%12:02}", "HIT" if number % 3 else "b", "000.00", str(number)]
        rows.append((number, row))
    return rows


def test_every_region_preserves_header_placement_focus_and_first_matching_column(monkeypatch):
    example = _regions()
    ordinary = _pages(monkeypatch, "0", example)
    assert _pages(monkeypatch, "1", example) == ordinary
    # The last permissible column must not advance the rank by one.
    hitlist = ordinary[4][3][1]
    assert (ordinary[4][0]["anchor"] << 8 | 255) in hitlist


@pytest.mark.parametrize("name", ["original_ranks", "original_hit_order"])
def test_decline_returns_the_complete_result_not_a_prefix(monkeypatch, name):
    if native.module is None:
        assert _pages(monkeypatch, "1", _regions()) == _pages(monkeypatch, "0", _regions())
        return
    calls = []

    def decline(*_):
        calls.append(name)
        raise native.module.Declined("synthetic")

    monkeypatch.setattr(native.module, name, decline)
    assert _pages(monkeypatch, "1", _regions()) == _pages(monkeypatch, "0", _regions())
    assert calls


def _words(values):
    return array("I", values).tobytes()


def test_native_hit_permutation_matches_the_physical_oracle():
    if native.module is None:
        assert sheet._kernel("original_hit_order") is None
        return
    rng = random.Random(2904)
    for n in (0, 1, 2, 127, 1400, 10001):
        presentation = list(range(n))
        rng.shuffle(presentation)
        order = _words(presentation)
        ranks = [0] * n
        for index, physical in enumerate(presentation):
            ranks[physical] = index
        assert native.module.original_ranks(order) == _words(ranks)
        hidden = set(range(3, n, 11))
        for rate in (0, 1, 3, 127):
            marks = {i: (17 * i + 255) % 256 for i in range(n) if rate and i % rate == 0}
            batches = []
            for start in range(0, n, 89):
                stop = min(start + 89, n)
                packed = [v for i in range(start, stop) if i in marks for v in (i - start, marks[i])]
                batches.append((start, stop, _words(packed)))
            oracle = _words(sorted(ranks[i] * 256 + col for i, col in marks.items() if i not in hidden))
            assert native.module.original_hit_order(order, _words(sorted(hidden)), batches) == oracle


def test_invalid_permutations_headers_and_batch_offsets_are_declined():
    if native.module is None:
        return
    m = native.module
    for order in (b"x", _words([0, 0]), _words([0, 2]), _words([2**32 - 1]), bytes((1048576 + 1) * 4)):
        with pytest.raises(m.Declined):
            m.original_ranks(order)
    order = _words([1, 0])
    for hidden, chunks in [
        (b"!", [(0, 2, b"")]), (_words([2]), [(0, 2, b"")]),
        (_words([1, 1]), [(0, 2, b"")]), (b"", []), (b"", [(1, 2, b"")]),
        (b"", [(0, 1, b""), (0, 2, b"")]), (b"", [(0, 0, b""), (0, 2, b"")]),
        (b"", [(0, 2, b"x")]), (b"", [(0, 2, _words([2, 0]))]),
        (b"", [(0, 2, _words([0, 256]))]), (b"", [(0, 2, _words([0, 3, 0, 4]))]),
        (b"", [(0, 2, _words([1, 3, 0, 4]))]),
    ]:
        with pytest.raises(m.Declined):
            m.original_hit_order(order, hidden, chunks)
    for bad in (_words([1, 1]), _words([0, 2]), b"x"):
        with pytest.raises(m.Declined):
            m.original_hit_order(bad, b"", [(0, 2, b"")])


def test_default_uses_only_display_kernels_and_keeps_the_rollback(monkeypatch):
    monkeypatch.delenv("FUNDS_TRACE_SOURCE_SHEET", raising=False)
    assert sheet._kernel("original_plain_rows") is None
    for name in ("original_order", "original_ranks", "original_hits", "original_hit_order"):
        assert sheet._kernel(name) is getattr(native.module, name, None)
    if native.module is not None:
        calls = []
        project = native.module.original_hit_order

        def observed(*args):
            calls.append(True)
            return project(*args)

        monkeypatch.setattr(native.module, "original_hit_order", observed)
        with sheet.Sheet(_regions(), {2, 15, 35}, []) as grid:
            page = grid.page(17, SimpleNamespace(center=None, query="HIT", hit=4))
            assert page["match"]["total"] > 100
            assert not grid.accelerated and calls == [True]
    for flag in ("0", "unknown"):
        monkeypatch.setenv("FUNDS_TRACE_SOURCE_SHEET", flag)
        assert all(sheet._kernel(k) is None for k in (
            "original_order", "original_ranks", "original_hits", "original_hit_order", "original_plain_rows"))
