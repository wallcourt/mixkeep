"""Cover art for the MP3s: download it once per album and make YouTube thumbnails square."""

from __future__ import annotations

import functools
import re
import subprocess

import requests

from .tools import ffmpeg_location

MAX_BYTES = 5_000_000
_YT_THUMB_RE = re.compile(r"^https://i\.ytimg\.com/vi/([\w-]{11})/")


def youtube_url(video_id: str) -> str:
    return f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg"


@functools.lru_cache(maxsize=64)  # songs from the same album share a cover
def get(url: str) -> bytes | None:
    """JPEG or PNG bytes for `url`, or None if it can't be fetched. Never raises."""
    try:
        m = _YT_THUMB_RE.match(url)
        if m:
            # Not every video has the full-size thumbnail; the medium one always exists.
            # Both are 16:9 with no black bars, so a centre square crop is clean.
            data = _download(url) or _download(f"https://i.ytimg.com/vi/{m.group(1)}/mqdefault.jpg")
            return _square(data) if data else None
        return _download(url)
    except Exception:  # noqa: BLE001 - a missing cover must never fail a song
        return None


def mime(data: bytes) -> str:
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"


def _download(url: str) -> bytes | None:
    try:
        r = requests.get(url, timeout=15)
    except requests.RequestException:
        return None
    if r.status_code != 200 or not r.headers.get("Content-Type", "").startswith("image/"):
        return None
    return r.content if 0 < len(r.content) <= MAX_BYTES else None


def _square(data: bytes) -> bytes:
    """Centre-crop to a square with FFmpeg; the original if that fails."""
    exe = ffmpeg_location() or "ffmpeg"
    try:
        out = subprocess.run(
            [exe, "-v", "error", "-i", "pipe:0", "-vf", "crop='min(iw,ih)':'min(iw,ih)'",
             "-frames:v", "1", "-q:v", "2", "-f", "image2", "-c:v", "mjpeg", "pipe:1"],
            input=data, capture_output=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return data
    return out.stdout if out.returncode == 0 and out.stdout[:2] == b"\xff\xd8" else data
