"""Local performance samples. Never serialize settings, frames, logs or identifiers."""

import math
import sys
import time
from collections import deque


def working_set():
    if sys.platform != "win32":
        return None
    import ctypes as c
    from ctypes import wintypes as w

    class Counters(c.Structure):
        _fields_ = [
            ("cb", w.DWORD),
            ("faults", w.DWORD),
            ("peak", c.c_size_t),
            ("resident", c.c_size_t),
            ("other", c.c_size_t * 6),
        ]

    try:
        kernel = c.WinDLL("kernel32")
        process = kernel.GetCurrentProcess
        process.restype = w.HANDLE
        read = kernel.K32GetProcessMemoryInfo
        read.argtypes = [w.HANDLE, c.POINTER(Counters), w.DWORD]
        info = Counters()
        info.cb = c.sizeof(info)
        if read(process(), c.byref(info), info.cb):
            return round(info.resident / 1048576, 1)
    except (OSError, AttributeError):
        pass
    return None


def p95(seq):
    return round(sorted(seq)[math.ceil(0.95 * len(seq)) - 1], 2) if seq else None


class PerformanceReport:
    def __init__(self):
        self.rows = deque(maxlen=900)
        self.active = False

    def begin(self):
        self.rows.clear()
        self.start = self.last = time.perf_counter()
        self.cpu = time.process_time()
        self.previous = (0,) * 8
        self.active = True

    def sample(self, engine, final=False):
        if not self.active:
            return
        now, cpu = time.perf_counter(), time.process_time()
        dt = now - self.last
        if final:
            self.active = False
        if dt <= 0:
            return
        with engine.lock:
            s, d = engine.state, engine.diagnostics
            totals = (
                s.received,
                d.transmitted,
                s.sent,
                s.invalid,
                d.gaps,
                d.reconnects,
                d.capacity_skips,
                d.missed_slots - d.capacity_skips,
            )
            intervals, acks, ages, arrivals = d.take_samples()
            connected = s.connected
            target, demo = engine.settings.fps, engine.settings.demo
            last = s.last_received
            scan = d.scan_ms
        rx, tx, ack, bad, gaps, reconnects, blocked, late = [
            a - b for a, b in zip(totals, self.previous)
        ]
        cpu_delta = cpu - self.cpu
        self.previous, self.last, self.cpu = totals, now, cpu
        self.rows.append(
            dict(
                end_s=round(now - self.start, 4),
                duration_s=round(dt, 5),
                connected=connected,
                demo=demo,
                target_fps=target,
                phone_packets=rx,
                sends=tx,
                confirmations=ack,
                invalid=bad,
                phone_gaps_100ms=gaps,
                reconnects=reconnects,
                capacity_skips=blocked,
                scheduler_skips=late,
                since_phone_ms=round(max(0, time.monotonic() - last) * 1000, 1)
                if last and not demo
                else None,
                arrival_p95_ms=p95(arrivals),
                arrival_max_ms=round(max(arrivals), 2) if arrivals else None,
                send_p95_ms=p95(intervals),
                send_max_ms=round(max(intervals), 2) if intervals else None,
                ack_p95_ms=p95(acks),
                age_at_send_p95_ms=p95(ages),
                last_scan_ms=round(scan, 2) if scan is not None else None,
                cpu_one_core_pct=round(100 * cpu_delta / dt, 2),
                app_ram_mib=working_set(),
            )
        )

    def export(self, version):
        rows = list(self.rows)
        duration = sum(r["duration_s"] for r in rows)
        if not duration:
            raise ValueError("Start tracking and wait a few seconds before saving.")
        rates = {
            k + "_per_s": round(sum(r[k] for r in rows) / duration, 2)
            for k in ("phone_packets", "sends", "confirmations")
        }
        return dict(
            version=version,
            duration_s=round(duration, 3),
            averages=rates,
            notes="Includes idle time. Counts per sample. Timing percentiles use up to 256 recent events per sample. Age starts at PC reception. Confirmations are API replies, not rendered frames. CPU and RAM cover the tracker only.",
            samples=rows,
        )
