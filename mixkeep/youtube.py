"""Find the best YouTube match for a track and save it as a tagged MP3."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yt_dlp
from mutagen.easyid3 import EasyID3
from mutagen.id3 import APIC, ID3, ID3NoHeaderError

from . import artwork
from .models import Track
from .tools import ydl_opts

SEARCH_RESULTS = 8
GOOD_SCORE = 80  # stop trying fallback queries once a result scores this well
MIN_SCORE = 20  # below this, report a failure rather than download a wrong song
ALTERNATIVES = 4  # runners-up kept for the review screen
REVIEW_SCORE = 95  # picks scoring below this are flagged for review
REVIEW_DURATION_DIFF = 15  # seconds; bigger length differences are flagged for review

# Words that usually mean "not the studio recording" unless the Spotify title has them too.
_PENALTY_WORDS = {
    "live": 25, "cover": 40, "karaoke": 60, "instrumental": 40, "remix": 30,
    "sped up": 50, "slowed": 50, "reverb": 30, "nightcore": 60, "8d": 50,
    "acoustic": 20, "lyrics": 3, "reaction": 60, "tutorial": 60, "lesson": 60,
    "1 hour": 60, "extended": 20, "mashup": 40, "fan made": 30, "bass boosted": 50,
    "performs": 40, "performance": 30, "concert": 30, "awards": 40, "tour": 15,
    "session": 15, "unplugged": 25, "rehearsal": 40, "demo": 20,
    "drumless": 60, "a cappella": 50, "acapella": 50, "edition": 30, "version": 20,
    "edit": 15, "stems": 50, "isolated": 50, "piano": 25, "orchestral": 30,
    "zumba": 60, "choreography": 60, "dance video": 40, "workout": 50, "fitness": 50,
}

# Words that commonly sit in (parentheses) on the correct upload and mean nothing.
_HARMLESS_QUALIFIERS = {
    "official", "audio", "video", "music", "lyric", "lyrics", "visualizer", "visualiser",
    "hq", "hd", "4k", "feat", "ft", "featuring", "explicit", "clean", "from", "the",
    "album", "remastered", "remaster", "with", "and", "mv", "m", "v", "a", "of",
    "original", "mix",  # "(Original Mix)" is the standard label for electronic releases
}
_BRACKETS_RE = re.compile(r"[(\[](.*?)[)\]]")

# Which version of a song to download: "match" the original's explicit/clean rating,
# or always prefer "explicit" or "clean" when YouTube has both.
VERSIONS = ("match", "explicit", "clean")
_CLEAN_RE = re.compile(r"\b(?:clean (?:version|edit)|radio (?:edit|version)|clean|edited|censored|"
                       r"kidz bop|family friendly)\b")
_EXPLICIT_RE = re.compile(r"\b(?:explicit|uncensored|dirty)\b")
WRONG_VERSION_PENALTY = 45
CLEAN_BONUS = 10
UNLABELLED_PENALTY = 25  # clean wanted, the original is explicit, and the upload doesn't say clean


def wanted_version(track: Track, versions: str = "match") -> str | None:
    """ "explicit", "clean" or None (no preference) for this track under the user's setting."""
    if versions in ("explicit", "clean"):
        return versions
    return {True: "explicit", False: "clean"}.get(track.explicit)


def _unlabelled_explicit(track: Track, title: str, versions: str) -> bool:
    """Clean wanted, but this upload of an explicit song doesn't say it's clean: probably explicit."""
    return (versions == "clean" and track.explicit is True
            and not _CLEAN_RE.search(_norm(title)) and not _EXPLICIT_RE.search(_norm(title)))


def _version_mismatch(track: Track, title: str, want: str | None) -> str | None:
    """ "clean" / "explicit" if a video title says it's the version the user doesn't want."""
    t, sp = _norm(title), _norm(track.title)
    if want == "explicit" and _CLEAN_RE.search(t) and not _CLEAN_RE.search(sp):
        return "clean"
    if want == "clean" and _EXPLICIT_RE.search(t) and not _EXPLICIT_RE.search(sp):
        return "explicit"
    return None


class Blocked(Exception):
    """YouTube is refusing this network for now ("Sign in to confirm you're not a bot", 429)."""


BLOCKED_MESSAGE = ("YouTube is temporarily blocking downloads from this network "
                   "(it asked to “confirm you’re not a bot”)")

_BLOCKED_RE = re.compile(r"not a bot|HTTP Error 429|Too Many Requests|rate.?limited",
                         re.IGNORECASE)


def is_blocked(e: BaseException) -> bool:
    return isinstance(e, Blocked) or bool(_BLOCKED_RE.search(str(e)))


class NoMatchError(Exception):
    def __init__(self, message: str, candidates: list["Candidate"]):
        super().__init__(message)
        self.candidates = candidates


@dataclass
class Candidate:
    id: str
    title: str
    channel: str
    duration: float | None
    score: float

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.id}"

    def to_dict(self) -> dict:
        return {
            "id": self.id, "url": self.url, "title": self.title, "channel": self.channel,
            "duration": self.duration, "score": round(self.score, 1),
            "thumbnail": f"https://i.ytimg.com/vi/{self.id}/mqdefault.jpg",
        }

    @classmethod
    def from_entry(cls, e: dict, track: Track | None = None, versions: str = "match") -> "Candidate":
        return cls(
            id=e["id"],
            title=e.get("title") or "",
            channel=e.get("channel") or e.get("uploader") or "",
            duration=e.get("duration"),
            score=_score(track, e, versions) if track else 0.0,
        )


def _norm(s: str) -> str:
    return re.sub(r"[^\w\s]", " ", s.lower())


def _score(track: Track, entry: dict, versions: str = "match") -> float:
    title = entry.get("title") or ""
    channel = entry.get("channel") or entry.get("uploader") or ""
    t, sp_title, sp_artist = _norm(title), _norm(track.title), _norm(track.primary_artist)
    score = 100.0

    # Duration is the strongest signal: the right recording is within a few seconds.
    dur = entry.get("duration")
    if dur and track.duration_s:
        diff = abs(dur - track.duration_s)
        score -= min(diff, 300) * (0.6 if diff <= 15 else 1.5)
    else:
        score -= 20

    # Auto-generated "Artist - Topic" channels carry the exact album audio.
    if channel.endswith(" - Topic"):
        score += 25
    if sp_artist and sp_artist in _norm(channel):
        score += 10
    if "official audio" in t:
        score += 8
    elif "official video" in t or "official music video" in t:
        score += 3

    # Title words should appear in the video title. Bracketed parts of the Spotify
    # title ("(feat. X)", "(from Some Album)") are often left off uploads, so only the
    # core title is required.
    core = _norm(_BRACKETS_RE.sub(" ", track.title.split(" - ")[0])) or sp_title
    words = [w for w in core.split() if len(w) > 1]
    if words:
        hits = sum(1 for w in words if w in t)
        score -= (1 - hits / len(words)) * 40
    if sp_artist and sp_artist not in t and sp_artist not in _norm(channel):
        score -= 15

    want = wanted_version(track, versions)
    # "Clean Version" / "Radio Edit" name the version wanted, not an alternate take.
    pt = _CLEAN_RE.sub(" ", t) if want == "clean" else t
    for word, penalty in _PENALTY_WORDS.items():
        if re.search(rf"\b{re.escape(word)}\b", pt) and word not in sp_title:
            score -= penalty

    if _version_mismatch(track, title, want):
        score -= WRONG_VERSION_PENALTY
    elif versions == "clean" and track.explicit is not False and _CLEAN_RE.search(t):
        score += CLEAN_BONUS  # asked for clean: favour uploads that say so
    elif _unlabelled_explicit(track, title, versions):
        score -= UNLABELLED_PENALTY

    # Unexplained words in brackets ("Drumless Edition", "Club Mix") usually mean an
    # alternate version. Words also found in the Spotify title/artists are fine.
    known = set(sp_title.split()) | set(_norm(track.artist).split()) | _HARMLESS_QUALIFIERS
    for group in _BRACKETS_RE.findall(title):
        unexplained = [w for w in _norm(group).split() if w not in known and not w.isdigit()]
        score -= min(len(unexplained) * 4, 16)
    return score


def _search(query: str) -> list[dict]:
    opts = ydl_opts(extract_flat="in_playlist", skip_download=True)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            result = ydl.extract_info(f"ytsearch{SEARCH_RESULTS}:{query}", download=False)
    except yt_dlp.utils.DownloadError as e:
        if is_blocked(e):
            raise Blocked(str(e)) from e
        raise
    return [e for e in (result.get("entries") or []) if e and e.get("id")]


def search_candidates(track: Track, queries: list[str] | None = None,
                      versions: str = "match") -> list[Candidate]:
    """Score YouTube results for `track`, best first, de-duplicated by video id.

    With no `queries`, tries the default query and falls back to variants: YouTube
    sometimes returns nothing for a bare query (e.g. titles with profanity).
    """
    base = f"{track.primary_artist} - {track.title}"
    auto = queries is None
    if auto:
        queries = [base, f"{track.primary_artist} {track.title} audio", f"{base} lyrics"]
        if versions == "clean" and track.explicit is not False:
            queries.insert(0, f"{base} clean")  # clean uploads rarely top a plain search

    found: dict[str, Candidate] = {}
    for query in queries:
        for e in _search(query):
            found.setdefault(e["id"], Candidate.from_entry(e, track, versions))
        if auto and found and max(c.score for c in found.values()) >= GOOD_SCORE:
            break
    return sorted(found.values(), key=lambda c: c.score, reverse=True)


def find_match(track: Track, versions: str = "match") -> tuple[Candidate, list[Candidate]]:
    """Return the best candidate plus the runners-up (for the review screen)."""
    base = f"{track.primary_artist} - {track.title}"
    cands = search_candidates(track, versions=versions)
    if not cands:
        raise NoMatchError(f"No YouTube results for {base!r}", [])
    best, rest = cands[0], cands[1:ALTERNATIVES + 1]
    if best.score < MIN_SCORE:
        raise NoMatchError(
            f"No convincing match (best guess: {best.title!r})", cands[:ALTERNATIVES + 1]
        )
    return best, rest


def assess(track: Track, cand: Candidate, versions: str = "match") -> tuple[str, list[str]]:
    """Return ("high" | "low", reasons) for whether a pick deserves a human look."""
    reasons = []
    wrong = _version_mismatch(track, cand.title, wanted_version(track, versions))
    if wrong:
        reasons.append(f"Looks like the {wrong} version")
    elif _unlabelled_explicit(track, cand.title, versions):
        reasons.append("May be the explicit version (the video doesn't say it's clean)")
    if cand.duration and track.duration_s:
        diff = cand.duration - track.duration_s
        if abs(diff) > REVIEW_DURATION_DIFF:
            reasons.append(f"{abs(diff):.0f}s {'longer' if diff > 0 else 'shorter'} than the original")
    elif not cand.duration:
        reasons.append("Video length unknown")
    if cand.score < REVIEW_SCORE:
        reasons.append("Title or channel doesn't clearly match")
    if reasons:
        artist = _norm(track.primary_artist)
        if not cand.channel.endswith(" - Topic") and artist not in _norm(cand.channel):
            reasons.append(f"Uploaded by {cand.channel or 'an unknown channel'} (not the artist's own channel)")
    return ("low" if reasons else "high"), reasons


_YT_ID_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|embed/|live/)|youtu\.be/|music\.youtube\.com/watch\?(?:.*&)?v=)"
    r"([A-Za-z0-9_-]{11})"
)


def parse_youtube_url(url: str) -> str:
    """Return the 11-character video id from a YouTube / YouTube Music link."""
    m = _YT_ID_RE.search(url.strip())
    if not m:
        raise ValueError("That doesn't look like a YouTube video link.")
    return m.group(1)


_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(name: str, max_len: int = 150) -> str:
    name = _BAD_CHARS.sub("_", name).strip(" .")
    return name[:max_len] or "untitled"


def track_filename(track: Track, total: int) -> str:
    width = max(2, len(str(total)))
    return safe_filename(f"{track.index:0{width}d} - {track.artist} - {track.title}") + ".mp3"


def download_mp3(
    url: str,
    dest: Path,
    bitrate: str = "192",
    progress_hook=None,
) -> Candidate:
    """Download the audio of `url` and convert it to MP3 at `dest` (a .mp3 path).

    Returns the downloaded video's details.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    stem = dest.with_suffix("")
    opts = ydl_opts(**{
        "noprogress": True,
        "format": "bestaudio/best",
        "outtmpl": str(stem) + ".%(ext)s",
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": bitrate,
            }
        ],
        "noplaylist": True,
    })
    if progress_hook:
        opts["progress_hooks"] = [progress_hook]
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as e:
        if is_blocked(e):
            raise Blocked(str(e)) from e
        raise
    if not dest.exists():
        raise RuntimeError("Conversion finished but the MP3 file is missing.")
    return Candidate.from_entry(info)


def tag_mp3(path: Path, track: Track, album: str | None, total: int) -> None:
    try:
        tags = EasyID3(str(path))
    except ID3NoHeaderError:
        tags = EasyID3()
    tags["title"] = track.title
    tags["artist"] = track.artist
    tags["tracknumber"] = f"{track.index}/{total}"
    album = track.album or album
    if album:
        tags["album"] = album
    if track.year:
        tags["date"] = track.year
    tags.save(str(path))

    cover = artwork.get(track.cover_url) if track.cover_url else None
    if cover:
        id3 = ID3(str(path))
        id3.delall("APIC")
        id3.add(APIC(encoding=3, mime=artwork.mime(cover), type=3, desc="Cover", data=cover))
        id3.save(str(path))
