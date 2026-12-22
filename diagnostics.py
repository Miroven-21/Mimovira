"""Bounded, local-only timing metrics. All calls use the bridge lock.

Arrival gaps are not packet loss: ARKit timecodes aren't guaranteed UDP sequence IDs.
VTS acknowledgement time excludes rendering and phone camera latency.
"""

import math
import sys
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass(frozen=True)
class Health:
    frame_age_ms: float | None = None
    ack_ms: float | None = None
    ack_p95_ms: float | None = None
    jitter_ms: float | None = None
    gaps: int = 0
    longest_gap_ms: float = 0.0
    missed_slots: int = 0
    reconnects: int = 0
    scan_ms: float | None = None
    send_interval_p95_ms: float | None = None
    send_interval_max_ms: float | None = None


class Diagnostics:
    def __init__(self):
        self.acks = deque(maxlen=120)
        self.send_intervals = deque(maxlen=120)
        self.last_send_start = None
        self.frame_age_ms = None
        self.last_arrival = self.last_interval = None
        self.jitter_ms = None
        self.gaps = self.missed_slots = self.reconnects = 0
        self.longest_gap_ms = 0.0
        self.scan_ms = None
        self.last_ack = None
        self.transmitted = self.capacity_skips = 0
        self.samples = None

    def take_samples(self):
        old = self.samples
        self.samples = tuple(deque(maxlen=256) for _ in range(4))
        return old or ((), (), (), ())

    def source_changed(self):
        self.last_arrival = self.last_interval = self.jitter_ms = None
        self.frame_age_ms = None

    def arrival(self, now):
        if self.last_arrival is not None:
            gap = max(0.0, now - self.last_arrival)
            if self.samples:
                self.samples[3].append(gap * 1000)
            if gap >= 0.1:
                self.gaps += 1
                self.longest_gap_ms = max(self.longest_gap_ms, gap * 1000)
                self.last_interval = None
                self.jitter_ms = None
            else:
                if self.last_interval is not None:
                    delta = abs(gap - self.last_interval) * 1000
                    self.jitter_ms = (
                        delta
                        if self.jitter_ms is None
                        else self.jitter_ms + (delta - self.jitter_ms) / 16
                    )
                self.last_interval = gap
        self.last_arrival = now

    def sent_frame(self, start, received):
        self.frame_age_ms = None if received is None else max(0.0, (start - received) * 1000)
        if self.last_send_start is not None and 0 <= start - self.last_send_start <= 1:
            self.send_intervals.append((start - self.last_send_start) * 1000)
        else:
            self.send_intervals.clear()
        self.transmitted += 1
        if self.samples:
            if self.last_send_start is not None:
                self.samples[0].append((start - self.last_send_start) * 1000)
            if self.frame_age_ms is not None:
                self.samples[2].append(self.frame_age_ms)
        self.last_send_start = start

    def acknowledged(self, start, end):
        self.acks.append(max(0.0, (end - start) * 1000))
        if self.samples:
            self.samples[1].append(self.acks[-1])
        self.last_ack = end

    def injected(self, start, end, received):
        self.sent_frame(start, received)
        self.acknowledged(start, end)

    def idle(self):
        self.last_send_start = None
        self.send_intervals.clear()

    def disconnected(self):
        self.idle()
        self.acks.clear()
        self.last_ack = self.frame_age_ms = self.scan_ms = None

    def view(self, now, connected, live):
        fresh = connected and self.last_ack is not None and now - self.last_ack <= 2
        ordered = sorted(self.acks) if fresh else []
        intervals = sorted(self.send_intervals) if fresh else []
        return Health(
            self.frame_age_ms if fresh and live else None,
            self.acks[-1] if ordered else None,
            ordered[math.ceil(0.95 * len(ordered)) - 1] if ordered else None,
            self.jitter_ms if live else None,
            self.gaps,
            self.longest_gap_ms,
            self.missed_slots,
            self.reconnects,
            self.scan_ms if connected else None,
            intervals[math.ceil(0.95 * len(intervals)) - 1] if intervals else None,
            intervals[-1] if intervals else None,
        )


def advance_deadline(deadline, now, fps):
    """Skip missed slots, never burst multiple stale frames to catch up."""
    period = 1 / fps
    next_slot = deadline + period
    if now <= next_slot:
        return next_slot, 0
    missed = math.floor((now - next_slot) / period) + 1
    return next_slot + missed * period, missed


def pace_frame(deadline, now, fps, started=None):
    """Maintain a steady cadence, but rebase after an overrun instead of waiting
    another full slot. Live injection capacity is separately bounded.
    """
    period = 1 / fps
    next_slot = deadline + period
    if started is not None:
        # A late wake-up must not cause a short, jittery catch-up interval.
        next_slot = max(next_slot, started + period * 0.9)
    if now <= next_slot:
        return next_slot, 0
    missed = math.floor((now - next_slot) / period) + 1
    return now, missed


@contextmanager
def precise_windows_timer():
    """Request 1 ms process timer resolution only while tracking, never busy-spin."""
    winmm = None
    if sys.platform == "win32":
        try:
            import ctypes

            candidate = ctypes.WinDLL("winmm")
            if candidate.timeBeginPeriod(1) == 0:
                winmm = candidate
        except (OSError, AttributeError):
            pass
    try:
        yield
    finally:
        if winmm is not None:
            winmm.timeEndPeriod(1)
