"""User-initiated controls for local data only. Never traverse export folders."""

import tkinter as tk
from tkinter import ttk, messagebox

from diagnostics import Diagnostics


def forget(storage, kind):
    if kind == "phone":
        (storage.directory / "phone.json").unlink(missing_ok=True)
    elif kind == "approval":
        # Remove the legacy file first so it cannot be reimported on startup.
        storage.credentials.legacy.unlink(missing_ok=True)
        storage.credentials.path.unlink(missing_ok=True)
        storage.credentials.memory.clear()
        storage.credentials.warning = None
    else:
        raise ValueError("Unknown data category.")


def manage(app):
    win = tk.Toplevel(app.root)
    win.title("Data & privacy")
    win.transient(app.root)
    box = ttk.Frame(win, padding=18)
    box.pack(fill="both", expand=True)
    anchor = "w"

    def note(text):
        ttk.Label(box, text=text, wraplength=470, justify="left").pack(anchor=anchor, pady=4)

    def action(label, callback):
        ttk.Button(box, text=label, command=callback, style="Compact.TButton").pack(
            fill="x", pady=3
        )

    def guarded(title, prompt, callback):
        if app.engine.running or app.closing:
            messagebox.showinfo(title, "Stop tracking first.", parent=win)
            return
        if not messagebox.askyesno(title, prompt, parent=win):
            return
        try:
            callback()
        except (ValueError, OSError) as exc:
            messagebox.showerror(title, str(exc), parent=win)
            return
        app.profile_status.set("Changes saved.")
        win.destroy()

    def clear_phone():
        forget(app.storage, "phone")
        if app.address_buttons[0]["text"] == "Hide":
            app.address_buttons[0].invoke()
        app.selected_address.set(app.addresses[0] if app.addresses else "")
        app.ip_text.set("•••.•••.•••.•••")
        app.settings_status.set("All phone approvals cleared")

    streams = app.streaming
    if streams.recovery:
        note(
            f"Read-only recovery. {len(streams.profiles)} usable profiles. Original copy: "
            + streams.recovery.name
        )
        action(
            "Adopt recovered profiles",
            lambda: guarded(
                win.title(),
                "Save only usable profiles and turn automatic options off? The original backup stays on disk.",
                streams.repair,
            ),
        )
    note(
        "Data stays in the local data folder until removed. Settings include facial calibration. Backups, model files and exports you saved separately are not removed here."
    )
    action(
        "Forget all phones",
        lambda: guarded(
            win.title(),
            "Remove every saved phone approval and address? Each phone will need approval again.",
            clear_phone,
        ),
    )
    action(
        "Clear saved VTS approvals",
        lambda: guarded(
            win.title(),
            "Remove all local approval tokens? Revoke plugin access separately in VTube Studio.",
            lambda: forget(app.storage, "approval"),
        ),
    )
    action(
        "Clear calibration",
        lambda: guarded(
            win.title(),
            "Reset current calibration? Saved model profiles are unchanged.",
            app.reset_calibration,
        ),
    )
    action(
        "Clear session diagnostics",
        lambda: guarded(
            win.title(),
            "Clear the connection log and performance samples from memory?",
            lambda: clear_diagnostics(app),
        ),
    )
    win.bind("<Escape>", lambda _: win.destroy())
    win.grab_set()


def clear_diagnostics(app):
    with app.engine.lock:
        app.engine.logs.clear()
        app.engine.diagnostics = Diagnostics()
    app.performance.rows.clear()
    app.performance.active = False
    app.log_text.configure(state="normal")
    app.log_text.delete("1.0", "end")
    app.log_text.configure(state="disabled")
    app.last_logs = ""
