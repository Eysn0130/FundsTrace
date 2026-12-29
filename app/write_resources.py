"""Local capacity estimates for an outer DuckDB write. Never adjust OS settings."""
import ctypes
import os
import sys
import time


class _MemoryStatus(ctypes.Structure):
    # Win32 MEMORYSTATUSEX (DWORD followed by DWORD, then seven DWORDLONGs).
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                ("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                ("commit_limit", ctypes.c_uint64), ("commit_available", ctypes.c_uint64),
                ("virtual", ctypes.c_uint64), ("virtual_available", ctypes.c_uint64),
                ("extended", ctypes.c_uint64)]


def _mac_available():
    system = ctypes.CDLL(None)
    task = ctypes.c_uint32.in_dll(system, "mach_task_self_")
    host = system.mach_host_self()
    try:
        # HOST_VM_INFO, vm_statistics_data_t. Free already includes speculative pages.
        pages = (ctypes.c_uint32 * 15)()
        count = ctypes.c_uint32(len(pages))
        if system.host_statistics(host, 2, pages, ctypes.byref(count)) == 0 and count.value >= 3:
            return (pages[0] + pages[2]) * os.sysconf("SC_PAGE_SIZE")  # free + inactive
    finally:
        system.mach_port_deallocate(task, host)


def _linux_groups():
    """Visible cgroup v2 limits, including enclosing slices and a namespace root."""
    from pathlib import Path
    base = Path("/sys/fs/cgroup")
    try:
        with open("/proc/self/cgroup", encoding="utf-8") as membership:
            for line in membership:
                if line.startswith("0::/"):
                    relative = Path(line[4:].rstrip("\n"))
                    if relative.is_absolute() or ".." in relative.parts:
                        break
                    group = base / relative
                    while group != base:
                        yield group
                        group = group.parent
                    break
    except (OSError, ValueError):
        pass
    yield base


def _linux_limits():
    for group in _linux_groups():
        try:
            limit = (group / "memory.max").read_text(encoding="ascii").strip()
            if limit != "max":
                yield group, max(0, int(limit))
        except (OSError, ValueError):
            continue


def memory_capacity(physical):
    """Stable ceiling for model residency, independent of transient page cache."""
    if sys.platform == "linux":
        for _, limit in _linux_limits():
            physical = limit if physical is None else min(limit, physical)
    return physical


def _linux_available(physical):
    # A parent's charge includes the other containers in that slice. Treat
    # page cache as occupied rather than promising it to an active reread.
    for group, limit in _linux_limits():
        try:
            used = int((group / "memory.current").read_text(encoding="ascii"))
            physical = min(physical, max(0, limit - used))
        except (OSError, ValueError):
            continue
    return physical


def _linux_workers(allowed):
    for group in _linux_groups():
        try:
            quota, period = (group / "cpu.max").read_text(encoding="ascii").split()
            if quota != "max" and int(period) > 0:
                allowed = min(allowed, max(1, int(quota) // int(period)))
        except (OSError, ValueError):
            continue
    return allowed


def cpu_capacity():
    """A stable upper bound, unaffected by other work at model startup."""
    total = os.cpu_count() or 1
    if sys.platform != "linux":
        return total
    try:
        total = min(total, max(1, len(os.sched_getaffinity(0))))
    except (AttributeError, OSError, ValueError):
        pass
    return _linux_workers(total)


def available_bytes() -> int | None:
    """Estimated physical memory available now. A smaller commit limit wins."""
    try:
        if sys.platform == "win32":
            status = _MemoryStatus()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return min(status.available, status.commit_available)
        elif sys.platform == "darwin":
            return _mac_available()
        elif sys.platform == "linux":
            with open("/proc/meminfo", encoding="ascii") as info:
                for line in info:
                    if line.startswith("MemAvailable:"):
                        _, value, unit = line.split()
                        if unit == "kB":
                            return _linux_available(max(0, int(value)) * 1024)
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError):
        pass
    return None


def _windows_idle(kernel):
    process, system = ctypes.c_size_t(), ctypes.c_size_t()
    # The current process pseudo-handle is (HANDLE)-1.
    if not kernel.GetProcessAffinityMask(ctypes.c_void_p(-1), ctypes.byref(process), ctypes.byref(system)):
        return 1
    cpus = process.value.bit_count()
    if cpus <= 1:
        return 1

    def ticks():
        idle, privileged, user = ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64()
        if not kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(privileged), ctypes.byref(user)):
            raise OSError("GetSystemTimes failed")
        return idle.value, privileged.value + user.value  # kernel time includes idle

    idle, total = ticks()
    time.sleep(0.02)  # span a scheduler tick, once per eligible outer write
    next_idle, next_total = ticks()
    elapsed = next_total - total
    if elapsed <= 0 or not 0 <= next_idle - idle <= elapsed:
        return 1
    return max(1, cpus * (next_idle - idle) // elapsed)


def idle_cpus() -> int:
    """Estimate idle logical CPUs within this process's affinity, at least one."""
    try:
        if sys.platform == "win32":
            return _windows_idle(ctypes.windll.kernel32)
        total = os.cpu_count() or 1
        allowed = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else total
        load = os.getloadavg()[0]
        idle = max(1, int(allowed * (1 - max(0, load) / total)))
        return _linux_workers(idle) if sys.platform == "linux" else idle
    except (AttributeError, OSError, ValueError, OverflowError, ctypes.ArgumentError):
        return 1
