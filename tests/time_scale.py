"""Shared time scale for the time limits of tests (CORE-2201-FLAKES).

A limit that says "this call is cheap" or "the hook answers within N seconds" measures the machine as much as the code: starting a process is
6-7 times slower on a loaded macOS than on the Linux station. `scale()` measures the machine once (the cost of starting an interpreter, against a
reference) and returns a factor from 1.0 to 3.0; `scaled(seconds)` multiplies a base limit by it. The base values stay as they were written for a
fast machine, so on one the limits do not change.

`SKILLSYNC_TEST_TIME_SCALE` overrides the measurement (a number; outside 1-3 or not a number it is ignored and the machine is measured).
Use it for limits of tests only; the production deadline of a hook has its own variable (`SKILLSYNC_HOOK_BUDGET_SCALE`, read by check-closure.py).
"""
import math
import os
import subprocess
import sys
import time

REFERENCE = 0.05   # seconds to start `python -c pass` on a fast, idle machine (Linux station: about 0.02)
LOW, HIGH = 1.0, 3.0
ENV = 'SKILLSYNC_TEST_TIME_SCALE'
_cached = None


def _measure():
    """Median of three starts of an empty interpreter, as a multiple of REFERENCE, within LOW..HIGH. A failed start counts as the slowest."""
    times = []
    for _ in range(3):
        started = time.perf_counter()
        try:
            subprocess.run([sys.executable, '-I', '-c', 'pass'], check=True, capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return HIGH
        times.append(time.perf_counter() - started)
    return min(HIGH, max(LOW, sorted(times)[1] / REFERENCE))


def scale():
    global _cached
    raw = os.environ.get(ENV, '').strip()
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = math.nan
        if LOW <= value <= HIGH:
            return value
    if _cached is None:
        _cached = _measure()
    return _cached


def scaled(seconds):
    """The limit `seconds` (written for a fast machine) for this machine."""
    return seconds * scale()


def hook_budget_scale():
    """The value for `SKILLSYNC_HOOK_BUDGET_SCALE` that matches this machine: `scale()` rounded up (1-5, the range that check-closure.py accepts)."""
    return str(min(5, max(1, math.ceil(scale()))))
