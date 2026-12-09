"""Convert / sync a playlist (Spotify, Apple Music or YouTube): match each track on YouTube, download, tag, write M3U.

Each output folder holds a `.mixkeep.json` manifest recording, per source
track, which file and which YouTube video it came from. That makes every run a
sync: re-running a playlist downloads only new tracks, renumbers files whose
position changed, moves removed tracks into REMOVED_DIR (or deletes them), and
restores tracks that come back. Fixes made on the review screen are stored as
"confirmed" and reused on every later run.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

from . import sources, tracklist, youtube
from .models import Track

MANIFEST = ".mixkeep.json"
LEGACY_MANIFESTS = (".spotifytomp3.json",)  # read for folders made before the rename
REMOVED_DIR = "Removed from playlist"
_CLEANUP_SUFFIXES = {".part", ".webm", ".m4a", ".opus", ".ytdl", ".mp4"}


@dataclass
class TrackStatus:
    index: int
    label: str
    source_id: str = ""
    duration: float = 0.0
    # queued | searching | downloading | converting | done | skipped | failed
    state: str = "queued"
    message: str = ""
    filename: str | None = None
    match: dict | None = None  # Candidate.to_dict() of the video in the MP3
    confidence: str | None = None  # high | low | confirmed
    reasons: list[str] = field(default_factory=list)
    alternatives: list[dict] = field(default_factory=list)
    details: dict = field(default_factory=dict)  # album, year and cover_url, once known
    tagged: int = 0  # TAG_VERSION once the MP3 has those tags (cover art included)
    busy: bool = False  # a replace/search is running for this track
    new: bool = False  # added to the playlist since the last sync

    @property
    def key(self) -> str:
        return self.source_id or self.label

    @property
    def needs_review(self) -> bool:
        return self.state == "failed" or (
            self.state in ("done", "skipped") and self.confidence == "low"
        )


@dataclass
class SyncSummary:
    first_run: bool = True
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    restored: list[str] = field(default_factory=list)
    renumbered: int = 0
    removed_action: str = "moved"  # moved | deleted


@dataclass
class Job:
    url: str
    out_root: Path
    bitrate: str = "192"
    versions: str = "match"  # explicit/clean preference: see youtube.VERSIONS
    workers: int = 3
    delete_removed: bool = False
    pasted: str | None = None  # song links pasted for a playlist over Spotify's 100-song limit
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    state: str = "starting"  # starting | running | finished | error
    error: str | None = None
    name: str = ""
    owner: str = ""
    kind: str = ""
    service: str = ""
    notes: list[str] = field(default_factory=list)
    truncated: bool = False
    progress: str = ""  # what's happening before tracks start, e.g. reading pasted songs
    cover_url: str | None = None
    folder: Path | None = None
    album: str | None = None
    tracks: list[TrackStatus] = field(default_factory=list)
    source: dict[int, Track] = field(default_factory=dict)  # index -> Track
    sync: SyncSummary = field(default_factory=SyncSummary)
    created: float = field(default_factory=time.time)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    @property
    def total(self) -> int:
        return max(self.source) if self.source else 0

    def track(self, index: int) -> TrackStatus | None:
        return next((t for t in self.tracks if t.index == index), None)

    def counts(self) -> dict[str, int]:
        c = {"total": len(self.tracks), "done": 0, "skipped": 0, "failed": 0, "review": 0}
        for t in self.tracks:
            if t.state in c:
                c[t.state] += 1
            if t.needs_review:
                c["review"] += 1
        return c

    def to_dict(self) -> dict:
        with self._lock:
            tracks = []
            for t in self.tracks:
                d = vars(t).copy()
                d["needs_review"] = t.needs_review
                tracks.append(d)
            return {
                "id": self.id,
                "url": self.url,
                "state": self.state,
                "error": self.error,
                "name": self.name,
                "owner": self.owner,
                "cover_url": self.cover_url,
                "service": self.service,
                "service_name": sources.SERVICE_NAMES.get(self.service, ""),
                "notes": self.notes,
                "truncated": self.truncated,
                "pasted": tracklist.is_list_url(self.url),
                "progress": self.progress,
                "folder": str(self.folder) if self.folder else None,
                "counts": self.counts(),
                "sync": vars(self.sync).copy(),
                "tracks": tracks,
            }


Notify = Callable[[Job, "TrackStatus | None"], None]


# --------------------------------------------------------------------------- manifest

def _load_manifest(folder: Path) -> dict:
    for name in (MANIFEST, *LEGACY_MANIFESTS):
        try:
            return json.loads((folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return {}


def _track_record(t: TrackStatus) -> dict:
    return {
        "label": t.label, "filename": t.filename if t.state != "failed" else None,
        "failed": t.state == "failed", "match": t.match, "confidence": t.confidence,
        "reasons": t.reasons, "alternatives": t.alternatives,
        "details": t.details, "tagged": t.tagged,
    }


def _save_manifest(job: Job, finished: bool = False) -> None:
    with job._lock:
        old = _load_manifest(job.folder)
        current = {t.key: _track_record(t) for t in job.tracks if not t.message.startswith("Duplicate")}
        # Keep records of removed tracks so a fix (and the moved file) can be reused
        # if the track is added back later.
        removed = {k: v for k, v in old.get("removed", {}).items() if k not in current}
        for k, v in old.get("tracks", {}).items():
            if k not in current:
                removed[k] = v
        data = {
            "version": 2,
            "source_url": job.url,
            "name": job.name,
            "owner": job.owner,
            "kind": job.kind,
            "service": job.service,
            "cover_url": job.cover_url,
            "bitrate": job.bitrate,
            "last_synced": time.time() if finished else old.get("last_synced"),
            "tracks": current,
            "removed": removed,
        }
        tmp = job.folder / (MANIFEST + ".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, job.folder / MANIFEST)
        for name in LEGACY_MANIFESTS:
            (job.folder / name).unlink(missing_ok=True)


def library(out_root: Path) -> list[dict]:
    """Every playlist previously converted into `out_root`, most recently synced first."""
    items = []
    if not out_root.is_dir():
        return items
    folders = {mf.parent for name in (MANIFEST, *LEGACY_MANIFESTS) for mf in out_root.glob(f"*/{name}")}
    for folder in folders:
        m = _load_manifest(folder)
        if not m.get("source_url"):
            continue
        tracks = m.get("tracks", {}).values()
        items.append({
            "name": m.get("name") or folder.name,
            "url": m["source_url"],
            "pasted": tracklist.is_list_url(m["source_url"]),
            "kind": m.get("kind") or "",
            "service_name": sources.SERVICE_NAMES.get(m.get("service") or "spotify", ""),
            "owner": m.get("owner") or "",
            "cover_url": m.get("cover_url"),
            "folder": str(folder),
            "last_synced": m.get("last_synced"),
            "track_count": len(tracks),
            "review_count": sum(1 for t in tracks if t.get("failed") or t.get("confidence") == "low"),
        })
    items.sort(key=lambda i: i["last_synced"] or 0, reverse=True)
    return items


# --------------------------------------------------------------------------- sync bookkeeping

def _folder_for(job: Job, name: str) -> Path:
    """The folder for this playlist, following it if the playlist was renamed at its source."""
    want = job.out_root / youtube.safe_filename(name)
    kind_id = sources.parse_url(job.url)
    for item in library(job.out_root):
        try:
            same = sources.parse_url(item["url"]) == kind_id
        except sources.SourceError:
            continue
        have = Path(item["folder"])
        if same and have != want:
            if want.exists():
                return have  # name clash: keep using the old folder
            os.replace(have, want)
            old_m3u = want / (youtube.safe_filename(item["name"]) + ".m3u8")
            old_m3u.unlink(missing_ok=True)
            break
    want.mkdir(parents=True, exist_ok=True)
    return want


def _reconcile(job: Job, manifest: dict) -> None:
    """Bring files already on disk in line with the playlist's current contents and order."""
    saved, removed_saved = manifest.get("tracks", {}), manifest.get("removed", {})
    s = job.sync
    s.first_run = not saved
    s.removed_action = "deleted" if job.delete_removed else "moved"
    current = {t.key: t for t in job.tracks}
    removed_dir = job.folder / REMOVED_DIR

    # 1. Tracks no longer in the playlist: move aside (or delete).
    for key, rec in saved.items():
        if key in current:
            continue
        s.removed.append(rec.get("label") or key)
        f = job.folder / rec["filename"] if rec.get("filename") else None
        if f and f.is_file():
            if job.delete_removed:
                f.unlink()
            else:
                removed_dir.mkdir(exist_ok=True)
                os.replace(f, removed_dir / f.name)

    # 2. Work out where each existing file should go now (positions may have shifted).
    moves: list[tuple[Path, Path, int]] = []
    for st in job.tracks:
        if st.message.startswith("Duplicate"):
            continue
        track = job.source[st.index]
        want = youtube.track_filename(track, job.total)
        rec = saved.get(st.key)
        if rec is None:
            rec = removed_saved.get(st.key)
            src = removed_dir / rec["filename"] if rec and rec.get("filename") else None
            if src and src.is_file():
                s.restored.append(st.label)
                moves.append((src, job.folder / want, st.index))
                continue
            if not s.first_run:
                st.new = True
                s.added.append(st.label)
            continue
        have = rec.get("filename")
        if have and have != want and (job.folder / have).is_file():
            moves.append((job.folder / have, job.folder / want, st.index))

    s.renumbered = sum(1 for src, _, _ in moves if src.parent == job.folder)
    # Two-phase rename so swapping positions never overwrites another track's file.
    staged = []
    for i, (src, dst, index) in enumerate(moves):
        tmp = job.folder / f".sync-{i}-{uuid.uuid4().hex[:6]}.mp3"
        os.replace(src, tmp)
        staged.append((tmp, dst, index))
    for tmp, dst, index in staged:
        if dst.exists():
            dst.unlink()  # a stale file with the same name; the manifest's copy wins
        os.replace(tmp, dst)
        youtube.tag_mp3(dst, job.source[index], job.album, job.total)  # new track number
    if removed_dir.is_dir() and not any(removed_dir.iterdir()):
        removed_dir.rmdir()


# --------------------------------------------------------------------------- main run

def _fetch(job: Job, notify: Notify):
    """The playlist's current contents: from its link, or from pasted / saved song links."""
    if not tracklist.is_list_url(job.url):
        return sources.fetch(job.url)
    name = tracklist.name_from_url(job.url)
    # Names that differ only in capitals are the same playlist (and the same folder on Mac and
    # Windows); reuse the existing folder's name so Linux doesn't make a second one.
    want = youtube.safe_filename(name).casefold()
    if job.out_root.is_dir():
        for folder in sorted(job.out_root.iterdir()):
            if folder.is_dir() and folder.name.casefold() == want:
                name = _load_manifest(folder).get("name") or folder.name
                if youtube.safe_filename(name).casefold() != want:
                    name = folder.name
                break
    job.name = name
    saved = tracklist.load(job.out_root / youtube.safe_filename(name))
    if job.pasted is None:
        if not saved:
            raise sources.SourceError(
                f"Mixkeep has no saved song list for “{name}”. Paste its songs again.")
        return tracklist.from_saved(saved, name)

    def progress(done: int, total: int, waiting: float = 0.0) -> None:
        text = f"Reading songs from Spotify: {done} of {total}" if total else ""
        if total and waiting:
            text += f" (Spotify asked Mixkeep to slow down, waiting {waiting:.0f}s)"
        if text != job.progress:
            job.progress = text
            notify(job, None)

    return tracklist.resolve(job.pasted, name, tracklist.cache_from(saved), progress)


def run(job: Job, on_update: Notify | None = None) -> Job:
    notify = on_update or (lambda *_: None)
    try:
        coll = _fetch(job, notify)
    except Exception as e:  # noqa: BLE001 - report any failure to the user
        job.state, job.error = "error", str(e)
        notify(job, None)
        return job
    job.progress = ""

    job.name, job.owner, job.cover_url = coll.name, coll.owner, coll.cover_url
    job.kind, job.service, job.notes = coll.kind, coll.service, coll.notes
    job.truncated = coll.truncated
    job.album = coll.name if coll.kind == "album" else None
    try:
        job.folder = _folder_for(job, coll.name)
    except OSError as e:
        job.state, job.error = "error", f"Couldn't prepare the output folder: {e}"
        notify(job, None)
        return job
    job.source = {t.index: t for t in coll.tracks}
    job.tracks = [
        TrackStatus(index=t.index, label=t.label, source_id=t.source_id, duration=t.duration_s)
        for t in coll.tracks
    ]
    first_pos: dict[str, int] = {}
    for st in job.tracks:  # the same song twice in a playlist only needs one file
        if st.key in first_pos:
            st.state, st.message = "skipped", f"Duplicate of #{first_pos[st.key]}"
        else:
            first_pos[st.key] = st.index

    manifest = _load_manifest(job.folder)
    old_source = manifest.get("source_url") or ""
    if tracklist.is_list_url(old_source) and not tracklist.is_list_url(job.url):
        # Syncing the link would drop every song past the first 100.
        job.state = "error"
        job.error = (f"“{job.name}” was saved from pasted songs, because its link only gives the "
                     "first 100. To update it, paste its songs again under the same name.")
        notify(job, None)
        return job
    if tracklist.is_list_url(job.url):
        if not job.cover_url:
            job.cover_url = manifest.get("cover_url")  # keep the artwork from an earlier link sync
        try:
            tracklist.save(job.folder, coll)
        except OSError as e:
            job.state, job.error = "error", f"Couldn't save the song list: {e}"
            notify(job, None)
            return job
    try:
        _reconcile(job, manifest)
    except OSError as e:
        job.state, job.error = "error", f"Couldn't update existing files: {e}"
        notify(job, None)
        return job
    saved = {**manifest.get("removed", {}), **manifest.get("tracks", {})}
    for st in job.tracks:  # details found on an earlier sync don't need looking up again
        _apply_details(job.source[st.index], (saved.get(st.key) or {}).get("details") or {})
    details = _DetailsLookup(job.service)
    job.state = "running"
    notify(job, None)

    def set_state(st: TrackStatus, state: str, message: str = "") -> None:
        with job._lock:
            st.state, st.message = state, message
        notify(job, st)

    def tag(track: Track, st: TrackStatus, dest: Path) -> None:
        details.fill(track)
        youtube.tag_mp3(dest, track, job.album, job.total)
        with job._lock:
            # Without a cover (Spotify busy, say), try again on the next sync.
            st.details, st.tagged = _details_of(track), TAG_VERSION if track.cover_url else 0

    def process(track: Track, st: TrackStatus) -> None:
        if st.message.startswith("Duplicate"):
            notify(job, st)
            return
        prev = saved.get(st.key) or {}
        fname = youtube.track_filename(track, job.total)
        dest = job.folder / fname
        st.filename = fname

        if dest.exists() and dest.stat().st_size > 0:
            with job._lock:
                if prev.get("match"):
                    st.match, st.alternatives = prev["match"], prev.get("alternatives", [])
                    st.confidence, st.reasons = prev.get("confidence"), prev.get("reasons", [])
            if (prev.get("tagged") or 0) >= TAG_VERSION:
                with job._lock:
                    st.details, st.tagged = prev.get("details") or {}, prev["tagged"]
            else:
                try:  # downloaded before Mixkeep added covers: add them now
                    tag(track, st, dest)
                except Exception:  # noqa: BLE001 - the MP3 itself is fine
                    pass
            set_state(st, "skipped", "Already downloaded")
            return

        found = None  # (best, alts, confidence, reasons), kept if only the download is retried
        while True:
            if not gate.wait(lambda left: _show_block_wait(job, notify, left)):
                set_state(st, "failed", STOPPED_MESSAGE)
                return
            try:
                if not found and track.explicit is None:
                    details.fill(track)  # whether it's explicit, before choosing a version
                found = found or _choose_video(track, prev, lambda: set_state(st, "searching"),
                                               job.versions)
                best, alts, confidence, reasons = found
                with job._lock:
                    st.match, st.alternatives = best.to_dict(), alts
                    st.confidence, st.reasons = confidence, reasons
                set_state(st, "downloading")
                youtube.download_mp3(best.url, dest, job.bitrate, _progress_hook(st, set_state))
            except youtube.Blocked:
                _cleanup_partials(job.folder, dest.stem)
                if gate.blocked():
                    _stopped_note(job)
                set_state(st, "queued", "Waiting for YouTube")
                continue
            except youtube.NoMatchError as e:
                with job._lock:
                    st.alternatives = [c.to_dict() for c in e.candidates]
                    st.match, st.confidence = None, None
                set_state(st, "failed", str(e))
                return
            except Exception as e:  # noqa: BLE001
                _cleanup_partials(job.folder, dest.stem)
                set_state(st, "failed", _short_error(e))
                return
            break
        gate.ok(lambda: _show_block_wait(job, notify, 0))
        try:
            tag(track, st, dest)
            set_state(st, "done")
        except Exception as e:  # noqa: BLE001
            _cleanup_partials(job.folder, dest.stem)
            set_state(st, "failed", _short_error(e))

    gate = _YouTubeGate()
    with ThreadPoolExecutor(max_workers=max(1, job.workers)) as pool:
        for track, st in zip(coll.tracks, job.tracks):
            pool.submit(process, track, st)

    job.progress = ""
    details.close()
    if tracklist.is_list_url(job.url):
        try:  # keep the details looked up during this run with the saved song list
            tracklist.save(job.folder, coll)
        except OSError:
            pass
    _write_m3u(job)
    _save_manifest(job, finished=True)
    job.state = "finished"
    notify(job, None)
    return job


# --------------------------------------------------------------------------- album details

TAG_VERSION = 2  # 2: album, year and cover art
DETAILS_GIVE_UP = 120.0  # stop looking up covers if Spotify refuses every lookup this long
_SPOTIFY_ID_RE = re.compile(r"^[A-Za-z0-9]{22}$")
_DETAIL_KEYS = ("album", "year", "cover_url", "explicit")


def _details_of(track: Track) -> dict:
    return {k: v for k in _DETAIL_KEYS if (v := getattr(track, k)) not in (None, "")}


def _apply_details(track: Track, details: dict) -> None:
    for k in _DETAIL_KEYS:
        if getattr(track, k) in (None, "") and details.get(k) not in (None, ""):
            setattr(track, k, details[k])


class _DetailsLookup:
    """Looks up album, year and cover for Spotify playlist songs, whose list doesn't have them.

    One request per song, paced like pasted song lists. If Spotify keeps refusing,
    songs are saved without a cover rather than held up.
    """

    def __init__(self, service: str):
        self.service = service
        self.session: requests.Session | None = None
        self.pacer: tracklist.Pacer | None = None
        self.tried: set[str] = set()
        self.lock = threading.Lock()

    def fill(self, track: Track) -> None:
        if (self.service != "spotify" or (track.cover_url and track.album)
                or not _SPOTIFY_ID_RE.match(track.source_id or "")):
            return
        with self.lock:
            if track.source_id in self.tried:
                return  # once per song per sync, even if Spotify had nothing
            self.tried.add(track.source_id)
            if self.session is None:
                self.session = requests.Session()
                self.pacer = tracklist.Pacer(give_up=DETAILS_GIVE_UP)
        info = tracklist.lookup(self.session, track.source_id, self.pacer)
        if info:
            _apply_details(track, info)

    def close(self) -> None:
        if self.session is not None:
            self.session.close()


# --------------------------------------------------------------------------- YouTube blocks

BLOCK_PAUSE = 60.0  # first pause after YouTube's "confirm you're not a bot"; doubles each time
BLOCK_MAX_PAUSE = 600.0
BLOCK_GIVE_UP = 1800.0  # stop the run if YouTube has refused everything for this long
STOPPED_MESSAGE = ("Not downloaded: YouTube is blocking downloads from this network for now. "
                   "Sync this playlist again later to get it.")


class _YouTubeGate:
    """Pauses every worker when YouTube starts refusing ("Sign in to confirm you're not a bot").

    The block covers the whole network for a while, so carrying on just fails every song.
    Each refusal pauses everyone (1 min, doubling up to 10); a success resets that. After
    half an hour of refusals the run stops, and the songs left are marked to retry later.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.paused_until = 0.0
        self.pause = 0.0
        self.blocked_since: float | None = None
        self.stopped = False

    def wait(self, on_wait) -> bool:
        """Sleep while paused. False once the run has given up."""
        while True:
            with self.lock:
                if self.stopped:
                    return False
                left = self.paused_until - time.monotonic()
            if left <= 0:
                return True
            on_wait(left)
            time.sleep(min(left, 1.0))

    def blocked(self) -> bool:
        """Record a refusal. True the moment the run gives up."""
        with self.lock:
            now = time.monotonic()
            if self.stopped:
                return False
            if self.blocked_since is None:
                self.blocked_since = now
            if now - self.blocked_since >= BLOCK_GIVE_UP:
                self.stopped = True
                return True
            if now >= self.paused_until:  # not already paused by another worker
                self.pause = min(BLOCK_MAX_PAUSE, max(BLOCK_PAUSE, self.pause * 2))
                self.paused_until = now + self.pause
            return False

    def ok(self, on_clear) -> None:
        with self.lock:
            was_blocked, self.blocked_since, self.pause = self.blocked_since is not None, None, 0.0
        if was_blocked:
            on_clear()


def _show_block_wait(job: Job, notify: Notify, left: float) -> None:
    text = ""
    if left > 0:
        wait = f"{int(left // 60) + 1} min" if left >= 60 else f"{int(left) + 1} s"
        text = f"YouTube asked Mixkeep to slow down. Trying again in {wait}"
    if text != job.progress:
        job.progress = text
        notify(job, None)


def _stopped_note(job: Job) -> None:
    with job._lock:
        job.notes.append("YouTube kept blocking downloads (“confirm you’re not a bot”) for half "
                         "an hour, so Mixkeep stopped. Everything downloaded so far is saved. Sync "
                         "this playlist again in an hour or two to get the rest.")


def _choose_video(track: Track, prev: dict, on_search, versions: str = "match"):
    """(best, alternatives, confidence, reasons) for a track that needs downloading."""
    if track.video_id and not (prev.get("confidence") == "confirmed" and prev.get("match")):
        # From a YouTube playlist: the video *is* the song, so there's nothing to match.
        best = youtube.Candidate(track.video_id, track.video_title or track.title,
                                 track.video_channel or "", track.duration_s or None, 100.0)
        return best, [], "high", []
    if prev.get("confidence") == "confirmed" and prev.get("match"):
        # The user picked this video on the review screen; don't second-guess it.
        best = youtube.Candidate(**{k: prev["match"][k] for k in
                                    ("id", "title", "channel", "duration", "score")})
        return best, prev.get("alternatives", []), "confirmed", []
    on_search()
    best, rest = youtube.find_match(track, versions)
    confidence, reasons = youtube.assess(track, best, versions)
    return best, [c.to_dict() for c in rest], confidence, reasons


# --------------------------------------------------------------------------- review actions

def search_track(job: Job, index: int, query: str | None = None) -> list[dict]:
    """Search YouTube again for one track (optionally with the user's own query)."""
    track = job.source[index]
    queries = [query.strip()] if query and query.strip() else None
    cands = youtube.search_candidates(track, queries, job.versions)[: youtube.ALTERNATIVES + 4]
    return [c.to_dict() for c in cands]


def claim_track(job: Job, index: int) -> bool:
    """Mark a track busy before starting a background replace, so pollers never miss it."""
    st = job.track(index)
    with job._lock:
        if st.busy:
            return False
        st.busy = True
        return True


def replace_track(job: Job, index: int, video_url: str, notify: Notify | None = None) -> None:
    """Re-download one track from a user-chosen video and remember the choice.

    Downloads to a temporary file first, so the old MP3 survives a failed download.
    """
    notify = notify or (lambda *_: None)
    track, st = job.source[index], job.track(index)
    video_id = youtube.parse_youtube_url(video_url)

    with job._lock:
        if not st.busy:  # callers may claim the track first via claim_track()
            st.busy = True
        prev_state = st.state

    def set_state(state: str, message: str = "") -> None:
        with job._lock:
            st.state, st.message = state, message
        notify(job, st)

    fname = st.filename or youtube.track_filename(track, job.total)
    dest = job.folder / fname
    tmp = dest.with_name(dest.stem + ".replacing.mp3")
    try:
        set_state("downloading")
        got = youtube.download_mp3(
            f"https://www.youtube.com/watch?v={video_id}", tmp, job.bitrate,
            _progress_hook(st, lambda _st, s, m="": set_state(s, m)),
        )
        youtube.tag_mp3(tmp, track, job.album, job.total)
        os.replace(tmp, dest)
        got.score = next((a["score"] for a in st.alternatives if a["id"] == video_id), got.score)
        with job._lock:
            old = st.match
            st.alternatives = [a for a in st.alternatives if a["id"] != video_id]
            if old and old["id"] != video_id:
                st.alternatives.insert(0, old)
            st.match, st.filename = got.to_dict(), fname
            st.confidence, st.reasons = "confirmed", []
            st.details, st.tagged = _details_of(track), TAG_VERSION
            st.busy = False
        set_state("done")
    except Exception as e:  # noqa: BLE001
        _cleanup_partials(job.folder, tmp.stem)
        tmp.unlink(missing_ok=True)
        with job._lock:
            st.busy = False
        # The old MP3 (if any) is untouched, so restore the previous state and say why.
        prefix = "" if prev_state == "failed" else "Replacement failed: "
        set_state(prev_state, prefix + _short_error(e))
    finally:
        _write_m3u(job)
        _save_manifest(job)


def confirm_track(job: Job, index: int) -> None:
    """Mark the current pick as correct so it's no longer flagged and is reused later."""
    st = job.track(index)
    with job._lock:
        if not st.match or st.state not in ("done", "skipped"):
            raise RuntimeError("There's no downloaded match to confirm for this track.")
        st.confidence, st.reasons = "confirmed", []
    _save_manifest(job)


# --------------------------------------------------------------------------- helpers

def _progress_hook(st: TrackStatus, set_state):
    def hook(d: dict) -> None:
        if d.get("status") == "downloading":
            total_b = d.get("total_bytes") or d.get("total_bytes_estimate")
            pct = f"{100 * d.get('downloaded_bytes', 0) / total_b:.0f}%" if total_b else ""
            set_state(st, "downloading", pct)
        elif d.get("status") == "finished":
            set_state(st, "converting")
    return hook


def _cleanup_partials(folder: Path, stem: str) -> None:
    for leftover in folder.glob(f"{_glob_escape(stem)}.*"):
        if leftover.suffix in _CLEANUP_SUFFIXES:
            leftover.unlink(missing_ok=True)


def _glob_escape(s: str) -> str:
    return "".join(f"[{c}]" if c in "*?[" else c for c in s)


def _write_m3u(job: Job) -> None:
    with job._lock:
        lines = ["#EXTM3U", f"#PLAYLIST:{job.name}"]
        for st in job.tracks:
            if st.state in ("done", "skipped") and st.filename:
                lines.append(f"#EXTINF:{int(st.duration) or -1},{st.label}")
                lines.append(st.filename)
    (job.folder / (youtube.safe_filename(job.name) + ".m3u8")).write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def _short_error(e: Exception) -> str:
    if youtube.is_blocked(e):
        return youtube.BLOCKED_MESSAGE + ". Try again later."
    msg = str(e).replace("ERROR: ", "").strip()
    return msg.splitlines()[0][:200] if msg else type(e).__name__
