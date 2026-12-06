"""Draw Mixkeep's app icon and write icon.png, icon.ico and (on macOS) icon.icns.

Run from the repo root:  python packaging/make_icons.py   (needs Pillow)
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
S = 1024  # master size
GREEN_TOP, GREEN_BOTTOM = (46, 160, 106), (22, 104, 66)


def draw() -> Image.Image:
    scale = 4  # draw large, then downsample for smooth edges
    n = S * scale
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))

    # Rounded-square background with a vertical gradient (macOS-style margins).
    margin, radius = int(n * 0.09), int(n * 0.2)
    grad = Image.new("RGBA", (n, n))
    gd = ImageDraw.Draw(grad)
    for y in range(n):
        t = y / (n - 1)
        gd.line([(0, y), (n, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(GREEN_TOP, GREEN_BOTTOM)) + (255,))
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).rounded_rectangle([margin, margin, n - margin, n - margin], radius, fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    cx, cy = n // 2, int(n * 0.41)
    r = int(n * 0.215)
    white, green = (255, 255, 255, 255), GREEN_BOTTOM + (255,)
    # Record: white disc, grooves, label, spindle hole.
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=white)
    for k in (0.84, 0.70):
        rr = int(r * k)
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=(214, 236, 224, 255), width=int(n * 0.006))
    lr = int(r * 0.36)
    d.ellipse([cx - lr, cy - lr, cx + lr, cy + lr], fill=green)
    hr = int(r * 0.09)
    d.ellipse([cx - hr, cy - hr, cx + hr, cy + hr], fill=white)

    # "Keep" arrow underneath: a short stem into a tray.
    stem_top, head_top, tip = int(n * 0.665), int(n * 0.70), int(n * 0.765)
    stem_w, aw = int(n * 0.034), int(n * 0.075)
    d.rectangle([cx - stem_w // 2, stem_top, cx + stem_w // 2, head_top + 2], fill=white)
    d.polygon([(cx - aw, head_top), (cx + aw, head_top), (cx, tip)], fill=white)
    tw, tray_y = int(n * 0.17), int(n * 0.795)
    d.rounded_rectangle([cx - tw, tray_y, cx + tw, tray_y + int(n * 0.03)], int(n * 0.015), fill=white)

    return img.resize((S, S), Image.LANCZOS)


def main() -> None:
    master = draw()
    master.save(HERE / "icon.png")
    master.save(HERE / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    if sys.platform == "darwin" and shutil.which("iconutil"):
        with tempfile.TemporaryDirectory() as tmp:
            iconset = Path(tmp) / "icon.iconset"
            iconset.mkdir()
            for size in (16, 32, 128, 256, 512):
                master.resize((size, size), Image.LANCZOS).save(iconset / f"icon_{size}x{size}.png")
                master.resize((size * 2, size * 2), Image.LANCZOS).save(iconset / f"icon_{size}x{size}@2x.png")
            subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(HERE / "icon.icns")], check=True)
    print("wrote", ", ".join(p.name for p in sorted(HERE.glob("icon.*"))))


if __name__ == "__main__":
    main()
