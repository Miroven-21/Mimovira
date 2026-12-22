"""Local-only trace recording and deterministic replay for face tracking.
Python 3.9+, standard library only. No camera, network or UI dependencies.
"""

import argparse
import json
import math
import statistics
import time
from pathlib import Path
from queue import Full, Queue
from threading import Lock, Thread


def clean(values):
    result = {}
    for k, v in values.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            result[str(k)] = float(v)
    return result


class Recorder:
    """Single capture timeline; background disk writes; bounded queue.
    Call frame() after processing each actual incoming frame, not on UI ticks.
    Use with-statement or close() after stopping the producer.
    """

    def __init__(self, path, capacity=2048):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("x", encoding="utf-8")
        self._queue = Queue(maxsize=capacity)
        self._lock = Lock()
        self._start = time.monotonic_ns()
        self._last = -1
        self._closed = False
        self._error = None
        self.dropped = 0
        self._file.write(
            json.dumps({"type": "header", "version": 1, "time_unit": "ns", "clock": "local_monotonic"})
            + "\n"
        )
        self._thread = Thread(target=self._write, daemon=True)
        self._thread.start()

    def _write(self):
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    break
                self._file.write(json.dumps(item, allow_nan=False, separators=(",", ":")) + "\n")
            self._file.write(json.dumps({"type": "end", "dropped": self.dropped}) + "\n")
        except Exception as exc:
            self._error = exc
        finally:
            self._file.close()

    def _put(self, record, now_ns=None):
        with self._lock:
            if self._closed or self._error:
                return False
            now = time.monotonic_ns() if now_ns is None else int(now_ns)
            elapsed = now - self._start
            # Event order follows the enqueue order, never the wall clock.
            elapsed = max(0, elapsed, self._last)
            self._last = elapsed
            record["t_ns"] = elapsed
            try:
                self._queue.put_nowait(record)
                return True
            except Full:
                self.dropped += 1
                return False

    def frame(self, raw, output, processing_ms=None, received_ns=None, context=None):
        item = {"type": "frame", "raw": clean(raw), "output": clean(output)}
        if context is not None:
            item["context"] = context
        if processing_ms is not None and math.isfinite(processing_ms) and processing_ms >= 0:
            item["processing_ms"] = float(processing_ms)
        return self._put(item, received_ns)

    def mark(self, label):
        return self._put({"type": "mark", "label": str(label)})

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        while self._thread.is_alive():
            try:
                self._queue.put(None, timeout=0.1)
                break
            except Full:
                pass
        self._thread.join()
        if self._error:
            raise RuntimeError("Trace write failed") from self._error

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


MAX_BYTES = 64 * 1024 * 1024
MAX_LINE = 256 * 1024
MAX_ROWS = 100_000


def load(path):
    from safe_files import parse_json

    path = Path(path)
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Choose a regular trace up to 64 MiB.")
    rows = []
    used = 0
    with path.open("rb") as f:
        while line := f.readline(MAX_LINE + 1):
            used += len(line)
            if used > MAX_BYTES or len(line) > MAX_LINE or len(rows) >= MAX_ROWS:
                raise ValueError("Trace exceeds the analysis limits.")
            if line.strip():
                row = parse_json(line)
                if not isinstance(row, dict):
                    raise ValueError("Invalid trace row.")
                rows.append(row)
    if not rows or rows[0].get("type") != "header" or rows[0].get("version") != 1:
        raise ValueError("Unsupported trace header")
    return rows


def replay(rows, processor):
    """processor(raw_dict, elapsed_seconds, delta_seconds) -> output dict.
    Supply a NEW engine instance for each replay; no network or sleeps needed.
    """
    previous = None
    for row in rows:
        if row.get("type") != "frame":
            yield dict(row)
            continue
        t = row["t_ns"] / 1e9
        dt = None if previous is None else t - previous
        previous = t
        start = time.perf_counter_ns()
        out = clean(processor(dict(row["raw"]), t, dt))
        ms = (time.perf_counter_ns() - start) / 1e6
        yield dict(row, output=out, processing_ms=ms)


def percentile(xs, p):
    if not xs:
        return None
    ys = sorted(xs)
    x = (len(ys) - 1) * p
    i = int(x)
    return ys[i] + (ys[min(i + 1, len(ys) - 1)] - ys[i]) * (x - i)


def summary(rows, channels=()):
    frames = [r for r in rows if r.get("type") == "frame"]
    ts = [r["t_ns"] / 1e9 for r in frames]
    intervals = [(b - a) * 1000 for a, b in zip(ts, ts[1:])]
    costs = [r["processing_ms"] for r in frames if "processing_ms" in r]
    footer = next((r for r in reversed(rows) if r.get("type") == "end"), None)
    result = {
        "frames": len(frames),
        "capture_duration_s": ts[-1] - ts[0] if len(ts) > 1 else 0,
        "observed_frame_rate_hz": (len(ts) - 1) / (ts[-1] - ts[0])
        if len(ts) > 1 and ts[-1] > ts[0]
        else None,
        "interframe_ms_p50": percentile(intervals, 0.5),
        "interframe_ms_p95": percentile(intervals, 0.95),
        "processing_ms_p50": percentile(costs, 0.5),
        "processing_ms_p95": percentile(costs, 0.95),
        "recording_drops": footer["dropped"] if footer else None,
        "complete": footer is not None,
    }
    # Only explicitly labelled neutral periods count as steady-state jitter.
    neutral = []
    current = None
    for r in rows:
        if r.get("type") == "mark" and r.get("label") == "neutral_start":
            current = []
        elif r.get("type") == "mark" and r.get("label") == "neutral_end":
            if current is not None:
                neutral.append(current)
            current = None
        elif r.get("type") == "frame" and current is not None:
            current.append(r)
    result["neutral_segments"] = len(neutral)
    result["channels"] = {}
    for channel in channels:
        values = [r["output"][channel] for r in frames if channel in r["output"]]
        group_values = [[r["output"][channel] for r in seg if channel in r["output"]] for seg in neutral]
        group_values = [g for g in group_values if len(g) >= 2]
        steps = [abs(b - a) for g in group_values for a, b in zip(g, g[1:])]
        n = sum(len(g) for g in group_values)
        sd = math.sqrt(sum(statistics.pvariance(g) * len(g) for g in group_values) / n) if n else None
        result["channels"][channel] = {
            "samples": len(values),
            "min": min(values) if values else None,
            "max": max(values) if values else None,
            "neutral_samples": n,
            "neutral_within_segment_sd": sd,
            "neutral_step_p95": percentile(steps, 0.95),
        }
    return result


def transitions(
    rows,
    source,
    target,
    raw_threshold=0.6,
    output_threshold=0.4,
    output_inverted=True,
    max_delay_ms=250,
    direction="close",
):
    """Threshold crossing lag proxy. Not camera-to-screen latency.
    Source is a closure-style ARKit coefficient. Target can be eye openness
    (inverted) or closure. Missing samples break continuity; source and output
    crossings must pair before the next source event and within the time limit.
    """

    def edges(key, ch, threshold, inverted):
        old = None
        found = []
        last_time = None
        for r in rows:
            if r.get("type") != "frame":
                continue
            t = r["t_ns"] / 1e6
            if last_time is not None and (t - last_time > 100 or "checkpoint" in r.get("context", {})):
                old = None
            last_time = t
            val = r[key].get(ch)
            if val is None:
                old = None
                continue
            high = val <= threshold if inverted else val >= threshold
            if old is not None and high != old and high == (direction == "close"):
                found.append(r["t_ns"] / 1e6)
            old = high
        return found

    a = edges("raw", source, raw_threshold, False)
    b = edges("output", target, output_threshold, output_inverted)
    lags = []
    j = 0
    unmatched = 0
    for i, t in enumerate(a):
        end = min(t + max_delay_ms, a[i + 1] if i + 1 < len(a) else math.inf)
        while j < len(b) and b[j] < t:
            j += 1
        if j < len(b) and b[j] <= end and (i + 1 == len(a) or b[j] < a[i + 1]):
            lags.append(b[j] - t)
            j += 1
        else:
            unmatched += 1
    return {
        "raw_crossings": len(a),
        "output_crossings": len(b),
        "matched": len(lags),
        "unmatched_raw": unmatched,
        "lag_ms_p50": percentile(lags, 0.5),
        "lag_ms_p95": percentile(lags, 0.95),
        "direction": direction,
    }


def compare(a, b, channels):
    def signature(rows):
        return [(r["t_ns"], r["raw"]) for r in rows if r.get("type") == "frame"]

    if signature(a) != signature(b):
        raise ValueError("A/B requires exactly the same captured raw frames and timestamps")
    return {"baseline": summary(a, channels), "candidate": summary(b, channels)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("report", "compare"):
        s = sub.add_parser(name)
        s.add_argument("trace")
        if name == "compare":
            s.add_argument("candidate")
        s.add_argument("--channels", nargs="*", default=[])
    s = sub.add_parser("blink")
    s.add_argument("trace")
    s.add_argument("raw")
    s.add_argument("output")
    s.add_argument("--raw-threshold", type=float, default=0.6)
    s.add_argument("--output-threshold", type=float, default=0.4)
    s.add_argument("--closure-output", action="store_true")
    s.add_argument("--direction", choices=["open", "close"], default="close")
    args = p.parse_args()
    rows = load(args.trace)
    if args.cmd == "report":
        result = summary(rows, args.channels)
    elif args.cmd == "compare":
        result = compare(rows, load(args.candidate), args.channels)
    else:
        result = transitions(
            rows,
            args.raw,
            args.output,
            args.raw_threshold,
            args.output_threshold,
            not args.closure_output,
            direction=args.direction,
        )
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
