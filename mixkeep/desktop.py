"""The desktop app: Mixkeep's web UI in its own window, no browser or terminal needed.

Started by double-clicking the packaged app, or by `mixkeep-desktop` after
`pip install "mixkeep[desktop]"`. `--selftest` checks a build without opening a
window (used by CI).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, updater


def _log_path() -> Path:
    return updater.data_dir() / "mixkeep.log"


def _make_logger():
    path = _log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 1_000_000:
            path.unlink()
    except OSError:
        pass

    def log(message: str) -> None:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}"
        try:
            with path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
        if sys.stdout and sys.stdout.isatty():
            print(line)
    return log


def _settings_path() -> Path:
    return updater.data_dir() / "settings.json"


def load_settings() -> dict:
    try:
        return json.loads(_settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(settings: dict) -> None:
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=1), encoding="utf-8")


def output_dir(settings: dict) -> Path:
    chosen = os.environ.get("MIXKEEP_OUTPUT") or settings.get("output_dir")
    return Path(chosen).expanduser() if chosen else Path.home() / "Music" / "Mixkeep"


def update_ytdlp(log) -> str:
    """Bring yt-dlp up to date before it's imported. Returns the version in use."""
    if getattr(sys, "frozen", False):
        updater.refresh_overlay(log=log)
        return updater.activate_overlay(log=log)
    updater.maybe_update(log=log)
    return updater.bundled_version()


def selftest() -> int:
    """Check that everything a conversion needs is present and runs. Prints a report."""
    from . import tools
    checks: dict[str, str] = {}
    ok = True

    def check(name, fn):
        nonlocal ok
        try:
            checks[name] = str(fn())
        except Exception as e:  # noqa: BLE001
            ok = False
            checks[name] = f"FAILED: {type(e).__name__}: {e}"

    def run_version(exe, *args):
        out = subprocess.run([exe, *args], capture_output=True, text=True, timeout=60, check=True)
        return out.stdout.splitlines()[0]

    def ffmpeg_bundled():
        # Always check the bundled copy: it's what users without ffmpeg rely on.
        import imageio_ffmpeg
        return run_version(imageio_ffmpeg.get_ffmpeg_exe(), "-version")

    def ffmpeg_in_use():
        return tools.ffmpeg_location() or "installed ffmpeg on PATH"

    def deno():
        path = tools.deno_path()
        if not path:
            raise FileNotFoundError("deno")
        return run_version(path, "--version")

    def web_ui():
        from . import web
        resp = web.app.test_client().get("/")
        assert resp.status_code == 200 and b"Mixkeep" in resp.data, resp.status_code
        return "page renders"

    check("mixkeep", lambda: __version__)
    check("yt-dlp", lambda: __import__("yt_dlp").version.__version__)
    check("yt-dlp-ejs", lambda: __import__("yt_dlp_ejs").__name__)
    check("mutagen", lambda: __import__("mutagen").version_string)
    check("ffmpeg (bundled)", ffmpeg_bundled)
    check("ffmpeg (in use)", ffmpeg_in_use)
    check("deno", deno)
    check("web ui", web_ui)
    check("sources", lambda: __import__("mixkeep.sources", fromlist=["x"]).SERVICE_NAMES)
    check("window", lambda: __import__("webview").__name__)
    report = json.dumps({"ok": ok, "checks": checks}, indent=1)
    if sys.stdout:  # a windowed Windows app has no console
        print(report)
    try:  # CI reads this file, since a windowed app's output may not reach the terminal
        path = updater.data_dir() / "selftest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report, encoding="utf-8")
    except OSError:
        pass
    return 0 if ok else 1


class _Api:
    """Functions the page can call through window.pywebview.api."""

    def __init__(self):
        self.window = None

    def choose_folder(self):
        import webview
        result = self.window.create_file_dialog(webview.FileDialog.FOLDER)
        return result[0] if result else None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="mixkeep-desktop", description="Open Mixkeep in its own window.")
    p.add_argument("--selftest", action="store_true", help="check the installation and exit")
    p.add_argument("--no-update", action="store_true", help="don't check for a newer yt-dlp")
    p.add_argument("--version", action="version", version=f"mixkeep {__version__}")
    # macOS passes "-psn_…" when launched from Finder on old systems; ignore unknown args.
    args, _ = p.parse_known_args(sys.argv[1:] if argv is None else argv)

    log = _make_logger()
    log(f"Mixkeep {__version__} starting ({sys.platform}, frozen={getattr(sys, 'frozen', False)})")
    if args.no_update:
        os.environ["MIXKEEP_NO_UPDATE"] = "1"
    log(f"yt-dlp {update_ytdlp(log)}")

    if args.selftest:
        return selftest()

    import webview
    from . import web

    settings = load_settings()

    def remember(folder: Path) -> None:
        settings["output_dir"] = str(folder)
        save_settings(settings)
        log(f"output folder set to {folder}")

    url, server = web.start_in_thread(output_dir(settings), on_output_change=remember)
    log(f"serving {url}")
    api = _Api()
    api.window = webview.create_window(
        "Mixkeep", url, js_api=api, width=1040, height=880, min_size=(640, 560),
        background_color="#f6f5f2",
    )
    try:
        webview.start()
    finally:
        server.shutdown()
        log("window closed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
