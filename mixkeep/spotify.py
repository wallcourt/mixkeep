"""Read track lists from public Spotify playlist / album / track links.

Uses Spotify's public embed page, which needs no API keys. The official Web
API only returns playlist items for playlists the signed-in user owns, so it
can't be used for arbitrary shared links.

Limitation: the embed page returns at most 100 tracks. For longer playlists the
user pastes the songs themselves (see tracklist.py).
"""

from __future__ import annotations

import base64
import html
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
                "isExplicit": entity.get("isExplicit"),
            }
        ]

    year = ((entity.get("releaseDate") or {}).get("isoString") or "")[:4] or None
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
                # An album's songs share its name, cover and year; a single song has its
                # cover and year here. Playlist songs need track_details() for theirs.
                album=entity.get("name") if kind == "album" else None,
                year=year if kind in ("album", "track") else None,
                cover_url=cover if kind in ("album", "track") else None,
                explicit=t.get("isExplicit") if t.get("isExplicit") is not None else None,
            )
        )

    if not tracks:
        raise SpotifyError("No tracks found at that link.")

    if kind == "album" and not year:
        try:  # the album page has no date; its first song's page does
            year = track_details(tracks[0].source_id, timeout=timeout, session=session)["year"]
        except (SourceError, requests.RequestException):
            year = None
        for t in tracks:
            t.year = year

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


_META_RE = re.compile(r'<meta (?:property|name)="([^"]+)" content="([^"]*)"')


def track_details(sid: str, timeout: float = 20, session: requests.Session | None = None) -> dict:
    """Title, artist, length, album, year and cover of one song.

    Reads the song's public page, whose link-preview tags name the album
    ("Artist · Album · Song · 2020"). Falls back to the embed page (no album name)
    if that page changes.
    """
    resp = (session or requests).get(f"https://open.spotify.com/track/{sid}",
                                     headers={"Accept-Language": "en-US,en;q=0.9"}, timeout=timeout)
    if resp.status_code == 404:
        raise SpotifyError("Spotify says that song doesn't exist.")
    if resp.status_code == 429:
        try:
            wait = float(resp.headers.get("Retry-After", 5))
        except ValueError:
            wait = 5.0
        raise RateLimited(wait)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    meta = {k: html.unescape(v) for k, v in _META_RE.findall(resp.text)}
    title, artist = meta.get("og:title", "").strip(), meta.get("music:musician_description", "").strip()
    if not title or not artist:
        t = fetch(f"https://open.spotify.com/track/{sid}", timeout=timeout, session=session).tracks[0]
        return {"title": t.title, "artist": t.artist, "duration_s": t.duration_s,
                "album": None, "year": t.year, "cover_url": t.cover_url, "explicit": t.explicit}
    album = None
    m = re.match(r"^(?P<album>.+) · Song · \d{4}$", meta.get("og:description", "").removeprefix(artist + " · "))
    if m:
        album = m.group("album").strip()
    try:
        duration = float(meta.get("music:duration") or 0)
    except ValueError:
        duration = 0.0
    return {"title": title, "artist": artist, "duration_s": duration, "album": album,
            "year": (meta.get("music:release_date") or "")[:4] or None,
            "cover_url": meta.get("og:image") or None, "explicit": _page_explicit(resp.text, sid)}


_STATE_RE = re.compile(r'<script id="initialState" type="text/plain">([^<]+)</script>')


def _page_explicit(page: str, sid: str) -> bool | None:
    """The song's own rating from the page's app data (the visible badges include other songs')."""
    m = _STATE_RE.search(page)
    if not m:
        return None
    try:
        state = json.loads(base64.b64decode(m.group(1)))
        item = state["entities"]["items"][f"spotify:track:{sid}"]
    except (ValueError, KeyError, TypeError):
        return None
    return "EXPLICIT" in ((item.get("contentRatingV2") or {}).get("labels") or [])
