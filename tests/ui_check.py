"""Run with python -m tests.ui_check from a graphical desktop."""

import json
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

from app import App, Storage
from tests.test_render_fps import RenderServer


def check():
    errors = []
    gate = threading.Event()

    def lookup():
        gate.wait(6)
        return ["192.168.1.11", "192.168.1.12"]

    with tempfile.TemporaryDirectory() as tmp, RenderServer() as server:
        root = tk.Tk()
        root.report_callback_exception = lambda typ, exc, tb: errors.append(str(exc))

        def pump(ms):
            root.after(ms, root.quit)
            root.mainloop()
            assert not errors, errors

        def wait_until(predicate, label, seconds=4):
            deadline = time.monotonic() + seconds
            while not predicate():
                assert time.monotonic() < deadline, label
                pump(40)

        started = time.monotonic()
        with patch("app.local_addresses", lookup):
            app = App(root, Storage(Path(tmp)))
            pump(150)
            assert time.monotonic() - started < 5, "GUI waited for network discovery"
            assert app.address_buttons[0].instate(["disabled"])
            gate.set()
            wait_until(lambda: app.address_results is None, "address discovery did not finish")
            assert len(app.addresses) == 2 and not app.address_buttons[0].instate(["disabled"])
        try:
            show, copy = app.address_buttons
            show.invoke()
            wait_until(app.address_choice.winfo_ismapped, "adapter chooser did not become visible")
            app.address_choice.current(1)
            assert app.selected_address.get() == "192.168.1.12"
            show.invoke()
            pump(50)
            assert not app.address_choice.winfo_ismapped()

            assert not (app.storage.directory / "phone.json").exists()
            app.demo_var.set(True)
            app.fps_var.set("60")
            app.vts_var.set(str(server.port))
            app.start_button.invoke()
            wait_until(lambda: app.metric_vars["vts"].get() == "54", "VTS render metric missing")
            assert app.engine.snapshot().connected
            times = []
            count = app.engine.snapshot().sent
            begin = time.monotonic()
            pages = list(app.pages)

            def move(i=0):
                times.append(time.monotonic())
                if i % 40 == 0:
                    app.nav[pages[(i // 40) % len(pages)]].invoke()
                width = 960 + (i * 3) % 310
                height = 650 + i % 170
                root.geometry(f"{width}x{height}+{i % 85}+{i % 35}")
                if i < 400:
                    root.after(12, move, i + 1)
                else:
                    root.after(150, root.quit)

            move()
            root.after(20000, root.quit)
            root.mainloop()
            elapsed = time.monotonic() - begin
            assert not errors, errors
            assert len(times) == 401
            assert app.page_size == (app.host.winfo_width(), app.host.winfo_height())
            assert app.resize_job is None
            delay = max(y - x for x, y in zip(times, times[1:]))
            rate = (app.engine.snapshot().sent - count) / elapsed
            assert delay < 1, "UI stalled for at least a second"
            assert rate > 25, "tracking stopped keeping up"
            print(
                json.dumps(
                    dict(
                        window_changes=len(times),
                        max_gap_ms=round(delay * 1000, 2),
                        tracking_fps=round(rate, 2),
                        pages=len(pages),
                    )
                )
            )
            app.stop_button.invoke()
            app.show_page("Dashboard")
            pump(950)
            assert app.metric_vars["vts"].get() == "—"
            assert not app.engine.running
        finally:
            gate.set()
            app.engine.stop()
            app.hotkeys.close()
            root.destroy()


if __name__ == "__main__":
    check()
