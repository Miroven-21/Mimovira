"""Local, configurable Windows system hotkey; no keyboard hooks or dependencies."""

from concurrent.futures import Future
import sys
import threading
from dataclasses import asdict, dataclass
from queue import Empty, Queue

from safe_files import read_json

MODIFIERS = {
    "None": 0,
    "Alt": 1,
    "Ctrl": 2,
    "Shift": 4,
    "Ctrl+Alt": 3,
    "Ctrl+Shift": 6,
    "Alt+Shift": 5,
    "Ctrl+Alt+Shift": 7,
}
KEYS = {
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
    **{c: ord(c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"},
}


@dataclass(frozen=True)
class Hotkey:
    enabled: bool = True
    modifiers: str = "Ctrl+Alt"
    key: str = "F9"

    def validate(self):
        if (
            type(self.enabled) is not bool
            or self.modifiers not in MODIFIERS
            or self.key not in KEYS
        ):
            raise ValueError("Invalid hotkey configuration.")
        if self.key == "F12":
            raise ValueError("F12 is reserved by Windows. Choose another key.")
        if self.modifiers == "None" and len(self.key) == 1:
            raise ValueError("Use a modifier with letters or numbers.")

    @property
    def label(self):
        return self.key if self.modifiers == "None" else f"{self.modifiers}+{self.key}"


def load_hotkey(storage):
    path = storage.directory / "hotkeys.json"
    if not path.exists():
        return Hotkey()
    cfg = Hotkey(**read_json(path, 4096))
    cfg.validate()
    return cfg


def save_hotkey(storage, cfg):
    cfg.validate()
    storage._write("hotkeys.json", asdict(cfg))


def next_blink_sync(mode):
    return "never" if mode == "always" else "always"


class WindowsBackend:
    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.user.RegisterHotKey.argtypes = [
            wintypes.HWND,
            ctypes.c_int,
            wintypes.UINT,
            wintypes.UINT,
        ]
        self.user.RegisterHotKey.restype = wintypes.BOOL
        self.user.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user.UnregisterHotKey.restype = wintypes.BOOL
        self.user.PeekMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
            wintypes.UINT,
        ]
        self.user.PeekMessageW.restype = wintypes.BOOL
        self.msg = wintypes.MSG()
        self.byref = ctypes.byref
        self.user.PeekMessageW(self.byref(self.msg), None, 0, 0, 0)

    def register(self, ident, config):
        # MOD_NOREPEAT: one toggle per physical key press, even when held.
        return bool(
            self.user.RegisterHotKey(
                None, ident, MODIFIERS[config.modifiers] | 0x4000, KEYS[config.key]
            )
        )

    def unregister(self, ident):
        self.user.UnregisterHotKey(None, ident)

    def poll(self):
        while self.user.PeekMessageW(self.byref(self.msg), None, 0x0312, 0x0312, 1):
            yield int(self.msg.wParam)


class GlobalHotkey:
    """The worker owns the Win32 message queue; only the Tk thread changes UI."""

    def __init__(self, backend_factory=None):
        self.commands = Queue()
        self.events = Queue()
        self.thread = None
        self.supported = backend_factory is not None or sys.platform == "win32"
        if self.supported:
            self.thread = threading.Thread(
                target=self._run, args=(backend_factory or WindowsBackend,), daemon=True
            )
            self.thread.start()

    def configure(self, cfg, timeout=1.0):
        cfg.validate()
        if not self.supported:
            return False, "Global hotkeys require Windows."
        reply = Future()
        self.commands.put((cfg, reply))
        try:
            return reply.result(timeout=timeout)
        except TimeoutError:
            if reply.cancel():
                return False, "Hotkey service did not respond."
            # The worker crossed the commit point before the deadline.
            return reply.result()

    def drain(self):
        count = 0
        while True:
            try:
                self.events.get_nowait()
                count += 1
            except Empty:
                return count

    def close(self):
        if self.thread is not None:
            self.commands.put((None, None))
            self.thread.join(timeout=1)
            self.thread = None

    def _run(self, factory):
        try:
            backend = factory()
        except Exception:
            backend = None
        current = None
        active = None
        try:
            while True:
                try:
                    cfg, reply = self.commands.get(timeout=0.015)
                except Empty:
                    cfg = reply = ...
                if cfg is None:
                    return
                if cfg is not ... and not reply.cancelled():
                    pending = None
                    ok = False
                    status = "Windows hotkey service unavailable."
                    try:
                        if backend is not None:
                            if not cfg.enabled:
                                ok, status = True, "Hotkey disabled."
                            elif cfg == current:
                                ok, status = True, f"Active: {cfg.label}"
                            else:
                                ident = 1 if active != 1 else 2
                                if backend.register(ident, cfg):
                                    pending = ident
                                    ok, status = True, f"Active: {cfg.label}"
                                else:
                                    status = f"{cfg.label} unavailable; choose another shortcut."
                    except OSError:
                        status = "Windows could not register the shortcut."
                    if not reply.set_running_or_notify_cancel():
                        if pending is not None:
                            backend.unregister(pending)
                        continue
                    previous = None
                    if ok and cfg != current:
                        previous = active
                        current = cfg if cfg.enabled else None
                        active = pending
                    try:
                        if previous is not None:
                            backend.unregister(previous)
                    finally:
                        reply.set_result((ok, status))
                if backend is not None:
                    for ident in backend.poll():
                        if active is not None and ident == active:
                            self.events.put(True)
        finally:
            if backend is not None and active is not None:
                backend.unregister(active)
