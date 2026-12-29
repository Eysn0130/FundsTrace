"""Capacity probes for import writes, without changing machine settings."""
import ctypes
import sys
from types import SimpleNamespace
from unittest.mock import mock_open

import pytest

from app import write_resources as resources


def _windows(monkeypatch, **methods):
    monkeypatch.setattr(resources, "sys", SimpleNamespace(platform="win32"))
    kernel = SimpleNamespace(**methods)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=kernel), raising=False)


@pytest.mark.parametrize("physical,commit,expected", [(7, 9, 7), (7, 5, 5), (0, 9, 0)])
def test_windows_limits_by_available_physical_and_commit_bytes(monkeypatch, physical, commit, expected):
    gib = 1024**3

    def status(pointer):
        # Check the Win32 byte offsets independently of the implementation's field names.
        words = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint64))
        assert words[0] == 64
        words[1], words[2], words[3], words[4] = 32 * gib, physical * gib, 64 * gib, commit * gib
        return 1

    _windows(monkeypatch, GlobalMemoryStatusEx=status)
    assert resources.available_bytes() == expected * gib


@pytest.mark.parametrize("idle_delta,expected", [(100, 4), (50, 2), (0, 1), (101, 1)])
def test_windows_idle_time_includes_kernel_idle_and_respects_affinity(monkeypatch, idle_delta, expected):
    def affinity(handle, process, system):
        ctypes.cast(process, ctypes.POINTER(ctypes.c_size_t))[0] = 0b110011
        ctypes.cast(system, ctypes.POINTER(ctypes.c_size_t))[0] = 0xff
        return 1

    samples = iter([(100, 180, 20), (100 + idle_delta, 280, 20)])

    def counters(*pointers):
        for pointer, value in zip(pointers, next(samples), strict=True):
            ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint64))[0] = value
        return 1

    _windows(monkeypatch, GetProcessAffinityMask=affinity, GetSystemTimes=counters)
    monkeypatch.setattr(resources, "time", SimpleNamespace(sleep=lambda _: None))
    assert resources.idle_cpus() == expected


def test_unavailable_windows_counters_do_not_raise_or_enable_parallel_work(monkeypatch):
    _windows(monkeypatch, GlobalMemoryStatusEx=lambda *_: 0, GetProcessAffinityMask=lambda *_: 0)
    assert resources.available_bytes() is None and resources.idle_cpus() == 1


def test_linux_reads_available_not_total_or_free_and_accounts_for_load(monkeypatch):
    monkeypatch.setattr(resources, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(resources, "_linux_groups", lambda: iter(()))
    info = "MemTotal: 16777216 kB\nMemFree: 4000 kB\nMemAvailable: 54321 kB\n"
    monkeypatch.setattr(resources, "open", mock_open(read_data=info), raising=False)
    monkeypatch.setattr(resources, "os", SimpleNamespace(
        cpu_count=lambda: 16, sched_getaffinity=lambda pid: {1, 2, 3, 4}, getloadavg=lambda: (8.0, 0, 0)))
    assert resources.available_bytes() == 54321 * 1024
    assert resources.idle_cpus() == 2
    monkeypatch.setattr(resources, "open", mock_open(read_data="MemAvailable: unknown\n"))
    monkeypatch.setattr(resources.os, "getloadavg", lambda: (18.0, 0, 0))
    assert resources.available_bytes() is None and resources.idle_cpus() == 1


def test_macos_missing_statistics_and_load_do_not_break_import(monkeypatch):
    def denied():
        raise OSError("synthetic")

    monkeypatch.setattr(resources, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(resources, "_mac_available", denied)
    monkeypatch.setattr(resources, "os", SimpleNamespace(cpu_count=lambda: 12, getloadavg=denied))
    assert resources.available_bytes() is None and resources.idle_cpus() == 1


@pytest.mark.skipif(sys.platform != "darwin", reason="exercises the actual Mach ABI")
def test_macos_host_statistics_read_on_the_host():
    assert resources.available_bytes() >= 0


def test_linux_nested_limits_reserve_memory_for_chat_and_other_slices(tmp_path, monkeypatch):
    parent = tmp_path / "shared"
    child = parent / "application"
    child.mkdir(parents=True)
    monkeypatch.setattr(resources, "_linux_groups", lambda: iter((child, parent)))
    gib = 1 << 30
    for group, limit, used, quota in ((parent, 16, 15, "200000"), (child, 8, 4, "350000")):
        (group / "memory.max").write_text(str(limit * gib))
        (group / "memory.current").write_text(str(used * gib))
        (group / "cpu.max").write_text(quota + " 100000")
    assert resources._linux_available(20 * gib) == gib
    assert resources._linux_available(gib // 2) == gib // 2
    assert resources._linux_workers(8) == 2
    assert resources._linux_workers(1) == 1
    (parent / "memory.max").write_text("max")
    (parent / "cpu.max").write_text("max 100000")
    assert resources._linux_available(20 * gib) == 4 * gib
    assert resources._linux_workers(8) == 3
    (child / "memory.current").write_text(str(9 * gib))
    (child / "cpu.max").write_text("50000 100000")
    assert resources._linux_available(20 * gib) == 0
    assert resources._linux_workers(8) == 1


def test_linux_group_walk_stops_at_controller_root(monkeypatch):
    from pathlib import Path
    base = Path("/sys/fs/cgroup")
    monkeypatch.setattr(resources, "open", mock_open(read_data="0::/a/b\n"), raising=False)
    assert list(resources._linux_groups()) == [base / "a/b", base / "a", base]
    monkeypatch.setattr(resources, "open", mock_open(read_data="0::/../hidden\n"))
    assert list(resources._linux_groups()) == [base]
