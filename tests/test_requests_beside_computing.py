"""A request stays quick while another thread of the process computes (foreground.take_quick_turns)."""
import asyncio
import ctypes
import sys
import threading
import time

import pytest

from app import foreground, main
from app.services import tracing


@pytest.fixture
def interval():
    before = sys.getswitchinterval()
    yield
    sys.setswitchinterval(before)


def _turns(count):
    """Seconds for ``count`` short waits outside the interpreter, each of which has to win its turn again."""
    began = time.perf_counter()
    for _ in range(count):
        time.sleep(0.0001)
    return time.perf_counter() - began


def test_small_steps_beside_a_computing_thread_do_not_wait_out_the_usual_interval(interval):
    over = threading.Event()

    def compute():
        while not over.is_set():
            sum(range(200))

    reader = threading.Thread(target=compute, daemon=True)
    reader.start()
    quick, usual = [], []
    try:
        for _ in range(5):  # the best of several: another process may take the processor at any time
            sys.setswitchinterval(0.005)
            usual.append(_turns(40))
            foreground.take_quick_turns()
            quick.append(_turns(40))
    finally:
        over.set()
        reader.join()
    assert min(quick) < min(usual) / 2


def test_the_application_starts_with_quick_turns(interval, monkeypatch):
    class Stop(Exception):
        pass

    def stop():
        raise Stop

    async def start():
        async with main.application_lifespan(main.app):
            pass

    monkeypatch.setattr(tracing, "begin", stop)  # nothing of the start beyond it: no database, no background thread
    sys.setswitchinterval(0.005)
    with pytest.raises(Stop):
        asyncio.run(start())
    assert sys.getswitchinterval() == pytest.approx(0.001)


def test_windows_still_waits_a_millisecond_and_counts_it_exactly(interval, monkeypatch):
    calls = []

    class Library:
        def __init__(self, name):
            self.name = name

        def timeBeginPeriod(self, milliseconds):
            calls.append((self.name, milliseconds))

    monkeypatch.setattr(ctypes, "WinDLL", Library, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    foreground.take_quick_turns()
    # Less than 1 ms is no wait there: two computing threads would slow each other down many times.
    assert sys.getswitchinterval() == pytest.approx(0.001)
    assert calls == [("winmm", 1)]


def test_the_application_starts_without_the_finer_tick(interval, monkeypatch):
    def missing(name):
        raise OSError(name)

    monkeypatch.setattr(ctypes, "WinDLL", missing, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    foreground.take_quick_turns()
    assert sys.getswitchinterval() == pytest.approx(0.001)
