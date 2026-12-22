"""Source-only console mode: use saved tuning without creating a Tk window."""

import argparse
from dataclasses import replace
from pathlib import Path

from bridge import Bridge, Storage
from phone import Discovery, Phone


def run(engine, emit=print):
    """Run until stopped or interrupted; release all engine threads on exit."""
    phone = None if engine.settings.demo else Phone.load(engine.storage)
    if not engine.settings.demo and (not phone or not phone.trusted):
        raise ValueError("Start tracking in the desktop app and approve your phone once.")
    discovery = Discovery(engine.storage, phone.pc_ip, interactive=False) if phone else None
    engine.start(discovery=discovery)
    previous = None
    try:
        while engine.running:
            state = engine.snapshot(include_health=False)
            status = (state.phone, state.vts)
            if status != previous:
                emit(f"{status[0]} | {status[1]}", flush=True)
                previous = status
            if engine.stop_event.wait(0.5):
                break
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
        for thread in engine.threads:
            thread.join(timeout=3)
    if engine.terminal_error:
        raise RuntimeError(engine.terminal_error)


def main():
    parser = argparse.ArgumentParser(
        description="Run Mimovira without a graphical interface. Ctrl+C stops tracking."
    )
    parser.add_argument("--settings-dir", type=Path)
    parser.add_argument(
        "--demo", action="store_true", help="Explicitly use synthetic motion rather than phone data"
    )
    args = parser.parse_args()
    from persistence import exclusive
    directory = args.settings_dir or Storage.default_directory()
    try:
        with exclusive(directory, ".session.lock"):
            start_console(parser, args, Storage(directory))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


def start_console(parser, args, storage):
    try:
        settings = replace(storage.load_settings(), demo=args.demo)
    except (OSError, ValueError, TypeError) as exc:
        parser.error(f"Check local settings: {exc}")
    print(
        "Headless mode uses saved settings. GUI hotkeys and automatic profile switching are unavailable. Ctrl+C to stop.",
        flush=True,
    )
    try:
        run(Bridge(settings, storage))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
