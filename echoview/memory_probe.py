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


def allocator_kib():
    """Report glibc's in-use, free arena and mmap bytes separately from RSS."""
    class Mallinfo(ctypes.Structure):
        _fields_ = [(name, ctypes.c_size_t) for name in (
            'arena', 'ordblks', 'smblks', 'hblks', 'hblkhd', 'usmblks',
            'fsmblks', 'uordblks', 'fordblks', 'keepcost',
        )]

    try:
        info = ctypes.CDLL(None).mallinfo2
    except AttributeError:
        return 'allocator_stats=unavailable'
    info.argtypes = []
    info.restype = Mallinfo
    stats = info()
    return (f'allocator_in_use_kib={stats.uordblks // 1024} '
            f'allocator_free_kib={stats.fordblks // 1024} '
            f'allocator_mmap_kib={stats.hblkhd // 1024}')
