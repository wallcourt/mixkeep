"""Explicit / clean versions: which YouTube upload wins. Runs offline."""

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mixkeep import converter, sources, spotify, youtube
from mixkeep.models import Collection, Track


def track(explicit, title="Money Trees"):
    return Track(1, title, "Kendrick Lamar", 386, "x" * 22, explicit=explicit)


def entry(title, vid="a"):
    return {"id": vid * 11, "title": title, "channel": "Kendrick Lamar - Topic", "duration": 386}


def best(t, titles, versions="match"):
    cands = [youtube.Candidate.from_entry(entry(title, chr(97 + i)), t, versions)
             for i, title in enumerate(titles)]
    return max(cands, key=lambda c: c.score).title


class ScoreTest(unittest.TestCase):
    def test_explicit_original_avoids_clean_uploads(self):
        titles = ["Kendrick Lamar - Money Trees (Clean)", "Kendrick Lamar - Money Trees"]
        self.assertEqual(best(track(True), titles), titles[1])
        # Unknown rating, no preference: the clean label alone doesn't decide.
        self.assertEqual(youtube.wanted_version(track(None)), None)

    def test_clean_original_avoids_explicit_uploads(self):
        titles = ["Kendrick Lamar - Money Trees (Explicit)", "Kendrick Lamar - Money Trees (Clean)"]
        self.assertEqual(best(track(False), titles), titles[1])

    def test_always_clean_prefers_clean_uploads(self):
        titles = ["Kendrick Lamar - Money Trees", "Kendrick Lamar - Money Trees (Clean Version)"]
        self.assertEqual(best(track(True), titles, "clean"), titles[1])
        self.assertEqual(best(track(True), titles, "match"), titles[0])

    def test_always_clean_flags_unlabelled_uploads_of_explicit_songs(self):
        t = track(True)
        c = youtube.Candidate.from_entry(entry("Kendrick Lamar - Money Trees"), t, "clean")
        self.assertIn("May be the explicit version", youtube.assess(t, c, "clean")[1][0])
        t = track(False)  # nothing to avoid: the song has no explicit version
        c = youtube.Candidate.from_entry(entry("Kendrick Lamar - Money Trees"), t, "clean")
        self.assertEqual(youtube.assess(t, c, "clean")[1], [])

    def test_always_explicit_overrides_a_clean_original(self):
        titles = ["Kendrick Lamar - Money Trees (Radio Edit)", "Kendrick Lamar - Money Trees"]
        self.assertEqual(best(track(False), titles, "explicit"), titles[1])

    def test_song_titles_with_the_words_are_fine(self):
        t = track(True, title="Clean")
        c = youtube.Candidate.from_entry(entry("Taylor Swift - Clean"), t)
        self.assertEqual(youtube.assess(t, c)[1], [])

    def test_wrong_version_is_flagged_for_review(self):
        t = track(True)
        c = youtube.Candidate.from_entry(entry("Kendrick Lamar - Money Trees (Clean)"), t)
        confidence, reasons = youtube.assess(t, c)
        self.assertEqual(confidence, "low")
        self.assertIn("Looks like the clean version", reasons)

    def test_clean_search_asks_youtube_for_clean_first(self):
        queries = []
        with mock.patch.object(youtube, "_search", lambda q: queries.append(q) or []):
            youtube.search_candidates(track(True), versions="clean")
        self.assertTrue(queries[0].endswith(" clean"))
        queries.clear()
        with mock.patch.object(youtube, "_search", lambda q: queries.append(q) or []):
            youtube.search_candidates(track(False), versions="clean")  # no explicit version exists
        self.assertNotIn("clean", queries[0])


class SpotifyRatingTest(unittest.TestCase):
    def page(self, labels):
        state = {"entities": {"items": {f"spotify:track:{'x' * 22}": {
            "contentRatingV2": {"labels": labels} if labels else None}}}}
        return ('<script id="initialState" type="text/plain">'
                + base64.b64encode(json.dumps(state).encode()).decode() + "</script>")

    def test_reads_the_songs_own_rating(self):
        self.assertTrue(spotify._page_explicit(self.page(["EXPLICIT"]), "x" * 22))
        self.assertFalse(spotify._page_explicit(self.page(None), "x" * 22))
        self.assertIsNone(spotify._page_explicit("<html></html>", "x" * 22))


class SyncVersionsTest(unittest.TestCase):
    def test_setting_reaches_the_search(self):
        seen = []
        coll = Collection(service="youtube", kind="playlist", name="Mix", owner="", cover_url=None,
                          tracks=[Track(1, "Song", "Artist", 200, "id1", explicit=True)])

        def find(t, versions="match"):
            seen.append(versions)
            return youtube.Candidate("v" * 11, "Artist - Song", "Artist", 200, 110.0), []

        def download(url, dest, bitrate="192", hook=None):
            dest.write_bytes(b"audio")
            return youtube.Candidate("v" * 11, "t", "c", 200, 0.0)

        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(sources, "fetch", lambda u: coll), \
             mock.patch.object(youtube, "find_match", find), \
             mock.patch.object(youtube, "download_mp3", download), \
             mock.patch.object(youtube, "tag_mp3", lambda *a, **k: None):
            job = converter.run(converter.Job(url="https://www.youtube.com/playlist?list=PLxxxxxxxxxxxx",
                                              out_root=Path(d), versions="clean"))
        self.assertEqual(job.state, "finished")
        self.assertEqual(seen, ["clean"])


if __name__ == "__main__":
    unittest.main()
