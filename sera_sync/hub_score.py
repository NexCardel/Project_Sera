"""
sera_sync/hub_score.py
----------------------
Lean Sync H1 (docs/Blueprint/sync-lean-blueprint.md, section 5): each PC's hub score, 0-100.

    score = hardware (40) + expected time on today (40) + condition now (20)

Hard rules: a low-tier PC scores 0 unless it is the only PC online; a laptop on battery scores at
most 10; a PC that reports pressure (memory near its limit, CPU ceiling hit) halves its score.

The score travels in the beacon as ``hs`` (with ``tier``). Nothing here elects a hub: that is H2.
No PySide6 imports. Every number comes in as an argument so the maths is testable; the sampling
helpers at the bottom read the machine (Windows only; elsewhere they return neutral values).
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from typing import Callable, Iterable, Optional

HARDWARE_MAX = 40
SCREENTIME_MAX = 40
CONDITION_MAX = 20

BATTERY_CAP = 10                 # a laptop on battery scores at most this
PRESSURE_FACTOR = 0.5            # a PC under pressure keeps this share of its score
FULL_DAY_HOURS = 8.0             # a weekday average of this many hours earns the full screen-time points
HISTORY_WEEKS = 4
RECOMPUTE_SECONDS = 600.0        # same cadence as the screen-time publish
TS = "%Y-%m-%d %H:%M:%S"

_TIER_POINTS = {"low": 6, "mid": 18, "high": 30}


# ---------------------------------------------------------------- the maths (pure)

def hardware_points(tier: str, cores: int, ram_gb: float) -> float:
    """0-40: tier up to 30, cores up to 5 (12 cores or more), RAM up to 5 (16 GB or more)."""
    base = _TIER_POINTS.get(tier, 0)
    return base + 5.0 * min(max(cores, 0), 12) / 12.0 + 5.0 * min(max(ram_gb, 0.0), 16.0) / 16.0


def _overlap_seconds(start: datetime, end: datetime, day: datetime) -> float:
    day_end = day + timedelta(days=1)
    lo, hi = max(start, day), min(end, day_end)
    return max(0.0, (hi - lo).total_seconds())


def expected_hours(sessions: Iterable[dict], now: datetime, weeks: int = HISTORY_WEEKS) -> float:
    """Average hours Sera was open on this weekday over the last ``weeks`` weeks.

    ``sessions``: rows like ``core.screentime.read_office`` gives (``started`` / ``closed`` as
    ``TS`` text, ``running``). A session with no end counts only while it is running (to ``now``).
    Weeks with no sessions count as 0 hours, so a PC that is rarely on scores low.
    """
    spans = []
    for s in sessions:
        try:
            t0 = datetime.strptime(s["started"], TS)
            if s.get("closed"):
                t1 = datetime.strptime(s["closed"], TS)
            elif s.get("running"):
                t1 = now
            else:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        if t1 > t0:
            spans.append((t0, t1))
    if weeks <= 0:
        return 0.0
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    total = 0.0
    for w in range(1, weeks + 1):
        day = today - timedelta(weeks=w)
        total += sum(_overlap_seconds(a, b, day) for a, b in spans)
    return total / weeks / 3600.0


def screentime_points(avg_hours: float) -> float:
    """0-40: linear up to FULL_DAY_HOURS."""
    return SCREENTIME_MAX * min(max(avg_hours, 0.0) / FULL_DAY_HOURS, 1.0)


def condition_points(free_ram_fraction: float, cpu_load_percent: float, on_mains: bool,
                     session_seconds: float) -> float:
    """0-20: free RAM up to 8 (half free or more), idle CPU up to 6 (80% load or more earns 0),
    mains power 4, a settled session 2 (a PC that has been running 1 hour or more)."""
    ram = 8.0 * min(max(free_ram_fraction, 0.0) / 0.5, 1.0)
    cpu = 6.0 * (1.0 - min(max(cpu_load_percent, 0.0) / 80.0, 1.0))
    mains = 4.0 if on_mains else 0.0
    settled = 2.0 * min(max(session_seconds, 0.0) / 3600.0, 1.0)
    return ram + cpu + mains + settled


def compute_score(*, tier: str, cores: int, ram_gb: float, avg_hours: float,
                  free_ram_fraction: float, cpu_load_percent: float, on_mains: bool,
                  session_seconds: float, pressure: bool = False, only_pc_online: bool = False) -> int:
    """The 0-100 hub score with the hard rules applied."""
    if tier == "low" and not only_pc_online:
        return 0
    score = (hardware_points(tier, cores, ram_gb) + screentime_points(avg_hours)
             + condition_points(free_ram_fraction, cpu_load_percent, on_mains, session_seconds))
    if not on_mains:
        score = min(score, BATTERY_CAP)
    if pressure:
        score *= PRESSURE_FACTOR
    return max(0, min(100, int(round(score))))


# ---------------------------------------------------------------- sampling the machine

class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


def free_ram_fraction() -> float:
    """Share of physical RAM that is free right now (0.5 if unknown)."""
    if sys.platform != "win32":
        return 0.5
    try:
        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(st)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)) and st.ullTotalPhys:
            return st.ullAvailPhys / st.ullTotalPhys
    except Exception:
        pass
    return 0.5


def on_mains() -> bool:
    """False only when Windows says the PC runs on battery (desktops and unknown count as mains)."""
    if sys.platform != "win32":
        return True
    try:
        st = _SYSTEM_POWER_STATUS()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
            return st.ACLineStatus != 0           # 0 = battery, 1 = mains, 255 = unknown
    except Exception:
        pass
    return True


class _CpuMeter:
    """System CPU load between two calls (GetSystemTimes)."""

    def __init__(self):
        self._last: Optional[tuple] = None

    @staticmethod
    def _times() -> Optional[tuple]:
        if sys.platform != "win32":
            return None
        try:
            class FT(ctypes.Structure):
                _fields_ = [("lo", ctypes.c_ulong), ("hi", ctypes.c_ulong)]
            idle, kern, user = FT(), FT(), FT()
            if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
                return None
            v = lambda f: (f.hi << 32) | f.lo
            return v(idle), v(kern) + v(user)         # kernel time includes idle time
        except Exception:
            return None

    def load_percent(self) -> float:
        now = self._times()
        last, self._last = self._last, now
        if now is None or last is None:
            return 0.0
        busy_total, idle = now[1] - last[1], now[0] - last[0]
        if busy_total <= 0:
            return 0.0
        return max(0.0, min(100.0, 100.0 * (busy_total - idle) / busy_total))


def process_memory_mb() -> float:
    """This process's working set in MB (0 if unknown)."""
    if sys.platform != "win32":
        return 0.0
    try:
        class PMC(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(pmc)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        h = k32.GetCurrentProcess()
        if ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(h), ctypes.byref(pmc), pmc.cb):
            return pmc.WorkingSetSize / (1024 * 1024)
    except Exception:
        pass
    return 0.0


# ---------------------------------------------------------------- the live score

class HubScorer:
    """Computes this PC's score at most every ``RECOMPUTE_SECONDS`` and when asked to (power or
    tier change, ``invalidate()``). ``score()`` and ``tier()`` are cheap and thread-safe: the beacon
    sender calls them every 10 s.

    ``sessions_fn()`` -> screen-time rows for THIS PC (see ``expected_hours``);
    ``only_pc_online_fn()`` -> True when no other PC is online (low tier may then host).
    """

    def __init__(self, sessions_fn: Optional[Callable[[], Iterable[dict]]] = None,
                 only_pc_online_fn: Optional[Callable[[], bool]] = None,
                 now_fn: Callable[[], datetime] = datetime.now,
                 clock: Callable[[], float] = time.monotonic):
        self._sessions_fn = sessions_fn
        self._only_pc_online_fn = only_pc_online_fn
        self._now_fn = now_fn
        self._clock = clock
        self._started = clock()
        self._lock = threading.Lock()
        self._cpu = _CpuMeter()
        self._value: Optional[int] = None
        self._at = 0.0
        self._mains = on_mains()

    def tier(self) -> str:
        try:
            from core import resource_governor
            return resource_governor.policy().tier
        except Exception:
            return "mid"

    def invalidate(self) -> None:
        with self._lock:
            self._at = 0.0

    def score(self) -> int:
        with self._lock:
            mains = on_mains()
            changed = mains != self._mains
            self._mains = mains
            if self._value is not None and not changed and self._clock() - self._at < RECOMPUTE_SECONDS:
                return self._value
        value = self._compute()
        with self._lock:
            self._value, self._at = value, self._clock()
        return value

    def _compute(self) -> int:
        tier, cores, ram_gb, limit_mb = "mid", os.cpu_count() or 2, 8.0, 1536
        try:
            from core import resource_governor
            pol = resource_governor.policy()
            tier, limit_mb = pol.tier, pol.memory_limit_mb
            specs = resource_governor.detect_specs()
            cores, ram_gb = specs.cores, specs.ram_gb
        except Exception:
            pass
        try:
            sessions = list(self._sessions_fn()) if self._sessions_fn else []
        except Exception:
            sessions = []
        now = self._now_fn()
        cpu = self._cpu.load_percent()
        used_mb = process_memory_mb()
        pressure = bool(limit_mb and used_mb >= 0.85 * limit_mb) or cpu >= 95.0
        try:
            only = bool(self._only_pc_online_fn()) if self._only_pc_online_fn else False
        except Exception:
            only = False
        return compute_score(
            tier=tier, cores=cores, ram_gb=ram_gb, avg_hours=expected_hours(sessions, now),
            free_ram_fraction=free_ram_fraction(), cpu_load_percent=cpu, on_mains=self._mains,
            session_seconds=self._clock() - self._started, pressure=pressure, only_pc_online=only)
