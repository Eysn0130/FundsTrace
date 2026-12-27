"""Bare quotation marks in a table that quotes every cell.

An export that puts each cell between quotation marks and does not double a mark inside one ("abc"de") writes no CSV.
Where the lines still show their cells, only the marks are doubled here: every reader of the text then finds the cells
the original writes, and records and physical lines keep their numbers. Nothing is taken out of a cell. A text that is
sound, or whose records cannot be told apart with certainty, is returned as it is, and is refused as before.
"""
import csv
from functools import lru_cache
import io
import re


SEPARATORS = (",", "\t", ";", "|")
_LONGEST_CELL = 1024 * 1024  # As every table import allows; the limit of the csv module holds for the whole process.
_HEAD_LINES = 32
_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n|\Z)")
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


class ReadText(str):
    """A text with its bare marks doubled. ``opened``: {record: its physical line, its text as the original writes it
    and how many cells it seems to have}, the lines whose cells cannot be told. Such a record holds the pieces of its
    line, filled up to a width no other record of the text has."""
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
    csv.field_size_limit(max(csv.field_size_limit(), _LONGEST_CELL))
    try:
        return text if _strict(text, mark) else _read(text, mark, record) or text
    except csv.Error:
        return text  # A cell too long to read.


def _strict(text, mark):
    """Whether the strict reader takes the text. It also takes marks inside a cell that opens with none (="001")."""
    try:
        for _ in csv.reader(io.StringIO(text, newline=""), delimiter=mark, strict=True):
            pass
    except csv.Error:
        return False
    return True


def _read(text, mark, record):
    # (start, end, width): width None where a line is no record. Lines are taken one by one from there on.
    parts, at = [], 0
    while at < len(text):
        if found := record.match(text, at):
            written, width = found[0], len(_cells(found[0], mark))
            line = written.rstrip("\r\n")
            if '""' in line and not _pieces(line, mark)[1] and any('"' in cell for cell in _cells(written, mark)):
                # A record by the rules of CSV, in a table that does not follow them: which cell a separator beside a
                # mark belongs to cannot be told either.
                if "\n" in line or "\r" in line:
                    return None
                width = None
        else:
            found, width = _LINE.match(text, at), None
            if _strict(found[0], mark):
                return None  # A mark inside a cell that opens with none: no table that quotes every cell.
        parts.append((at, found.end(), width))
        at = found.end()
    # The width of the nearest records before and after each, headings among them: tables may follow each other.
    widths, near, after = {width for _, _, width in parts if width}, [None] * len(parts), 0
    for index in range(len(parts) - 1, -1, -1):
        near[index] = after
        after = after if (parts[index][2] or 0) < 2 else parts[index][2]
    free = max(widths, default=0) + 1

    result, opened, waits, sound, before, physical = [], {}, False, 0, 0, 1
    for number, (start, end, width) in enumerate(parts, 1):
        written = text[start:end]
        line = written.rstrip("\r\n")
        breaks = _LINE_BREAK.findall(written)
        first, physical = physical, physical + len(breaks)
        columns = {before, near[number - 1]} - {0}
        if width is not None:
            result.append(written)
            if not line:
                continue
            several = "\n" in line or "\r" in line
            if several and any(_fits(each, mark, columns | {width}) for each in _LINE_BREAK.split(line)):
                return None  # One cell with line breaks, or records of their own.
            if waits and (line[0] != '"' or line[-1] != '"' or several and width != before
                          or not several and width != before and _patterns(mark)[1].fullmatch(line) is None):
                return None  # The line before may go on here.
            waits, sound, before = False, sound + 1, width if width > 1 else before
            continue
        if not before or len(line) < 2 or line[0] != '"' or line[-1] != '"':
            return None  # It may go on in the next line, or be the rest of the one before.
        pieces, _ = _pieces(line, mark)
        if len(pieces) == 1 and (waits or f'"{mark}' in line[1:-1] or f'{mark}"' in line[1:-1]):
            return None  # The line before may go on here, or it writes cells without quotes.
        if len(pieces) == 1 or _fits(line, mark, columns):  # A line of one cell is a note between the rows.
            waits, sound = False, sound + 1
        else:
            opened[number], waits = {"line": first, "text": line, "cells": len(pieces)}, True
            pieces.extend([""] * (free - len(pieces)))
            while len(pieces) in widths:
                pieces.append("")
        result.append(_quoted(pieces, mark) + written[len(line):])
    if 2 * len(opened) > sound:
        return None  # No table of this shape.
    read = ReadText("".join(result))
    read.opened = opened
    return read


def _fits(line, mark, columns):
    if len(line) < 2 or line[0] != '"' or line[-1] != '"':
        return False
    pieces, certain = _pieces(line, mark)
    return certain and len(pieces) in columns


def original(stream, mark):
    """The decoded stream itself, rewound, or one of its text with the bare marks doubled: what the import reads."""
    head = stream.read(65536)
    stream.seek(0)
    if separator(head) != mark:
        return stream
    read = readable(stream.read())
    if isinstance(read, ReadText):
        return io.StringIO(read, newline="")
    stream.seek(0)
    return stream
