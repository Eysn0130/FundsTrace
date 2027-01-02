"""The rows of a sheet that has been read past: packed away, not lost.

A large sheet lets each row go soon after it was read. What is asked about a later row may still look back at any of
them: a line that names a currency, the title of the first page, the payments of one day. So that a long table is read
as a short one is, a row let go is packed with its neighbours and unpacked where somebody asks for it again.
"""
import pickle
import zlib

_BLOCK = 256


class ReadRows(list):
    """A sheet's rows, by their place. ``let_go`` packs the row at a place; reading it works as before."""

    def __init__(self, rows):
        super().__init__(rows)
        self._waiting, self._blocks, self._open = [], [], (None, None)

    def let_go(self, at):
        self._waiting.append(at)
        if len(self._waiting) == _BLOCK:
            rows = {place: list.__getitem__(self, place) for place in self._waiting}
            # In place of a row stands the number of its block.
            for place in self._waiting:
                list.__setitem__(self, place, len(self._blocks))
            self._blocks.append(zlib.compress(pickle.dumps(rows, pickle.HIGHEST_PROTOCOL), 1))
            self._waiting = []

    def _row(self, at, row):
        if type(row) is not int:
            return row
        number, rows = self._open
        if number != row:
            rows = pickle.loads(zlib.decompress(self._blocks[row]))
            self._open = row, rows
        return rows[at]

    def __getitem__(self, at):
        found = list.__getitem__(self, at)
        if not isinstance(at, slice):
            return self._row(at if at >= 0 else at + len(self), found) if type(found) is int else found
        if not self._blocks:
            return found
        return [self._row(place, row) for place, row in zip(range(*at.indices(len(self))), found)]

    def __iter__(self):
        for at in range(len(self)):
            yield self[at]

    def __reversed__(self):
        for at in range(len(self) - 1, -1, -1):
            yield self[at]
