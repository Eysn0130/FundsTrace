"""Synthetic bank ledgers laid out as text PDFs: columns, wrapping, ruling and paging, all invented data."""
from pdf_forms import Page, document, width


class Ledger:
    """A table printed page by page.

    ``columns`` are ``(heading, left, right, align)``; a cell may hold line breaks.
    ``head`` and ``foot`` are printed on every page as ``(x, text)`` lines.
    """

    def __init__(self, columns, *, ruled=False, valign="top", size=8, pitch=11, gap=6, per_page=20, head=(), foot=(),
                 heading="every", titles=None, page_size=(842, 595)):
        self.columns, self.ruled, self.valign, self.size = columns, ruled, valign, size
        self.pitch, self.gap, self.per_page, self.head, self.foot = pitch, gap, per_page, head, foot
        self.heading, self.titles, self.page_size = heading, titles or [column[0] for column in columns], page_size

    def _cell(self, page, column, top, height, text, align=None):
        _name, left, right, own = column
        align = align or own
        lines = str(text).split("\n")
        used = (len(lines) - 1) * self.pitch + self.size
        room = height - self.gap
        start = top + self.gap / 2 + {"top": 0, "middle": (room - used) / 2, "bottom": room - used}[self.valign]
        for index, line in enumerate(lines):
            x = {"left": left + 2, "right": right - 2, "center": (left + right) / 2}[align]
            page.text(x, start + self.size + index * self.pitch, line, self.size, align=align)

    def _row(self, page, top, cells, align=None, ruled=None):
        tall = max(len(str(cell).split("\n")) for cell in cells if cell is not None)
        height = (tall - 1) * self.pitch + self.size + self.gap
        for column, cell in zip(self.columns, cells):
            if cell not in (None, ""):
                self._cell(page, column, top, height, cell, align)
            if self.ruled if ruled is None else ruled:
                page.box(column[1], top, column[2], top + height)
        return top + height

    def pages(self, rows, *, pages=None):
        """``rows`` are cell lists, or ``("line", text pairs)`` for a full-width line."""
        result, chunks = [], [rows[at:at + self.per_page] for at in range(0, len(rows), self.per_page)]
        for number, chunk in enumerate(chunks, 1):
            page, y = Page(self.page_size), 24
            for line in (self.head(number, len(chunks)) if callable(self.head) else self.head):
                for x, text in line:
                    page.text(x, y, text, self.size)
                y += self.pitch + 2
            if self.heading == "every" or number == 1:
                y = self._row(page, y, self.titles, "center" if self.ruled else None)
            for row in chunk:
                if isinstance(row, tuple):
                    for x, text in row[1]:
                        page.text(x, y + self.size + self.gap / 2, text, self.size)
                    y += self.size + self.gap
                else:
                    y = self._row(page, y, row)
            y += 2 * self.pitch + 6
            for line in (self.foot(number, len(chunks)) if callable(self.foot) else self.foot):
                for x, text in line:
                    page.text(x, y, text, self.size)
                y += self.pitch + 2
            result.append(page)
        return result

    def raw(self, rows, **options):
        return document(self.pages(rows), **options)


def money(cents, sign=""):
    text = f"{abs(cents) // 100:,}.{abs(cents) % 100:02d}"
    return ("-" if cents < 0 else sign) + text
