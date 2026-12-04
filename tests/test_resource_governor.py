"""core/resource_governor.py: PC tiers, policies, and the Windows calls on real processes."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from core import resource_governor as rg
from core.resource_governor import Specs

REPO = Path(__file__).resolve().parents[1]
win_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects / priorities")


@pytest.mark.parametrize("cores,ram,tier", [
    (2, 16.0, "low"), (8, 4.0, "low"), (4, 3.9, "low"),
    (4, 16.0, "mid"), (8, 8.0, "mid"), (6, 7.8, "mid"),
    (8, 16.0, "high"), (16, 32.0, "high"),
])
def test_classify(cores, ram, tier):
    assert rg.classify(Specs(cores, ram)) == tier


def test_weaker_tiers_are_never_looser():
    low, mid, high = rg.POLICIES["low"], rg.POLICIES["mid"], rg.POLICIES["high"]
    assert low.sync_interval_factor >= mid.sync_interval_factor >= high.sync_interval_factor == 1.0
    assert low.memory_limit_mb <= mid.memory_limit_mb <= high.memory_limit_mb
    assert low.cpu_cap_percent <= mid.cpu_cap_percent and high.cpu_cap_percent is None
    for p in rg.POLICIES.values():
        assert p.memory_limit_mb >= 1024           # a safety net, far above the ~270 MB normal peak


def test_env_override_and_sync_interval(monkeypatch):
    monkeypatch.setattr(rg, "_policy", None)
    monkeypatch.setenv(rg.TIER_ENV, "low")
    assert rg.policy().tier == "low"
    assert rg.sync_interval(20.0) == 40.0
    monkeypatch.setattr(rg, "_policy", None)
    monkeypatch.setenv(rg.TIER_ENV, "bogus")         # ignored: the detected tier is used
    assert rg.policy() is rg.POLICIES[rg.classify(rg.detect_specs())]
    monkeypatch.setattr(rg, "_policy", None)


def test_detect_specs_is_sane():
    s = rg.detect_specs()
    assert s.cores >= 1 and s.ram_gb > 0.5


_CHILD = r"""
import ctypes, json, subprocess, sys
from ctypes import wintypes
sys.path.insert(0, sys.argv[1])
from core import memlog
memlog.mark = lambda stage: None                   # keep the real logs/memory.log clean
from core import resource_governor as rg
pol = rg.apply_main()
k = ctypes.WinDLL("kernel32")
k.GetCurrentProcess.restype = wintypes.HANDLE
k.GetPriorityClass.argtypes = [wintypes.HANDLE]
in_job = wintypes.BOOL()
k.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
k.IsProcessInJob(k.GetCurrentProcess(), rg._job, ctypes.byref(in_job))

# a worker is adopted into the job and lowered
w = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
rg.adopt(w, "miner")
w_in_job = wintypes.BOOL()
k.IsProcessInJob(wintypes.HANDLE(int(w._handle)), rg._job, ctypes.byref(w_in_job))
w_prio = k.GetPriorityClass(wintypes.HANDLE(int(w._handle)))
w.kill()

# anything else Sera starts leaves the job silently
o = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
o_in_job = wintypes.BOOL()
k.IsProcessInJob(wintypes.HANDLE(int(o._handle)), rg._job, ctypes.byref(o_in_job))
o.kill()

# the memory safety net: an allocation past the limit fails instead of swapping the PC
try:
    blob = bytearray((pol.memory_limit_mb + 64) * 1024 * 1024)
    over = "allocated"
except MemoryError:
    over = "MemoryError"
print(json.dumps({"tier": pol.tier, "priority": k.GetPriorityClass(k.GetCurrentProcess()),
                  "in_job": bool(in_job), "worker_in_job": bool(w_in_job), "worker_priority": w_prio,
                  "other_in_job": bool(o_in_job), "over_limit": over}))
"""


@win_only
@pytest.mark.parametrize("tier", ["low", "high"])
def test_real_process_gets_policy(tier):
    env = dict(os.environ, **{rg.TIER_ENV: tier})
    out = subprocess.run([sys.executable, "-c", _CHILD, str(REPO)], capture_output=True, text=True,
                         env=env, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    pol = rg.POLICIES[tier]
    assert got["tier"] == tier
    assert got["in_job"] is True
    assert got["priority"] == pol.main_priority
    assert got["worker_in_job"] is True
    assert got["worker_priority"] == pol.miner_priority
    assert got["other_in_job"] is False
    assert got["over_limit"] == "MemoryError"


@win_only
def test_raise_current_thread():
    assert rg.raise_current_thread() is True
