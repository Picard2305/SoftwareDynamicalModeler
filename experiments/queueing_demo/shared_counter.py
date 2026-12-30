"""Windows QPC readings in native integer ticks."""

import ctypes
import os


class WindowsCounter:
    def __init__(self, domain_id):
        if os.name != "nt":
            raise RuntimeError("shared QPC timing requires Windows")
        if not isinstance(domain_id, str) or not domain_id:
            raise ValueError("a shared counter session ID is required")
        self.domain_id = domain_id
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._counter = kernel.QueryPerformanceCounter
        self._frequency = kernel.QueryPerformanceFrequency
        for function in (self._counter, self._frequency):
            function.argtypes = [ctypes.POINTER(ctypes.c_longlong)]
            function.restype = ctypes.c_int
        self.frequency_hz = self._read(self._frequency)
        if self.frequency_hz <= 0:
            raise RuntimeError("invalid QPC frequency")

    @staticmethod
    def _read(function):
        value = ctypes.c_longlong()
        if not function(ctypes.byref(value)):
            raise OSError(ctypes.get_last_error(), "QPC operation failed")
        return value.value

    def read(self):
        return self._read(self._counter)


def compare_counter_bounds(first, second):
    """Treat readings within one QPC tick across threads as unordered."""
    for bounds in (first, second):
        if (not isinstance(bounds, (list, tuple)) or len(bounds) != 2
                or any(type(v) is not int or v < 0 for v in bounds) or bounds[0] > bounds[1]):
            raise ValueError("counter bounds must be ordered nonnegative integers")
    if first[1] + 1 < second[0]:
        return "before"
    if second[1] + 1 < first[0]:
        return "after"
    return "overlap"
