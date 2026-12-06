"""yt-dlp self-update logic (offline: PyPI and pip are faked)."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mixkeep import updater


class UpdaterTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.pip_calls = []
        self.logs = []
        patches = [
            mock.patch.object(updater, "cache_dir", lambda: self.cache),
            mock.patch.object(updater.metadata, "version", lambda pkg: "2026.11.01"),
            mock.patch.object(updater, "_latest_version", lambda timeout: "2026.12.06"),
            mock.patch.object(updater.subprocess, "run", self.fake_pip),
            mock.patch.dict(updater.sys.modules, {"yt_dlp": None}),
            mock.patch.dict(updater.os.environ, {}, clear=False),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        updater.sys.modules.pop("yt_dlp", None)  # pretend yt-dlp isn't loaded yet
        updater.os.environ.pop("MIXKEEP_NO_UPDATE", None)
        self.pip_result = subprocess.CompletedProcess([], 0, "", "")

    def fake_pip(self, cmd, **kw):
        self.pip_calls.append(cmd)
        return self.pip_result

    def update(self, **kw):
        return updater.maybe_update(log=self.logs.append, **kw)

    def test_version_comparison(self):
        self.assertTrue(updater.is_newer("2026.12.06", "2026.11.30"))
        self.assertTrue(updater.is_newer("2026.12.06.1", "2026.12.06"))
        self.assertFalse(updater.is_newer("2026.12.06", "2026.12.06"))
        self.assertFalse(updater.is_newer("2026.01.02", "2026.11.30"))

    def test_upgrades_when_newer(self):
        self.assertEqual(self.update(), "2026.12.06")
        self.assertEqual(len(self.pip_calls), 1)
        self.assertEqual(self.pip_calls[0][1:5], ["-m", "pip", "install", "--upgrade"])
        self.assertIn("yt-dlp==2026.12.06", self.pip_calls[0])

    def test_checks_at_most_daily(self):
        self.update()
        self.assertIsNone(self.update())
        self.assertEqual(len(self.pip_calls), 1)
        self.assertEqual(self.update(force=True), "2026.12.06")

    def test_no_update_when_current(self):
        with mock.patch.object(updater, "_latest_version", lambda timeout: "2026.11.01"):
            self.assertIsNone(self.update())
        self.assertEqual(self.pip_calls, [])

    def test_opt_out_and_frozen_and_already_loaded(self):
        with mock.patch.dict(updater.os.environ, {"MIXKEEP_NO_UPDATE": "1"}):
            self.assertIsNone(self.update())
        with mock.patch.object(updater.sys, "frozen", True, create=True):
            self.assertIsNone(self.update())
        with mock.patch.dict(updater.sys.modules, {"yt_dlp": object()}):
            self.assertIsNone(self.update())
        self.assertEqual(self.pip_calls, [])

    def test_failures_never_raise(self):
        def offline(timeout):
            raise OSError("no network")
        with mock.patch.object(updater, "_latest_version", offline):
            self.assertIsNone(self.update(force=True))
        self.pip_result = subprocess.CompletedProcess([], 1, "", "externally-managed-environment")
        self.assertIsNone(self.update(force=True))
        self.assertIn("couldn't update", self.logs[-1])


if __name__ == "__main__":
    unittest.main()
