from __future__ import annotations

import argparse
import sys
import threading
import time
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from queue import Empty, SimpleQueue
from tkinter import filedialog, messagebox, ttk

import interface as ui
import model_motion
import privacy
import model_support
from advanced import RANGES
from bridge import Bridge, Settings, Storage
from calibration import STEPS, apply_calibration, summarize
from hotkeys import (
    KEYS,
    MODIFIERS,
    GlobalHotkey,
    Hotkey,
    load_hotkey,
    next_blink_sync,
    save_hotkey,
)
from identity import NAME, VERSION
from performance_report import PerformanceReport
from phone import Discovery, Phone, local_addresses
from presets import PRESETS, apply_preset
from safe_files import export_json
from streaming import StreamingStore, apply_profile

ORIENTATION_CHOICES = {
    "portrait": "Portrait / No Correction",
    "landscape_left": "Landscape - Camera Left",
    "landscape_right": "Landscape - Camera Right",
    "upside_down": "Upside Down - Camera Bottom",
}
BLINK_SYNC_CHOICES = {
    "never": "Never",
    "always": "Always",
    "when_turning": "When Turning",
}
TRACKING_LOST_CHOICES = {
    "sleep": "Auto Sleep",
    "hold": "Hold Pose",
    "idle": "Return to Idle",
}


HELP = """Getting started

1. Open VTube Studio and load your Live2D model. Enable Allow Plugin API access (default port 8001).
2. On a trusted private network, click Copy IP. With multiple adapters, use Show to select the PC address on your phone’s network. In Live Link Face, select Live Link (ARKit), enable Stream Head Rotation, and add the PC IP and UDP port under Live Link > Add Target. Return to the main screen and enable LIVE.
3. Click Start tracking. Remember your phone once and allow Mimovira in VTube Studio. Each remembered device reconnects automatically. Stop the old stream before switching phones. Device IDs are self-reported and UDP is unencrypted.
4. Face the phone with a natural posture, eyes naturally open and looking straight ahead, then click Calibrate. This sets neutral head pose, gaze and eye openness. Do not close your eyes or open them excessively during calibration.

Dashboard frame rates

Phone FPS counts incoming phone frames. Tracking FPS counts tracking updates. VTS FPS shows the render rate reported by VTube Studio. A dash means there is no recent reading.

Eye and expression tuning

Calibrate with relaxed eyes. Resting Open defaults to 0.76. Watch Left Eye and Right Eye in Live inputs as you narrow or widen your eyes. Eye Open Gain changes sensitivity and Blink Gain changes how easily your lids close. Animated Eyelids separates blink detection from the visual lid animation. Partial Lid Smooth controls analog squints (and legacy eye smoothing if animation is disabled). Mouth Gain adjusts opening; Smile Gain adjusts smile and smiling eyes; Brow Gain adjusts raised and furrowed brows without changing neutral brows.

Blink sync and tracking loss

Never preserves independent blinking. Always synchronizes both eyes to the more closed eye in Animated Eyelids mode; legacy mode averages unless Fast Blink Detection is enabled. With Eye Occlusion Hold enabled, When Turning uses independent held-eye tracking instead of copying the more open eye. Disable Eye Occlusion Hold for the legacy behavior. Use Never for independent winks. After one second without valid phone data, Hold Pose keeps the last frame; Return to Idle releases inputs to VTS. Auto Sleep drives a model-specific or built-in sleep motion after one second without packets or two seconds of exactly repeated poses. Tracking resumes automatically. Stop always releases inputs. ARKit UDP has no face-presence flag. Import a compatible tracking-loss motion under Motion. VTS webcam A/B algorithms do not apply to this ARKit bridge.

Smoothing and saving

Studio Motion adds independent gaze smoothing and motion presets in Tracking > Eyes. Higher smoothing is steadier; lower values respond faster; zero disables smoothing. Overall smoothing defaults to 100 ms (mouth smoothing capped at 25 ms); Partial Lid Smooth defaults to 30 ms for new desktop settings. Animated Eyelids defaults to 65 ms close, 115 ms open and 16 ms closed hold. Changes are applied immediately and saved automatically. Save Settings saves tuning and calibration immediately. Restore Defaults resets gains, smoothing, inversion and tracking options while retaining ports, FPS, orientation and calibration.

Phone orientation

Choose the position of the front camera as you face the phone. Recalibrate after moving or rotating it. Use Portrait / No Correction if the incoming orientation is already correct. Orientation correction affects head rotation axes, not facial eye or mouth directions.

Troubleshooting

No phone data: check IP, UDP port, LIVE, ARKit mode and iOS local network permission. Limit Windows Firewall to the phone IPv4 and UDP port on Private networks only. If the phone address changes, check any address-specific firewall rule. If the PC address changes, stop tracking, click Refresh IP and update the target in Live Link Face. If Unreal Engine occupies UDP 11111, change both ends to 11112.
VTS not connected: check the API switch and port; approve the plugin in VTS. If denied, stop and start again.
Values change but model does not move: check VTS input mappings (FaceAngleX/Y/Z, EyeOpenLeft/Right, MouthOpen, MouthSmile). The model must have corresponding bindings; advanced mouth or tongue movement requires model support. Stop competing tracking plugins.
Reversed head or gaze: use inversion or Swap Eyes in tuning. Head angles are converted from radians to degrees by default.
Demo Motion uses synthetic data to test VTS, not phone connectivity. It defaults to off on restart.
This app receives ARKit UDP without Unreal Engine. MetaHuman Animator mode is unsupported. Only the optional model link tools can edit model files. The data folder is private. Windows saves authorization using current-user DPAPI.
"""


class App:
    def __init__(self, root: tk.Tk, storage: Storage):
        self.root, self.storage = root, storage
        error = None
        try:
            self.settings = storage.load_settings()
        except (ValueError, TypeError, OSError) as exc:
            self.settings = Settings.desktop()
            error = str(exc)
        self.engine = Bridge(self.settings, storage)
        self.streaming = StreamingStore(storage)
        self.eye_job = None
        self.motion_job = None
        self.last_profile_model = None
        self.last_profile_display = None
        self.ready = False
        self.stopping = False
        self.controls_running = False
        self.closing = False
        self.save_job = None
        self.last_logs = ""
        self.cpu_sample = (time.monotonic(), time.process_time())
        self.cpu_percent = None
        self.addresses = []
        self.address_results = None
        self.start_when_ready = False
        self.restart_phone = False
        self._phone_dialog = False
        self.root.title(f"{NAME}  ·  {VERSION}")
        width = min(1280, max(640, self.root.winfo_screenwidth() - 80))
        height = min(850, max(560, self.root.winfo_screenheight() - 90))
        self.root.geometry(f"{width}x{height}+40+10")
        self.root.minsize(min(960, width), min(650, height))
        self.root.configure(bg="#111119")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.hotkey_config = load_hotkey(storage)
        except (OSError, ValueError, TypeError):
            self.hotkey_config = Hotkey(enabled=False)
            self.engine.log("Could not load the saved hotkey.")
        self.hotkeys = GlobalHotkey()
        self.performance = PerformanceReport()
        self.root.after(1000, self.sample_performance)
        self._style()
        self._build()
        self.refresh_addresses()
        self.ready = True
        if self.streaming.recovery:
            self.profile_status.set("Profile file damaged. Review recovery in Data & privacy.")
            self.engine.log("Profiles are read-only. Recovery copy saved. Open Data & privacy.")
            self.show_page("Profiles")
        _, status = self.hotkeys.configure(self.hotkey_config)
        self.hotkey_status.set(status)
        self.root.after(30, self.poll_hotkey)
        if error:
            self.engine.log("Could not load settings. Defaults in use.")
        self.engine.log(
            "Enable the VTS plugin API and connect; use Live Link (ARKit) on your phone."
        )
        self.root.bind(
            "<Control-Shift-C>",
            lambda _: self.calibrate() if self.engine.running else None,
        )
        self.root.bind("<Control-Shift-S>", lambda _: self.save(show_error=True))
        self.root.bind("<Control-Shift-M>", lambda _: self.root.iconify())
        self.root.after(100, self.tick)
        if self.streaming.auto_connect and not error and not self.streaming.recovery:
            self.root.after(
                300,
                lambda: (
                    self.start()
                    if not self.closing and not self.engine.running
                    else None
                ),
            )

    def _style(self):
        ui.setup(self)

    def _build(self):
        specs = [
            ("Dashboard", "Manage your tracking session and connection."),
            ("Tracking", "Fine-tune movement and monitor live inputs."),
            ("Calibration", "Personalize tracking to your face"),
            ("Advanced", "Manage extra expression inputs."),
            ("Compatibility", "Check inputs available on your model."),
            ("Profiles", "Model settings, backups and startup options."),
            ("Performance", "Local timing, connection quality and resource usage"),
            ("Setup Guide", "Connect your phone and VTube Studio."),
            ("Connection Log", "Diagnostics and connection events"),
        ]
        ui.shell(self, VERSION, specs)
        ui.dashboard(self)
        self._adjust(self.pages["Tracking"])
        self._smart_tab(self.pages["Calibration"])
        self._advanced_tab(self.pages["Advanced"])
        self._compat_tab(self.pages["Compatibility"])
        self._profiles_tab(self.pages["Profiles"])
        self._performance_tab(self.pages["Performance"])
        help_tab = self.pages["Setup Guide"]
        log_tab = self.pages["Connection Log"]
        help_text = tk.Text(
            help_tab,
            wrap="word",
            font=ui.font(14),
            bg="#111119",
            fg="#d4d3e4",
            relief="flat",
            padx=8,
            pady=8,
            insertbackground="#f4f3fa",
        )
        scroll = ttk.Scrollbar(help_tab, command=help_text.yview)
        help_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        help_text.pack(fill="both", expand=True)
        help_text.insert("1.0", HELP)
        help_text.configure(state="disabled")
        self.log_text = tk.Text(
            log_tab,
            wrap="word",
            font=ui.font(14),
            bg="#111119",
            fg="#d4d3e4",
            relief="flat",
            state="disabled",
            padx=6,
            pady=6,
        )
        log_scroll = ttk.Scrollbar(log_tab, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        log_scroll.pack(side="right", fill="y")
        self.log_text.pack(fill="both", expand=True)
        self.show_page("Dashboard")

    def _performance_tab(self, parent):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(0, 8))
        ttk.Label(row, text="Session health", style="Sub.TLabel").pack(side="left")
        ttk.Button(
            row, text="Save Performance Report", command=self.save_performance
        ).pack(side="right")
        ttk.Label(
            parent,
            text="Last 15 min in memory. Save before closing or restarting. No face data or IDs.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(0, 12))
        cards = ttk.Frame(parent)
        cards.pack(fill="x")
        self.health_vars = {}
        fields = (
            ("age", "FRAME AGE AT SEND"),
            ("ack", "VTS ACK TIME"),
            ("p95", "VTS ACK / P95"),
            ("jitter", "PHONE ARRIVAL JITTER"),
            ("cpu", "APP CPU / ONE CORE"),
            ("scan", "LAST MODEL SCAN"),
        )
        for i, (key, title) in enumerate(fields):
            col = i % 3
            cards.columnconfigure(col, weight=1, uniform="health")
            card = ttk.Frame(cards, style="Card.TFrame", padding=12)
            card.grid(row=i // 3, column=col, sticky="nsew", padx=4, pady=4)
            ttk.Label(card, text=title, style="MetricCaption.TLabel").pack(anchor="w")
            var = tk.StringVar(value="—")
            self.health_vars[key] = var
            ttk.Label(card, textvariable=var, style="Metric.TLabel").pack(
                anchor="w", pady=(5, 0)
            )
        panel = ttk.Frame(parent, style="Card.TFrame", padding=14)
        panel.pack(fill="x", pady=12)
        self.health_summary = tk.StringVar(
            value="Start a connection to collect session statistics."
        )
        ttk.Label(
            panel,
            textvariable=self.health_summary,
            style="Panel.TLabel",
            justify="left",
            wraplength=640,
        ).pack(anchor="w")
        self.health_advice = tk.StringVar(value="Waiting for data")
        ttk.Label(
            panel, textvariable=self.health_advice, style="Panel.TLabel", wraplength=640
        ).pack(anchor="w", pady=(10, 0))
        ttk.Label(
            parent,
            text="Frame age measures time since reception on this PC, not camera latency. ACK is a local API round trip, not display latency. Arrival gaps (100 ms or more) are not a packet-loss percentage. Missed slots indicate scheduling delays, not lost UDP packets. CPU is this Python process only, where 100% equals one logical core.",
            wraplength=650,
            style="Muted.TLabel",
            justify="left",
        ).pack(anchor="w", pady=8)

    def sample_performance(self):
        if self.closing:
            return
        try:
            self.performance.sample(self.engine, final=not self.engine.running)
        finally:
            self.root.after(1000, self.sample_performance)

    def save_performance(self):
        try:
            report = self.performance.export(VERSION)
        except ValueError as exc:
            messagebox.showinfo("Performance", str(exc))
            return
        path = filedialog.asksaveasfilename(
            initialfile=f"{NAME}-performance.json",
            defaultextension=".json",
            filetypes=[("JSON report", "*.json")],
        )
        if path:
            try:
                export_json(path, report, self.storage.directory)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Performance", str(exc))

    def refresh_health(self, state):
        h = state.health
        now, cpu = time.monotonic(), time.process_time()
        old_now, old_cpu = self.cpu_sample
        if now - old_now >= 1:
            self.cpu_percent = max(0, (cpu - old_cpu) / (now - old_now) * 100)
            self.cpu_sample = now, cpu
        for key, value in (
            ("age", h.frame_age_ms),
            ("ack", h.ack_ms),
            ("p95", h.ack_p95_ms),
            ("jitter", h.jitter_ms),
            ("scan", h.scan_ms),
        ):
            self._display(
                self.health_vars[key], "—" if value is None else f"{value:.1f} ms"
            )
        self._display(
            self.health_vars["cpu"],
            "—" if self.cpu_percent is None else f"{self.cpu_percent:.1f}%",
        )
        cadence = (
            "—"
            if h.send_interval_p95_ms is None
            else f"{h.send_interval_p95_ms:.1f} / {h.send_interval_max_ms:.1f} ms"
        )
        self._display(
            self.health_summary,
            f"Send interval P95 / max (last 120): {cadence}\nPhone gaps ≥100 ms: {h.gaps}    |    Longest: {h.longest_gap_ms:.0f} ms\nMissed send slots: {h.missed_slots}    |    Successful VTS reconnects: {h.reconnects}\nValid packets: {state.received}    |    Invalid packets: {state.invalid}    |    Rate-limited: {state.dropped_excess}    |    Acknowledged sends: {state.sent}",
        )
        if not self.engine.running:
            advice = "Offline — start a connection."
        elif not state.connected:
            advice = "VTS unavailable — check API access or authorization."
        elif self.demo_var.get():
            advice = "Demo mode — no phone timing is measured."
        elif not state.last_received or now - state.last_received > 1:
            advice = (
                "Waiting for live phone data — check Wi-Fi, LIVE and the target IP."
            )
        elif h.ack_p95_ms is not None and h.ack_p95_ms > 1000 / self.settings.fps:
            advice = "VTS ACK latency exceeds one send interval. Check ACK FPS and send interval P95; two live requests may overlap without queuing extra poses."
        elif h.jitter_ms is not None and h.jitter_ms > 10:
            advice = "Phone packet timing varies. Check the local Wi-Fi connection."
        else:
            advice = "Live — monitor the timing values during your stream."
        self._display(self.health_advice, advice)

    def _profiles_tab(self, parent):
        panel = ttk.Frame(parent, style="Card.TFrame", padding=18)
        panel.pack(fill="x", pady=(0, 12))
        header = ttk.Frame(panel, style="Panel.TFrame")
        header.pack(fill="x")
        ttk.Label(header, text="MODEL PROFILE", style="MetricCaption.TLabel").pack(
            side="left"
        )
        self.privacy_button = ttk.Button(header, text="Data & privacy", style="Compact.TButton",
                   command=lambda: privacy.manage(self))
        self.privacy_button.pack(side="right")
        self.profile_model_text = tk.StringVar(value="Waiting for model detection")
        ttk.Label(
            panel,
            textvariable=self.profile_model_text,
            style="Panel.TLabel",
            font=ui.font(18, True),
            wraplength=650,
        ).pack(anchor="w", pady=6)
        self.profile_status = tk.StringVar(
            value="Save your tuning and calibration for the loaded model."
        )
        ttk.Label(
            panel,
            textvariable=self.profile_status,
            style="Panel.TLabel",
            wraplength=650,
        ).pack(anchor="w", pady=4)
        actions = ttk.Frame(panel, style="Panel.TFrame")
        actions.pack(fill="x", pady=8)
        self.profile_save = ttk.Button(
            actions,
            text="Save for this model",
            command=self.save_model_profile,
            state="disabled",
        )
        self.profile_save.pack(side="left")
        self.profile_load = ttk.Button(
            actions,
            text="Load saved profile",
            command=self.load_model_profile,
            state="disabled",
        )
        self.profile_load.pack(side="left", padx=8)
        self.profile_delete = ttk.Button(
            actions,
            text="Delete profile",
            command=self.delete_model_profile,
            state="disabled",
        )
        self.profile_delete.pack(side="left")
        options = ttk.Frame(parent, padding=6)
        options.pack(fill="x")
        self.auto_profile_var = tk.BooleanVar(value=self.streaming.auto_load)
        self.auto_connect_var = tk.BooleanVar(value=self.streaming.auto_connect)
        ttk.Checkbutton(
            options,
            text="Automatically load saved profile when model changes",
            variable=self.auto_profile_var,
            command=self.save_streaming_preferences,
        ).pack(anchor="w", pady=4)
        ttk.Checkbutton(
            options,
            text="Start connection when the app opens",
            variable=self.auto_connect_var,
            command=self.save_streaming_preferences,
        ).pack(anchor="w", pady=4)
        ttk.Label(
            options,
            text="Tracking resumes automatically when the phone and VTS reconnect.",
            style="Muted.TLabel",
            wraplength=650,
        ).pack(anchor="w", pady=8)
        backups = ttk.Frame(parent, style="Card.TFrame", padding=18)
        backups.pack(fill="x", pady=4)
        ttk.Label(backups, text="PORTABLE BACKUP", style="MetricCaption.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            backups,
            text="Includes settings, calibration and model profiles. Excludes API tokens, phone addresses and tracking recordings.",
            style="Panel.TLabel",
            wraplength=650,
        ).pack(anchor="w", pady=8)
        row = ttk.Frame(backups, style="Panel.TFrame")
        row.pack(fill="x")
        ttk.Button(row, text="Export backup", command=self.export_backup).pack(
            side="left"
        )
        ttk.Button(row, text="Import backup", command=self.import_backup).pack(
            side="left", padx=8
        )
        ttk.Label(
            parent,
            text="App shortcuts: Ctrl+Shift+C — calibrate   |   Ctrl+Shift+S — save   |   Ctrl+Shift+M — minimize",
            style="Muted.TLabel",
            wraplength=680,
        ).pack(anchor="w", pady=8)

    def save_streaming_preferences(self):
        try:
            self.streaming.preferences(self.auto_profile_var.get(), self.auto_connect_var.get())
        except (ValueError, OSError) as exc:
            self.auto_profile_var.set(self.streaming.auto_load)
            self.auto_connect_var.set(self.streaming.auto_connect)
            self.profile_status.set("Changes not saved.")
            messagebox.showerror("Streaming preferences", str(exc))

    def apply_settings(self, candidate, *, persisted=False):
        candidate.validate()
        if not persisted:
            self.storage.save_settings(candidate)
        self.smart_cancel()
        if self.save_job:
            self.root.after_cancel(self.save_job)
            self.save_job = None
        self.settings = candidate
        self.engine.update_settings(candidate)
        with self.engine.lock:
            self.engine.reset_mapper = True
            self.engine.test_value = None
        self.ready = False
        try:
            self.udp_var.set(str(candidate.udp_port))
            self.vts_var.set(str(candidate.vts_port))
            self.fps_var.set(str(candidate.fps))
            self.demo_var.set(candidate.demo)
            self.orientation_var.set(ORIENTATION_CHOICES[candidate.phone_orientation])
            self.advanced_var.set(candidate.advanced_mode)
            for key, (var, _) in self.tuning.items():
                var.set(getattr(candidate, key))
                self.tune(key)
            for key, var in self.switches.items():
                var.set(getattr(candidate, key))
            for key, (var, _, choices) in self.tracking_choices.items():
                value = getattr(candidate, key)
                if key in ("raise_action", "tilt_action"):
                    choices[value] = value
                var.set(choices[value])
            self.last_actions = None
        finally:
            self.ready = True
        self.settings_status.set("Settings saved")

    def save_model_profile(self):
        model = self.engine.snapshot().compatibility
        try:
            if model.model_id in self.streaming.profiles and not messagebox.askyesno(
                "Update profile", "Replace the saved tuning for this model?"
            ):
                return
            self.streaming.put(model.model_id, model.model, self.read_settings())
            self.profile_status.set("Profile saved for " + model.model)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("Save profile", str(exc))

    def load_model_profile(self, automatic=False):
        model = self.engine.snapshot().compatibility
        entry = self.streaming.profiles.get(model.model_id)
        if not entry:
            return
        try:
            self.apply_settings(apply_profile(self.read_settings(), entry["settings"]))
            self.profile_status.set(
                ("Automatically loaded " if automatic else "Loaded ") + entry["name"]
            )
            self.engine.log("Model profile loaded.")
        except (OSError, ValueError, TypeError) as exc:
            self.profile_status.set("Profile load failed: " + str(exc))
            self.engine.log("Profile not loaded. Check Profiles.")

    def delete_model_profile(self):
        model = self.engine.snapshot().compatibility
        if model.model_id in self.streaming.profiles and messagebox.askyesno(
            "Delete profile",
            "Delete the saved profile for this model? Current tuning is unchanged.",
        ):
            try:
                self.streaming.delete(model.model_id)
                self.profile_status.set("Profile deleted")
            except (OSError, ValueError) as exc:
                messagebox.showerror("Delete profile", str(exc))

    def refresh_profiles(self, state):
        model = state.compatibility
        key = model.model_id if state.connected else ""
        saved = key in self.streaming.profiles
        signature = (key, model.model, saved)
        if signature != self.last_profile_display:
            self.last_profile_display = signature
            self.profile_model_text.set(
                model.model if key else "Waiting for model detection"
            )
            self.profile_save.configure(state="normal" if key else "disabled")
            for btn in (self.profile_load, self.profile_delete):
                btn.configure(state="normal" if saved else "disabled")
        # Do not reload on transient disconnects, which would erase unsaved tuning.
        if key and key != self.last_profile_model:
            self.last_profile_model = key
            if saved and self.auto_profile_var.get():
                self.load_model_profile(automatic=True)
            else:
                self.profile_status.set(
                    "Saved profile available"
                    if saved
                    else "No saved profile; current tuning retained."
                )

    def export_backup(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON backup", "*.json")],
            initialfile=f"{NAME}-backup.json",
        )
        if path:
            try:
                self.streaming.export(path, self.read_settings())
                self.profile_status.set("Backup exported")
            except (OSError, ValueError, TypeError) as exc:
                messagebox.showerror("Export backup", str(exc))

    def import_backup(self):
        if self.engine.running:
            messagebox.showinfo(
                "Import backup", "Stop tracking before importing a backup."
            )
            return
        path = filedialog.askopenfilename(filetypes=[("JSON backup", "*.json")])
        if not path:
            return
        try:
            candidate, profiles, auto_load, auto_connect = self.streaming.read_backup(
                path
            )
            if not messagebox.askyesno(
                "Import backup",
                f"Replace all settings and {len(self.streaming.profiles)} current profiles?\n\n"
                f"Phone UDP port   {self.settings.udp_port} → {candidate.udp_port}\n"
                f"VTS API port   {self.settings.vts_port} → {candidate.vts_port}\n"
                f"Auto-connect on next launch   {'On' if auto_connect else 'Off'}\n"
                f"Auto-load profiles   {'On' if auto_load else 'Off'}\n"
                f"Incoming profiles   {len(profiles)}\n\n"
                "Phone approval and VTS credentials stay on this computer.",
            ):
                return
            self.streaming.restore(candidate, profiles, auto_load, auto_connect)
            self.apply_settings(candidate, persisted=True)
            self.auto_profile_var.set(auto_load)
            self.auto_connect_var.set(auto_connect)
            self.last_profile_model = None
            self.profile_status.set("Backup imported")
        except (OSError, ValueError, TypeError) as exc:
            self.profile_status.set("Import failed. Review the error before retrying.")
            messagebox.showerror("Import backup", str(exc))

    def _queue_layout(self, event):
        # One pending update per burst, without delaying the final size.
        if (
            not self.closing
            and self.resize_job is None
            and (event.width, event.height) != self.page_size
        ):
            self.resize_job = self.host.after(32, self._layout_page)

    def _layout_page(self):
        self.resize_job = None
        if self.closing or self.active_page is None:
            return
        size = self.host.winfo_width(), self.host.winfo_height()
        if min(size) <= 1 or size == self.page_size:
            return
        self.pages[self.active_page].place(x=0, y=0, width=size[0], height=size[1])
        self.page_size = size

    def show_page(self, name):
        if self.active_page == name:
            return
        if self.active_page is not None:
            self.pages[self.active_page].place_forget()
        if self.resize_job is not None:
            self.host.after_cancel(self.resize_job)
            self.resize_job = None
        self.active_page = name
        self.page_size = None
        self._layout_page()
        self.page_title.set(name)
        self.page_subtitle.set(self.page_descriptions[name])
        for key, button in self.nav.items():
            button.configure(
                image=self.icons[ui.nav_icon(key, key == name)],
                style="Selected.Nav.TButton" if key == name else "Nav.TButton",
            )

    def _compat_tab(self, parent):
        self.compat_summary = tk.StringVar(
            value="Connect to VTube Studio to inspect the model"
        )
        ttk.Label(parent, textvariable=self.compat_summary, wraplength=645).pack(
            anchor="w", pady=4
        )
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text="AUTO SCAN EVERY 15 S", style="Muted.TLabel").pack(
            side="left"
        )
        ttk.Button(row, text="Test Selected", command=self._test_compat).pack(
            side="left", padx=6
        )
        ttk.Label(
            parent,
            text="Automatically checks the loaded model, parameter IDs and available tracking inputs. Rig movement and bindings cannot be verified by this API.",
            wraplength=645,
        ).pack(anchor="w", pady=4)
        self.compat_table = ttk.Treeview(
            parent, columns=("id", "status"), show="tree headings", height=10
        )
        self.compat_table.heading("#0", text="Expression")
        self.compat_table.heading("id", text="Detected Live2D output IDs")
        self.compat_table.heading("status", text="Detection / Input status")
        self.compat_table.column("#0", width=140)
        self.compat_table.column("id", width=270)
        self.compat_table.column("status", width=220)
        scroll = ttk.Scrollbar(parent, command=self.compat_table.yview)
        scroll.pack(side="right", fill="y")
        self.compat_table.configure(yscrollcommand=scroll.set)
        self.compat_table.pack(fill="both", expand=True)
        from compatibility import FEATURES

        for key in FEATURES:
            self.compat_table.insert(
                "", "end", iid=key, text=key, values=("—", "Waiting")
            )
        self.last_compat_display = None

    def _test_compat(self):
        selected = self.compat_table.selection()
        if not selected:
            messagebox.showinfo("Test", "Select an expression first.")
            return
        key = selected[0]
        state = self.engine.snapshot()
        if (
            not state.connected
            or not self.advanced_var.get()
            or key not in state.available
        ):
            messagebox.showinfo(
                "Test", "Enable advanced mode and wait for the input to register first."
            )
            return
        self.test_name.set(key)
        self.test_amount.set(-1 if key == "MouthPucker" else RANGES[key][1])
        self.test_advanced()

    def _refresh_compat(self, state):
        report = state.compatibility
        signature = (report, state.available, state.connected, self.advanced_var.get())
        if signature == self.last_compat_display:
            return
        self.last_compat_display = signature
        matches = dict(report.matches)
        count = sum(bool(ids) for ids in matches.values())
        from compatibility import recommendation_text

        headline, advice = recommendation_text(
            report, state.connected, state.available, self.advanced_var.get()
        )
        self.dashboard_compat.set(
            (headline if state.connected else "View compatibility") + "   →"
        )
        self.compat_summary.set(
            f"{report.model or 'Model'} | {headline}\n{advice}\n{count}/{len(self.compat_table.get_children())} advanced features detected; {report.count} Live2D parameters.\n{report.note}"
        )
        for key in self.compat_table.get_children():
            ids = matches.get(key, ())
            status = (
                ("Detected" if ids else "Not detected") if report.matches else "Unknown"
            )
            if ids:
                status += (
                    " / input ready"
                    if self.advanced_var.get() and key in state.available
                    else " / input not active"
                )
            self.compat_table.item(key, values=(", ".join(ids) or "—", status))

    def _advanced_tab(self, parent):
        self.advanced_var = tk.BooleanVar(value=self.settings.advanced_mode)
        self.switches["advanced_mode"] = self.advanced_var
        ttk.Checkbutton(
            parent,
            text="Enable additional facial inputs (experimental)",
            variable=self.advanced_var,
            command=self.changed,
        ).pack(anchor="w")
        ttk.Label(
            parent,
            text="Standard mode is the default. Stop other tracking plugins first. Map inputs in VTS Model Settings.",
            wraplength=645,
        ).pack(anchor="w", pady=5)
        self.advanced_model = tk.StringVar(value="Connect to inspect model")
        ttk.Label(parent, textvariable=self.advanced_model, wraplength=645).pack(
            anchor="w", pady=4
        )
        row = ttk.Frame(parent)
        row.pack(fill="x")
        self.test_name = tk.StringVar(value="JawOpen")
        ttk.Combobox(
            row,
            textvariable=self.test_name,
            values=tuple(RANGES),
            state="readonly",
            width=22,
        ).pack(side="left")
        self.test_amount = tk.DoubleVar(value=1)
        ttk.Scale(row, variable=self.test_amount, from_=-1, to=1).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(row, text="Test for 3 seconds", command=self.test_advanced).pack(
            side="left"
        )
        ttk.Button(row, text="Cancel test", command=self.cancel_advanced).pack(
            side="left"
        )
        self.advanced_table = ttk.Treeview(
            parent, columns=("value", "status"), show="tree headings", height=9
        )
        self.advanced_table.heading("#0", text="Input / raw ARKit channel")
        self.advanced_table.heading("value", text="Value")
        self.advanced_table.heading("status", text="VTS status")
        self.advanced_table.column("#0", width=230)
        self.advanced_table.column("value", width=80)
        self.advanced_table.column("status", width=170)
        scroll = ttk.Scrollbar(parent, command=self.advanced_table.yview)
        scroll.pack(side="right", fill="y")
        self.advanced_table.configure(yscrollcommand=scroll.set)
        self.advanced_table.pack(fill="both", expand=True)
        from livelink import BLENDSHAPES

        for k in RANGES:
            self.advanced_table.insert("", "end", iid="out:" + k, text=k)
        for k in BLENDSHAPES:
            self.advanced_table.insert("", "end", iid="raw:" + k, text="Raw: " + k)

    def test_advanced(self):
        if not self.engine.snapshot().connected or not self.advanced_var.get():
            messagebox.showinfo("Test", "Connect VTS and enable advanced mode first.")
            return
        k = self.test_name.get()
        lo, hi = RANGES[k]
        if k not in self.engine.snapshot().available:
            messagebox.showinfo(
                "Test",
                "This input is not active. Enable the relevant engine and wait for registration.",
            )
            return
        with self.engine.lock:
            self.engine.test_value = (
                k,
                max(lo, min(hi, self.test_amount.get())),
                time.monotonic() + 3,
            )

    def cancel_advanced(self):
        with self.engine.lock:
            self.engine.test_value = None

    def _smart_tab(self, parent):
        self.smart_index = 0
        self.smart_data = {}
        self.smart_busy = False
        self.smart_generation = 0
        self._displayed_inputs = {}
        self.smart_source = None
        self.smart_status = tk.StringVar(
            value="Connect your phone, then start calibration."
        )
        self.smart_raw = tk.StringVar(value="Waiting for live ARKit data")
        panel = ttk.Frame(parent, style="Card.TFrame", padding=20)
        panel.pack(fill="x")
        ttk.Label(panel, text="GUIDED SETUP", style="MetricCaption.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            panel,
            text="Calibrate in five poses",
            style="Panel.TLabel",
            font=ui.font(20, True),
        ).pack(anchor="w", pady=(6, 4))
        ttk.Label(
            panel,
            text="Your settings change only after all five poses pass.",
            style="Quiet.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            panel, textvariable=self.smart_status, style="Panel.TLabel", wraplength=610
        ).pack(anchor="w", pady=16)
        row = ttk.Frame(panel, style="Panel.TFrame")
        row.pack(anchor="w")
        self.smart_button = ttk.Button(
            row, text="Start Wizard", command=self.smart_next, style="Accent.TButton"
        )
        self.smart_button.pack(side="left")
        ttk.Button(row, text="Cancel / Restart", command=self.smart_cancel).pack(
            side="left", padx=8
        )
        live = ttk.Frame(parent, style="Card.TFrame", padding=20)
        live.pack(fill="x", pady=14)
        ttk.Label(live, text="LIVE ARKIT VALUES", style="MetricCaption.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            live,
            textvariable=self.smart_raw,
            style="Panel.TLabel",
            justify="left",
            wraplength=610,
        ).pack(anchor="w", pady=(10, 0))
        ttk.Label(
            parent,
            text="Calibration saves locally and keeps your head offsets and inversion settings.",
            style="Muted.TLabel",
            wraplength=650,
        ).pack(anchor="w")

    def smart_cancel(self):
        self.smart_generation += 1
        self.smart_index = 0
        self.smart_data = {}
        self.smart_source = None
        self.smart_busy = False
        self.smart_button.configure(text="Start Wizard", state="normal")
        self.smart_status.set("Wizard reset. Existing calibration unchanged.")

    def smart_next(self):
        if self.smart_busy:
            return
        if not self.engine.running or self.demo_var.get():
            self.smart_status.set(
                "Connect a real phone first; demo data cannot be calibrated."
            )
            return
        if (
            not self.smart_data
            and self.smart_index == 0
            and self.smart_button.cget("text") == "Start Wizard"
        ):
            self.smart_status.set("1/5  " + STEPS[0][1])
            self.smart_button.configure(text="Capture Pose")
            return
        kind, prompt = STEPS[self.smart_index]
        with self.engine.lock:
            source = self.engine.selected_source
        if self.smart_index and source != self.smart_source:
            self.smart_cancel()
            self.smart_status.set("Phone source changed. Restart the wizard.")
            return
        self.smart_source = source
        self.smart_busy = True
        self.smart_button.configure(state="disabled")
        self.smart_status.set(
            prompt + (" Capturing after 2 seconds. Hold for another 1.5 seconds.")
        )
        generation = self.smart_generation
        start = time.monotonic() + 2

        def finish():
            if generation != self.smart_generation or self.closing:
                return
            try:
                with self.engine.lock:
                    frames = [
                        f
                        for t, f in self.engine.calibration_frames
                        if start <= t <= start + 1.5
                    ]
                    recent = self.engine.latest
                    current_source = self.engine.selected_source
                if current_source != source:
                    raise ValueError(
                        "Phone source changed; cancel and restart the wizard."
                    )
                if (
                    not self.engine.running
                    or not recent
                    or time.monotonic() - recent[1] > 0.5
                ):
                    raise ValueError("Phone disconnected; retry this pose.")
                unique = {f.frame_number: f for f in frames}
                data = {**self.smart_data, **summarize(list(unique.values()), kind)}
                if kind == "eyes_closed" and any(
                    c - z < 0.05
                    for c, z in zip(data["blink_closed"], data["blink_zero"])
                ):
                    raise ValueError(
                        "Eye closure too small; retry with both eyes closed."
                    )
                if kind == "neutral" and any(z >= 0.9 for z in data["blink_zero"]):
                    raise ValueError("Keep eyes naturally open; retry.")
                if kind == "mouth_open" and data["jaw_high"] - data["jaw_low"] < 0.05:
                    raise ValueError("Mouth opening too small; retry.")
                if self.smart_index == len(STEPS) - 1:
                    candidate = apply_calibration(self.read_settings(), data)
                    self.storage.save_settings(candidate)
                    self.settings = candidate
                    self.engine.update_settings(candidate)
                    with self.engine.lock:
                        self.engine.reset_mapper = True
                    self.ready = False
                    try:
                        for key, (var, _) in self.tuning.items():
                            var.set(getattr(candidate, key))
                            self.tune(key)
                        for key, var in self.switches.items():
                            var.set(getattr(candidate, key))
                    finally:
                        self.ready = True
                    self.smart_cancel()
                    self.smart_status.set(
                        "Calibration complete and saved. Try blinking, opening your mouth and moving your head."
                    )
                    self.engine.log("Smart calibration completed and saved.")
                else:
                    self.smart_data = data
                    self.smart_index += 1
                    self.smart_status.set(
                        f"{self.smart_index + 1}/5  " + STEPS[self.smart_index][1]
                    )
            except (ValueError, KeyError, OSError, TypeError) as exc:
                self.smart_status.set(f"Retry step {self.smart_index + 1}: {exc}")
            finally:
                self.smart_busy = False
                self.smart_button.configure(state="normal")

        self.root.after(3550, finish)

    def _adjust(self, parent):
        parent.columnconfigure(0, weight=2, uniform="split")
        parent.columnconfigure(1, weight=3, uniform="split")
        parent.rowconfigure(0, weight=1)
        left, right_shell = (
            ttk.Frame(parent, style="Card.TFrame", padding=(12, 14)),
            ttk.Frame(parent),
        )
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        right_shell.grid(row=0, column=1, sticky="nsew")
        self.tuning_tabs = ttk.Notebook(right_shell)
        self.tuning_tabs.pack(fill="both", expand=True)
        pages = {}
        for name in ("Eyes", "Mouth", "Head", "Motion"):
            shell = ttk.Frame(self.tuning_tabs)
            self.tuning_tabs.add(shell, text=name)
            canvas = tk.Canvas(
                shell, bg="#111119", highlightthickness=0, yscrollincrement=20
            )
            scroll = ttk.Scrollbar(shell, command=canvas.yview)
            canvas.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            canvas.pack(side="left", fill="both", expand=True)
            page = ttk.Frame(canvas, padding=8)
            window = canvas.create_window((0, 0), window=page, anchor="nw")

            def update_region(event, c=canvas):
                size = event.width, event.height
                if size != getattr(c, "_content_size", None):
                    c._content_size = size
                    c.configure(scrollregion=(0, 0, *size))

            def fit_width(event, c=canvas, w=window):
                if event.width != getattr(c, "_inner_width", None):
                    c._inner_width = event.width
                    c.itemconfigure(w, width=event.width)

            page.bind("<Configure>", update_region)
            canvas.bind("<Configure>", fit_width)
            pages[name] = (page, canvas)
        self._live_inputs(left)
        self._tracking_options(pages)
        self._sliders(pages)
        self._motion_switches(pages)
        self._scroll_bindings(pages)

    def _live_inputs(self, left):
        ttk.Label(
            left, text="Live inputs", font=ui.font(17, True), style="Panel.TLabel"
        ).pack(anchor="w", pady=(0, 10))
        self.meters = {}
        self._displayed_meters = {}
        for key, label, low, high in (
            ("FaceAngleX", "Head Yaw", -30, 30),
            ("FaceAngleY", "Head Pitch", -30, 30),
            ("FaceAngleZ", "Head Roll", -30, 30),
            ("EyeOpenLeft", "Left Eye", 0, 1),
            ("EyeOpenRight", "Right Eye", 0, 1),
            ("MouthOpen", "Mouth Open", 0, 1),
            ("MouthSmile", "Mouth Form", -1, 1),
            ("CheekPuff", "Cheek Puff", 0, 1),
            ("Brows", "Brows", 0, 1),
        ):
            row = ttk.Frame(left, style="Panel.TFrame")
            row.pack(fill="x", pady=5)
            ttk.Label(row, style="Panel.TLabel", text=label, width=11).pack(side="left")
            number = tk.StringVar(value="—")
            ttk.Label(
                row, style="Panel.TLabel", textvariable=number, width=6, anchor="e"
            ).pack(side="right")
            progress = ttk.Progressbar(row, maximum=1.0, length=70)
            progress.pack(side="left", fill="x", expand=True, padx=(6, 10))
            self.meters[key] = (number, progress, low, high)
        calibrate = ttk.Frame(left, style="Panel.TFrame")
        calibrate.pack(fill="x", pady=(12, 4))
        self.calibrate_button = ttk.Button(
            calibrate, text="Calibrate", command=self.calibrate
        )
        self.calibrate_button.pack(side="left")
        self.clear_calibration_button = ttk.Button(
            calibrate, text="Reset", command=self.clear_calibration
        )
        self.clear_calibration_button.pack(side="left", padx=(8, 0))
        ttk.Label(left, text="Eyes open, look straight", style="Quiet.TLabel").pack(
            anchor="w"
        )

        range_row = ttk.Frame(left, style="Panel.TFrame")
        range_row.pack(fill="x", pady=4)
        for label, kind in (
            ("Eyes shut", "eyes_closed"),
            ("Lips shut", "mouth_closed"),
            ("Open jaw", "mouth_open"),
        ):
            ttk.Button(
                range_row,
                text=label,
                style="Pose.TButton",
                command=lambda k=kind: self.capture_range(k),
            ).pack(side="left", padx=1, expand=True, fill="x")
        ttk.Label(
            left,
            text="Hold a pose and select it to calibrate.",
            style="Quiet.TLabel",
            wraplength=235,
        ).pack(anchor="w")

    def _tracking_options(self, pages):
        right = pages["Head"][0]
        ttk.Label(right, text="Head orientation", style="Sub.TLabel").pack(
            anchor="w", pady=(0, 8)
        )
        orientation_row = ttk.Frame(right)
        orientation_row.pack(fill="x", pady=(0, 6))
        ttk.Label(orientation_row, text="Phone Orientation", width=17).pack(side="left")
        self.orientation_var = tk.StringVar(
            value=ORIENTATION_CHOICES[self.settings.phone_orientation]
        )
        self.orientation_combo = ttk.Combobox(
            orientation_row,
            textvariable=self.orientation_var,
            values=tuple(ORIENTATION_CHOICES.values()),
            width=23,
            state="readonly",
        )
        self.orientation_combo.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.orientation_combo.bind("<<ComboboxSelected>>", lambda _: self.changed())
        self.last_actions = None
        self.gesture_edits = False
        self.tracking_choices = {}
        for key, label, choices in (
            (
                "raise_action",
                "Raise both brows",
                {
                    "Off": "Off",
                    getattr(self.settings, "raise_action"): self.settings.raise_action,
                },
            ),
            (
                "tilt_action",
                "Tilt head",
                {"Off": "Off", self.settings.tilt_action: self.settings.tilt_action},
            ),
            ("tracking_lost", "Tracking Loss", TRACKING_LOST_CHOICES),
            ("blink_sync", "Blink Sync", BLINK_SYNC_CHOICES),
        ):
            row = ttk.Frame(pages["Eyes" if key == "blink_sync" else "Motion"][0])
            row.pack(fill="x", pady=(0, 6))
            ttk.Label(row, text=label, width=17).pack(side="left")
            variable = tk.StringVar(value=choices[getattr(self.settings, key)])
            combo = ttk.Combobox(
                row,
                textvariable=variable,
                values=tuple(choices.values()),
                width=20,
                state="readonly",
            )
            combo.pack(side="left", fill="x", expand=True, padx=(6, 0))
            combo.bind("<<ComboboxSelected>>", lambda _: self.changed())
            self.tracking_choices[key] = variable, combo, choices
            if key in ("raise_action", "tilt_action"):
                combo.bind(
                    "<<ComboboxSelected>>",
                    lambda event, k=key: self.assign_expression(k),
                )
        self.switches = {}
        panel = pages["Motion"][0]
        self.motion_status = tk.StringVar(value="Connect to detect expressions")
        ttk.Label(panel, textvariable=self.motion_status, wraplength=300).pack(
            anchor="w", pady=3
        )
        sleep_row = ttk.Frame(panel)
        sleep_row.pack(fill="x", pady=4)
        ttk.Button(sleep_row, text="Test Sleep (6 s)", command=self.test_sleep).pack(
            side="left"
        )
        ttk.Button(sleep_row, text="Import sleep", command=self.import_sleep).pack(
            side="left", padx=3
        )
        self.inputs_ready = False
        self.link_status = tk.StringVar(value="Waiting for independent inputs")
        ttk.Label(
            panel,
            text="Hold a gesture for 0.65 s to toggle. Return to neutral before repeating.",
            wraplength=300,
        ).pack(anchor="w", pady=4)
        for key, label in (
            ("independent_inputs", "Independent brows and body"),
            ("swap_brows", "Swap brow sides"),
        ):
            var = tk.BooleanVar(value=getattr(self.settings, key))
            self.switches[key] = var
            ttk.Checkbutton(panel, text=label, variable=var, command=self.changed).pack(
                anchor="w"
            )
        ttk.Label(panel, textvariable=self.link_status, wraplength=300).pack(anchor="w")
        buttons = ttk.Frame(panel)
        buttons.pack(fill="x", pady=4)
        ttk.Button(buttons, text="Link model", command=self.link_model).pack(
            side="left"
        )
        ttk.Button(
            buttons, text="Undo links", command=lambda: self.link_model(True)
        ).pack(side="left", padx=4)
        ttk.Label(
            panel,
            text="Connect once to register inputs. Close VTube Studio before linking the .vtube.json file.",
            wraplength=300,
        ).pack(anchor="w", pady=4)
        animated = tk.BooleanVar(value=self.settings.animated_blinks)
        self.switches["animated_blinks"] = animated
        ttk.Checkbutton(
            pages["Eyes"][0],
            text="Animated Eyelids",
            variable=animated,
            command=self.changed,
        ).pack(anchor="w", pady=(3, 8))
        self.eye_record = ttk.Button(
            pages["Eyes"][0], text="Record eyes (8s)", command=self.record_eyes
        )
        self.eye_record.pack(anchor="w", pady=(0, 5))
        preset_row = ttk.Frame(pages["Eyes"][0])
        preset_row.pack(fill="x", pady=(0, 6))
        preset_choice = tk.StringVar(value="Anime")
        ttk.Combobox(
            preset_row,
            textvariable=preset_choice,
            values=tuple(PRESETS),
            state="readonly",
            width=13,
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(
            preset_row,
            text="Apply preset",
            command=lambda: self.select_motion_preset(preset_choice.get()),
        ).pack(side="right", padx=(6, 0))
        ttk.Label(
            pages["Eyes"][0],
            text="Presets change motion only; calibration, gains and blink sync stay intact.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w")

    def _sliders(self, pages):
        groups = {
            **{f"vowel_{k}_gain": "Mouth" for k in "aiueo"},
            "brow_smoothing_ms": "Head",
            "motion_adaptation": "Motion",
            "gaze_smoothing_ms": "Eyes",
            "gaze_stability": "Eyes",
            "blink_gain": "Eyes",
            "eye_open_gain": "Eyes",
            "resting_open": "Eyes",
            "eye_gain": "Eyes",
            "blink_smoothing_ms": "Eyes",
            "blink_close_ms": "Eyes",
            "blink_open_ms": "Eyes",
            "blink_hold_ms": "Eyes",
            "blink_threshold": "Eyes",
            "smile_squint_compensation": "Eyes",
            "down_blink_assist": "Eyes",
            "eye_hold_angle": "Eyes",
            "gaze_deadzone": "Eyes",
            "mouth_gain": "Mouth",
            "smile_gain": "Mouth",
            "cheek_puff_gain": "Mouth",
            "cheek_puff_deadzone": "Mouth",
            "pout_assist": "Mouth",
            "lip_seal_assist": "Mouth",
            "vowel_shape_assist": "Mouth",
            "mouth_smoothing_ms": "Mouth",
            "tongue_gain": "Mouth",
            "brow_gain": "Head",
            "head_gain": "Head",
            "yaw_offset": "Head",
            "pitch_offset": "Head",
            "roll_offset": "Head",
        }
        self.tuning = {}
        self.sliders = {}
        for key, label, low, high in (
            ("blink_close_ms", "Lid Close Time", 25, 180),
            ("blink_open_ms", "Lid Open Time", 30, 250),
            ("blink_hold_ms", "Lid Closed Hold", 0, 100),
            ("blink_smoothing_ms", "Partial Lid Smooth", 0, 120),
            ("gaze_smoothing_ms", "Gaze Smooth", 0, 250),
            ("gaze_stability", "Gaze Stability", 0, 0.05),
            ("blink_gain", "Blink Gain", 0.1, 3),
            ("eye_open_gain", "Eye Open Gain", 0.1, 3),
            ("resting_open", "Resting Open", 0.2, 1),
            ("mouth_gain", "Mouth Gain", 0.1, 4),
            ("smile_gain", "Smile Gain", 0.1, 3),
            ("cheek_puff_gain", "Cheek Puff Gain", 0.1, 5),
            ("cheek_puff_deadzone", "Puff Deadzone", 0, 0.5),
            ("pout_assist", "Hmph / Pout Assist", 0, 1),
            ("lip_seal_assist", "Lip Seal Assist", 0, 1),
            ("vowel_shape_assist", "Vowel Shape Assist", 0, 1),
            ("mouth_smoothing_ms", "Mouth Smoothing", 0, 120),
            *(
                (f"vowel_{k.lower()}_gain", f"Vowel {k} Gain", 0.25, 2.5)
                for k in "AIUEO"
            ),
            ("brow_smoothing_ms", "Brow Smoothing", 0, 250),
            ("motion_adaptation", "Motion Adaptation", 0, 1),
            ("tongue_gain", "Tongue Gain", 0.1, 3),
            ("brow_gain", "Brow Gain", 0.1, 3),
            ("head_gain", "Head Gain", 0.1, 3),
            ("eye_gain", "Gaze Gain", 0.1, 3),
            ("smoothing_ms", "Overall Smooth", 0, 250),
            ("blink_threshold", "Blink Threshold", 0.15, 1),
            ("smile_squint_compensation", "Smile Blink Guard", 0, 1),
            ("down_blink_assist", "Downward Blink Assist", 0, 1),
            ("eye_hold_angle", "Eye Hold Angle", 15, 60),
            ("gaze_deadzone", "Gaze Deadzone", 0, 0.25),
            ("recovery_ms", "Recovery Blend", 0, 500),
            ("body_follow", "Body Follow", 0, 1),
            ("yaw_offset", "Yaw Offset", -30, 30),
            ("pitch_offset", "Pitch Offset", -30, 30),
            ("roll_offset", "Roll Offset", -30, 30),
        ):
            row = ttk.Frame(pages[groups.get(key, "Motion")][0])
            row.pack(fill="x", pady=5)
            ttk.Label(row, text=label, width=17).pack(side="left")
            variable = tk.DoubleVar(value=getattr(self.settings, key))
            number = tk.StringVar()
            ttk.Label(row, textvariable=number, width=7, anchor="e").pack(side="right")
            self.tuning[key] = variable, number
            slider = ttk.Scale(
                row,
                from_=low,
                to=high,
                variable=variable,
                length=170,
                command=lambda _, k=key: self.tune(k),
            )
            slider.pack(side="left", fill="x", expand=True, padx=(6, 10))
            self.sliders[key] = slider
            self.tune(key)
        ttk.Label(
            pages["Eyes"][0],
            text="Keep Fast Blink Detection and Stable Eyelids off for continuous movement. With Resting Open below 1 in this mode, use Eyes Closed calibration and Blink Gain for front-facing closure. Blink Threshold adjusts the visible eye on turns with Always sync and Eye Occlusion Hold off.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w", pady=(2, 4))
        ttk.Label(
            pages["Mouth"][0],
            text="Cheek Puff Gain amplifies actual cheek inflation. Puff Deadzone suppresses small idle readings. Hmph / Pout Assist approximates closed-lip pouting via MouthSmile for standard rigs; set to 0 if it changes speech or conflicts with your rig. The model must bind CheekPuff to a puff parameter for actual cheek inflation.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w", pady=(4, 6))
        self.build_blink_hotkey(pages["Eyes"][0])

    def _motion_switches(self, pages):
        switch_groups = {
            "face_motion_v2": "Motion",
            "articulation_v2": "Mouth",
            "preserve_blinks": "Eyes",
            "studio_motion": "Motion",
            "invert_x": "Head",
            "invert_y": "Head",
            "invert_z": "Head",
            "swap_eyes": "Eyes",
            "invert_gaze": "Eyes",
            "fast_blink": "Eyes",
            "animated_blinks": "Eyes",
            "stable_eyelids": "Eyes",
            "eye_occlusion_hold": "Eyes",
            "reverse_occlusion_side": "Eyes",
            "mouth_engine": "Mouth",
        }
        for index, (key, text) in enumerate(
            (
                ("invert_x", "Invert Yaw"),
                ("invert_y", "Invert Pitch"),
                ("invert_z", "Invert Roll"),
                ("swap_eyes", "Swap Left/Right Eyes"),
                ("invert_gaze", "Invert Gaze"),
                ("fast_blink", "Fast Blink Detection"),
                ("stable_eyelids", "Stable Eyelids / Winks"),
                ("eye_occlusion_hold", "Eye Occlusion Hold"),
                ("reverse_occlusion_side", "Reverse Occlusion Side"),
                ("preserve_blinks", "Preserve Short Blinks"),
                ("studio_motion", "Studio Motion Engine"),
                ("face_motion_v2", "Adaptive Face v2"),
                ("articulation_v2", "Articulation v2"),
                ("adaptive_smoothing", "Legacy Adaptive Smooth"),
                ("advanced_filter", "Legacy Velocity Filter"),
                ("mouth_engine", "Enable Advanced Mouth Engine"),
            )
        ):
            variable = tk.BooleanVar(value=getattr(self.settings, key))
            self.switches[key] = variable
            page = pages[switch_groups.get(key, "Motion")][0]
            first = (
                page.winfo_children()[0]
                if key == "mouth_engine" and page.winfo_children()
                else None
            )
            toggle = ttk.Checkbutton(
                page, text=text, variable=variable, command=self.changed
            )
            if first is not None:
                toggle.pack(anchor="w", pady=(3, 8), before=first)
            else:
                toggle.pack(anchor="w", pady=3)
        ttk.Label(
            pages["Eyes"][0],
            text="Animated Eyelids: a complete eased close and reopen, even for a short blink. Close/Open Time control animation duration; Closed Hold controls the minimum closed pose. Fast Blink Detection still changes detection, not animation speed. Turn off Animated Eyelids for raw tracking.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w", pady=(4, 6))
        ttk.Label(
            pages["Motion"][0],
            text="Adaptive Face v2 separates head, brows, lips and body response; eye controls retain the previous engine. Motion Adaptation controls strength. Recovery Blend eases non-eye motion after idle reacquisition from nominal neutral.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w", pady=(4, 6))
        ttk.Label(
            pages["Eyes"][0],
            text="Preserve Short Blinks processes recent intermediate phone samples without queuing VTS frames. Gaze Smooth and Stability apply with Studio Motion enabled.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w", pady=(4, 6))
        ttk.Label(
            pages["Eyes"][0],
            text="Stable Eyelids / Winks: keeps each confirmed closed eye closed through noisy readings and detects weaker independent winks. Use Blink Sync: Never for winks. Disable to restore the previous eyelid mapping.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w", pady=(4, 6))
        ttk.Label(
            pages["Eyes"][0],
            text="With continuous lids and Blink Sync set to Always, leave Eye Occlusion Hold off to follow the visible eye on turns. Eye Hold Angle sets the turn angle. Use Reverse Occlusion Side if the wrong eye drives both lids.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w", pady=(4, 6))
        ttk.Label(
            pages["Mouth"][0],
            text="Enable Advanced Mouth Engine + Articulation v2 for independent jaw, lip seal and asymmetric lip inputs. Vowel gains manually tune geometric estimates. Advanced mode and model bindings are required for custom inputs. Turn off Articulation v2 for v1.3 mouth mapping.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w", pady=(4, 6))

    @staticmethod
    def _scroll_bindings(pages):
        for page, canvas in pages.values():

            def scroll_controls(event, c=canvas):
                c.yview_scroll(-int(event.delta / 120) * 3, "units")
                return "break"

            def bind_scroll(widget):
                widget.bind("<MouseWheel>", scroll_controls)
                for child in widget.winfo_children():
                    bind_scroll(child)

            bind_scroll(page)
            canvas.bind("<MouseWheel>", scroll_controls)

    def build_blink_hotkey(self, parent):
        panel = ttk.Frame(parent, padding=(0, 6))
        panel.pack(fill="x")
        ttk.Label(panel, text="Blink Sync Hotkey", style="Sub.TLabel").pack(anchor="w")
        self.hotkey_enabled = tk.BooleanVar(value=self.hotkey_config.enabled)
        self.hotkey_modifiers = tk.StringVar(value=self.hotkey_config.modifiers)
        self.hotkey_key = tk.StringVar(value=self.hotkey_config.key)
        self.hotkey_status = tk.StringVar(value="Not registered")
        ttk.Checkbutton(
            panel, text="Enable global shortcut", variable=self.hotkey_enabled
        ).pack(anchor="w")
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=4)
        ttk.Combobox(
            row,
            textvariable=self.hotkey_modifiers,
            values=tuple(MODIFIERS),
            state="readonly",
            width=14,
        ).pack(side="left", fill="x", expand=True)
        ttk.Combobox(
            row,
            textvariable=self.hotkey_key,
            values=tuple(k for k in KEYS if k != "F12"),
            state="readonly",
            width=5,
        ).pack(side="left", padx=5)
        ttk.Button(
            row, text="Apply", style="Compact.TButton", command=self.apply_hotkey
        ).pack(side="right")
        ttk.Button(
            panel, text="Toggle Always / Never", command=self.toggle_blink_sync
        ).pack(fill="x", pady=3)
        ttk.Label(
            panel, textvariable=self.hotkey_status, style="Muted.TLabel", wraplength=300
        ).pack(anchor="w")
        ttk.Label(
            panel,
            text="Works while gaming or minimized on Windows. One press switches modes; hold does not repeat.",
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w")

    def apply_hotkey(self):
        candidate = Hotkey(
            self.hotkey_enabled.get(),
            self.hotkey_modifiers.get(),
            self.hotkey_key.get(),
        )
        try:
            candidate.validate()
            ok, status = self.hotkeys.configure(candidate)
            if not ok:
                self.hotkey_status.set(status + " Previous binding unchanged.")
                return
            try:
                save_hotkey(self.storage, candidate)
            except OSError:
                self.hotkeys.configure(self.hotkey_config)
                raise
            self.hotkey_config = candidate
            self.hotkey_status.set(status)
        except (ValueError, OSError) as exc:
            self.hotkey_status.set(str(exc))

    def toggle_blink_sync(self):
        if not self.ready or self.closing:
            return
        try:
            self.read_settings().validate()
        except (ValueError, TypeError):
            self.settings_status.set("Invalid settings; not saved")
            return
        mode = next_blink_sync(self.settings.blink_sync)
        candidate = replace(self.read_settings(), blink_sync=mode)
        try:
            self.storage.save_settings(candidate)
        except (ValueError, OSError):
            self.settings_status.set("Save failed; check log")
            self.engine.log("Could not save blink sync.")
            return
        self.engine.update_settings(candidate)
        self.settings = candidate
        self.tracking_choices["blink_sync"][0].set(BLINK_SYNC_CHOICES[mode])
        self.engine.log(f"Blink Sync: {BLINK_SYNC_CHOICES[mode]}")
        self.settings_status.set("Settings saved")

    def assign_expression(self, field):
        key = self.engine.snapshot(include_health=False).compatibility.model_id
        if not key:
            return
        if self.settings.gesture_model != key:
            other = "tilt_action" if field == "raise_action" else "raise_action"
            self.tracking_choices[other][0].set("Off")
            self.settings = replace(self.settings, gesture_model=key)
        self.gesture_edits = True
        try:
            self.changed()
        finally:
            self.gesture_edits = False
        self.last_actions = None

    def refresh_actions(self, state):
        key = state.compatibility.model_id
        signature = (key, state.expressions, state.sleep_kind, state.connected)
        if signature == self.last_actions:
            return
        self.last_actions = signature
        self.motion_status.set(
            f"{len(state.expressions)} expressions  /  Sleep: {state.sleep_kind}"
            if key
            else "Connect and load a model"
        )
        for field in ("raise_action", "tilt_action"):
            var, combo, choices = self.tracking_choices[field]
            names = ("Off",) + state.expressions
            value = getattr(self.settings, field)
            var.set(
                value
                if self.settings.gesture_model == key and value in names
                else "Off"
            )
            choices.clear()
            choices.update((x, x) for x in names)
            choices[var.get()] = var.get()
            combo.configure(values=names, state="readonly" if key else "disabled")

    def import_sleep(self):
        key = self.engine.snapshot().compatibility.model_id
        if not key:
            messagebox.showinfo("Sleep", "Connect and load a model first.")
            return
        path = filedialog.askopenfilename(
            title="Select the loaded model's .vtube.json",
            filetypes=[("VTube Studio", "*.vtube.json")],
        )
        if not path:
            return
        if self.motion_job is not None:
            return
        generation = self.engine.generation
        result = SimpleQueue()
        self.motion_job = result
        self.settings_status.set("Preparing sleep motion…")

        def prepare():
            try:
                result.put(model_motion.prepare_motion(path, key))
            except Exception as exc:
                result.put(exc)

        def finish():
            if self.closing:
                return
            if result.empty():
                self.root.after(50, finish)
                return
            self.motion_job = None
            outcome = result.get()
            if (self.engine.generation != generation or not self.engine.snapshot().connected
                    or self.engine.snapshot().compatibility.model_id != key):
                self.settings_status.set("Motion cancelled. Model or session changed.")
                return
            try:
                if isinstance(outcome, Exception):
                    raise ValueError("Cannot import this motion. Check the model and curve format.") from outcome
                clip, count, converted = outcome
                self.storage._write(model_motion.filename(key), converted)
                with self.engine.lock:
                    if self.engine.state.compatibility.model_id != key or self.engine.generation != generation:
                        self.settings_status.set("Motion saved for the previous model.")
                        return
                    self.engine.sleep_clip = clip
                    self.engine.state.sleep_kind = "Model"
                    self.engine.preview_until = 0.0
                self.settings_status.set(f"Sleep motion saved ({count}/6 channels).")
            except (OSError, ValueError) as exc:
                self.settings_status.set("Motion import failed.")
                messagebox.showerror("Sleep", str(exc))

        threading.Thread(target=prepare, daemon=True).start()
        self.root.after(50, finish)

    def test_sleep(self):
        if not self.engine.snapshot().connected:
            messagebox.showinfo("Sleep", "Connect to VTube Studio first.")
        else:
            now = time.monotonic()
            self.engine.preview_until = (
                0.0 if self.engine.preview_until > now else now + 6.0
            )

    def link_model(self, undo=False):
        if self.engine.running:
            messagebox.showinfo(
                "Model links", "Stop tracking and close VTube Studio first."
            )
            return
        if not undo and not self.inputs_ready:
            messagebox.showinfo(
                "Model links",
                "Enable independent inputs, connect to VTS and wait for Inputs ready (5/5). Then stop tracking and close VTS.",
            )
            return
        path = filedialog.askopenfilename(
            title="Select .vtube.json", filetypes=[("VTube Studio", "*.vtube.json")]
        )
        if not path:
            return
        try:
            raw, doc, changes = model_support.plan(path, undo)
            if not changes:
                messagebox.showinfo(
                    "Model links",
                    "No matching changes. Existing custom mappings were left alone.",
                )
                return
            prompt = (
                "Close VTube Studio before applying these changes. A backup will be saved beside the file.\n"
                + path
                + "\n\n"
                + "\n".join(changes)
            )
            if not messagebox.askyesno("Model links", prompt):
                return
            backup = model_support.patch_model(path, undo, raw)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("Model links", str(exc))
            return
        if not undo:
            self.switches["independent_inputs"].set(True)
            self.changed()
            self.save(show_error=True)
        messagebox.showinfo("Model links", "Saved. Backup: " + str(backup))

    def poll_hotkey(self):
        if self.closing:
            return
        try:
            for _ in range(self.hotkeys.drain()):
                self.toggle_blink_sync()
        except (OSError, ValueError, TypeError):
            self.settings_status.set("Check settings before using the shortcut.")
        finally:
            if not self.closing:
                self.root.after(30, self.poll_hotkey)

    def tune(self, key):
        variable, number = self.tuning[key]
        number.set(
            f"{variable.get():.0f} ms"
            if key.endswith("_ms")
            else f"{variable.get():.3f}"
            if key == "gaze_stability"
            else f"{variable.get():.1f}°"
            if key.endswith("_offset") or key == "eye_hold_angle"
            else f"{variable.get():.2f}"
            if key
            in (
                "blink_threshold",
                "gaze_deadzone",
                "body_follow",
                "smile_squint_compensation",
                "down_blink_assist",
                "cheek_puff_deadzone",
                "pout_assist",
                "lip_seal_assist",
                "vowel_shape_assist",
            )
            else f"{variable.get():.2f}×"
        )
        self.changed()

    def read_settings(self) -> Settings:
        orientation = next(
            key
            for key, label in ORIENTATION_CHOICES.items()
            if label == self.orientation_var.get()
        )
        return replace(
            self.settings,
            udp_port=int(self.udp_var.get()),
            vts_port=int(self.vts_var.get()),
            fps=int(self.fps_var.get()),
            demo=self.demo_var.get(),
            phone_orientation=orientation,
            **{
                key: next(
                    value for value, label in choices.items() if label == variable.get()
                )
                for key, (variable, _, choices) in self.tracking_choices.items()
                if self.gesture_edits or key not in ("raise_action", "tilt_action")
            },
            **{k: variable.get() for k, (variable, _) in self.tuning.items()},
            **{k: variable.get() for k, variable in self.switches.items()},
        )

    def changed(self):
        if not self.ready or self.closing:
            return
        try:
            candidate = self.read_settings()
            self.engine.update_settings(candidate)
            self.settings = candidate
            if self.save_job:
                self.root.after_cancel(self.save_job)
            self.settings_status.set("Saving pending...")
            self.save_job = self.root.after(500, self.save)
        except ValueError:
            self.settings_status.set("Invalid settings; not saved")

    def save(self, show_error=False) -> bool:
        if self.save_job:
            self.root.after_cancel(self.save_job)
        self.save_job = None
        try:
            candidate = self.read_settings()
            self.engine.update_settings(candidate)
            self.settings = candidate
            self.storage.save_settings(self.settings)
            self.settings_status.set("Settings saved")
            if show_error:
                self.engine.log(
                    "Settings saved; tuning and calibration will persist after restart."
                )
            return True
        except (OSError, ValueError, TypeError) as exc:
            self.settings_status.set("Save failed; check log")
            self.engine.log("Failed to save settings. Check values and folder access.")
            if show_error:
                messagebox.showerror("Save Settings Failed", str(exc), parent=self.root)
            return False

    def select_motion_preset(self, name):
        try:
            self.apply_settings(apply_preset(self.read_settings(), name))
            self.settings_status.set(f"{name} motion preset applied")
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("Motion preset", str(exc), parent=self.root)

    def restore_defaults(self):
        defaults = Settings.desktop()
        self.settings = replace(
            self.settings, raise_action="Off", tilt_action="Off", gesture_model=""
        )
        self.ready = False
        try:
            for key, (variable, _) in self.tuning.items():
                variable.set(getattr(defaults, key))
                self.tune(key)
            for key, variable in self.switches.items():
                variable.set(getattr(defaults, key))
            for key, (variable, _, choices) in self.tracking_choices.items():
                variable.set(choices[getattr(defaults, key)])
        finally:
            self.ready = True
        if self.save(show_error=True):
            with self.engine.lock:
                self.engine.reset_mapper = True
            self.settings_status.set("Defaults restored and saved")
            self.engine.log(
                "Tuning and tracking defaults restored; connection, orientation and calibration retained."
            )

    def start(self):
        if self.engine.running or self.closing or self._phone_dialog:
            return
        try:
            candidate = self.read_settings()
            candidate.validate()
            discovery = None
            if not candidate.demo:
                if self.address_results is not None:
                    self.start_when_ready = True
                    self.settings_status.set("Checking network adapters…")
                    return
                target = self.selected_address.get()
                if target not in self.addresses:
                    raise ValueError("Connect to a private network and click Refresh IP.")
                discovery = Discovery(self.storage, target)
            self.engine.update_settings(candidate)
            self.settings = candidate
            self.last_profile_model = None
            self.cancel_recording()
            self.engine.start(discovery=discovery)
            self.performance.begin()
            with self.engine.lock:
                self.engine.diagnostics.take_samples()
            self.save()
            self._controls(True)
        except OSError as exc:
            messagebox.showerror(
                "Cannot Listen on Phone Port",
                f"UDP port {self.udp_var.get()} is unavailable.\nTry port 11112 here and on your phone.\n\n{exc}",
            )
        except (ValueError, TypeError) as exc:
            messagebox.showerror("Check Settings", str(exc))

    def _controls(self, running):
        self.controls_running = running
        for widget in self.connection_widgets:
            widget.configure(
                state="disabled"
                if running
                else ("readonly" if isinstance(widget, ttk.Combobox) else "normal")
            )
        self.start_button.pack_forget()
        self.stop_button.pack_forget()
        (self.stop_button if running else self.start_button).pack(side="right")
        self.stop_button.configure(state="normal" if running else "disabled")

    def stop(self):
        self.restart_phone = self.start_when_ready = False
        self.smart_cancel()
        self.performance.sample(self.engine, final=True)
        self.cancel_recording()
        self.engine.stop()
        self.stopping = True
        self.stop_button.configure(state="disabled")

    def calibrate(self):
        try:
            self.read_settings().validate()
            self.engine.calibrate(persist=True)
            self.settings = self.engine.settings
            self.settings_status.set("Calibration saved")
        except (ValueError, OSError) as exc:
            messagebox.showinfo("Calibrate", str(exc))

    def record_eyes(self):
        with self.engine.lock:
            live = (
                self.engine.latest is not None
                and self.engine.state.connected
                and not self.engine.settings.demo
                and time.monotonic() - self.engine.latest[1] < 0.5
            )
            if live:
                generation = self.engine.generation
                self.engine.eye_samples = (time.monotonic(), [])
        if not live:
            messagebox.showinfo(
                "Eye sample",
                "Start live phone tracking with VTube Studio first.",
                parent=self.root,
            )
            return
        self.eye_record.configure(
            text="Turn, close and reopen your eyes…", state="disabled"
        )
        self.eye_job = self.root.after(8050, lambda: self.finish_eye_sample(generation))

    def cancel_recording(self):
        if self.eye_job is not None:
            self.root.after_cancel(self.eye_job)
            self.eye_job = None
            self.eye_record.configure(text="Record eyes (8s)", state="normal")
        with self.engine.lock:
            self.engine.eye_samples = None

    def finish_eye_sample(self, generation):
        if generation != self.engine.generation or self.engine.stop_event.is_set():
            return
        self.eye_job = None
        self.eye_record.configure(text="Record eyes (8s)", state="normal")
        with self.engine.lock:
            recording = self.engine.eye_samples
            self.engine.eye_samples = None
        if not recording or not recording[1]:
            messagebox.showinfo(
                "Eye sample", "No live eye readings received.", parent=self.root
            )
            return
        dest = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save eyelid and head turn readings",
            initialfile=f"{NAME}-eye-sample.json",
            defaultextension=".json",
            filetypes=[("JSON", "*.json")],
        )
        if not dest:
            return
        report = dict(
            version=VERSION,
            swap_eyes=self.settings.swap_eyes,
            sync=self.settings.blink_sync,
            rest=self.settings.resting_open,
            reverse_side=self.settings.reverse_occlusion_side,
            orientation=self.settings.phone_orientation,
            turn_angle=self.settings.eye_hold_angle,
            columns=[
                "ms",
                "phone_arrival_ms",
                "blinkL",
                "blinkR",
                "wideL",
                "wideR",
                "squintL",
                "squintR",
                "outputL",
                "outputR",
                "yawRad",
                "pitchRad",
            ],
            rows=recording[1],
        )
        try:
            export_json(dest, report, self.storage.directory)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Eye sample", str(exc), parent=self.root)

    def capture_range(self, kind):
        # Delay so the performer can close their eyes without looking at the UI.
        self.engine.log("Hold calibration pose; capturing in 2 seconds.")

        def capture():
            try:
                self.read_settings().validate()
                self.settings = self.engine.calibrate_range(kind, persist=True)
                self.engine.log(f"Calibration captured: {kind}")
            except (ValueError, OSError) as exc:
                messagebox.showinfo("Range Calibration", str(exc))

        generation = self.smart_generation
        self.root.after(
            2000,
            lambda: (
                capture()
                if generation == self.smart_generation and not self.closing
                else None
            ),
        )

    def reset_calibration(self):
        candidate = replace(
            self.settings,
            head_zero=(0.0, 0.0, 0.0),
            gaze_zero=(0.0, 0.0, 0.0, 0.0),
            blink_zero=(0.0, 0.0),
            wide_zero=(0.0, 0.0),
            squint_zero=(0.0, 0.0),
            blink_closed=(1.0, 1.0),
            jaw_range=(0.0, 1.0),
        )
        self.apply_settings(candidate)
        self.engine.log("Head, gaze and eye calibration reset.")

    def clear_calibration(self):
        try:
            self.reset_calibration()
        except (OSError, ValueError) as exc:
            messagebox.showerror("Calibration", str(exc))

    def refresh_addresses(self):
        if self.engine.running or self.address_results is not None or self.closing:
            return
        if self.address_buttons[0]["text"] == "Hide":
            self.address_buttons[0].invoke()
        for button in self.address_buttons:
            button.state(["disabled"])
        self.ip_text.set("Checking…")
        self.address_results = SimpleQueue()

        def lookup(results):
            try:
                results.put(local_addresses())
            except (ValueError, OSError):
                results.put([])

        threading.Thread(target=lookup, args=(self.address_results,), daemon=True).start()

    def _receive_addresses(self):
        if self.address_results is None:
            return
        try:
            self.addresses = self.address_results.get_nowait()
        except Empty:
            return
        self.address_results = None
        self.address_choice.configure(values=self.addresses)
        self.ip_text.set("•••.•••.•••.•••" if self.addresses else "Unavailable")
        if self.addresses:
            if self.selected_address.get() not in self.addresses:
                try:
                    phone = Phone.load(self.storage)
                except (ValueError, OSError):
                    phone = None
                self.selected_address.set(
                    phone.pc_ip if phone and phone.pc_ip in self.addresses else self.addresses[0]
                )
            for button in self.address_buttons:
                button.state(["!disabled"])
        else:
            self.selected_address.set("")
            self.settings_status.set("No private adapter. Connect to Wi-Fi or Ethernet and refresh.")
        if self.start_when_ready:
            self.start_when_ready = False
            self.start()

    def copy_ip(self):
        # The same selection drives the UDP bind. It is locked during tracking.
        if self.selected_address.get() in self.addresses:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.selected_address.get())
            self.settings_status.set("Target IP copied")

    def _review_phone(self):
        with self.engine.lock:
            session = self.engine.discovery
            if not session or self.engine.stop_event.is_set():
                return
            candidate = session.pending
            if not candidate or self._phone_dialog:
                return
            if time.monotonic() - session.pending_seen > 1.5:
                session.pending = None
                return
            remembered = candidate.key in session.trusted
        if not remembered and (self.root.grab_current() or self.root.state() == "iconic"):
            return
        try:
            self._phone_dialog = True
            accepted = remembered or messagebox.askyesno(
                NAME,
                "Remember this phone?\nIt will connect automatically next time.",
                parent=self.root,
                default="no",
            )
            with self.engine.lock:
                if self.engine.discovery is not session or self.engine.stop_event.is_set():
                    return
                switch = session.resolve(candidate, accepted, time.monotonic())
                self.settings_status.set(session.notice)
            if switch:
                # Never join recordings, calibration frames or gesture state across phones.
                self.stop()
                self.restart_phone = True
        except (ValueError, OSError) as exc:
            self.stop()
            messagebox.showerror("Could not remember phone", str(exc), parent=self.root)
        finally:
            self._phone_dialog = False

    @staticmethod
    def _display(variable, text):
        # StringVar writes trigger Tk traces, layout and painting even for equal text.
        if variable.get() != text:
            variable.set(text)

    def tick(self):
        if self.closing:
            if not self.engine.running:
                self.root.destroy()
                return
            self.root.after(100, self.tick)
            return
        if self.engine.stop_event.is_set() and self.eye_job is not None:
            self.cancel_recording()
        self._receive_addresses()
        self._review_phone()
        if self.restart_phone and not self.engine.running and not self.closing:
            self.restart_phone = False
            self.stopping = False
            self._controls(False)
            self.start()
        visible = self.root.state() != "iconic" and self.root.winfo_viewable()
        page = self.active_page if visible else None
        if page == "Dashboard":
            self.engine.want_render_fps.set()
        elif self.engine.want_render_fps.is_set():
            self.engine.want_render_fps.clear()
        state = self.engine.snapshot(include_health=page == "Performance")
        self._refresh_model_inputs(page, state)
        self.refresh_profiles(state)
        self.refresh_actions(state)
        if not visible:
            if (self.stopping or self.controls_running) and not self.engine.running:
                self.stopping = False
                self._controls(False)
            self.root.after(750, self.tick)
            return
        self._refresh_compat(state)
        if page == "Performance":
            self.refresh_health(state)
        self._refresh_visible(page, state)
        if self.stopping and not self.engine.running:
            self.stopping = False
            self._controls(False)
        elif not self.engine.running and self.controls_running and not self.stopping:
            self._controls(False)
        self.root.after(50 if page == "Tracking" else 250, self.tick)

    def _refresh_model_inputs(self, page, state):
        if page in ("Calibration", "Advanced"):
            with self.engine.lock:
                latest = self.engine.latest
            raw = (
                latest[0].values if latest and time.monotonic() - latest[1] < 1 else {}
            )
            if page == "Calibration":
                if raw and time.monotonic() - latest[1] < 0.5:
                    rows = (
                        (
                            "EyeBlinkLeft",
                            "EyeBlinkRight",
                            "EyeWideLeft",
                            "EyeWideRight",
                        ),
                        (
                            "JawOpen",
                            "MouthClose",
                            "BrowInnerUp",
                            "MouthSmileLeft",
                            "MouthSmileRight",
                        ),
                    )
                    self._display(
                        self.smart_raw,
                        "\n".join(
                            "  |  ".join(f"{k}: {raw.get(k, 0):.2f}" for k in row)
                            for row in rows
                        ),
                    )
                else:
                    self._display(self.smart_raw, "Waiting for live ARKit data")
            else:
                self._display(
                    self.advanced_model,
                    state.model_info.splitlines()[0][:88]
                    if self.advanced_var.get()
                    else "Standard mode — advanced inputs disabled",
                )
                for item in self.advanced_table.get_children():
                    kind, k = item.split(":", 1)
                    data = raw if kind == "raw" else state.values
                    row = (
                        f"{data[k]:.3f}" if k in data else "—",
                        "Raw"
                        if kind == "raw"
                        else "Available"
                        if state.connected and k in state.available
                        else "Not registered",
                    )
                    if self._displayed_inputs.get(item) != row:
                        self._displayed_inputs[item] = row
                        self.advanced_table.item(item, values=row)
        if (
            self.engine.running
            and not self.stopping
            and (not state.connected or not self.settings.independent_inputs)
        ):
            self.inputs_ready = False
            if self.link_status.get() != "Independent inputs inactive":
                self.link_status.set("Independent inputs inactive")
        if state.connected and state.available and self.settings.independent_inputs:
            count = sum(key in state.available for key in model_support.INPUTS)
            self.inputs_ready = count == 5
            status = (
                "Inputs ready (5/5)"
                if self.inputs_ready
                else f"Inputs {count}/5 - check Connection Log"
            )
            if self.link_status.get() != status:
                self.link_status.set(status)

    def _refresh_visible(self, page, state):
        active_rx = (
            self.engine.running
            and not self.engine.stop_event.is_set()
            and state.last_received
            and time.monotonic() - state.last_received <= 1
        )
        rx = f"{state.rx_fps:.0f}" if active_rx else "0"
        tx = f"{state.tx_fps:.0f}" if state.connected else "0"
        if page == "Dashboard":
            self._display(self.metric_vars["rx"], rx if active_rx else "—")
            self._display(self.metric_vars["tx"], tx if state.connected else "—")
            self._display(
                self.metric_vars["vts"],
                "—" if state.vts_fps is None else f"{state.vts_fps:.0f}",
            )
            self._display(
                self.metric_vars["mode"],
                "Advanced" if self.advanced_var.get() else "Standard",
            )
            self._display(
                self.dashboard_model,
                state.compatibility.model
                or ("No model loaded" if state.connected else "No model connected"),
            )
            self._display(
                self.source_status,
                f"Received   {state.received:,}       •       Confirmed   {state.sent:,}       •       Invalid   {state.invalid:,}",
            )
        running = self.engine.running
        if not running:
            status, color = "Offline", ui.DIM
        elif self.stopping:
            status, color = "Stopping", ui.DIM
        elif not state.connected:
            status, color = "Connecting", "#ffbd8c"
        elif self.demo_var.get():
            status, color = "Demo", ui.ACC
        elif "sleep" in state.vts.lower():
            status, color = "Sleeping", ui.ACC
        elif active_rx:
            status, color = "Live", ui.GREEN
        else:
            status, color = "Waiting", "#ffbd8c"
        badge = "●  " + status
        if self.sidebar_state.get() != badge:
            self.sidebar_state.set(badge)
            self.badge.configure(fg=color)
        if running:
            phone = (
                "Receiving"
                if active_rx and state.phone == "Phone data OK"
                else state.phone
            )
            detail = f"Phone: {phone}    •    {state.vts}"
            self._display(
                self.footer_status, detail if len(detail) <= 75 else detail[:69] + "…"
            )
        else:
            self._display(self.footer_status, self.engine.terminal_error or "Phone offline     •     VTS offline")
        if page == "Tracking":
            for key, (number, progress, low, high) in self.meters.items():
                value = state.values.get(key)
                if value is None:
                    display = "—", 0.0
                else:
                    text = (
                        f"{value:.1f}°"
                        if key.startswith("FaceAngle")
                        else f"{value:.2f}"
                    )
                    display = text, round((value - low) / (high - low), 3)
                previous = self._displayed_meters.get(key)
                if display != previous:
                    self._displayed_meters[key] = display
                    self._display(number, display[0])
                    if previous is None or previous[1] != display[1]:
                        progress.configure(value=display[1])
        if page == "Connection Log":
            with self.engine.lock:
                logs = "\n".join(self.engine.logs)
            if logs != self.last_logs:
                self.log_text.configure(state="normal")
                self.log_text.delete("1.0", "end")
                self.log_text.insert("1.0", logs)
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
                self.last_logs = logs

    def close(self):
        if not self.save(show_error=True) and not messagebox.askyesno(
            "Unsaved changes", "Close without saving changes?", parent=self.root
        ):
            return
        self.cancel_recording()
        self.hotkeys.close()
        self.engine.stop()
        self.closing = True
        self.root.withdraw()


def main():
    parser = argparse.ArgumentParser(description=f"{NAME} — iPhone face tracking for VTube Studio")
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run protocol and network integration self-test",
    )
    parser.add_argument("--report", type=Path, help="Self-test JSON report path")
    parser.add_argument("--settings-dir", type=Path, help="Custom settings directory")
    parser.add_argument(
        "--smoke-test", action="store_true", help="Create GUI and exit for smoke test"
    )
    args = parser.parse_args()
    if args.self_test:
        if getattr(sys, "frozen", False):
            parser.error(
                "Source tests are available in the source package, not the portable executable."
            )
        import io
        import unittest

        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(
            unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent / "tests"), top_level_dir=str(Path(__file__).resolve().parent))
        )
        report = {
            "version": VERSION,
            "success": result.wasSuccessful(),
            "tests": result.testsRun,
            "output": stream.getvalue(),
        }
        if args.report:
            directory = args.settings_dir or Path(__file__).resolve().parent / "data"
            export_json(args.report, report, directory)
        elif sys.stdout:
            print(report["output"])
        raise SystemExit(0 if result.wasSuccessful() else 1)
    from persistence import exclusive
    root = tk.Tk()
    directory = args.settings_dir or Storage.default_directory()
    try:
        with exclusive(directory, ".session.lock"):
            launch_window(root, args, directory)
    except (OSError, ValueError) as exc:
        messagebox.showerror(f"{NAME} startup", str(exc), parent=root)
        root.destroy()
        raise SystemExit(1) from exc


def launch_window(root, args, directory):
    app = App(root, Storage(directory))
    if args.smoke_test:
        root.update()
        if app.resize_job is not None:
            app.host.after_cancel(app.resize_job)
            app._layout_page()
            root.update()
        app.storage.save_settings(app.settings)
        report = {
            "version": VERSION,
            "success": True,
            "title": root.title(),
            "size": [root.winfo_width(), root.winfo_height()],
            "meters": len(app.meters),
        }
        if args.report:
            directory = args.settings_dir or Path(__file__).resolve().parent / "data"
            export_json(args.report, report, directory)
        elif sys.stdout:
            print(report)
        app.hotkeys.close()
        root.destroy()
    else:
        root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        if not getattr(sys, "frozen", False):
            raise
        import tempfile
        import traceback

        detail = traceback.format_exc()
        log = Path(tempfile.gettempdir()) / f"{NAME}-crash.log"
        try:
            log.write_text(detail, encoding="utf-8")
        except OSError:
            pass
        try:
            messagebox.showerror(
                NAME,
                f"The app could not start. Keep the executable in a writable folder.\n\n{detail.splitlines()[-1]}\n\nDiagnostic log: {log}",
            )
        except tk.TclError:
            if sys.stderr:
                print(f"{NAME} startup failed.", file=sys.stderr)
        raise SystemExit(1)
