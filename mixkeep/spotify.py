"""Read track lists from public Spotify playlist / album / track links.

Uses Spotify's public embed page, which needs no API keys. The official Web
API only returns playlist items for playlists the signed-in user owns, so it
can't be used for arbitrary shared links.

Limitation: the embed page returns at most 100 tracks. For longer playlists the
user pastes the songs themselves (see tracklist.py).
"""

from __future__ import annotations

import json
import re

import requests

from .models import Collection, SourceError, Track

EMBED_LIMIT = 100
TRUNCATED_NOTE = (
    "Spotify only shares the first 100 songs of a playlist through its link. To get every "
    "song, open the playlist in the Spotify desktop app, click a song, press Ctrl+A (⌘A on "
    "a Mac) and Ctrl+C (⌘C), then paste the songs into Mixkeep under the same playlist name."
)

_URL_RE = re.compile(
    r"(?:open\.spotify\.com/(?:intl-[a-z]{2}/)?(?:embed/)?|spotify:)"
    r"(playlist|album|track)[/:]([A-Za-z0-9]{22})"
)
_NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S
)
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


SpotifyError = SourceError  # kept for older imports


class RateLimited(SourceError):
    def __init__(self, retry_after: float):
        super().__init__("Spotify is asking us to slow down. Try again in a minute.")
        self.retry_after = retry_after


def parse_url(url: str) -> tuple[str, str]:
    m = _URL_RE.search(url.strip())
    if not m:
        raise SpotifyError(
            "That doesn't look like a Spotify playlist, album or track link."
        )
    return m.group(1), m.group(2)


def fetch(url: str, timeout: float = 20, session: requests.Session | None = None) -> Collection:
    kind, sid = parse_url(url)
    resp = (session or requests).get(
        f"https://open.spotify.com/embed/{kind}/{sid}", headers=_HEADERS, timeout=timeout
    )
    if resp.status_code == 404:
        raise SpotifyError("Spotify says that link doesn't exist (is it private?).")
    if resp.status_code == 429:
        try:
            wait = float(resp.headers.get("Retry-After", 5))
        except ValueError:
            wait = 5.0
        raise RateLimited(wait)
    resp.raise_for_status()
    resp.encoding = "utf-8"  # pages omit the charset; requests would guess Latin-1

    m = _NEXT_DATA_RE.search(resp.text)
    if not m:
        raise SpotifyError("Couldn't read the Spotify page; its format may have changed.")
    try:
        entity = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    except (KeyError, TypeError, json.JSONDecodeError) as e:
        raise SpotifyError("Unexpected Spotify page layout; its format may have changed.") from e

    cover = None
    sources = (entity.get("coverArt") or {}).get("sources") or []
    if sources:
        cover = max(sources, key=lambda s: s.get("width") or 0).get("url")
    else:  # album and track embeds keep artwork under visualIdentity instead
        images = (entity.get("visualIdentity") or {}).get("image") or []
        if images:
            cover = max(images, key=lambda i: i.get("maxWidth") or 0).get("url")

    owner = entity.get("subtitle") or ""
    raw_tracks = entity.get("trackList")
    if kind == "track" or not raw_tracks:
        # A single-track embed describes the track itself.
        raw_tracks = [
            {
                "uri": entity.get("uri", f"spotify:track:{sid}"),
                "title": entity.get("title") or entity.get("name"),
                "subtitle": ", ".join(a.get("name", "") for a in entity.get("artists", []))
                or entity.get("subtitle", ""),
                "duration": entity.get("duration", 0),
            }
        ]

    tracks = []
    for i, t in enumerate(raw_tracks, start=1):
        if t.get("entityType", "track") != "track":
            continue  # skip podcast episodes
        title = (t.get("title") or "").strip()
        if not title:
            continue
        tracks.append(
            Track(
                index=i,
                title=title,
                artist=(t.get("subtitle") or "").replace(" ", " ").strip(),
                duration_s=(t.get("duration") or 0) / 1000,
                source_id=(t.get("uri") or "").rsplit(":", 1)[-1],
            )
        )

    if not tracks:
        raise SpotifyError("No tracks found at that link.")

    notes = []
    truncated = kind == "playlist" and len(raw_tracks) >= EMBED_LIMIT
    if truncated:
        notes.append(TRUNCATED_NOTE)
    return Collection(
        service="spotify",
        kind=kind,
        name=entity.get("name") or entity.get("title") or sid,
        owner=owner,
        cover_url=cover,
        tracks=tracks,
        notes=notes,
        truncated=truncated,
    )
