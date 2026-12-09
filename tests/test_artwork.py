"""Album, year and cover art in the MP3s. Runs offline."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mutagen.id3 import ID3

from mixkeep import artwork, converter, sources, spotify, youtube
from mixkeep.models import Collection, Track
from mixkeep.tools import ffmpeg_location

PAGE = """<html><head>
<meta property="og:title" content="Despacito"/>
<meta property="og:description" content="Luis Fonsi, Daddy Yankee · VIDA · Song · 2019"/>
<meta property="og:image" content="https://i.scdn.co/image/abc"/>
<meta name="music:duration" content="229"/>
<meta name="music:release_date" content="2019-02-01"/>
<meta name="music:musician_description" content="Luis Fonsi, Daddy Yankee"/>
</head></html>"""
JPEG = b"\xff\xd8\xff\xe0 not really a jpeg"
IDS = {k: k * 22 for k in "AB"}


class FakeSession:
    def __init__(self, text, status=200):
        self.text, self.status = text, status

    def get(self, url, **kw):
        return mock.Mock(status_code=self.status, text=self.text, headers={},
                         raise_for_status=lambda: None)


class DetailsTest(unittest.TestCase):
    def test_reads_album_year_and_cover_from_the_song_page(self):
        info = spotify.track_details("x" * 22, session=FakeSession(PAGE))
        self.assertEqual(info, {"title": "Despacito", "artist": "Luis Fonsi, Daddy Yankee",
                                "duration_s": 229.0, "album": "VIDA", "year": "2019",
                                "cover_url": "https://i.scdn.co/image/abc", "explicit": None})

    def test_album_names_with_dots_survive(self):
        page = PAGE.replace("· VIDA ·", "· Vol. 1 · Live ·")
        self.assertEqual(spotify.track_details("x" * 22, session=FakeSession(page))["album"],
                         "Vol. 1 · Live")

    def test_slow_down_is_reported(self):
        with self.assertRaises(spotify.RateLimited):
            spotify.track_details("x" * 22, session=FakeSession("", status=429))


class TagTest(unittest.TestCase):
    def test_embeds_cover_album_and_year(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "song.mp3"
            path.write_bytes(b"")
            track = Track(3, "Despacito", "Luis Fonsi", 229, "x", album="VIDA", year="2019",
                          cover_url="https://i.scdn.co/image/abc")
            with mock.patch.object(artwork, "get", return_value=JPEG):
                youtube.tag_mp3(path, track, None, 10)
                youtube.tag_mp3(path, track, None, 10)  # tagging again doesn't stack covers
            tags = ID3(str(path))
            self.assertEqual(str(tags["TALB"]), "VIDA")
            self.assertEqual(str(tags["TDRC"]), "2019")
            self.assertEqual(len(tags.getall("APIC")), 1)
            self.assertEqual(tags.getall("APIC")[0].data, JPEG)

    def test_no_cover_still_tags(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "song.mp3"
            path.write_bytes(b"")
            with mock.patch.object(artwork, "get", return_value=None):
                youtube.tag_mp3(path, Track(1, "T", "A", 1, "x", cover_url="http://gone"), None, 1)
            self.assertEqual(ID3(str(path)).getall("APIC"), [])

    @unittest.skipUnless(ffmpeg_location() or __import__("shutil").which("ffmpeg"), "no ffmpeg")
    def test_youtube_thumbnails_are_cropped_square(self):
        exe = ffmpeg_location() or "ffmpeg"
        wide = subprocess.run([exe, "-v", "error", "-f", "lavfi", "-i", "color=red:size=320x180",
                               "-frames:v", "1", "-f", "image2", "-c:v", "mjpeg", "pipe:1"],
                              capture_output=True, check=True).stdout
        square = artwork._square(wide)
        probe = subprocess.run([exe, "-i", "pipe:0"], input=square, capture_output=True).stderr
        self.assertIn(b"180x180", probe)


class SyncDetailsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lookups, self.tagged = [], []
        coll = Collection(service="spotify", kind="playlist", name="Mix", owner="", cover_url=None,
                          tracks=[Track(i, f"Song {k}", "Artist", 200, IDS[k])
                                  for i, k in enumerate("AB", start=1)])

        def details(sid, session=None, **kw):
            self.lookups.append(sid)
            if self.refuse:
                raise spotify.SourceError("gone")
            return {"title": "x", "artist": "x", "duration_s": 1, "album": f"Album {sid[0]}",
                    "year": "2001", "cover_url": f"http://cover/{sid[0]}"}

        def download(url, dest, bitrate="192", hook=None):
            dest.write_bytes(b"audio")
            return youtube.Candidate("v" * 11, "t", "c", 200, 0.0)

        self.refuse = False
        for p in (
            mock.patch.object(sources, "fetch", lambda u: coll),
            mock.patch.object(spotify, "track_details", details),
            mock.patch.object(youtube, "find_match",
                              lambda t, *a: (youtube.Candidate("v" * 11, t.title, "Artist", 200, 110.0), [])),
            mock.patch.object(youtube, "download_mp3", download),
            mock.patch.object(youtube, "tag_mp3",
                              lambda path, t, album, total: self.tagged.append((t.album, t.cover_url))),
        ):
            p.start()
            self.addCleanup(p.stop)

    def run_job(self):
        self.lookups.clear()
        self.tagged.clear()
        return converter.run(converter.Job(url="https://open.spotify.com/playlist/0123456789abcdefghijkl",
                                           out_root=self.root))

    def manifest(self, job):
        return json.loads((job.folder / converter.MANIFEST).read_text())

    def test_covers_added_once_and_to_older_downloads(self):
        job = self.run_job()
        self.assertEqual(sorted(self.tagged), [("Album A", "http://cover/A"), ("Album B", "http://cover/B")])
        self.assertEqual(len(self.lookups), 2)

        job = self.run_job()  # nothing new: no lookups, files left alone
        self.assertEqual((self.lookups, self.tagged), ([], []))

        # Songs downloaded by an older Mixkeep (no details in the manifest) get covers on sync.
        m = self.manifest(job)
        for rec in m["tracks"].values():
            rec.pop("details"), rec.pop("tagged")
        (job.folder / converter.MANIFEST).write_text(json.dumps(m))
        job = self.run_job()
        self.assertEqual(len(self.tagged), 2)
        self.assertEqual(job.counts()["skipped"], 2)

    def test_lookup_failure_retries_next_sync(self):
        self.refuse = True
        job = self.run_job()
        self.assertEqual(job.counts()["done"], 2)  # songs still saved, just without covers
        self.assertTrue(all(r["tagged"] == 0 for r in self.manifest(job)["tracks"].values()))
        self.refuse = False
        self.run_job()
        self.assertEqual(sorted(c for _, c in self.tagged), ["http://cover/A", "http://cover/B"])


if __name__ == "__main__":
    unittest.main()
