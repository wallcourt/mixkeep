"""Sync behaviour tests. The playlist source and YouTube are faked, so these run offline.

Run: .venv/bin/python -m unittest discover tests
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mixkeep import converter, sources, youtube
from mixkeep.models import Collection, Track

URL = "https://open.spotify.com/playlist/0123456789abcdefghijkl"
SONGS = {k: (f"Artist {k}", f"Song {k}") for k in "ABCDEFG"}


def collection(keys):
    tracks = [
        Track(index=i, title=SONGS[k][1], artist=SONGS[k][0], duration_s=200, source_id=f"id{k}")
        for i, k in enumerate(keys, start=1)
    ]
    return Collection(service="spotify", kind="playlist", name="My Mix", owner="me", cover_url=None, tracks=tracks)


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.folder = self.root / "My Mix"
        self.downloads = []

        def fake_find(track, *a):
            vid = f"vid{track.source_id[-1]}xxxxxxx"[:11]
            return youtube.Candidate(vid, track.title, track.artist, 200, 110.0), []

        def fake_download(url, dest, bitrate="192", hook=None):
            self.downloads.append(dest.name)
            dest.write_bytes(b"fake audio for " + url.encode())
            return youtube.Candidate(url[-11:], "t", "c", 200, 0.0)

        patches = [
            mock.patch.object(youtube, "find_match", fake_find),
            mock.patch.object(youtube, "download_mp3", fake_download),
            mock.patch.object(youtube, "tag_mp3", lambda *a, **k: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def sync(self, keys, **kw):
        self.downloads.clear()
        with mock.patch.object(sources, "fetch", lambda url: collection(keys)):
            job = converter.run(converter.Job(url=URL, out_root=self.root, **kw))
        self.assertEqual(job.state, "finished", job.error)
        return job

    def mp3s(self, folder=None):
        return sorted(p.name for p in (folder or self.folder).glob("*.mp3"))

    def m3u(self):
        return [line for line in (self.folder / "My Mix.m3u8").read_text().splitlines()
                if not line.startswith("#")]

    def test_first_run_downloads_everything(self):
        job = self.sync("ABCD")
        self.assertEqual(len(self.downloads), 4)
        self.assertTrue(job.sync.first_run)
        self.assertEqual(job.sync.added, [])  # nothing is "new" on the first run
        self.assertEqual(self.mp3s()[0], "01 - Artist A - Song A.mp3")

    def test_resync_unchanged_downloads_nothing(self):
        self.sync("ABCD")
        job = self.sync("ABCD")
        self.assertEqual(self.downloads, [])
        self.assertFalse(job.sync.first_run)
        self.assertEqual((job.sync.added, job.sync.removed, job.sync.renumbered), ([], [], 0))

    def test_add_remove_reorder(self):
        self.sync("ABCD")
        original = (self.folder / "01 - Artist A - Song A.mp3").read_bytes()
        job = self.sync("EADC")  # E new at top, B removed, C and D swapped

        self.assertEqual(self.downloads, ["01 - Artist E - Song E.mp3"])  # only the new song
        self.assertEqual(job.sync.added, ["Artist E - Song E"])
        self.assertEqual(job.sync.removed, ["Artist B - Song B"])
        self.assertEqual(job.sync.renumbered, 3)
        self.assertEqual(self.mp3s(), [
            "01 - Artist E - Song E.mp3", "02 - Artist A - Song A.mp3",
            "03 - Artist D - Song D.mp3", "04 - Artist C - Song C.mp3",
        ])
        # A's file was renamed, not re-downloaded.
        self.assertEqual((self.folder / "02 - Artist A - Song A.mp3").read_bytes(), original)
        self.assertEqual(self.mp3s(self.folder / converter.REMOVED_DIR), ["02 - Artist B - Song B.mp3"])
        self.assertEqual(self.m3u(), self.mp3s())
        self.assertTrue(job.track(1).new)
        self.assertFalse(job.track(2).new)

    def test_readded_track_is_restored_not_downloaded(self):
        self.sync("ABC")
        self.sync("AC")
        job = self.sync("ABC")
        self.assertEqual(self.downloads, [])
        self.assertEqual(job.sync.restored, ["Artist B - Song B"])
        self.assertEqual(job.sync.added, [])
        self.assertIn("02 - Artist B - Song B.mp3", self.mp3s())
        self.assertFalse((self.folder / converter.REMOVED_DIR).exists())  # emptied folder is tidied

    def test_confirmed_fix_survives_removal_and_return(self):
        job = self.sync("AB")
        job.track(2).confidence = "confirmed"
        job.track(2).match = dict(job.track(2).match, id="fixedvideo1", title="the fix")
        converter._save_manifest(job)
        self.sync("A", delete_removed=True)  # file deleted this time, so it must re-download
        with mock.patch.object(youtube, "find_match", side_effect=AssertionError("searched again")):
            self.sync("AB")
        self.assertEqual(self.downloads, ["02 - Artist B - Song B.mp3"])
        self.assertIn(b"fixedvideo1", (self.folder / "02 - Artist B - Song B.mp3").read_bytes())

    def test_delete_removed(self):
        self.sync("ABC")
        job = self.sync("AC", delete_removed=True)
        self.assertEqual(job.sync.removed_action, "deleted")
        self.assertFalse((self.folder / converter.REMOVED_DIR).exists())
        self.assertEqual(self.mp3s(), ["01 - Artist A - Song A.mp3", "02 - Artist C - Song C.mp3"])

    def test_duplicate_track_gets_one_file(self):
        job = self.sync("ABA")
        self.assertEqual(len(self.downloads), 2)
        self.assertEqual(job.track(3).message, "Duplicate of #1")

    def test_failed_track_is_retried_on_next_sync(self):
        def failing_find(track, *a):
            raise youtube.NoMatchError("nothing", [])
        with mock.patch.object(youtube, "find_match", failing_find):
            job = self.sync("AB")
        self.assertEqual(job.counts()["failed"], 2)
        job = self.sync("AB")
        self.assertEqual(len(self.downloads), 2)
        self.assertEqual(job.counts()["failed"], 0)

    def test_renamed_playlist_keeps_its_files(self):
        self.sync("AB")
        renamed = collection("AB")
        renamed.name = "My Mix 2026"
        self.downloads.clear()
        with mock.patch.object(sources, "fetch", lambda url: renamed):
            job = converter.run(converter.Job(url=URL, out_root=self.root))
        self.assertEqual(self.downloads, [])
        self.assertEqual(job.folder.name, "My Mix 2026")
        self.assertFalse(self.folder.exists())
        self.assertEqual(sorted(p.name for p in job.folder.glob("*.m3u8")), ["My Mix 2026.m3u8"])

    def test_youtube_playlist_videos_are_used_directly(self):
        coll = Collection(service="youtube", kind="playlist", name="My Mix", owner="me", cover_url=None, tracks=[
            Track(1, "Song A", "Artist A", 200, "vidAAAAAAAA", video_id="vidAAAAAAAA",
                  video_title="Artist A - Song A (Official Video)", video_channel="ArtistAVEVO"),
        ])
        with mock.patch.object(sources, "fetch", lambda url: coll), \
                mock.patch.object(youtube, "find_match", side_effect=AssertionError("searched")):
            job = converter.run(converter.Job(url="https://www.youtube.com/playlist?list=PLxxxxxxxxxxxx",
                                              out_root=self.root))
        self.assertEqual(job.state, "finished", job.error)
        self.assertEqual(self.downloads, ["01 - Artist A - Song A.mp3"])
        self.assertEqual((job.track(1).match["id"], job.track(1).confidence), ("vidAAAAAAAA", "high"))

    def test_library_lists_synced_playlists(self):
        self.sync("ABC")
        lib = converter.library(self.root)
        self.assertEqual(len(lib), 1)
        self.assertEqual((lib[0]["name"], lib[0]["url"], lib[0]["track_count"]), ("My Mix", URL, 3))
        self.assertIsNotNone(lib[0]["last_synced"])
        manifest = json.loads((self.folder / converter.MANIFEST).read_text())
        self.assertEqual(manifest["version"], 2)


if __name__ == "__main__":
    unittest.main()
