"""Pasted song lists (playlists over Spotify's 100-song link limit). Runs offline."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mixkeep import cli, converter, sources, spotify, tracklist, youtube
from mixkeep.models import Collection, SourceError, Track

IDS = {k: f"{k * 22}" for k in "ABCDEFG"}  # 22-character Spotify IDs
LINK = "https://open.spotify.com/playlist/0123456789abcdefghijkl"


def setUpModule():
    # Tests don't need to be polite to a fake Spotify.
    patch = mock.patch.object(tracklist, "MIN_INTERVAL", 0.0)
    patch.start()
    unittest.addModuleCleanup(patch.stop)


def pasted(keys, extra=""):
    return "\n".join(f"https://open.spotify.com/track/{IDS[k]}?si=x" for k in keys) + extra


def fake_track_page(sid, session=None, **kw):
    if sid == IDS["G"]:
        raise SourceError("Spotify says that song doesn't exist")
    k = sid[0]
    return {"title": f"Song {k}", "artist": f"Artist {k}", "duration_s": 200,
            "album": f"Album {k}", "year": "2020", "cover_url": f"http://cover/{k}"}


class ParseTest(unittest.TestCase):
    def test_links_in_order_with_duplicates(self):
        text = (f"spotify:track:{IDS['B']}\r\nhttps://open.spotify.com/intl-de/track/{IDS['A']}\n\n"
                f"https://open.spotify.com/track/{IDS['B']}\n"
                "https://open.spotify.com/episode/0123456789abcdefghijkl\n"
                "https://open.spotify.com/local/The+Band/Some+Album/My+Song%21/215\n")
        items, notes = tracklist.parse_text(text)
        self.assertEqual(items, [("track", IDS["B"]), ("track", IDS["A"]), ("track", IDS["B"]),
                                 ("local", ("The Band", "My Song!", 215.0))])
        self.assertEqual(len(notes), 1)
        self.assertIn("Skipped 1 link", notes[0])

    def test_nothing_found_explains_how_to_copy(self):
        with self.assertRaisesRegex(SourceError, "desktop app.*only gives the first 100"):
            tracklist.parse_text(LINK)
        with self.assertRaisesRegex(SourceError, "No Spotify song links"):
            tracklist.parse_text("just some text")

    def test_identity_follows_folder_name(self):
        self.assertEqual(sources.parse_url(tracklist.make_url("My  Mix ")),
                         sources.parse_url(tracklist.make_url("my mix")))
        self.assertEqual(tracklist.name_from_url(tracklist.make_url("AC/DC: 50% hits")), "AC/DC: 50% hits")
        with self.assertRaises(SourceError):
            tracklist.make_url("   ")


class ResolveTest(unittest.TestCase):
    def test_resolve_uses_cache_and_skips_unreadable(self):
        calls = []

        def page(sid, session=None, **kw):
            calls.append(sid)
            return fake_track_page(sid)

        cache = {IDS["A"]: {"id": IDS["A"], "title": "Cached A", "artist": "X", "duration_s": 1}}
        with mock.patch.object(spotify, "track_details", page):
            coll = tracklist.resolve(pasted("ABGB"), "Mix", cache)
        self.assertEqual([t.title for t in coll.tracks], ["Cached A", "Song B", "Song B"])
        self.assertEqual([t.index for t in coll.tracks], [1, 2, 3])
        self.assertEqual(sorted(u[-22:] for u in calls), [IDS["B"], IDS["G"]])  # B looked up once
        self.assertIn("1 song couldn't be read", coll.notes[0])

    def test_slow_down_waits_and_loses_no_songs(self):
        # Spotify refuses a long run of lookups (429 with "Retry-After: 0"), then recovers.
        refusals = [8]
        waits = []

        def page(sid, session=None, **kw):
            if refusals[0] > 0:
                refusals[0] -= 1
                raise spotify.RateLimited(0)
            return fake_track_page(sid)

        with mock.patch.object(spotify, "track_details", page), \
             mock.patch.object(tracklist, "MIN_BACKOFF", 0.01), \
             mock.patch.object(tracklist, "MIN_INTERVAL", 0.0), \
             mock.patch.object(tracklist, "MAX_INTERVAL", 0.0):
            coll = tracklist.resolve(pasted("ABCDEF"), "Mix",
                                     on_progress=lambda d, n, w: waits.append(w))
        self.assertEqual([t.title for t in coll.tracks], [f"Song {k}" for k in "ABCDEF"])
        self.assertEqual(coll.notes, [])

    def test_pacer_backs_off_and_recovers(self):
        p = tracklist.Pacer(interval=0.1)
        tracklist.MIN_INTERVAL = 0.05  # restored by the module patch
        p.limited(0)
        self.assertGreaterEqual(p.waiting(), 9)  # "Retry-After: 0" still pauses
        self.assertAlmostEqual(p.interval, 0.2)
        p.limited(0)  # a second worker hitting the same pause doesn't stack it
        self.assertAlmostEqual(p.interval, 0.2)
        p.paused_until = 0
        p.limited(0)
        self.assertGreaterEqual(p.waiting(), 19)  # doubles
        for _ in range(50):
            p.ok()
        self.assertLess(p.interval, 0.4)
        self.assertEqual(p.backoff, 0)

    def test_gives_up_after_long_refusal(self):
        with mock.patch.object(spotify, "track_details", side_effect=spotify.RateLimited(0)), \
             mock.patch.object(tracklist, "MIN_BACKOFF", 0.01), \
             mock.patch.object(tracklist, "GIVE_UP_AFTER", 0.3):
            with self.assertRaisesRegex(SourceError, "Couldn't read any"):
                tracklist.resolve(pasted("AB"), "Mix")


class PastedSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.downloads = []

        def fake_download(url, dest, bitrate="192", hook=None):
            self.downloads.append(dest.name)
            dest.write_bytes(b"audio")
            return youtube.Candidate(url[-11:], "t", "c", 200, 0.0)

        for p in (
            mock.patch.object(youtube, "find_match",
                              lambda t, *a: (youtube.Candidate("v" * 11, t.title, t.artist, 200, 110.0), [])),
            mock.patch.object(youtube, "download_mp3", fake_download),
            mock.patch.object(youtube, "tag_mp3", lambda *a, **k: None),
            mock.patch.object(spotify, "track_details", fake_track_page),
        ):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def run_job(self, url, text=None):
        self.downloads.clear()
        return converter.run(converter.Job(url=url, out_root=self.root, pasted=text))

    def test_paste_then_resync_and_update(self):
        url = tracklist.make_url("Big Mix")
        job = self.run_job(url, pasted("ABC"))
        self.assertEqual(job.state, "finished", job.error)
        self.assertEqual(len(self.downloads), 3)
        folder = self.root / "Big Mix"
        self.assertEqual(len(tracklist.load(folder)), 3)

        # Sync from the library: uses the saved list, no Spotify lookups.
        with mock.patch.object(spotify, "track_details", side_effect=AssertionError("looked up")):
            job = self.run_job(url)
        self.assertEqual((job.state, self.downloads), ("finished", []))

        # Pasting an updated list syncs the changes; known songs aren't looked up again.
        looked_up = []
        with mock.patch.object(spotify, "track_details",
                               lambda u, **kw: looked_up.append(u) or fake_track_page(u)):
            job = self.run_job(url, pasted("DAC"))
        self.assertEqual(len(looked_up), 1)
        self.assertEqual(job.sync.added, ["Artist D - Song D"])
        self.assertEqual(job.sync.removed, ["Artist B - Song B"])
        item = converter.library(self.root)[0]
        self.assertTrue(item["pasted"])
        self.assertEqual(item["url"], url)

    def test_paste_upgrades_a_link_folder_and_blocks_the_link_after(self):
        first100 = Collection(service="spotify", kind="playlist", name="Big Mix", owner="me",
                              cover_url="http://cover", truncated=True,
                              tracks=[Track(i, f"Song {k}", f"Artist {k}", 200, IDS[k])
                                      for i, k in enumerate("AB", start=1)])
        with mock.patch.object(sources, "fetch", lambda u: first100):
            job = self.run_job(LINK)
        self.assertTrue(job.truncated)

        job = self.run_job(tracklist.make_url("big mix"), pasted("ABC"))
        self.assertEqual(job.state, "finished", job.error)
        self.assertEqual(self.downloads, ["03 - Artist C - Song C.mp3"])  # A and B reused
        self.assertEqual((job.name, job.folder.name), ("Big Mix", "Big Mix"))  # not a "big mix" copy
        self.assertEqual(job.cover_url, "http://cover")
        self.assertEqual(len(converter.library(self.root)), 1)

        with mock.patch.object(sources, "fetch", lambda u: first100):
            job = self.run_job(LINK)
        self.assertEqual(job.state, "error")
        self.assertIn("paste its songs again", job.error)
        self.assertEqual(len(list((self.root / "Big Mix").glob("*.mp3"))), 3)

    def test_sync_without_saved_list(self):
        job = self.run_job(tracklist.make_url("Nothing here"))
        self.assertEqual(job.state, "error")
        self.assertIn("Paste its songs again", job.error)

    def test_cli_songs_file(self):
        f = self.root / "Road Trip.txt"
        f.write_text(pasted("AB"))
        with mock.patch("sys.stdout"):
            code = cli.main(["--songs", str(f), "-o", str(self.root / "out"), "--no-update"])
        self.assertEqual(code, 0)
        self.assertEqual(len(list((self.root / "out" / "Road Trip").glob("*.mp3"))), 2)


if __name__ == "__main__":
    unittest.main()
