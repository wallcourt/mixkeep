"""Read YouTube / YouTube Music playlists (and single videos) as track lists.

The videos are already chosen, so they're downloaded as-is with no matching. The only
work is turning video titles like "Artist - Song (Official Video)" into clean
artist/title tags.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

import yt_dlp

from . import artwork
from .models import Collection, SourceError, Track
from .tools import ydl_opts

_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_LIST_RE = re.compile(r"^[A-Za-z0-9_-]{10,}$")
_UNAVAILABLE = {"[private video]", "[deleted video]", "[unavailable video]"}

# Bracketed bits that describe the upload rather than the song.
_JUNK_WORDS = {
    "official", "oficial", "video", "vídeo", "audio", "áudio", "lyric", "lyrics", "letra", "visualizer",
    "visualiser", "music", "musical", "mv", "m/v", "hd", "hq", "4k", "1080p", "performance", "clip",
    "officiel", "videoclip", "explicit", "clean", "color", "coded", "remastered", "remaster", "version",
    "full", "song", "with", "en", "vivo", "short", "film", "lyrical", "exclusive", "m", "v",
}
_BRACKET_RE = re.compile(r"\s*[(\[【「]([^)\]】」]*)[)\]】」]")
_SEP_RE = re.compile(r"\s+[-–—~]\s+")
_QUOTED_RE = re.compile(r"""^(?P<artist>[^'"‘“”’]+?)\s+['"‘“](?P<title>[^'"’”]+)['"’”](?P<rest>.*)$""")
_QUOTES_RE = re.compile(r"""['"‘“][^'"’”]*['"’”]""")
_CHANNEL_JUNK_RE = re.compile(r"(\s*-\s*Topic|VEVO|\s+Official|\s+Oficial|\s+Music|\s+TV)$", re.I)


def parse_url(url: str) -> tuple[str, str] | None:
    """Return ("playlist", list_id) or ("video", video_id) for a YouTube link, else None."""
    try:
        u = urlparse(url.strip() if "://" in url else "https://" + url.strip())
    except ValueError:
        return None
    if (u.hostname or "").lower() not in _HOSTS:
        return None
    q = parse_qs(u.query)
    lid = (q.get("list") or [""])[0]
    if _LIST_RE.match(lid) and not (_is_personal(lid) and q.get("v")):
        return "playlist", lid
    if u.hostname == "youtu.be":
        vid = u.path.lstrip("/").split("/")[0]
    elif u.path.startswith(("/shorts/", "/live/", "/embed/")):
        vid = u.path.split("/")[2]
    else:
        vid = (q.get("v") or [""])[0]
    return ("video", vid) if _ID_RE.match(vid) else None


def _is_personal(list_id: str) -> bool:
    """A Mix ("RD…", made up for each viewer), Watch later or Liked videos: nobody else can read it.

    YouTube Music's own "RDCLAK…" playlists are ordinary public ones.
    """
    return (list_id.startswith("RD") and not list_id.startswith("RDCLAK")) or list_id in ("WL", "LL")


def _norm(s: str) -> str:
    return re.sub(r"[^\w]", "", s.lower())


def clean_channel(channel: str) -> str:
    prev = None
    while prev != channel:  # "ArtistVEVO", "Artist - Topic", "Artist Official Music"
        prev, channel = channel, _CHANNEL_JUNK_RE.sub("", channel).strip()
    return channel


def _strip_junk(title: str) -> str:
    def drop(m: re.Match) -> str:
        words = re.findall(r"\w+", m.group(1).lower())
        return "" if words and all(w in _JUNK_WORDS for w in words) else m.group(0)
    title = _BRACKET_RE.sub(drop, title)
    title = re.sub(r"\s+(?:official\s+)?(?:music\s+)?(?:video|audio)\s*$", "", title, flags=re.I)
    return re.sub(r"\s{2,}", " ", title).strip(" -–—|")


def _is_junk(segment: str) -> bool:
    words = re.findall(r"\w+", segment.lower())
    return bool(words) and all(w in _JUNK_WORDS for w in words)


def split_title(video_title: str, channel: str) -> tuple[str, str]:
    """Best-effort (artist, title) from a music video's title and channel."""
    chan = clean_channel(channel or "")
    raw = video_title or ""
    if (channel or "").endswith(" - Topic"):
        return chan, _strip_junk(raw)  # auto-generated channels: the title is just the song

    # "Artist - Song (Official Video) | Album name | Credits": keep the part that names the song.
    segments = [seg.strip() for seg in re.split(r"\s+\|\s*|\s*\|\s+", raw) if seg.strip()]
    if len(segments) > 1:
        raw = next((seg for seg in segments if _SEP_RE.search(seg)), segments[0])

    # K-pop style: ARTIST 'Song' Official MV  (only when nothing outside the quotes splits it)
    m = _QUOTED_RE.match(raw)
    if m and not _SEP_RE.search(_QUOTES_RE.sub("", raw)):
        artist = m.group("artist").strip(" -–—")
        if artist and len(artist) <= 60:
            return artist, _strip_junk(m.group("title"))

    title = _strip_junk(raw)
    # Drop separator-delimited segments that are only junk: "BENDECIDOS - VIDEO OFICIAL".
    title = " - ".join(seg for seg in _SEP_RE.split(title) if not _is_junk(seg)) or title
    parts = _SEP_RE.split(title, maxsplit=1)
    if len(parts) == 2:
        left, right = parts[0].strip(), parts[1].strip()
        c = _norm(chan)
        # "Song - Artist" is less common but happens; trust the channel name to tell.
        if c and (c in _norm(right) or _norm(right.split(",")[0]) in c) and not (
            c in _norm(left) or _norm(left) in c
        ):
            return right, left
        return left, right
    return chan, title


def _video_track(e: dict, index: int) -> Track:
    channel = e.get("channel") or e.get("uploader") or ""
    artist, title = split_title(e.get("title") or "", channel)
    if e.get("track") and e.get("artists"):  # YouTube Music metadata, when present
        artist, title = ", ".join(e["artists"]), e["track"]
    return Track(
        index=index,
        title=title or e.get("title") or e["id"],
        artist=artist,
        duration_s=float(e.get("duration") or 0),
        source_id=e["id"],
        video_id=e["id"],
        video_title=e.get("title"),
        video_channel=channel,
        album=e.get("album") or None,
        year=str(e.get("release_year") or "") or None,
        cover_url=artwork.youtube_url(e["id"]),
    )


def fetch(url: str, timeout: float = 30) -> Collection:
    parsed = parse_url(url)
    if not parsed:
        raise SourceError("That doesn't look like a YouTube playlist or video link.")
    kind, yid = parsed
    target = (f"https://www.youtube.com/playlist?list={yid}" if kind == "playlist"
              else f"https://www.youtube.com/watch?v={yid}")
    opts = ydl_opts(extract_flat="in_playlist", skip_download=True, socket_timeout=timeout)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(target, download=False)
    except yt_dlp.utils.DownloadError as e:
        msg = str(e).replace("ERROR: ", "")
        if kind == "playlist" and _is_personal(yid):
            raise SourceError("That's a YouTube Mix (or your own Watch later / Liked list), which only "
                              "you can see, so Mixkeep can't read it. Paste a song's link or a "
                              "regular playlist instead.") from e
        raise SourceError(f"YouTube couldn't open that link: {msg.splitlines()[0][:200]}") from e

    if kind == "video":
        t = _video_track(info, 1)
        return Collection(service="youtube", kind="track", name=t.title, owner=t.artist,
                          cover_url=f"https://i.ytimg.com/vi/{yid}/hqdefault.jpg", tracks=[t])

    tracks, skipped = [], 0
    for e in info.get("entries") or []:
        if not e or not e.get("id"):
            continue
        if (e.get("title") or "").strip().lower() in _UNAVAILABLE:
            skipped += 1
            continue
        tracks.append(_video_track(e, len(tracks) + 1))
    if not tracks:
        raise SourceError("That YouTube playlist is empty or private.")

    notes = []
    if skipped:
        notes.append(f"{skipped} private or deleted video{'s' if skipped > 1 else ''} in the playlist "
                     "can't be downloaded and were left out.")
    thumbs = info.get("thumbnails") or []
    name = info.get("title") or yid
    if name.startswith("Album - "):  # YouTube Music album playlists
        name = name[len("Album - "):]
    return Collection(
        service="youtube",
        kind="album" if yid.startswith("OLAK5uy_") else "playlist",
        name=name,
        owner=clean_channel(info.get("channel") or info.get("uploader") or ""),
        cover_url=thumbs[-1]["url"] if thumbs else None,
        tracks=tracks,
        notes=notes,
    )
