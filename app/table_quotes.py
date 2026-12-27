"""Bare quotation marks in a table that quotes every cell.

An export that puts each cell between quotation marks and does not double a mark inside one ("abc"de") writes no CSV.
Where the lines still show their cells, only the marks are doubled here: every reader of the text then finds the cells
the original writes, and records and physical lines keep their numbers. Nothing is taken out of a cell. A text that is
sound, or whose records cannot be told apart with certainty, is returned as it is, and is refused as before.
"""
import csv
from collections import Counter
from functools import lru_cache
import io
import re


SEPARATORS = (",", "\t", ";", "|")
_HEAD_LINES = 32
_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n|\Z)")


class ReadText(str):
    """A text with its bare marks doubled. ``opened``: {record: its line as the original writes it}, the lines whose
    cells cannot be told. Such a record holds the pieces of its line and never as many as the table has columns."""
    opened = {}


@lru_cache(maxsize=None)
def _patterns(separator):
    mark = re.escape(separator)
    cell = rf'(?:"[^"]*+(?:""[^"]*+)*+"|[^"{mark}\r\n]*+)'
    return (re.compile(rf"{cell}(?:{mark}{cell})*+(?:\r\n|\r|\n|\Z)"),
            re.compile(rf'"[^"\r\n]*"(?:{mark}"[^"\r\n]*")+'))


def separator(head):
    """The separator of the first line in ``head`` that quotes all of its two or more cells, or None."""
    for line in head.splitlines()[:_HEAD_LINES]:
        if line.startswith('"'):
            found = [mark for mark in SEPARATORS if _patterns(mark)[1].fullmatch(line)]
            if found:
                return found[0] if len(found) == 1 else None
    return None


def _cells(record, mark):
    return next(csv.reader(io.StringIO(record, newline=""), delimiter=mark, strict=True), [])


def _pieces(line, mark):
    """(cells, certain) of a line between its outer marks. Where two separators overlap ("a",","b"), which of them is a
    cell's text cannot be told."""
    between, last = f'"{mark}"', len(line) - 1
    pieces, start, certain = [], 1, True
    at = line.find(between, start)
    while 0 <= at <= last - 3:
        certain &= at >= start
        pieces.append(line[start:at])
        start = at + 3
        at = line.find(between, at + 1)
    pieces.append(line[start:last])
    return pieces, certain


def _quoted(cells, mark):
    return mark.join('"' + cell.replace('"', '""') + '"' for cell in cells)


def readable(text):
    """``text`` itself, or a ``ReadText`` whose records every CSV reader finds."""
    if '"' not in text or (mark := separator(text[:65536])) is None:
        return text
    record = _patterns(mark)[0]
    at = 0
    while at < len(text) and (found := record.match(text, at)):
        at = found.end()
    if at >= len(text):
        return text
    return _read(text, mark, record) or text


def _read(text, mark, record):
    # (start, end, width): width None where a line is no record. Lines are taken one by one from there on.
    parts, at = [], 0
    while at < len(text):
        if found := record.match(text, at):
            parts.append((at, found.end(), len(_cells(found[0], mark))))
        else:
            found = _LINE.match(text, at)
            parts.append((at, found.end(), None))
        at = found.end()
    widths = Counter(width for _, _, width in parts if width is not None and width > 1)
    if not widths:
        return None
    [(columns, _)] = widths.most_common(1)
    if next(index for index, part in enumerate(parts) if part[2] == columns) > next(
            index for index, part in enumerate(parts) if part[2] is None):
        return None

    def fits(line):
        if len(line) < 2 or line[0] != '"' or line[-1] != '"':
            return False
        pieces, certain = _pieces(line, mark)
        return certain and len(pieces) == columns

    result, opened, waits, sound = [], {}, False, 0
    for number, (start, end, width) in enumerate(parts, 1):
        written = text[start:end]
        line = written.rstrip("\r\n")
        if width is not None and '""' in line and not _pieces(line, mark)[1] and any(
                '"' in cell for cell in _cells(written, mark)):
            # A record by the rules of CSV, in a table that does not follow them: which cell a separator beside a mark
            # belongs to cannot be told either.
            if "\n" in line or "\r" in line:
                return None
            width = None
        if width is not None:
            result.append(written)
            if not line:
                continue
            several = "\n" in line or "\r" in line
            if several and any(fits(each) for each in re.split(r"\r\n|\r|\n", line)):
                return None  # One cell with line breaks, or records of their own.
            if waits and (line[0] != '"' or line[-1] != '"' or width != columns and (
                    several or _patterns(mark)[1].fullmatch(line) is None)):
                return None  # The line before may go on here.
            waits, sound = False, sound + 1
            continue
        if len(line) < 2 or line[0] != '"' or line[-1] != '"':
            return None  # It may go on in the next line, or be the rest of the one before.
        pieces, certain = _pieces(line, mark)
        if certain and len(pieces) == columns:
            waits, sound = False, sound + 1
        else:
            opened[number], waits = line, True
            if len(pieces) == columns:
                pieces.append("")
        result.append(_quoted(pieces, mark) + written[len(line):])
    if 2 * len(opened) > sound:
        return None  # No table of this shape.
    read = ReadText("".join(result))
    read.opened = opened
    return read


def original(stream):
    """The decoded stream itself, rewound, or one of its text with the bare marks doubled."""
    head = stream.read(65536)
    stream.seek(0)
    if separator(head) is None:
        return stream
    text = stream.read()
    if isinstance(read := readable(text), ReadText):
        return io.StringIO(read, newline="")
    stream.seek(0)
    return stream


def records(stream, mark, lines):
    """The records of a decoded stream of the original, as ``readable`` reads them, each through ``lines``. Only a table
    that breaks off under the strict reading is read whole."""
    done = 0
    try:
        for row in csv.reader(lines(stream), delimiter=mark, strict=True):
            done += 1
            yield row
        return
    except csv.Error:
        stream.seek(0)
        if separator(stream.read(65536)) != mark:
            raise
        stream.seek(0)
        text = stream.read()
        read = readable(text)
        if read is text:
            raise
    again = io.StringIO(read, newline="")
    for number, row in enumerate(csv.reader(lines(again), delimiter=mark, strict=True), 1):
        if number > done:
            yield row
