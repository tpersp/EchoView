"""On-demand diagnostic for unused allocator pages on Linux."""
import ctypes
import time
from pathlib import Path


def resident_kib():
    for line in Path('/proc/self/status').read_text().splitlines():
        if line.startswith('VmRSS:'):
            return int(line.split()[1])
    raise ValueError('VmRSS unavailable')


def measure():
    trim = ctypes.CDLL(None).malloc_trim
    trim.argtypes = [ctypes.c_size_t]
    trim.restype = ctypes.c_int
    before = resident_kib()
    started = time.monotonic()
    trim(0)
    elapsed = (time.monotonic() - started) * 1000
    return before, resident_kib(), elapsed
