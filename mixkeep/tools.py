"""Locate the helper programs yt-dlp needs, whether Mixkeep was installed with pip
or packaged as a desktop app, and build the yt-dlp options every call shares.

* ffmpeg converts the downloaded audio to MP3. An installed ffmpeg is preferred (it
  comes with ffprobe); otherwise the copy from the imageio-ffmpeg package is used.
* Deno runs the JavaScript challenges YouTube serves. It comes from the `deno` package
  for pip installs, or sits in the app bundle's `bin/` folder.
"""

from __future__ import annotations

import functools
import shutil
import sys
import sysconfig
from pathlib import Path


def bundle_dir() -> Path | None:
    """Where a packaged app keeps its bundled files, or None when running from pip."""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if getattr(sys, "frozen", False) and meipass else None


@functools.lru_cache(maxsize=1)
def ffmpeg_location() -> str | None:
    """A path for yt-dlp's `ffmpeg_location`, or None to let it search PATH."""
    if shutil.which("ffmpeg"):
        return None
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - missing package or no binary for this platform
        return None


@functools.lru_cache(maxsize=1)
def deno_path() -> str | None:
    exe = "deno" + (sysconfig.get_config_var("EXE") or (".exe" if sys.platform == "win32" else ""))
    bundle = bundle_dir()
    if bundle and (bundle / "bin" / exe).is_file():
        return str(bundle / "bin" / exe)
    try:
        import deno
        return deno.find_deno_bin()
    except Exception:  # noqa: BLE001
        return shutil.which("deno")


def ydl_opts(**extra) -> dict:
    """Options shared by every yt-dlp call, plus `extra`."""
    opts = {"quiet": True, "no_warnings": True}
    if location := ffmpeg_location():
        opts["ffmpeg_location"] = location
    if deno := deno_path():
        opts["js_runtimes"] = {"deno": {"path": deno}}
    opts.update(extra)
    return opts
