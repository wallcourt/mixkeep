"""Keep yt-dlp current. YouTube changes often, and an old yt-dlp is the usual reason
downloads suddenly break.

At most once a day, before yt-dlp is imported, Mixkeep compares its yt-dlp with the
latest release on PyPI:

* pip / pipx installs: upgrade yt-dlp (with its JavaScript add-ons) in Mixkeep's own
  environment.
* the packaged desktop app, which can't pip-install into itself: download the new
  yt-dlp and yt-dlp-ejs wheels (both pure Python), check them against PyPI's SHA-256
  hashes, unpack them into Mixkeep's data folder, and import them in place of the
  bundled copy. If the downloaded copy fails to load, the bundled one is used.

Every failure is ignored: an update must never stop Mixkeep from starting.
Turn it off with `--no-update` or MIXKEEP_NO_UPDATE=1.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from importlib import metadata
from pathlib import Path

PACKAGE = "yt-dlp"
CHECK_EVERY = 24 * 3600  # seconds
PYPI = "https://pypi.org/pypi/{name}/json"
_EJS_PIN_RE = re.compile(r"^yt-dlp-ejs\s*==\s*([\w.]+)\s*;.*extra\s*==\s*['\"]default['\"]")
_OVERLAY_PACKAGES = ("yt_dlp/", "yt_dlp_ejs/")


# --------------------------------------------------------------------------- shared

def cache_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "mixkeep"


def data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Mixkeep"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Mixkeep"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "mixkeep"


def _parse(version: str) -> tuple[int, ...]:
    """yt-dlp versions are dates like 2026.12.06 or 2026.12.06.1."""
    return tuple(int(n) for n in re.findall(r"\d+", version)) or (0,)


def is_newer(latest: str, installed: str) -> bool:
    return _parse(latest) > _parse(installed)


def _due(stamp: Path, now: float) -> bool:
    try:
        return now - float(stamp.read_text().strip()) >= CHECK_EVERY
    except (OSError, ValueError):
        return True


def _mark(stamp: Path, now: float) -> None:
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(str(now))  # recorded even if the update fails, to retry tomorrow
    except OSError:
        pass


def _pypi(name: str, timeout: float, version: str | None = None) -> dict:
    url = PYPI.format(name=name) if not version else f"https://pypi.org/pypi/{name}/{version}/json"
    req = urllib.request.Request(url, headers={"User-Agent": "mixkeep-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def _latest_version(timeout: float) -> str:
    return _pypi(PACKAGE, timeout)["info"]["version"]


def _disabled() -> bool:
    return bool(os.environ.get("MIXKEEP_NO_UPDATE"))


# --------------------------------------------------------------------------- pip installs

def maybe_update(log=print, force: bool = False, timeout: float = 4.0) -> str | None:
    """Upgrade yt-dlp with pip if a newer release exists. Returns the new version, or None."""
    if _disabled() or getattr(sys, "frozen", False):
        return None  # opted out, or the packaged app (see refresh_overlay)
    if "yt_dlp" in sys.modules:
        return None  # too late: the old version is already loaded
    stamp = cache_dir() / "yt-dlp-update-check"
    now = time.time()
    if not force and not _due(stamp, now):
        return None
    _mark(stamp, now)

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
             "--disable-pip-version-check", f"{PACKAGE}[default,deno]=={latest}"],
            capture_output=True, text=True, timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired):
        log("  couldn't update yt-dlp; continuing with the current version.")
        return None
    if result.returncode != 0:
        log("  couldn't update yt-dlp; continuing with the current version.")
        return None
    return latest


# --------------------------------------------------------------------------- packaged app

def overlay_root() -> Path:
    return data_dir() / "yt-dlp"


def bundled_version() -> str:
    try:
        return metadata.version(PACKAGE)
    except metadata.PackageNotFoundError:
        return "0"


def _current_overlay() -> tuple[str, Path] | None:
    root = overlay_root()
    try:
        version = (root / "current").read_text().strip()
    except OSError:
        return None
    folder = root / version
    if version and (folder / "yt_dlp" / "__init__.py").is_file():
        return version, folder
    return None


def _wheel(release: dict) -> dict:
    """The pure-Python wheel from a PyPI release listing."""
    for f in release["urls"]:
        if f["packagetype"] == "bdist_wheel" and f["filename"].endswith("-py3-none-any.whl"):
            return f
    raise LookupError(f"no pure-Python wheel for {release['info']['name']}")


def _download_verified(file: dict, timeout: float) -> bytes:
    req = urllib.request.Request(file["url"], headers={"User-Agent": "mixkeep-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if hashlib.sha256(data).hexdigest() != file["digests"]["sha256"]:
        raise ValueError(f"SHA-256 mismatch for {file['filename']}")
    return data


def _extract(wheel: bytes, dest: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(wheel)) as zf:
        for name in zf.namelist():
            if not name.startswith(_OVERLAY_PACKAGES) or name.endswith("/"):
                continue
            target = (dest / name).resolve()
            if not target.is_relative_to(dest.resolve()):  # refuse path traversal
                raise ValueError(f"unsafe path in wheel: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(name))


def refresh_overlay(log=print, force: bool = False, timeout: float = 4.0,
                    download_timeout: float = 30.0) -> str | None:
    """Download a newer yt-dlp for the packaged app. Returns the new version, or None."""
    if _disabled():
        return None
    stamp = cache_dir() / "yt-dlp-overlay-check"
    now = time.time()
    if not force and not _due(stamp, now):
        return None
    _mark(stamp, now)
    try:
        current = _current_overlay()
        have = max(bundled_version(), current[0] if current else "0", key=_parse)
        release = _pypi(PACKAGE, timeout)
        latest = release["info"]["version"]
        if not is_newer(latest, have):
            return None
        log(f"Downloading yt-dlp {latest} (keeps YouTube downloads working)…")
        pin = next((m.group(1) for r in release["info"].get("requires_dist") or []
                    if (m := _EJS_PIN_RE.match(r))), None)
        ejs = _pypi("yt-dlp-ejs", timeout, pin)
        wheels = [_download_verified(_wheel(release), download_timeout),
                  _download_verified(_wheel(ejs), download_timeout)]

        root = overlay_root()
        staging = root / f".staging-{latest}"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        for w in wheels:
            _extract(w, staging)
        final = root / latest
        shutil.rmtree(final, ignore_errors=True)
        staging.rename(final)
        (root / "current").write_text(latest)
        for old in root.iterdir():  # keep only the version in use
            if old.is_dir() and old != final:
                shutil.rmtree(old, ignore_errors=True)
        return latest
    except Exception as e:  # noqa: BLE001
        log(f"  couldn't download a newer yt-dlp ({type(e).__name__}); using the bundled one.")
        return None


def activate_overlay(log=print) -> str:
    """Import the downloaded yt-dlp if it's newer than the bundled one. Returns the version used."""
    bundled = bundled_version()
    current = _current_overlay()
    if current and is_newer(current[0], bundled) and "yt_dlp" not in sys.modules:
        version, folder = current
        sys.path.insert(0, str(folder))
        try:
            import importlib
            yt_dlp = importlib.import_module("yt_dlp")
            importlib.import_module("yt_dlp_ejs")
            if str(folder) in (getattr(yt_dlp, "__file__", "") or ""):
                return version
        except Exception as e:  # noqa: BLE001
            log(f"Downloaded yt-dlp {version} failed to load ({type(e).__name__}); using the bundled one.")
        # Fall back: forget the overlay and anything imported from it.
        sys.path.remove(str(folder))
        for mod in [m for m in sys.modules if m.split(".")[0] in ("yt_dlp", "yt_dlp_ejs")]:
            del sys.modules[mod]
        try:
            (overlay_root() / "current").unlink()
        except OSError:
            pass
    return bundled
