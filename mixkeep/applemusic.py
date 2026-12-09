"""Read track lists from public Apple Music playlist / album / song links.

Apple's public web pages embed the track list as JSON (`serialized-server-data`),
so no Apple developer token is needed. Song links are resolved through their album page,
which carries the duration.
"""

from __future__ import annotations

import json
import re
from urllib.parse import parse_qs, urlparse

import requests

from .models import Collection, SourceError, Track

_URL_RE = re.compile(
    r"music\.apple\.com/(?P<cc>[a-z]{2})/(?P<kind>playlist|album|song)/(?:[^/?#]+/)?"
    r"(?P<id>pl\.[\w.-]+|\d+)"
)
_DATA_RE = re.compile(r'<script type="application/json" id="serialized-server-data">(.*?)</script>', re.S)
_COUNT_RE = re.compile(r"^([\d,.]+)\s+songs?\b", re.I)
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def parse_url(url: str) -> tuple[str, str] | None:
    """Return (kind, id) for an Apple Music link, or None if it isn't one.

    An album link with ?i=<song id> means a single song.
    """
    m = _URL_RE.search(url.strip())
    if not m:
        return None
    kind, cid = m.group("kind"), m.group("id")
    if kind == "album":
        song = parse_qs(urlparse(url.strip()).query).get("i", [None])[0]
        if song and song.isdigit():
            return "song", song
    return kind, cid


def _page(url: str, timeout: float) -> dict:
    resp = requests.get(url, headers=_HEADERS, timeout=timeout)
    if resp.status_code == 404:
        raise SourceError("Apple Music says that link doesn't exist (is the playlist shared publicly?).")
    resp.raise_for_status()
    resp.encoding = "utf-8"  # pages omit the charset; requests would guess Latin-1
    m = _DATA_RE.search(resp.text)
    if not m:
        raise SourceError("Couldn't read the Apple Music page; its format may have changed.")
    try:
        return json.loads(m.group(1))["data"][0]["data"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
        raise SourceError("Unexpected Apple Music page layout; its format may have changed.") from e


def _artwork(art: dict | None, size: int = 600) -> str | None:
    tmpl = ((art or {}).get("dictionary") or {}).get("url")
    if not tmpl:
        return None
    return tmpl.replace("{w}", str(size)).replace("{h}", str(size)).replace("{f}", "jpg")


def _links(item: dict) -> str:
    return ", ".join(link["title"] for link in item.get("subtitleLinks") or [] if link.get("title"))


def _album_name(item: dict) -> str | None:
    links = item.get("tertiaryLinks") or []
    return (links[0].get("title") or None) if links else None


def _section(sections: list[dict], kind: str) -> dict | None:
    return next((s for s in sections if s.get("itemKind") == kind), None)


def fetch(url: str, timeout: float = 20) -> Collection:
    parsed = parse_url(url)
    if not parsed:
        raise SourceError("That doesn't look like an Apple Music playlist, album or song link.")
    kind, cid = parsed

    only_song = None
    if kind == "song":
        only_song = cid
        if "/song/" in url:
            # Song pages lack durations; find the album the song belongs to.
            data = _page(url, timeout)
            head = (_section(data.get("sections", []), "songDetailHeader") or {}).get("items", [{}])[0]
            album_url = (head.get("contentDescriptor") or {}).get("url")
            if not album_url:
                raise SourceError("Couldn't find the album for that Apple Music song.")
            url = album_url
        kind = "album"

    data = _page(url, timeout)
    sections = data.get("sections", [])
    header = (_section(sections, "containerDetailHeaderLockup") or {}).get("items", [{}])[0]
    track_list = _section(sections, "trackLockup")
    if not track_list or not track_list.get("items"):
        raise SourceError("No songs found at that Apple Music link.")

    name = header.get("title") or cid
    owner = _links(header)
    album_cover = (_artwork(header.get("artwork")) or _artwork(track_list.get("containerArtwork"))
                   if kind == "album" else None)
    tracks: list[Track] = []
    for item in track_list["items"]:
        ids = (item.get("contentDescriptor") or {}).get("identifiers") or {}
        tid = str(ids.get("storeAdamID") or item.get("id", "").rsplit(" - ", 1)[-1])
        if only_song and tid != only_song:
            continue
        if not item.get("title"):
            continue
        tracks.append(Track(
            index=len(tracks) + 1,
            title=item["title"].strip(),
            # Album tracks often omit the artist when it's the album artist.
            artist=_links(item) or owner,
            duration_s=(item.get("duration") or 0) / 1000,
            source_id=tid,
            # Playlist songs carry their own cover and album; an album's songs use the album's.
            album=name if kind == "album" else _album_name(item),
            cover_url=_artwork(item.get("artwork")) or album_cover,
            explicit=bool(item.get("showExplicitBadge")),
        ))
    if not tracks:
        raise SourceError("Couldn't find that song on its Apple Music album page.")

    notes = []
    footer = (_section(sections, "containerDetailTracklistFooterLockup") or {}).get("items", [{}])[0]
    m = _COUNT_RE.match(footer.get("description") or "")
    total = int(re.sub(r"\D", "", m.group(1))) if m else None
    if not only_song and total and total > len(tracks):
        notes.append(f"Apple Music's public page only lists the first {len(tracks)} of {total} "
                     "songs, so the rest aren't included.")

    if only_song:
        name, owner, kind = tracks[0].title, tracks[0].artist, "track"
    return Collection(
        service="apple",
        kind=kind,
        name=name,
        owner=owner,
        cover_url=_artwork(header.get("artwork")) or _artwork(track_list.get("containerArtwork")),
        tracks=tracks,
        notes=notes,
    )

