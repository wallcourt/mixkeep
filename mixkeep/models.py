"""Service-neutral track lists. Each source (Spotify, Apple Music, YouTube) produces these."""

from __future__ import annotations

from dataclasses import dataclass, field


class SourceError(Exception):
    """A link couldn't be recognised or read. The message is shown to the user as-is."""


@dataclass
class Track:
    index: int  # 1-based position in the playlist
    title: str
    artist: str  # comma-separated artists
    duration_s: float
    source_id: str  # the service's own ID for this track; identifies its file across syncs
    # Set when the source *is* a YouTube video, so no matching is needed.
    video_id: str | None = None
    video_title: str | None = None
    video_channel: str | None = None
    # Album details for the MP3's tags and cover art (filled in when the source has them).
    album: str | None = None
    year: str | None = None
    cover_url: str | None = None
    explicit: bool | None = None  # None: the source doesn't say

    @property
    def primary_artist(self) -> str:
        return self.artist.split(",")[0].split(" & ")[0].strip()

    @property
    def label(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title


@dataclass
class Collection:
    service: str  # spotify | apple | youtube
    kind: str  # playlist | album | track
    name: str
    owner: str
    cover_url: str | None
    tracks: list[Track] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # warnings to show, e.g. a truncated list
    truncated: bool = False  # the service cut the list short (Spotify links stop at 100 songs)
