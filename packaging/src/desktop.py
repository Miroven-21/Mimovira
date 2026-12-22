"""Start only with the isolated runtime shipped with Mimovira."""
import ctypes

def start():
    try:
        from bootstrap import installed
        if not installed():
            raise RuntimeError("The bundled websockets version does not match requirements.txt.")
        import app
        app.main()
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, f"Mimovira could not start.\n\n{exc}", "Mimovira", 16)
        raise SystemExit(3) from exc

if __name__ == "__main__":
    start()
