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
                            return max(0, int(value)) * 1024
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError):
        pass
    return None


def total_bytes() -> int | None:
    """Physical memory of this computer, None where it cannot be read."""
    try:
        if sys.platform == "win32":
            status = _MemoryStatus()
            status.length = ctypes.sizeof(status)
            return status.total if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError):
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
        return max(1, int(allowed * (1 - max(0, load) / total)))
    except (AttributeError, OSError, ValueError, OverflowError, ctypes.ArgumentError):
        return 1
