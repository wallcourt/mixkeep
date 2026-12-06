"""Write THIRD-PARTY-NOTICES.txt for the desktop app from the build environment's packages.

Run in the build environment before PyInstaller:  python packaging/notices.py
"""

import sys
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

# Present in the build environment but not shipped in the app.
BUILD_ONLY = {
    "mixkeep", "pip", "setuptools", "wheel", "pyinstaller", "pyinstaller-hooks-contrib", "altgraph",
    "macholib", "pefile", "pywin32-ctypes", "packaging", "pillow", "pyflakes",
}

HEADER = """Mixkeep desktop app: third-party notices
=========================================

Mixkeep's own code is MIT licensed (see LICENSE below). This app also bundles the
programs and libraries listed further down, each under its own license.

Two bundled components are licensed under the GNU General Public License: FFmpeg
(the audio converter) and mutagen (the MP3 tag library, GPL-2.0-or-later). The app
bundle as a whole is therefore distributed under the terms of the GNU GPL, version 2
or (at your option) any later version. Corresponding source code:

  Mixkeep:     https://github.com/wallcourt/mixkeep
  mutagen:     https://github.com/quodlibet/mutagen   (version listed below)
  FFmpeg:      https://ffmpeg.org/download.html       (version listed below). The binary
               comes from the imageio-ffmpeg project (https://github.com/imageio/imageio-ffmpeg),
               which uses these builds: Windows https://www.gyan.dev/ffmpeg/builds/,
               macOS Intel https://evermeet.cx/ffmpeg/, others built by imageio-binaries
               (https://github.com/imageio/imageio-binaries).
  Deno:        https://github.com/denoland/deno       (MIT)
  Python:      https://www.python.org/downloads/source/ (PSF License)

The GNU GPL v2 is at https://www.gnu.org/licenses/old-licenses/gpl-2.0.html

Mixkeep is not affiliated with, endorsed by, or sponsored by Spotify, Apple or YouTube.
"""


def _license(m) -> str:
    lic = m.get("License-Expression")
    if lic:
        return lic
    classifiers = [c.split("::")[-1].strip() for c in m.get_all("Classifier") or [] if c.startswith("License ::")]
    if classifiers:
        return "; ".join(classifiers)
    raw = (m.get("License") or "").strip().splitlines()
    return raw[0][:80] if raw else "see project"


def _url(m) -> str:
    for entry in m.get_all("Project-URL") or []:
        label, _, url = entry.partition(",")
        if label.strip().lower() in ("source", "repository", "source code", "homepage", "home"):
            return url.strip()
    return (m.get("Home-page") or "").strip()


def main() -> None:
    rows = []
    for dist in metadata.distributions():
        name = dist.metadata["Name"]
        if not name or name.lower() in BUILD_ONLY:
            continue
        rows.append((name, dist.version, _license(dist.metadata), _url(dist.metadata)))
    rows.sort(key=lambda r: r[0].lower())

    ffmpeg_version = "unknown"
    try:
        import subprocess

        import imageio_ffmpeg
        out = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-version"], capture_output=True, text=True).stdout
        ffmpeg_version = out.split()[2]
    except Exception:  # noqa: BLE001
        pass

    lines = [HEADER, "Bundled programs", "----------------",
             f"FFmpeg {ffmpeg_version}  GPL  https://ffmpeg.org",
             f"Python {sys.version.split()[0]}  PSF-2.0  https://www.python.org", "",
             "Bundled Python packages", "-----------------------"]
    width = max(len(r[0]) for r in rows) + 2
    for name, version, lic, url in rows:
        lines.append(f"{name.ljust(width)}{version.ljust(14)}{lic}" + (f"  {url}" if url else ""))
    lines += ["", "", "Mixkeep license", "---------------", (ROOT / "LICENSE").read_text()]
    (HERE / "THIRD-PARTY-NOTICES.txt").write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote THIRD-PARTY-NOTICES.txt ({len(rows)} packages)")


if __name__ == "__main__":
    main()
