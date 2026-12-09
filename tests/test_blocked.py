"""YouTube's "Sign in to confirm you're not a bot": pause and retry, then stop. Runs offline."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mixkeep import converter, sources, youtube
from mixkeep.models import Collection, Track

BOT = ("ERROR: [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies-from-browser "
       "or --cookies for the authentication.")


class BlockedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        coll = Collection(service="spotify", kind="playlist", name="Mix", owner="", cover_url=None,
                          tracks=[Track(i, f"Song {i}", "Artist", 200, f"id{i}") for i in range(1, 7)])
        for p in (
            mock.patch.object(sources, "fetch", lambda u: coll),
            mock.patch.object(youtube, "find_match",
                              lambda t, *a: (youtube.Candidate("v" * 11, t.title, "Artist", 200, 110.0), [])),
            mock.patch.object(youtube, "tag_mp3", lambda *a, **k: None),
            mock.patch.object(converter, "BLOCK_PAUSE", 0.01),
            mock.patch.object(converter, "BLOCK_MAX_PAUSE", 0.02),
        ):
            p.start()
            self.addCleanup(p.stop)

    def run_job(self):
        return converter.run(converter.Job(url="https://open.spotify.com/playlist/0123456789abcdefghijkl", out_root=self.root))

    def test_recognises_the_bot_check(self):
        self.assertTrue(youtube.is_blocked(Exception(BOT)))
        self.assertTrue(youtube.is_blocked(Exception("HTTP Error 429: Too Many Requests")))
        self.assertFalse(youtube.is_blocked(Exception("Video unavailable")))
        self.assertFalse(youtube.is_blocked(Exception("Sign in to confirm your age. This video may be inappropriate")))
        self.assertIn("not a bot", converter._short_error(Exception(BOT)))

    def test_pauses_and_loses_no_songs(self):
        refusals = [10]

        def download(url, dest, bitrate="192", hook=None):
            if refusals[0] > 0:
                refusals[0] -= 1
                raise youtube.Blocked(BOT)
            dest.write_bytes(b"audio")
            return youtube.Candidate("v" * 11, "t", "c", 200, 0.0)

        with mock.patch.object(youtube, "download_mp3", download):
            job = self.run_job()
        self.assertEqual(job.state, "finished")
        self.assertEqual(job.counts()["failed"], 0)
        self.assertEqual(len(list(job.folder.glob("*.mp3"))), 6)
        self.assertEqual(job.progress, "")

    def test_stops_when_the_block_lasts(self):
        with mock.patch.object(youtube, "download_mp3", side_effect=youtube.Blocked(BOT)), \
             mock.patch.object(converter, "BLOCK_GIVE_UP", 0.2):
            job = self.run_job()
        self.assertEqual(job.state, "finished")
        self.assertEqual(job.counts()["failed"], 6)
        self.assertTrue(all(t.message == converter.STOPPED_MESSAGE for t in job.tracks))
        self.assertEqual(len(job.notes), 1)
        self.assertIn("Sync this playlist again", job.notes[0])

        # Syncing again later picks up where it left off.
        def download(url, dest, bitrate="192", hook=None):
            dest.write_bytes(b"audio")
            return youtube.Candidate("v" * 11, "t", "c", 200, 0.0)

        with mock.patch.object(youtube, "download_mp3", download):
            job = self.run_job()
        self.assertEqual(job.counts()["failed"], 0)


if __name__ == "__main__":
    unittest.main()
