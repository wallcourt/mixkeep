"""Keep yt-dlp current. YouTube changes often, and an old yt-dlp is the usual reason
downloads suddenly break.

At most once a day, before yt-dlp is imported, compare the installed version with the
latest on PyPI and upgrade it in Mixkeep's own environment. Every failure is ignored:
an update must never stop Mixkeep from starting.

Turn it off with `--no-update` or MIXKEEP_NO_UPDATE=1.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from importlib import metadata
from pathlib import Path

PACKAGE = "yt-dlp"
CHECK_EVERY = 24 * 3600  # seconds
PYPI_URL = f"https://pypi.org/pypi/{PACKAGE}/json"


def cache_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "mixkeep"


def _parse(version: str) -> tuple[int, ...]:
    """yt-dlp versions are dates like 2026.12.06 or 2026.12.06.1."""
    parts = []
    for p in version.split("."):
        digits = "".join(c for c in p if c.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def is_newer(latest: str, installed: str) -> bool:
    return _parse(latest) > _parse(installed)


def _due(stamp: Path, now: float) -> bool:
    try:
        return now - float(stamp.read_text().strip()) >= CHECK_EVERY
    except (OSError, ValueError):
        return True


def _latest_version(timeout: float) -> str:
    req = urllib.request.Request(PYPI_URL, headers={"User-Agent": "mixkeep-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)["info"]["version"]


def maybe_update(log=print, force: bool = False, timeout: float = 4.0) -> str | None:
    """Upgrade yt-dlp if a newer release exists. Returns the new version, or None."""
    if os.environ.get("MIXKEEP_NO_UPDATE") or getattr(sys, "frozen", False):
        return None  # opted out, or a bundled app that updates as a whole
    if "yt_dlp" in sys.modules:
        return None  # too late: the old version is already loaded
    stamp = cache_dir() / "yt-dlp-update-check"
    now = time.time()
    if not force and not _due(stamp, now):
        return None
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(str(now))  # record the attempt even if it fails, to retry tomorrow
    except OSError:
        pass

    try:
        installed = metadata.version(PACKAGE)
        latest = _latest_version(timeout)
    except Exception:  # noqa: BLE001 - offline, PyPI down, not installed via pip…
        return None
    if not is_newer(latest, installed):
        return None

    log(f"Updating yt-dlp {installed} → {latest} (keeps YouTube downloads working)…")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet",
             "--disable-pip-version-check", f"{PACKAGE}=={latest}"],
            capture_output=True, text=True, timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired):
        log("  couldn't update yt-dlp; continuing with the current version.")
        return None
    if result.returncode != 0:
        log("  couldn't update yt-dlp; continuing with the current version.")
        return None
    return latest
