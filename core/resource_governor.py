"""
resource_governor.py
--------------------
Keeps Sera from making a weak PC unresponsive. Three parts:

  1. Sort the PC into a tier (low / mid / high) from its logical cores and installed RAM.
  2. Lower Sera's claim on the PC instead of capping it, so it still uses CPU nobody else wants:
       * the main (UI) process runs below normal priority on a low-tier PC
       * worker processes (capture worker, SDIS miner) run below normal / idle priority, in
         Windows "Efficiency mode" (EcoQoS), with low I/O priority and low memory priority
       * the sync timer runs less often on weaker PCs
  3. A safety net set far above normal use: a per-process memory limit (a leak ends in a
     crash and a restart, not a PC that swaps to a standstill) and, on low / mid tiers, a CPU
     ceiling for Sera as a whole, so a runaway loop can never take the whole machine.

The safety net is a Windows job object. Children of Sera leave it silently (a browser Sera opens,
the update agent, explorer), except the workers, which `adopt()` puts in on purpose.

SERA_PERF_TIER=low|mid|high overrides the detected tier (for testing on a strong PC).
Every Windows call is best effort: a failure is logged once and Sera runs as before.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any, Dict, Optional

# ---- priority classes ---------------------------------------------------------------------------

IDLE = 0x00000040
BELOW_NORMAL = 0x00004000
NORMAL = 0x00000020

# ---- policy per tier ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Policy:
    tier: str
    main_priority: int                 # the UI process, once any startup boost is over
    worker_priority: int               # the capture worker
    miner_priority: int                # the SDIS miner (a long batch job)
    cpu_cap_percent: Optional[int]     # ceiling for Sera's job as a whole, % of all cores; None = none
    memory_limit_mb: int               # per process; ~4x the main process's normal peak (~270 MB)
    sync_interval_factor: float        # multiplies sync_engine.SYNC_INTERVAL_SECONDS


POLICIES: Dict[str, Policy] = {
    "low": Policy("low", BELOW_NORMAL, BELOW_NORMAL, IDLE, 50, 1024, 2.0),
    "mid": Policy("mid", NORMAL, BELOW_NORMAL, IDLE, 70, 1536, 1.5),
    "high": Policy("high", NORMAL, BELOW_NORMAL, BELOW_NORMAL, None, 2048, 1.0),
}

TIER_ENV = "SERA_PERF_TIER"


@dataclass(frozen=True)
class Specs:
    cores: int
    ram_gb: float


def classify(specs: Specs) -> str:
    """low: 2 cores or fewer, or ~4 GB RAM or less. mid: 4 cores or fewer, or ~8 GB or less."""
    if specs.cores <= 2 or specs.ram_gb < 5.0:
        return "low"
    if specs.cores <= 4 or specs.ram_gb < 9.0:
        return "mid"
    return "high"


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def detect_specs() -> Specs:
    cores = os.cpu_count() or 2
    ram_gb = 8.0
    if sys.platform == "win32":
        try:
            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(st)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                ram_gb = st.ullTotalPhys / (1024 ** 3)
        except Exception:
            pass
    return Specs(cores, ram_gb)


_policy: Optional[Policy] = None
_specs: Optional[Specs] = None


def policy() -> Policy:
    """This PC's policy (detected once)."""
    global _policy, _specs
    if _policy is None:
        _specs = detect_specs()
        forced = os.environ.get(TIER_ENV, "").strip().lower()
        _policy = POLICIES[forced if forced in POLICIES else classify(_specs)]
    return _policy


def sync_interval(base: float) -> float:
    return base * policy().sync_interval_factor


# ---- Windows plumbing ---------------------------------------------------------------------------

_JobObjectExtendedLimitInformation = 9
_JobObjectCpuRateControlInformation = 15
_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
_JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
_JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK = 0x00001000
_CPU_RATE_CONTROL_ENABLE = 0x1
_CPU_RATE_CONTROL_HARD_CAP = 0x4

_ProcessMemoryPriority = 0
_ProcessPowerThrottling = 4
_PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
_PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
_PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION = 0x4
MEMORY_PRIORITY_LOW = 2
MEMORY_PRIORITY_BELOW_NORMAL = 4
_NT_ProcessIoPriority = 33
_IO_PRIORITY_LOW = 1
_THREAD_PRIORITY_HIGHEST = 2


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount",
                                                    "OtherOperationCount", "ReadTransferCount",
                                                    "WriteTransferCount", "OtherTransferCount")]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class _JOBOBJECT_CPU_RATE_CONTROL_INFORMATION(ctypes.Structure):
    _fields_ = [("ControlFlags", wintypes.DWORD), ("CpuRate", wintypes.DWORD)]


class _PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


class _MEMORY_PRIORITY_INFORMATION(ctypes.Structure):
    _fields_ = [("MemoryPriority", wintypes.ULONG)]


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.GetCurrentThread.restype = wintypes.HANDLE
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
    k.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    return k


_job = None                 # kept for the life of the process: adopt() assigns workers to it
_lock = threading.Lock()
_warned: set = set()


def _log(msg: str) -> None:
    """Console, plus logs/memory.log (the installed app has no console)."""
    try:
        from core import memlog
        memlog.mark(f"governor: {msg}")
    except Exception:
        print(f"[Governor] {msg}")


def _warn_once(key: str, msg: str) -> None:
    if key not in _warned:
        _warned.add(key)
        _log(msg)


def _set_priority(handle, priority_class: int) -> bool:
    try:
        return bool(_k32().SetPriorityClass(handle, priority_class))
    except Exception:
        return False


def _set_efficiency_mode(handle) -> bool:
    """EcoQoS: Windows runs the process at an efficient clock / on efficiency cores, and its
    timer-resolution requests no longer speed up the whole system's timer."""
    try:
        mask = _PROCESS_POWER_THROTTLING_EXECUTION_SPEED | _PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION
        st = _PROCESS_POWER_THROTTLING_STATE(_PROCESS_POWER_THROTTLING_CURRENT_VERSION, mask, mask)
        return bool(_k32().SetProcessInformation(handle, _ProcessPowerThrottling, ctypes.byref(st), ctypes.sizeof(st)))
    except Exception:
        return False


def _set_memory_priority(handle, level: int) -> bool:
    """Lower memory priority: Windows trims this process's pages before the user's apps' pages."""
    try:
        info = _MEMORY_PRIORITY_INFORMATION(level)
        return bool(_k32().SetProcessInformation(handle, _ProcessMemoryPriority, ctypes.byref(info), ctypes.sizeof(info)))
    except Exception:
        return False


def _set_io_priority_low(handle) -> bool:
    try:
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtSetInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG]
        value = wintypes.ULONG(_IO_PRIORITY_LOW)
        return ntdll.NtSetInformationProcess(handle, _NT_ProcessIoPriority, ctypes.byref(value), ctypes.sizeof(value)) == 0
    except Exception:
        return False


def _create_job(pol: Policy):
    k = _k32()
    job = k.CreateJobObjectW(None, None)
    if not job:
        return None
    ext = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    # Silent breakaway: whatever Sera launches (a browser, explorer, the update agent) is not
    # held to Sera's limits. The workers are put in on purpose by adopt().
    ext.BasicLimitInformation.LimitFlags = (_JOB_OBJECT_LIMIT_PROCESS_MEMORY | _JOB_OBJECT_LIMIT_BREAKAWAY_OK
                                            | _JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK)
    ext.ProcessMemoryLimit = pol.memory_limit_mb * 1024 * 1024
    if not k.SetInformationJobObject(job, _JobObjectExtendedLimitInformation, ctypes.byref(ext), ctypes.sizeof(ext)):
        _warn_once("job-mem", f"memory safety net not set (error {ctypes.get_last_error()})")
    if pol.cpu_cap_percent:
        cpu = _JOBOBJECT_CPU_RATE_CONTROL_INFORMATION(_CPU_RATE_CONTROL_ENABLE | _CPU_RATE_CONTROL_HARD_CAP,
                                                      pol.cpu_cap_percent * 100)
        if not k.SetInformationJobObject(job, _JobObjectCpuRateControlInformation, ctypes.byref(cpu), ctypes.sizeof(cpu)):
            _warn_once("job-cpu", f"CPU ceiling not set (error {ctypes.get_last_error()})")
    return job


# ---- public -------------------------------------------------------------------------------------

def apply_main(boosting: bool = False) -> Policy:
    """Call once at start-up in the main (UI) process. With boosting=True the start-up boost owns
    the priority for now; settle_priority() is then called when the boost ends."""
    global _job
    pol = policy()
    specs = _specs or detect_specs()
    if sys.platform != "win32":
        return pol
    with _lock:
        if _job is None:
            try:
                job = _create_job(pol)
                if job and _k32().AssignProcessToJobObject(job, _k32().GetCurrentProcess()):
                    _job = job
                elif job:
                    _warn_once("job-assign", f"safety net not applied (error {ctypes.get_last_error()})")
            except Exception as exc:
                _warn_once("job", f"safety net not applied: {exc}")
    if not boosting:
        settle_priority()
    cap = f"{pol.cpu_cap_percent}%" if pol.cpu_cap_percent else "none"
    _log(f"tier={pol.tier} cores={specs.cores} ram={specs.ram_gb:.1f}GB cpu-ceiling={cap} "
         f"mem-limit={pol.memory_limit_mb}MB sync-x{pol.sync_interval_factor:g} job={'on' if _job else 'off'}")
    return pol


def settle_priority() -> bool:
    """The main process's normal priority for this tier (after any start-up boost)."""
    if sys.platform != "win32":
        return False
    return _set_priority(_k32().GetCurrentProcess(), policy().main_priority)


def adopt(proc: Any, role: str) -> None:
    """Put a worker child (a subprocess.Popen) in Sera's job and lower its claim on the PC.
    role: "worker" (capture worker) or "miner" (SDIS miner)."""
    if sys.platform != "win32":
        return
    handle = getattr(proc, "_handle", None)
    if not handle:
        return
    handle = wintypes.HANDLE(int(handle))
    pol = policy()
    try:
        if _job is not None and not _k32().AssignProcessToJobObject(_job, handle):
            _warn_once(f"adopt-{role}", f"{role} not put in the job (error {ctypes.get_last_error()})")
    except Exception:
        pass
    _set_priority(handle, pol.miner_priority if role == "miner" else pol.worker_priority)
    _set_efficiency_mode(handle)
    _set_io_priority_low(handle)
    _set_memory_priority(handle, MEMORY_PRIORITY_LOW if role == "miner" else MEMORY_PRIORITY_BELOW_NORMAL)


def raise_current_thread() -> bool:
    """For a liveness thread (heartbeat, supervisor) in a lowered process: run it at the
    process's highest thread priority, so a busy PC cannot starve it into a false 'worker hung'."""
    if sys.platform != "win32":
        return False
    try:
        k = _k32()
        return bool(k.SetThreadPriority(k.GetCurrentThread(), _THREAD_PRIORITY_HIGHEST))
    except Exception:
        return False
