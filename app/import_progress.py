"""Rows read by the preview running on this thread, reported to its progress channel.

Readers report how far the current table has been collected; an archive marks
each new member. A table read more than once (for example while choosing its
delimiter) counts its furthest position, not every pass. Only a preview that
installed a sink with reporting() observes anything; nothing is stored here.
"""
from contextlib import contextmanager
import threading

_local = threading.local()


class Rows:
    """Rows read so far: finished members plus the furthest row of the current one."""

    def __init__(self):
        self.finished, self.current = 0, 0

    @property
    def total(self):
        return self.finished + self.current

    def at(self, position):
        self.current = max(self.current, position)

    def next_member(self):
        self.finished, self.current = self.finished + self.current, 0


def rows_read(position):
    """The current table has been collected up to this row."""
    sink = getattr(_local, "sink", None)
    if sink is not None:
        sink.at(position)


def next_member():
    sink = getattr(_local, "sink", None)
    if sink is not None:
        sink.next_member()


@contextmanager
def reporting(sink):
    previous = getattr(_local, "sink", None)
    _local.sink = sink
    try:
        yield
    finally:
        _local.sink = previous
