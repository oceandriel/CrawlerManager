"""系统与进程资源采样，仅用标准库（Windows ctypes / Linux procfs）。"""

import ctypes
import os
import shutil
import threading
import time
from ctypes import wintypes

IS_WINDOWS = os.name == "nt"


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _filetime_to_int(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


class SystemMonitor:
    """缓存上一次采样，用两次差值计算 CPU 占用。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._cpu_prev = self._read_cpu_times()
        self._proc_prev = {}
        self._started = time.time()

    # ---------- 系统级 ----------
    def _read_cpu_times(self):
        """返回 (忙碌时间, 总时间)，单位任意但需稳定。"""
        if IS_WINDOWS:
            idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
            if not ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
            ):
                return (0, 0)
            total = _filetime_to_int(kernel) + _filetime_to_int(user)
            return (total - _filetime_to_int(idle), total)
        try:
            with open("/proc/stat", "r", encoding="utf-8") as fh:
                parts = [int(x) for x in fh.readline().split()[1:]]
        except OSError:
            return (0, 0)
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        total = sum(parts)
        return (total - idle, total)

    def cpu_percent(self):
        with self._lock:
            busy, total = self._read_cpu_times()
            prev_busy, prev_total = self._cpu_prev
            self._cpu_prev = (busy, total)
        delta = total - prev_total
        if delta <= 0:
            return 0.0
        return round(max(0.0, min(100.0, (busy - prev_busy) / delta * 100)), 1)

    def memory(self):
        if IS_WINDOWS:
            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return {"total": 0, "used": 0, "percent": 0.0}
            total = stat.ullTotalPhys
            used = total - stat.ullAvailPhys
            return {"total": total, "used": used, "percent": round(used / total * 100, 1) if total else 0.0}
        try:
            info = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    key, _, rest = line.partition(":")
                    info[key] = int(rest.strip().split()[0]) * 1024
            total = info.get("MemTotal", 0)
            available = info.get("MemAvailable", info.get("MemFree", 0))
            used = total - available
            return {"total": total, "used": used, "percent": round(used / total * 100, 1) if total else 0.0}
        except (OSError, ValueError):
            return {"total": 0, "used": 0, "percent": 0.0}

    def disk(self, path=None):
        try:
            usage = shutil.disk_usage(path or os.getcwd())
        except OSError:
            return {"total": 0, "used": 0, "percent": 0.0}
        return {
            "total": usage.total,
            "used": usage.used,
            "percent": round(usage.used / usage.total * 100, 1) if usage.total else 0.0,
        }

    def system(self, disk_path=None):
        load = None
        if hasattr(os, "getloadavg"):
            try:
                load = [round(x, 2) for x in os.getloadavg()]
            except OSError:
                load = None
        return {
            "cpu": self.cpu_percent(),
            "memory": self.memory(),
            "disk": self.disk(disk_path),
            "load": load,
            "uptime": int(time.time() - self._started),
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    # ---------- 进程级 ----------
    def process(self, pid):
        if not pid:
            return {"cpu": None, "rss_mb": None}
        try:
            if IS_WINDOWS:
                result = self._process_windows(pid)
            else:
                result = self._process_linux(pid)
        except Exception:
            result = {"cpu": None, "rss_mb": None}
        if result["rss_mb"] is None:
            self._proc_prev.pop(pid, None)
        return result

    def _process_linux(self, pid):
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as fh:
            data = fh.read()
        rest = data.rsplit(")", 1)[1].split()
        ticks = int(rest[11]) + int(rest[12])
        rss_pages = int(rest[21])
        clk = os.sysconf("SC_CLK_TCK")
        page = os.sysconf("SC_PAGE_SIZE")
        now = time.time()
        prev = self._proc_prev.get(pid)
        self._proc_prev[pid] = (ticks, now)
        cpu = None
        if prev and now > prev[1]:
            cpu = round(max(0.0, (ticks - prev[0]) / clk / (now - prev[1]) * 100), 1)
        return {"cpu": cpu, "rss_mb": round(rss_pages * page / 1048576, 1)}

    def _process_windows(self, pid):
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        handle = kernel32.OpenProcess(0x0400 | 0x0010, False, pid)
        if not handle:
            return {"cpu": None, "rss_mb": None}
        try:
            created, exited = _FILETIME(), _FILETIME()
            kern, user = _FILETIME(), _FILETIME()
            cpu = None
            if kernel32.GetProcessTimes(
                handle,
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kern),
                ctypes.byref(user),
            ):
                total = _filetime_to_int(kern) + _filetime_to_int(user)
                now = time.time()
                prev = self._proc_prev.get(pid)
                self._proc_prev[pid] = (total, now)
                if prev and now > prev[1]:
                    cpu = round(max(0.0, (total - prev[0]) / 1e7 / (now - prev[1]) * 100), 1)
            counters = _PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            rss = None
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                rss = round(counters.WorkingSetSize / 1048576, 1)
            return {"cpu": cpu, "rss_mb": rss}
        finally:
            kernel32.CloseHandle(handle)
