"""All recording streams use one monotonic time base in nanoseconds."""

from time import perf_counter_ns as clock

NS = 1_000_000_000

__all__ = ["NS", "clock"]
