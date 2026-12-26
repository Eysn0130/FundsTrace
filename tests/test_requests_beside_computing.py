"""A request stays quick while another thread of the process computes (foreground.take_quick_turns)."""
import asyncio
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
    try:
        sys.setswitchinterval(0.005)
        usual = _turns(100)
        foreground.take_quick_turns()
        quick = _turns(100)
    finally:
        over.set()
        reader.join()
    assert quick < usual / 2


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
    # Below 1 ms: Windows cuts the wait to whole milliseconds, and stretches what is left to its clock's tick.
    assert sys.getswitchinterval() < 0.001
