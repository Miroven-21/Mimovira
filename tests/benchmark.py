"""Measure on a quiet desktop without coverage. JSON lines contain synthetic timings only."""

import json
import platform
import tempfile
import time
from pathlib import Path

from bridge import Bridge, Settings, Storage
from tests.test_bridge import until
from tests.test_live_pipeline import DelayedAckVTS


def sample(delay_ms):
    with tempfile.TemporaryDirectory() as tmp, DelayedAckVTS(delay_ms / 1000) as peer:
        engine = Bridge(Settings(demo=True, fps=60, vts_port=peer.port), Storage(Path(tmp)))
        engine.start()
        try:
            until(lambda: engine.snapshot().sent >= 10)
            start = time.monotonic()
            first = engine.snapshot().sent
            time.sleep(3)
            state = engine.snapshot()
            duration = time.monotonic() - start
            if not state.connected or peer.peak > 2:
                raise RuntimeError("Connection or live queue bound failed")
            return dict(
                python=platform.python_version(),
                system=platform.system(),
                delay_ms=delay_ms,
                duration_s=round(duration, 3),
                confirmed_per_second=round((state.sent - first) / duration, 2),
                ack_p95_ms=state.health.ack_p95_ms,
                send_p95_ms=state.health.send_interval_p95_ms,
                max_pending=peer.peak,
            )
        finally:
            engine.stop()
            until(lambda: not engine.running)


if __name__ == "__main__":
    for run in range(3):
        for delay in (27, 36):
            print(json.dumps(dict(run=run + 1, **sample(delay))), flush=True)
