"""Recognise a link from any supported service and read its track list."""

from __future__ import annotations

from . import applemusic, spotify, tracklist, ytplaylist
from .models import Collection, SourceError

SERVICE_NAMES = {"spotify": "Spotify", "apple": "Apple Music", "youtube": "YouTube"}


def parse_url(url: str) -> tuple[str, str, str]:
    """Return (service, kind, id). Two links to the same playlist give the same tuple."""
    url = (url or "").strip()
    if tracklist.is_list_url(url):
        return tracklist.identity(url)
    try:
        kind, sid = spotify.parse_url(url)
        return "spotify", kind, sid
    except SourceError:
        pass
    for service, parser in (("apple", applemusic.parse_url), ("youtube", ytplaylist.parse_url)):
        parsed = parser(url)
        if parsed:
            return (service, *parsed)
    raise SourceError(
        "That doesn't look like a Spotify, Apple Music or YouTube playlist, album or song link."
    )


def fetch(url: str) -> Collection:
    service, _, _ = parse_url(url)
    return {"spotify": spotify.fetch, "apple": applemusic.fetch, "youtube": ytplaylist.fetch}[service](url)
