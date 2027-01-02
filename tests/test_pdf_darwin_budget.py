"""The Mac worker stays isolated and refuses to read without memory evidence."""
import os
import sys
import time

import pytest

from app import pdf_glyphs as reader


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin worker telemetry")
def test_owned_process_usage_comes_back_in_bytes():
    used = reader._darwin_usage(os.getpid())
    assert isinstance(used, int) and used > 1024 * 1024


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin worker telemetry")
@pytest.mark.parametrize("failure", ["limit", "unknown", "lost", "late"])
def test_memory_observer_stops_the_worker_even_while_the_consumer_is_idle(monkeypatch, failure):
    started = []
    original = reader.subprocess.Popen

    def launch(*args, **kwargs):
        p = original(*args, **kwargs)
        started.append(p)
        return p

    def usage(pid):
        assert pid == started[0].pid and pid != os.getpid()
        observed.append(pid)
        if len(observed) == 1 and failure in {"late", "lost"}:
            return 1024
        if failure in {"unknown", "lost"}:
            raise OSError("simulated counter failure")
        return reader.MEMORY_BYTES

    observed = []
    monkeypatch.setattr(reader, "_darwin_usage", usage)
    monkeypatch.setattr(reader.subprocess, "Popen", launch)
    # No PDF or document is needed to prove that the parent stops the child.
    monkeypatch.setattr(reader, "_command", lambda: [sys.executable, "-I", "-c", "import time; time.sleep(60)"])
    begin = time.monotonic()
    with pytest.raises(reader.PdfReadError) as refused:
        list(reader.pages(b""))
    assert str(refused.value) == (reader.UNAVAILABLE if failure in {"unknown", "lost"} else reader.TOO_LARGE)
    assert len(started) == 1 and started[0].poll() is not None
    assert len(observed) == (2 if failure in {"lost", "late"} else 1)
    assert time.monotonic() - begin < 10


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin high-water accounting")
def test_short_lived_peak_also_stops_the_reader(monkeypatch):
    import resource
    from types import SimpleNamespace

    for peak in (reader.MEMORY_BYTES, reader.MEMORY_BYTES + 1):
        monkeypatch.setattr(resource, "getrusage", lambda _who: SimpleNamespace(ru_maxrss=peak))
        with pytest.raises(MemoryError):
            reader._check_peak()
    monkeypatch.setattr(resource, "getrusage", lambda _who: SimpleNamespace(ru_maxrss=0))
    with pytest.raises(reader.PdfReadError, match="unavailable"):
        reader._check_peak()


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin monitor")
def test_unreported_usage_rejects_before_consuming_input(monkeypatch):
    monkeypatch.setattr(reader, "_darwin_usage", lambda _pid: 0)
    with pytest.raises(reader.PdfReadError) as refused:
        next(reader.pages(b"synthetic"))
    assert str(refused.value) == reader.UNAVAILABLE
