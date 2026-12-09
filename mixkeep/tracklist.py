"""Playlists made from a pasted list of Spotify song links.

Spotify's public playlist page stops at 100 songs, but its desktop app copies every
selected song as a link (select all, then copy). Pasting those links into Mixkeep
gets around the limit: each song is read from its own public page, which needs no
API keys.

A pasted playlist has no link to re-read, so its song list is saved in its folder
(SONGS_FILE). Syncing it again reuses that list; pasting an updated list under the
same name syncs the changes. The name is what identifies the playlist.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from typing import Callable
from urllib.parse import quote, unquote, unquote_plus

import requests

from . import spotify, youtube
from .models import Collection, SourceError, Track

SCHEME = "mixkeep:list/"  # the "link" stored for a pasted playlist: SCHEME + quoted name
SONGS_FILE = ".mixkeep-songs.json"
WORKERS = 4  # parallel lookups
MIN_INTERVAL = 0.4  # seconds between lookups at full speed (all workers together): 150 a minute
MAX_INTERVAL = 2.0
MIN_BACKOFF = 10.0
MAX_BACKOFF = 120.0
GIVE_UP_AFTER = 600.0  # stop if Spotify has refused every lookup for this long

_TRACK_RE = re.compile(r"(?:open\.spotify\.com/(?:intl-[a-z]{2}/)?track/|spotify:track:)([A-Za-z0-9]{22})")
# Songs from the user's own files copy as open.spotify.com/local/artist/album/title/seconds.
_LOCAL_RE = re.compile(r"(?:open\.spotify\.com/local/|spotify:local:)([^\s/:]*)[/:]([^\s/:]*)[/:]([^\s/:]*)[/:](\d*)")
_OTHER_RE = re.compile(r"open\.spotify\.com/(?:intl-[a-z]{2}/)?(playlist|album|episode|show|artist)/")

HOW_TO = ("open the playlist in the Spotify desktop app, click any song, press Ctrl+A (⌘A on a Mac) "
          "to select every song, then Ctrl+C (⌘C) to copy them")


# --------------------------------------------------------------------------- identity

def is_list_url(url: str) -> bool:
    return (url or "").startswith(SCHEME)


def make_url(name: str) -> str:
    return SCHEME + quote(clean_name(name), safe="")


def name_from_url(url: str) -> str:
    return unquote(url[len(SCHEME):])


def clean_name(name: str) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise SourceError("Give the playlist a name.")
    return name


def identity(url: str) -> tuple[str, str, str]:
    """Same shape as sources.parse_url; names that make the same folder are the same playlist."""
    return "list", "playlist", youtube.safe_filename(name_from_url(url)).casefold()


# --------------------------------------------------------------------------- reading pasted text

def parse_text(text: str) -> tuple[list[tuple[str, object]], list[str]]:
    """Return ([(kind, value)...], notes). kind is "track" (value: ID) or "local" (value: Track)."""
    items: list[tuple[str, object]] = []
    others = 0
    for line in (text or "").splitlines():
        found = False
        for m in _TRACK_RE.finditer(line):
            items.append(("track", m.group(1)))
            found = True
        for m in _LOCAL_RE.finditer(line):
            artist, _album, title, secs = (unquote_plus(g) for g in m.groups())
            if title:
                items.append(("local", (artist, title, float(secs or 0))))
                found = True
        if not found and _OTHER_RE.search(line):
            others += 1
    notes = []
    if others:
        notes.append(f"Skipped {others} link{'s' if others != 1 else ''} that "
                     f"{'aren’t songs' if others != 1 else 'isn’t a song'} (podcast episodes, "
                     "albums or playlists).")
    if not items:
        raise SourceError(
            "No Spotify song links found. To copy a playlist's songs, " + HOW_TO + "."
            + (" A playlist link on its own only gives the first 100 songs." if others else "")
        )
    return items, notes


class Pacer:
    """Spaces out requests from all workers and backs off together when Spotify says "slow down".

    Spotify answers too many requests with 429 and "Retry-After: 0", and keeps refusing for a
    while, so retrying straight away doesn't help. Each 429 pauses everyone (10 s, doubling up to
    2 min) and halves the request rate; a run of successes speeds back up.
    """

    def __init__(self, interval: float | None = None, give_up: float | None = None):
        self.interval = MIN_INTERVAL if interval is None else interval
        self.give_up = give_up
        self.backoff = 0.0
        self.next_at = 0.0
        self.paused_until = 0.0
        self.streak = 0
        self.last_success = time.monotonic()
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next_at, self.paused_until)
            self.next_at = at + self.interval
        if at > now:
            time.sleep(at - now)

    def ok(self) -> None:
        with self.lock:
            self.last_success = time.monotonic()
            self.backoff = 0.0
            self.streak += 1
            if self.streak >= 50:
                self.streak = 0
                self.interval = max(MIN_INTERVAL, self.interval * 0.8)

    def limited(self, retry_after: float) -> None:
        with self.lock:
            now = time.monotonic()
            self.streak = 0
            if now < self.paused_until:
                return  # another worker already backed off for this
            self.backoff = min(MAX_BACKOFF, max(MIN_BACKOFF, self.backoff * 2, retry_after))
            self.paused_until = now + self.backoff
            self.interval = min(MAX_INTERVAL, self.interval * 2)

    def waiting(self) -> float:
        return max(0.0, self.paused_until - time.monotonic())

    def stalled(self) -> bool:
        limit = GIVE_UP_AFTER if self.give_up is None else self.give_up
        return time.monotonic() - self.last_success > limit


def lookup(session: requests.Session, sid: str, pacer: Pacer) -> dict | None:
    """Title, artist, length, album, year and cover of one song from its public page.

    None if it can't be read.
    """
    errors = 0
    while not pacer.stalled():
        pacer.wait()
        try:
            info = spotify.track_details(sid, session=session)
        except spotify.RateLimited as e:
            pacer.limited(e.retry_after)  # not this song's fault: wait and try again
            continue
        except SourceError:
            return None  # removed or unavailable song
        except requests.RequestException:
            errors += 1
            if errors >= 3:
                return None
            time.sleep(2 * errors)
            continue
        pacer.ok()
        return info
    return None


def resolve(text: str, name: str, cache: dict[str, dict] | None = None,
            on_progress: Callable[[int, int, float], None] | None = None) -> Collection:
    """Turn pasted song links into a Collection. `cache` maps song ID -> saved details.

    on_progress(done, total, waiting_s) is called as songs are read; waiting_s > 0 means
    Spotify asked us to slow down and lookups are paused.
    """
    name = clean_name(name)
    items, notes = parse_text(text)
    cache = cache or {}
    to_fetch = list(dict.fromkeys(v for k, v in items if k == "track" and v not in cache))
    found = dict(cache)
    progress = on_progress or (lambda *_: None)
    progress(0, len(to_fetch), 0.0)
    if to_fetch:
        pacer = Pacer()
        with requests.Session() as session, ThreadPoolExecutor(WORKERS) as pool:
            futures = {pool.submit(lookup, session, sid, pacer): sid for sid in to_fetch}
            pending, done = set(futures), 0
            while pending:
                finished, pending = wait(pending, timeout=1.0)
                for f in finished:
                    info = f.result()
                    if info:
                        found[futures[f]] = info
                    done += 1
                progress(done, len(to_fetch), pacer.waiting())

    tracks, missing = [], []
    for kind, value in items:
        if kind == "local":
            artist, title, secs = value
            sid = f"local:{artist}:{title}".casefold()
            info = {"title": title, "artist": artist, "duration_s": secs}
        else:
            sid, info = value, found.get(value)
            if not info:
                missing.append(f"https://open.spotify.com/track/{sid}")
                continue
        tracks.append(Track(index=len(tracks) + 1, title=info["title"], artist=info["artist"],
                            duration_s=info["duration_s"], source_id=sid, album=info.get("album"),
                            year=info.get("year"), cover_url=info.get("cover_url"),
                            explicit=info.get("explicit")))
    if not tracks:
        raise SourceError("Couldn't read any of those songs from Spotify. Try again in a minute.")
    if missing:
        notes.append(f"{len(missing)} song{'s' if len(missing) != 1 else ''} couldn't be read from "
                     "Spotify and {} left out. Paste the same songs again later to add {}: ".format(
                         "were" if len(missing) != 1 else "was",
                         "them" if len(missing) != 1 else "it")
                     + ", ".join(missing[:5]) + (" …" if len(missing) > 5 else ""))
    return Collection(service="spotify", kind="playlist", name=name, owner="", cover_url=None,
                      tracks=tracks, notes=notes)


# --------------------------------------------------------------------------- saved list

def load(folder: Path) -> list[dict]:
    try:
        data = json.loads((folder / SONGS_FILE).read_text(encoding="utf-8"))
        return list(data.get("songs") or [])
    except (OSError, ValueError, AttributeError):
        return []


def cache_from(songs: list[dict]) -> dict[str, dict]:
    return {s["id"]: s for s in songs if s.get("id") and not s["id"].startswith("local:")}


def from_saved(songs: list[dict], name: str) -> Collection:
    tracks = [Track(index=i, title=s["title"], artist=s.get("artist", ""),
                    duration_s=s.get("duration_s", 0), source_id=s["id"], album=s.get("album"),
                    year=s.get("year"), cover_url=s.get("cover_url"), explicit=s.get("explicit"))
              for i, s in enumerate(songs, start=1)]
    return Collection(service="spotify", kind="playlist", name=name, owner="", cover_url=None,
                      tracks=tracks)


def save(folder: Path, coll: Collection) -> None:
    data = {"version": 1, "name": coll.name, "songs": [
        {"id": t.source_id, "title": t.title, "artist": t.artist, "duration_s": t.duration_s,
         **{k: v for k in ("album", "year", "cover_url", "explicit") if (v := getattr(t, k)) is not None}}
        for t in coll.tracks]}
    tmp = folder / (SONGS_FILE + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, folder / SONGS_FILE)
