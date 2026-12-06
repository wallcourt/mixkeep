# PyInstaller recipe for the Mixkeep desktop app.
#   pip install -e ".[build]" && pyinstaller packaging/mixkeep.spec --noconfirm
# Produces dist/Mixkeep.app on macOS and dist/Mixkeep/ (Mixkeep.exe) on Windows.
# yt-dlp, pywebview and imageio-ffmpeg bring their own PyInstaller hooks.

import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

import deno

ROOT = Path(SPECPATH).parent
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "mixkeep" / "__init__.py").read_text()).group(1)

datas = [
    (str(ROOT / "mixkeep" / "templates"), "mixkeep/templates"),
    *collect_data_files("yt_dlp_ejs"),       # the JavaScript yt-dlp runs in Deno
    *copy_metadata("yt-dlp"),                # lets the updater see the bundled version
    (str(ROOT / "packaging" / "THIRD-PARTY-NOTICES.txt"), "."),
]
binaries = [(deno.find_deno_bin(), "bin")]   # tools.deno_path() looks in <bundle>/bin

a = Analysis(
    [str(ROOT / "packaging" / "mixkeep_app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=["yt_dlp_ejs", "mixkeep.web", "mixkeep.converter"],
    excludes=["tkinter", "PyInstaller", "pip", "setuptools"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Mixkeep",
    console=False,
    icon=str(ROOT / "packaging" / ("icon.icns" if sys.platform == "darwin" else "icon.ico")),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Mixkeep", upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Mixkeep.app",
        icon=str(ROOT / "packaging" / "icon.icns"),
        bundle_identifier="io.github.wallcourt.mixkeep",
        version=VERSION,
        info_plist={
            "CFBundleDisplayName": "Mixkeep",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.music",
            "NSHumanReadableCopyright": "MIT licensed. Not affiliated with Spotify, Apple or YouTube.",
        },
    )
