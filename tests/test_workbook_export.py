"""The tracked-flow workbook keeps every row and every character past the limits of one sheet and one cell."""
import io
import tempfile

import openpyxl
import pandas as pd
import pytest
from openpyxl.utils.escape import unescape

from app import workbook_export
from test_export_integrity import imported, records, track, workbook

HEADERS = ["交易时间", "本方账号", "对方账号", "收支标志", "金额", "摘要"]


def _written(frame, name="表"):
    stream = io.BytesIO()
    with workbook_export.TableWorkbook(stream) as book:
        names = book.add(frame, name)
    return names, openpyxl.load_workbook(io.BytesIO(stream.getvalue()))


def _whole(book, sheet, cell):
    """The text of one cell, put back together from the long-text sheet."""
    return "".join(row["内容"] for row in records(book[workbook_export.LONG_TEXT_SHEET])
                   if (row["工作表"], row["单元格"]) == (sheet, cell))


def test_a_canvas_longer_than_one_sheet_continues_on_the_next(client, make_case, monkeypatch):
    cid = make_case("SYN more rows than a sheet")
    imported(client, cid, HEADERS, [[f"2026-01-01 10:00:{second:02}", "SYN-A", "SYN-C", "支出", f"0.{second + 1:02}", "SYN"]
                                    for second in range(7)])
    flows = track(client, cid)
    whole = workbook(client, cid)
    monkeypatch.setattr(workbook_export, "MAX_ROWS", 4)
    split = workbook(client, cid)
    for name in ("追踪流水", "原始账簿观察"):
        parts = [title for title in split.sheetnames if title.split("(")[0] == name]
        assert parts == [name, f"{name}(2)", f"{name}(3)"]
        assert [split[part].max_row for part in parts] == [4, 4, 2]
        assert [row for part in parts for row in records(split[part])] == records(whole[name])
    assert {row["流水ID"] for part in ("追踪流水", "追踪流水(2)", "追踪流水(3)") for row in records(split[part])} == {
        flow["id"] for flow in flows}


def test_a_long_or_control_character_summary_is_exported_whole(client, make_case):
    cid = make_case("SYN long summary")
    long = "长" * 40_000 + "尾"
    imported(client, cid, HEADERS, [["2026-01-01 10:00:00", "SYN-A", "SYN-C", "支出", "0.01", long],
                                    ["2026-01-01 10:00:01", "SYN-A", "SYN-C", "支出", "0.02", "SYN\x07x_x0041_"]])
    track(client, cid)
    book = workbook(client, cid)
    first, second = records(book["追踪流水"])
    assert len(first["摘要"]) == workbook_export.MAX_CELL
    assert first["摘要"].endswith(f"全文见工作表「{workbook_export.LONG_TEXT_SHEET}」）")
    cell = f"{openpyxl.utils.get_column_letter(list(first).index('摘要') + 1)}2"
    assert _whole(book, "追踪流水", cell) == long
    assert unescape(second["摘要"]) == "SYN\x07x_x0041_"


@pytest.mark.parametrize("text", ["𠮷" * 20_000, "a\x01" * 20_000, "_x0041_" * 9_000, "=1+1" * 10_000,
                                  "_x0041\x07" * 9_000, "\uffff\ufffe" * 9_000])
def test_pieces_fit_a_cell_and_join_to_the_whole(text):
    _, book = _written(pd.DataFrame({"文": [text]}))
    pieces = [row["内容"] for row in records(book[workbook_export.LONG_TEXT_SHEET])]
    assert all(len(piece.encode("utf-16-le")) // 2 <= workbook_export.MAX_CELL for piece in pieces)
    assert "".join(map(unescape, pieces)) == text
    assert book["表"]["A2"].data_type == "s"


@pytest.mark.parametrize("text", ["_x0041\x07B", "A\uffffB", "A\ufffeB", "_x0041_", "__x0041__", "=1\n2", "#N/A"])
def test_any_text_reads_back_as_written(text):
    _, book = _written(pd.DataFrame({"文": [text]}))
    assert unescape(book["表"]["A2"].value) == text


class _Full(io.BytesIO):
    def write(self, _data):
        raise OSError("SYN no space")


@pytest.mark.parametrize("stream, row", [(io.BytesIO(), [object()]), (_Full(), ["SYN"])])
def test_a_failed_export_leaves_no_rows_on_disk(tmp_path, monkeypatch, stream, row):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with pytest.raises((ValueError, OSError)):
        with workbook_export.TableWorkbook(stream) as book:
            book.add(pd.DataFrame({"文": ["SYN"]}), "一")
            assert list(tmp_path.iterdir())
            book.add(pd.DataFrame({"文": row}), "二")
    assert list(tmp_path.iterdir()) == []


def test_text_that_just_fits_stays_in_its_cell():
    text = "长" * workbook_export.MAX_CELL
    names, book = _written(pd.DataFrame({"文": [text]}))
    assert names == book.sheetnames == ["表"] and book["表"]["A2"].value == text


def test_an_empty_table_keeps_its_heading():
    names, book = _written(pd.DataFrame(columns=["甲", "乙"]))
    assert names == ["表"] and list(book["表"].values) == [("甲", "乙")]
