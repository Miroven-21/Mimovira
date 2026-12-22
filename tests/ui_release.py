"""Interactive desktop regression checks with disposable settings and synthetic IPs."""

import tempfile
import tkinter as tk
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch

from app import App, Storage
from phone import Phone
from hotkeys import GlobalHotkey
from tests.test_hotkeys import FakeBackend


def check():
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        storage = Storage(Path(tmp) / "data")
        root = tk.Tk()
        root.report_callback_exception = lambda typ, exc, tb: errors.append(str(exc))
        with (
            patch("app.local_addresses", return_value=["192.168.0.3", "192.168.0.4"]),
            patch("app.GlobalHotkey", side_effect=lambda: GlobalHotkey(FakeBackend)),
        ):
            app = App(root, storage)
            root.update()

        def wait(ms):
            root.after(ms, root.quit)
            root.mainloop()
            assert not errors, errors

        try:
            for size in ("960x650", "1100x680", "1280x850"):
                root.geometry(size)
                wait(170)
                for key, button in app.nav.items():
                    assert button.winfo_viewable(), key
                    top = button.winfo_rooty() - root.winfo_rooty()
                    assert 0 <= top and top + button.winfo_height() <= root.winfo_height(), (
                        size,
                        key,
                    )
                    button.invoke()
                    assert app.page_title.get() == key, key
                    root.update_idletasks()
                    assert app.active_page == key and app.pages[key].winfo_ismapped(), key
                    if key == "Profiles":
                        for action in (app.privacy_button, app.profile_delete):
                            assert action.winfo_viewable() and action.winfo_width() > 35, action
            app.nav["Profiles"].invoke()
            app.privacy_button.invoke()
            wait(80)
            dialog = next(x for x in root.winfo_children() if isinstance(x, tk.Toplevel))
            assert dialog.title() == "Data & privacy"
            controls = dialog.winfo_children()[0].winfo_children()
            labels = [w.cget("text") for w in controls if w.winfo_class() == "TButton"]
            assert labels == [
                "Forget all phones",
                "Clear saved VTS approvals",
                "Clear calibration",
                "Clear session diagnostics",
            ], labels
            dialog.destroy()
            old = app.settings
            backup = Path(tmp) / "copy.json"
            app.streaming.export(backup, replace(old, udp_port=11112))
            with (
                patch("app.filedialog.askopenfilename", return_value=str(backup)),
                patch("app.messagebox.askyesno", return_value=True),
                patch("app.messagebox.showerror") as error,
            ):
                with patch.object(storage, "_write", side_effect=OSError("test")):
                    app.import_backup()
                    assert app.settings == old and error.called
                    assert app.profile_status.get() != "Backup imported"
                app.import_backup()
                assert app.settings.udp_port == 11112 and storage.load_settings().udp_port == 11112
            app.nav["Dashboard"].invoke()
            app.udp_var.set("0")
            app.changed()
            app.hotkeys.events.put(True)
            wait(100)
            assert (
                app.engine.settings.udp_port == 11112 and app.settings.blink_sync == old.blink_sync
            )
            app.udp_var.set("11112")
            app.hotkeys.events.put(True)
            wait(100)
            assert app.settings.blink_sync != old.blink_sync
            phone = Phone("192.168.0.2", "192.168.0.4")
            with patch.object(Phone, "check_adapter"):
                phone.save(storage)
            app.selected_address.set("192.168.0.3")
            with (
                patch.object(root, "clipboard_append") as copy,
                patch.object(root, "clipboard_clear"),
            ):
                app.address_buttons[1].invoke()
                copy.assert_called_once_with("192.168.0.3")
                app.selected_address.set(phone.pc_ip)
                app.address_buttons[1].invoke()
                copy.assert_called_with(phone.pc_ip)
            assert not errors, errors
            print(
                "Passed",
                "en",
                len(app.nav),
                "pages at 3 sizes, privacy, restore, hotkey and IP",
            )
        finally:
            app.engine.stop()
            app.hotkeys.close()
            root.destroy()


if __name__ == "__main__":
    check()
