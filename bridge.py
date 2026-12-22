"""Coordinate UDP input, tracking, model state and VTube Studio sessions."""

from __future__ import annotations

import errno
import math
import socket
import sys
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import model_motion
import model_support
from advanced import register
from compatibility import Compatibility, inspect_model
from credentials import Credentials
from diagnostics import Diagnostics, Health, pace_frame, precise_windows_timer
from livelink import BLENDSHAPES as BLENDSHAPES
from livelink import FaceFrame as FaceFrame
from livelink import PacketError, decode_packet, demo_frame
from local_vts import local_connection
from mapper import Mapper, clamp, eye_direction, neutral_eyes
from mapping_lab import MappingCapture
from motion import face_recovery, recovery_blend
from phone import Discovery, Phone
from safe_files import parse_json, write_json
from persistence import contents, digest, preserve, transaction
from settings import Settings
from sleep_motion import Playback
from vts_client import (
    PLUGIN_DEVELOPER,
    PLUGIN_NAME,
    APIError,
    AuthDenied,
    Cancelled,
    VTSClient,
)


class Storage:
    @staticmethod
    def default_directory():
        base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
        return base / "data"

    def __init__(self, directory: Path | None = None):
        self.directory = directory if directory is not None else self.default_directory()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.credentials = Credentials(self.directory)
        self.credentials.load()
        self.invalid_settings = False

        with transaction(self.directory):
            self.settings_revision = self._revision()

    def _revision(self):
        path = self.directory / "settings.json"
        try:
            return digest(contents(path))
        except (ValueError, OSError):
            return "unreadable"

    def check_settings(self):
        if self._revision() != self.settings_revision:
            raise ValueError("Settings changed elsewhere. Restart before saving.")
        if self.settings_revision == "unreadable":
            raise ValueError("Preserve the unreadable settings file before resetting it.")
        if self.invalid_settings:
            raw = contents(self.directory / "settings.json")
            if raw is not None:
                preserve(self.directory, "settings-invalid-", raw)

    def load_settings(self) -> Settings:
        with transaction(self.directory):
            self.settings_revision = self._revision()
            try:
                raw = contents(self.directory / "settings.json")
                settings = Settings.desktop() if raw is None else Settings.from_saved(parse_json(raw))
                settings.validate()
            except (ValueError, TypeError, OSError):
                self.invalid_settings = True
                raise
            self.invalid_settings = False
            return replace(settings, demo=False)

    def _write(self, name: str, data: dict) -> None:
        write_json(self.directory / name, data)

    def save_settings(self, settings: Settings) -> None:
        settings.validate()
        with transaction(self.directory):
            self.check_settings()
            self._write("settings.json", asdict(settings))
            self.settings_revision = self._revision()
            self.invalid_settings = False

    def load_token(self, port: int, owner="") -> str | None:
        return self.credentials.get(port, owner)

    def save_token(self, port: int, token: str | None, owner="") -> None:
        self.credentials.put(port, token, owner)


@dataclass
class Snapshot:
    phone: str = "Not started"
    vts: str = "Not connected"
    connected: bool = False
    source: str = "—"
    layout: str = "—"
    received: int = 0
    invalid: int = 0
    sent: int = 0
    rx_fps: float = 0.0
    tx_fps: float = 0.0
    vts_fps: float | None = None
    vts_fps_at: float = 0.0
    last_received: float = 0.0
    dropped_excess: int = 0
    values: dict[str, float] = field(default_factory=dict)
    model_info: str = "Connect to inspect model"
    available: tuple[str, ...] = ()
    expressions: tuple = ()
    sleep_kind: str = "Built-in"
    compatibility: Compatibility = field(default_factory=Compatibility)
    health: Health = field(default_factory=Health)


class Bridge:
    def __init__(self, settings: Settings, storage: Storage):
        settings.validate()
        self.settings, self.storage = settings, storage
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.state = Snapshot()
        self.diagnostics = Diagnostics()
        self.mapped_received = None
        self.logs: deque[str] = deque(maxlen=300)
        self.preview_until = 0.0
        self.sleep_clip = model_motion.REST
        self.pose_changed_at = None
        self.latest: tuple[FaceFrame, float] | None = None
        self.calibration_frames = deque(maxlen=600)
        self.eye_samples = None
        # Only recent unconsumed samples; never queue outgoing API frames.
        self.pending_samples = deque(maxlen=8)
        self.threads: list[threading.Thread] = []
        self.udp: socket.socket | None = None
        self.mapper = Mapper()
        self.held_values: dict[str, float] = {}
        self.was_valid = False
        self.recovery_start = None
        self.recovery_origin = {}
        self.reset_mapper = False
        self.scan_requested = threading.Event()
        self.want_render_fps = threading.Event()
        self.gesture_request = None
        self.test_value = None
        self.selected_source: tuple[str, str, str] | None = None
        self.capture = None
        self.phone = None
        self.discovery = None
        self.allowed_ip = "127.0.0.1"
        self.generation = 0
        self.terminal_error = None
        if storage.credentials.warning:
            self.log(storage.credentials.warning)

    @property
    def running(self) -> bool:
        return any(thread.is_alive() for thread in self.threads)

    def log(self, message: str) -> None:
        with self.lock:
            clean = "".join(c if c.isprintable() else " " for c in str(message)[:512])
            self.logs.append(f"{time.strftime('%H:%M:%S')}  {clean}")

    def _frozen(self, now):
        return (
            self.settings.tracking_lost == "sleep"
            and not self.settings.demo
            and self.pose_changed_at is not None
            and now - self.pose_changed_at >= 2.0
        )

    def snapshot(self, include_health: bool = True) -> Snapshot:
        with self.lock:
            state = replace(self.state, values=self.state.values.copy())
            last_valid = self.latest[1] if self.latest is not None else state.last_received
            now = time.monotonic()
            if not state.connected or self.stop_event.is_set() or now - state.vts_fps_at > 2.5:
                state.vts_fps = None
            if not self.stop_event.is_set() and last_valid and now - last_valid > 1:
                state.phone = "Phone data interrupted; waiting for recovery"
                state.rx_fps = 0.0
            live = bool(last_valid and now - last_valid <= 1 and not self.stop_event.is_set())
            if live and self._frozen(now):
                state.phone = "Frozen pose stream - waiting for fresh tracking"
                live = False
            if state.tx_fps and self.diagnostics.last_ack and now - self.diagnostics.last_ack > 1:
                state.tx_fps = 0.0
            if include_health:
                state.health = self.diagnostics.view(now, state.connected, live)
            return state

    def update_settings(self, settings: Settings) -> None:
        settings.validate()
        with self.lock:
            if (
                settings.swap_eyes != self.settings.swap_eyes
                or settings.advanced_mode != self.settings.advanced_mode
                or settings.advanced_filter != self.settings.advanced_filter
                or settings.studio_motion != self.settings.studio_motion
            ):
                self.reset_mapper = True
                self.test_value = None
            if settings.phone_orientation != self.settings.phone_orientation:
                self.reset_mapper = True
                self.log("Phone orientation changed; position your phone and calibrate.")
            if (
                settings.preserve_blinks != self.settings.preserve_blinks
                or settings.animated_blinks != self.settings.animated_blinks
            ):
                self.pending_samples.clear()
            self.settings = settings

    def calibrate(self, *, persist=False) -> Settings:
        with self.lock:
            if self.latest is None or time.monotonic() - self.latest[1] > 1:
                raise ValueError("No live phone data yet; connect the phone first.")
            v = self.latest[0].values
            recent = [
                frame.values
                for stamp, frame in self.calibration_frames
                if 0 <= self.latest[1] - stamp <= 0.20
            ]
            eyes = neutral_eyes(recent if len(recent) >= 3 else [v])
            blink_zero = eyes["blink_zero"]
            if any(value >= 0.9 for value in blink_zero):
                raise ValueError("Open both eyes naturally, look straight ahead and calibrate.")
            candidate = replace(
                self.settings,
                head_zero=tuple(v[k] for k in ("HeadYaw", "HeadPitch", "HeadRoll")),
                gaze_zero=(*eye_direction(v, "Left"), *eye_direction(v, "Right")),
                **eyes,
                blink_closed=tuple(
                    c if c - z >= 0.05 else 1.0
                    for c, z in zip(self.settings.blink_closed, blink_zero)
                ),
            )
            candidate.validate()
            if persist:
                self.storage.save_settings(candidate)
            self.settings = candidate
            self.reset_mapper = True
            settings = self.settings
        self.log(
            "Head, gaze and eye openness calibrated; recalibrate if posture or phone position changes."
        )
        return settings

    def calibrate_range(self, kind: str, *, persist=False) -> Settings:
        with self.lock:
            if self.latest is None or time.monotonic() - self.latest[1] > 0.5:
                raise ValueError("No recent live phone data.")
            v = self.latest[0].values
            jaw = clamp(clamp(v.get("JawOpen", 0)) - 0.3 * clamp(v.get("MouthClose", 0)))
            if kind == "eyes_closed":
                candidate = replace(
                    self.settings,
                    blink_closed=tuple(
                        clamp(v.get("EyeBlink" + side, 0)) for side in ("Left", "Right")
                    ),
                )
            elif kind == "mouth_closed":
                candidate = replace(self.settings, jaw_range=(jaw, self.settings.jaw_range[1]))
            elif kind == "mouth_open":
                candidate = replace(self.settings, jaw_range=(self.settings.jaw_range[0], jaw))
            else:
                raise ValueError("Unknown calibration step")
            candidate.validate()
            if persist:
                self.storage.save_settings(candidate)
            self.settings = candidate
            self.reset_mapper = True
            return candidate

    def start_capture(self, path):
        with self.lock:
            if self.capture is not None:
                raise ValueError("A capture is already running")
            if not self.running or self.stop_event.is_set():
                raise ValueError("Start tracking before recording")
            self.capture = MappingCapture(path)

    def stop_capture(self):
        with self.lock:
            capture, self.capture = self.capture, None
        if capture is not None:
            capture.close()
        return capture

    def start(self, phone: Phone | None = None, *, discovery: Discovery | None = None) -> None:
        if self.running:
            raise ValueError("Previous connection is still shutting down; please wait.")
        self.settings.validate()
        udp = None
        if discovery is not None and (phone is not None or self.settings.demo):
            raise ValueError("Choose a single phone input mode.")
        if not self.settings.demo:
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    udp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                self.phone = phone
                self.allowed_ip = phone.phone_ip if phone else "127.0.0.1"
                bind_ip = discovery.pc_ip if discovery else (phone.pc_ip if phone else "127.0.0.1")
                udp.bind((bind_ip, self.settings.udp_port))
                udp.settimeout(0.2)
            except OSError:
                udp.close()
                raise
        self.terminal_error = None
        self.udp = udp
        self.discovery = discovery
        self.generation += 1
        self.eye_samples = None
        self.stop_event.clear()
        self.mapper.reset()
        self.held_values = {}
        self.was_valid = False
        self.recovery_start = None
        self.recovery_origin = {}
        self.latest = None
        self.pose_changed_at = None
        self.calibration_frames.clear()
        self.pending_samples.clear()
        self.selected_source = None
        self.test_value = None
        self.diagnostics = Diagnostics()
        self.mapped_received = None
        self.state = Snapshot(
            phone="Demo data (not phone)" if self.settings.demo else "Waiting for phone ARKit data"
        )
        self.threads = []
        if udp:
            self.threads.append(threading.Thread(target=self._receive, args=(udp,), daemon=True))
        self.threads.append(threading.Thread(target=self._send, daemon=True))
        for thread in self.threads:
            thread.start()
        self.log(
            f"{'Demo mode' if self.settings.demo else 'Listening on UDP ' + str(self.settings.udp_port)}; VTS port {self.settings.vts_port}"
        )

    def stop(self) -> None:
        self.stop_event.set()
        with self.lock:
            udp, self.udp = self.udp, None
            self.generation += 1
            self.eye_samples = None
            self.latest = None
            self.selected_source = None
            self.calibration_frames.clear()
            self.pending_samples.clear()
            self.held_values.clear()
            self.recovery_origin.clear()
            self.state.values = {}
            self.gesture_request = None
            self.test_value = None
            self.phone = None
            self.discovery = None
            self.preview_until = 0
        if udp:
            udp.close()
        try:
            self.stop_capture()
        except (ValueError, OSError, RuntimeError):
            self.log("Capture could not be finalized. Check available disk space.")
        with self.lock:
            self.state.connected = False
            self.state.tx_fps = self.state.rx_fps = 0.0
            self.state.vts_fps = None
            self.diagnostics.disconnected()
            self.state.phone = "Stopped"
            self.state.vts = "Stopped; model parameters will release in about 1 second"

    def _terminate(self, message):
        self.terminal_error = message
        self.stop()
        self._status(message, False)
        self.log("Phone receiver closed.")

    def _receive(self, udp: socket.socket) -> None:
        tick, count = time.monotonic(), 0
        last_error = 0.0
        # Limit decoding work while accepting ordinary 60/120 Hz bursts.
        budget = 60.0
        refreshed = tick
        discovery = self.discovery
        while not self.stop_event.is_set():
            try:
                data, addr = udp.recvfrom(8192)
            except socket.timeout:
                continue
            except OSError as exc:
                if self.stop_event.is_set():
                    break
                if exc.errno in (errno.EMSGSIZE, 10040) or getattr(exc, "winerror", 0) == 10040:
                    with self.lock:
                        self.state.invalid += 1
                    continue
                self._terminate(f"UDP receive failed (OS code {exc.errno}). Check the adapter.")
                break
            if discovery is None:
                if addr[0] != self.allowed_ip:
                    continue
            elif not discovery.on_link(addr[0]):
                continue
            now = time.monotonic()
            budget = min(60.0, budget + max(0.0, now - refreshed) * 240.0)
            refreshed = now
            if budget < 1:
                with self.lock:
                    self.state.dropped_excess += 1
                continue
            budget -= 1
            try:
                frame = decode_packet(data)
            except PacketError as exc:
                with self.lock:
                    self.state.invalid += 1
                    if self.latest is None or now - self.latest[1] > 1:
                        self.state.source = "Local network" if discovery else addr[0]
                        self.state.phone = f"Received phone data, but could not parse: {exc}"
                if now - last_error > 5:
                    self.log(str(exc))
                    last_error = now
                continue
            source = (addr[0], frame.device, frame.subject)
            with self.lock:
                if self.stop_event.is_set():
                    break
                if discovery:
                    try:
                        allowed = discovery.offer(addr[0], frame.device, frame.subject, now)
                    except (OSError, ValueError):
                        allowed = None
                    if allowed is False:
                        if self.latest is None or now - self.latest[1] > 1.5:
                            self.state.phone = discovery.notice
                        continue
                    if allowed is None:
                        # Handle the stop outside the lock, including capture finalization.
                        break
                # A different performer always starts in a fresh tracking session.
                if self.selected_source != source:
                    if self.selected_source is not None and (
                        not discovery or self.selected_source[1:] != source[1:]
                    ):
                        continue
                    self.pose_changed_at = None
                    self.selected_source = source
                    self.diagnostics.source_changed()
                    tick, count = now, 0
                    self.state.rx_fps = 0.0
                    self.calibration_frames.clear()
                    self.pending_samples.clear()
                    self.reset_mapper = True
                    self.log(f"Approved phone connected ({frame.layout}).")
                if self.stop_event.is_set():
                    break
                if self.latest and now - self.latest[1] > 1:
                    tick, count = now, 0
                    self.state.rx_fps = 0.0
                # Ignore timecode changes. Only identical values on ALL 61
                # channels for two seconds qualify as a frozen stream.
                if (
                    self.pose_changed_at is None
                    or not self.latest
                    or now - self.latest[1] > 1
                    or frame.values != self.latest[0].values
                ):
                    self.pose_changed_at = now
                self.diagnostics.arrival(now)
                self.latest = frame, now
                if self.settings.preserve_blinks and self.settings.animated_blinks:
                    self.pending_samples.append(self.latest)
                self.calibration_frames.append((now, frame))
                self.state.received += 1
                self.state.last_received = now
                if (
                    self.state.phone != "Phone data OK"
                    or self.state.layout != frame.layout
                    or count == 0
                ):
                    self.state.source = "Approved phone"
                    self.state.layout = frame.layout
                    self.state.phone = "Phone data OK"
                count += 1
                if now - tick >= 1:
                    self.state.rx_fps = count / (now - tick)
                    tick, count = now, 0
        if not self.stop_event.is_set():
            self._terminate("Cannot save phone approval. Check access to the data folder.")

    def _status(self, text: str, connected: bool) -> None:
        with self.lock:
            if connected and self.stop_event.is_set():
                return
            if self.state.vts != text:
                self.log(text)
            elif self.state.connected == connected:
                return
            self.state.vts, self.state.connected = text, connected
            if not connected:
                self.diagnostics.disconnected()
                self.state.tx_fps = 0.0
                self.state.vts_fps = None
                self.state.available = ()
                self.state.compatibility = Compatibility()
                self.state.expressions = ()
                self.sleep_clip = model_motion.REST
                self.state.sleep_kind = "Built-in"
                self.state.model_info = "Connect to inspect model"

    def _mapped(self, now: float) -> tuple[dict[str, float], bool]:
        with self.lock:
            settings, latest = self.settings, self.latest
            if self._frozen(now):
                latest = None
            capture = self.capture
            pending = tuple(self.pending_samples)
            self.pending_samples.clear()
            if self.reset_mapper:
                self.mapper.reset()
                self.reset_mapper = False
        if latest is not None:
            now = max(now, latest[1])
        if settings.demo:
            latest = demo_frame(now), now
            with self.lock:
                self.state.source, self.state.layout = "Demo data (not phone)", "demo"
        valid = latest is not None and now - latest[1] <= 1.0
        self.mapped_received = latest[1] if valid and not settings.demo else None
        if valid:

            def map_sample(sample, stamp):
                context = (
                    capture.before(self.mapper, settings, sample[0], stamp, sample[1])
                    if capture
                    else None
                )
                start = time.perf_counter_ns() if context is not None else 0
                output = self.mapper.map(sample[0], settings, stamp)
                if context is not None:
                    capture.after(
                        context,
                        settings,
                        sample[0].values,
                        output,
                        (time.perf_counter_ns() - start) / 1e6,
                    )
                return output

            if settings.preserve_blinks and settings.animated_blinks and not settings.demo:
                # Apply intervening recent observations to the blink state machine,
                # then send only the newest pose. Never replay stale network data.
                for sample in pending:
                    if (
                        sample is latest
                        or sample[1] >= latest[1]
                        or not 0 <= now - sample[1] <= 0.08
                    ):
                        continue
                    if self.mapper.last_time is not None and sample[1] <= self.mapper.last_time:
                        continue
                    map_sample(sample, sample[1])
            values = map_sample(latest, now)
            if (
                not self.was_valid
                and self.held_values
                and (settings.tracking_lost == "hold" or settings.face_motion_v2)
                and settings.recovery_ms > 0
            ):
                self.recovery_start = now
                self.recovery_origin = self.held_values.copy()
            if self.recovery_start is not None:
                elapsed = now - self.recovery_start
                if settings.tracking_lost == "hold":
                    values = recovery_blend(
                        self.recovery_origin,
                        values,
                        elapsed,
                        settings.recovery_ms / 1000,
                    )
                elif settings.face_motion_v2:
                    values = face_recovery(values, elapsed, settings.recovery_ms / 1000)
                if elapsed >= settings.recovery_ms / 1000:
                    self.recovery_start = None
            self.held_values = values.copy()
        else:
            self.recovery_start = None
            values = self.held_values.copy() if settings.tracking_lost == "hold" else {}
            if self.was_valid or self.mapper.last_time is not None:
                self.mapper.reset()
        self.was_valid = valid
        with self.lock:
            if self.stop_event.is_set():
                self.held_values = {}
                self.recovery_origin = {}
                return {}, False
            self.state.values = values
            if self.eye_samples is not None and valid and not settings.demo:
                started, rows = self.eye_samples
                if 0 <= now - started <= 8 and len(rows) < 1200:
                    raw = latest[0].values
                    rows.append(
                        [
                            round((now - started) * 1000),
                            round((latest[1] - started) * 1000),
                            *(
                                round(raw.get(k + side, 0.0), 4)
                                for k in ("EyeBlink", "EyeWide", "EyeSquint")
                                for side in ("Left", "Right")
                            ),
                            round(values["EyeOpenLeft"], 4),
                            round(values["EyeOpenRight"], 4),
                            round(raw.get("HeadYaw", 0.0), 4),
                            round(raw.get("HeadPitch", 0.0), 4),
                        ]
                    )
        return values, valid

    def _scan_model(self, client, session_stop=None):
        """A read-only model query; never hold the bridge lock across API I/O."""
        started = time.monotonic()
        try:
            model = client.request("Live2DParameterListRequest", timeout=1.0)
            ids = [p.get("name", "") for p in model.get("parameters", [])]
            compatibility = inspect_model(model)
            info = (
                model.get("modelName", "No model")
                + " | "
                + str(len(ids))
                + " Live2D parameters\n"
                + ", ".join(ids)
            )
        except (APIError, TimeoutError) as exc:
            compatibility = Compatibility("Unknown", note=str(exc))
            info = str(exc)
        key = compatibility.model_id
        actions = ()
        if key:
            try:
                actions = model_support.expressions(
                    client.request("HotkeysInCurrentModelRequest", {}, timeout=0.8), key
                )
            except (APIError, TimeoutError, ValueError, TypeError, AttributeError):
                pass
        with self.lock:
            changed = key != self.state.compatibility.model_id
        if changed:
            try:
                clip = model_motion.load(self.storage, key)
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                IndexError,
                AttributeError,
                OverflowError,
            ):
                clip = model_motion.REST
                self.log("Invalid model sleep file. Using built-in motion.")
        with self.lock:
            if self.stop_event.is_set() or (
                session_stop is not None and (session_stop.is_set() or not self.state.connected)
            ):
                return
            if changed:
                self.sleep_clip = clip
                self.preview_until = 0.0
                self.gesture_request = None
                self.state.sleep_kind = "Built-in" if clip is model_motion.REST else "Model"
            self.state.expressions = actions
            self.state.compatibility = compatibility
            self.state.model_info = info
            self.diagnostics.scan_ms = (time.monotonic() - started) * 1000

    def _read_render_fps(self, client, session_stop):
        """Read VTS rendering stats on the monitor socket, never the injection socket."""
        value = None
        try:
            stats = client.request("StatisticsRequest", timeout=0.25)
            raw = stats.get("framerate") if isinstance(stats, dict) else None
            if type(raw) in (int, float) and raw >= 0 and math.isfinite(raw):
                value = float(raw)
        except (RuntimeError, TimeoutError, OverflowError, ValueError):
            pass  # Optional telemetry can be unavailable even while tracking works.
        with self.lock:
            if session_stop.is_set() or self.stop_event.is_set() or not self.state.connected:
                return
            self.state.vts_fps = value
            self.state.vts_fps_at = time.monotonic()

    def _model_monitor(self, port, token, session_stop, owner):
        """Separate connection for scans and expression hotkeys. Never inject poses."""
        if not token:
            return
        next_scan = time.monotonic() + 15.0
        next_check = time.monotonic() + 1.0
        next_stats = 0.0
        while not session_stop.is_set() and not self.stop_event.is_set():
            if (
                self.gesture_request is None
                and not self.scan_requested.is_set()
                and time.monotonic() < min(next_scan, next_check)
            ):
                session_stop.wait(0.1)
                continue
            try:
                with local_connection(port, monitor=True, expected_owner=owner) as (ws, _):
                    client = VTSClient(ws, session_stop)
                    auth = client.request(
                        "AuthenticationRequest",
                        {
                            "pluginName": PLUGIN_NAME,
                            "pluginDeveloper": PLUGIN_DEVELOPER,
                            "authenticationToken": token,
                        },
                        timeout=1.0,
                    )
                    if auth.get("authenticated") is not True:
                        raise AuthDenied("VTS monitor lost authorization. Start again to approve.")
                    while not session_stop.is_set() and not self.stop_event.is_set():
                        if (
                            self.gesture_request is None
                            and not self.scan_requested.is_set()
                            and time.monotonic() < min(next_scan, next_check)
                        ):
                            session_stop.wait(0.1)
                            continue
                        with self.lock:
                            action, self.gesture_request = self.gesture_request, None
                        if action:
                            name, stamp, model_id = action
                            if (
                                time.monotonic() - stamp < 1
                                and model_id == self.settings.gesture_model
                                and name
                                in (
                                    self.settings.raise_action,
                                    self.settings.tilt_action,
                                )
                            ):
                                try:
                                    model_support.toggle(client, name, model_id)
                                    self.log("Expression toggled.")
                                except (ValueError, RuntimeError, TimeoutError):
                                    self.log("Gesture skipped. Check the model and permissions.")
                            continue
                        next_check = time.monotonic() + 1.0
                        if self.want_render_fps.is_set() and time.monotonic() >= next_stats:
                            next_stats = time.monotonic() + 1.0
                            self._read_render_fps(client, session_stop)
                        if not self.scan_requested.is_set() and time.monotonic() < next_scan:
                            try:
                                current = client.request("CurrentModelRequest", timeout=0.6)
                            except (APIError, TimeoutError):
                                continue
                            if current.get("modelID", "") == self.state.compatibility.model_id:
                                continue
                        self.scan_requested.clear()
                        self._scan_model(client, session_stop)
                        next_scan = time.monotonic() + 15.0
            except Cancelled:
                return
            except APIError as exc:
                if exc.code == 50:
                    if not session_stop.is_set() and not self.stop_event.is_set():
                        self._terminate(str(exc))
                    return
                session_stop.wait(3)
            except AuthDenied as exc:
                if not session_stop.is_set() and not self.stop_event.is_set():
                    self._terminate(str(exc))
                return
            except Exception:
                next_scan = time.monotonic() + 15.0
                next_check = time.monotonic() + 3
                self.scan_requested.clear()
                if not session_stop.is_set() and not self.stop_event.is_set():
                    self.log("Background model scan unavailable. Retrying.")

    def _send(self) -> None:
        try:
            with precise_windows_timer():
                self._send_loop()
        finally:
            self.mapper.reset()
            if not self.stop_event.is_set():
                self._terminate("Tracking stopped unexpectedly. Check the connection log.")

    def _send_loop(self) -> None:
        port = self.settings.vts_port
        fatal = False
        connected_once = False
        while not self.stop_event.is_set() and not fatal:
            session_stop = threading.Event()
            monitor = None
            try:
                self._status("Connecting to VTube Studio...", False)
                with local_connection(port) as (ws, owner):
                    client = VTSClient(ws, self.stop_event)
                    client.authenticate(self.storage, port, self._status, owner)
                    if self.storage.credentials.warning:
                        self.log(self.storage.credentials.warning)
                    parameters = client.request("InputParameterListRequest")
                    ranges = {
                        p["name"]: (float(p["min"]), float(p["max"]))
                        for p in parameters.get("defaultParameters", [])
                    }
                    if not ranges:
                        raise RuntimeError("VTS did not return default parameters")
                    self.preview_until = 0.0
                    no_data_since = time.monotonic()
                    self.gesture_request = None
                    self.mapper.reset()
                    if connected_once:
                        with self.lock:
                            self.diagnostics.reconnects += 1
                    connected_once = True
                    # Initial metadata is obtained before tracking begins. Later scans
                    # use a read-only connection so they cannot delay the frame loop.
                    self._scan_model(client)
                    self.scan_requested.clear()
                    monitor = threading.Thread(
                        target=self._model_monitor,
                        args=(port, self.storage.load_token(port, owner), session_stop, owner),
                        daemon=True,
                    )
                    monitor.start()
                    self._status("VTS connected; waiting for tracking data", True)
                    self._stream(client, parameters, ranges, no_data_since)
            except Cancelled:
                break
            except AuthDenied as exc:
                self._status(str(exc), False)
                fatal = True
            except APIError as exc:
                if exc.code in (1, 8, 9, 50, 51):
                    self._status(str(exc), False)
                    fatal = True
                else:
                    self._status(
                        f"{exc}; retrying in 3 seconds (check other tracking plugins)",
                        False,
                    )
            except Exception as exc:
                if not self.stop_event.is_set():
                    self._status(f"VTS not connected ({type(exc).__name__}). Retrying in 3 seconds", False)
            finally:
                with self.lock:
                    session_stop.set()
                if monitor is not None:
                    monitor.join(timeout=1.5)
            if not fatal and not self.stop_event.is_set():
                # Keep the local data preview active while VTS is unavailable.
                until = time.monotonic() + 3
                while not self.stop_event.is_set() and time.monotonic() < until:
                    self._mapped(time.monotonic())
                    self.stop_event.wait(1 / self.settings.fps)
        if fatal:
            self._terminate(self.state.vts)
        elif self.stop_event.is_set() and self.terminal_error is None:
            self._status("Stopped; model parameters will release in about 1 second", False)

    def _register_mode(self, client, parameters, mode):
        advanced_active = mode[0]
        current = (
            client.request("InputParameterListRequest")
            if advanced_active or mode[3]
            else parameters
        )
        if advanced_active:
            ranges = register(
                client,
                current,
                self.log,
                mouth_engine=mode[1],
                articulation=mode[2],
            )
        else:
            ranges = {
                p["name"]: (float(p["min"]), float(p["max"]))
                for p in parameters.get("defaultParameters", [])
            }
        if mode[3]:
            ranges.update(model_support.register_inputs(client, current, PLUGIN_NAME, self.log))
        with self.lock:
            self.state.available = tuple(ranges)
        return ranges

    def _live_pose(self, now, model_key, rig, playback, no_data_since, advanced_active, ranges):
        values, valid = self._mapped(now)
        sleep_mode = self.settings.tracking_lost == "sleep"
        preview = self.preview_until > now
        asleep = self.sleep_clip is not None and (
            preview
            or (sleep_mode and not valid and (self.held_values or now - no_data_since >= 1.0))
        )
        asleep = bool(asleep)
        values = playback.apply(values, asleep, now)
        values, action = rig.process(
            values,
            self.settings,
            now,
            None if asleep else self.mapped_received,
        )
        with self.lock:
            if (
                action
                and action in self.state.expressions
                and model_key == self.state.compatibility.model_id == self.settings.gesture_model
            ):
                self.gesture_request = (action, now, model_key)
            if self.stop_event.is_set():
                raise Cancelled()
            self.state.values = values
            test = self.test_value
        if not asleep and advanced_active and test and now < test[2] and test[0] in ranges:
            values = dict(values)
            values[test[0]] = test[1]
            with self.lock:
                if not self.stop_event.is_set():
                    self.state.values = values.copy()
        payload = [
            {"id": key, "value": clamp(value, *ranges[key])}
            for key, value in values.items()
            if key in ranges
        ]
        active = valid or bool(values)
        if active and not payload:
            raise RuntimeError("No available VTS default tracking parameters")
        return active, payload, sleep_mode, valid, asleep, preview

    def _idle(
        self,
        client,
        sleep_mode,
        release_pending,
        ranges,
        now,
        last_idle_request,
        idle_injection_supported,
    ):
        client.drain_live()
        # Stop updating values so parameter ownership expires after 1s.
        # VTS error 450 can mean this version rejects empty injections.
        # https://github.com/DenchiSoft/VTubeStudio/blob/master/Files/ErrorID.cs
        if sleep_mode:
            # Signal loss once on a parameter we just drove.
            # Do not replay the motion or claim its inputs while asleep.
            if release_pending and "FaceAngleX" in ranges:
                release_pending = False
                try:
                    client.request(
                        "InjectParameterDataRequest",
                        {
                            "faceFound": False,
                            "mode": "set",
                            "parameterValues": [
                                {
                                    "id": "FaceAngleX",
                                    "value": 0.0,
                                    "weight": 0.0,
                                }
                            ],
                        },
                    )
                except APIError as exc:
                    if exc.code == 50:
                        raise
                    self.log(f"Sleep signal rejected, releasing tracking by timeout: {exc}")
                last_idle_request = now
            elif now - last_idle_request >= 1.0:
                client.request("APIStateRequest")
                last_idle_request = now
        elif now - last_idle_request >= 0.5:
            if idle_injection_supported:
                try:
                    client.request(
                        "InjectParameterDataRequest",
                        {
                            "faceFound": False,
                            "mode": "set",
                            "parameterValues": [],
                        },
                    )
                except APIError as exc:
                    if exc.code != 450:
                        raise
                    idle_injection_supported = False
            if not idle_injection_supported:
                client.request("APIStateRequest")
            last_idle_request = now
        with self.lock:
            self.state.tx_fps = 0.0
            self.diagnostics.idle()
        return release_pending, last_idle_request, idle_injection_supported

    def _stream(self, client, parameters, ranges, no_data_since):
        advanced_active = None
        registered_mode = None
        rig = model_support.Motion()
        playback = Playback(self.sleep_clip)
        active_model = None
        tick, count, deadline = time.monotonic(), 0, time.perf_counter()
        release_pending = False
        idle_injection_supported = True
        last_idle_request = 0.0

        def acknowledged(start, end):
            nonlocal tick, count
            count += 1
            with self.lock:
                self.diagnostics.acknowledged(start, end)
                self.state.sent += 1
                if end - tick >= 1:
                    self.state.tx_fps = count / (end - tick)
                    tick, count = end, 0

        while not self.stop_event.is_set():
            at_capacity = len(client.pending) == client.max_pending
            client.wait_for_slot(deadline)
            if at_capacity:
                skipped = int((time.perf_counter() - deadline) * self.settings.fps)
                if skipped > 0:
                    with self.lock:
                        self.diagnostics.missed_slots += skipped
                        self.diagnostics.capacity_skips += skipped
            with self.lock:
                model_key = self.state.compatibility.model_id
                if active_model != model_key or playback.clip is not self.sleep_clip:
                    active_model = model_key
                    rig = model_support.Motion()
                    playback = Playback(self.sleep_clip)
                mode = (
                    self.settings.advanced_mode,
                    self.settings.advanced_mode and self.settings.mouth_engine,
                    self.settings.advanced_mode
                    and self.settings.mouth_engine
                    and self.settings.articulation_v2,
                    self.settings.independent_inputs,
                )
            if registered_mode != mode:
                registered_mode = mode
                advanced_active = mode[0]
                ranges = self._register_mode(client, parameters, mode)
            # Sample only after waiting for capacity and making control requests.
            now = time.monotonic()
            frame_start = time.perf_counter()
            active, payload, sleep_mode, valid, asleep, preview = self._live_pose(
                now, model_key, rig, playback, no_data_since, advanced_active, ranges
            )
            if active:
                release_pending = True
                injection_started = time.monotonic()
                queued = client.send_live(
                    {
                        "faceFound": True,
                        "mode": "set",
                        "parameterValues": payload,
                    },
                    acknowledged,
                )
                with self.lock:
                    if queued:
                        self.diagnostics.sent_frame(injection_started, self.mapped_received)
                    else:
                        # Never queue this sample for later transmission.
                        self.diagnostics.missed_slots += 1
                        self.diagnostics.capacity_skips += 1
                    if time.monotonic() - tick >= 1 and count == 0:
                        self.state.tx_fps = 0.0
                        tick = time.monotonic()
            else:
                release_pending, last_idle_request, idle_injection_supported = self._idle(
                    client,
                    sleep_mode,
                    release_pending,
                    ranges,
                    now,
                    last_idle_request,
                    idle_injection_supported,
                )
                tick, count = time.monotonic(), 0
            status = (
                "VTS connected - demo data"
                if self.settings.demo
                else (
                    "VTS connected - driving model"
                    if valid
                    else (
                        "VTS connected - holding pose (phone data interrupted)"
                        if active
                        else "VTS connected - Auto Sleep: tracking released"
                        if sleep_mode and self.held_values
                        else "VTS connected - waiting for phone data"
                    )
                )
            )
            if asleep:
                status = (
                    "VTS connected - Sleep preview"
                    if preview
                    else "VTS connected - Playing sleep motion"
                )
            self._status(status, True)
            deadline, missed = pace_frame(
                deadline,
                time.perf_counter(),
                self.settings.fps,
                started=frame_start,
            )
            if missed and active:
                with self.lock:
                    self.diagnostics.missed_slots += missed
