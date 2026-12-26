"""Measure only the visible reasoning boundaries observed on a model stream."""
import time


class ReasoningTiming:
    def __init__(self):
        self._active_index = None
        self._block_started_ns = None
        self._block_total_ns = 0
        self._completed_blocks = set()
        self._invalid_blocks = False
        self._first_delta_ns = None
        self._last_delta_ns = None

    def block_started(self, index):
        if self._active_index is not None or index in self._completed_blocks:
            self._invalid_blocks = True
            return
        self._active_index = index
        self._block_started_ns = time.monotonic_ns()

    def block_finished(self, index):
        if self._active_index != index or self._block_started_ns is None:
            self._invalid_blocks = True
            return
        self._block_total_ns += time.monotonic_ns() - self._block_started_ns
        self._completed_blocks.add(index)
        self._active_index = None
        self._block_started_ns = None

    def visible_delta(self):
        now = time.monotonic_ns()
        if self._first_delta_ns is None:
            self._first_delta_ns = now
        else:
            self._last_delta_ns = now

    def metadata(self):
        if self._invalid_blocks or self._active_index is not None:
            return {}
        if self._completed_blocks:
            return {'duration_ms': self._block_total_ns // 1_000_000, 'duration_source': 'observed_blocks'}
        if self._last_delta_ns is not None:
            return {'duration_ms': (self._last_delta_ns - self._first_delta_ns) // 1_000_000,
                    'duration_source': 'observed_deltas'}
        return {}
