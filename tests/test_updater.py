"""yt-dlp self-update logic (offline: PyPI and pip are faked)."""

import hashlib
import io
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile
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
        self.assertIn("yt-dlp[default,deno]==2026.12.06", self.pip_calls[0])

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



def fake_wheel(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return buf.getvalue()


def release(name, version, wheel_bytes, requires=()):
    return {
        "info": {"name": name, "version": version, "requires_dist": list(requires)},
        "urls": [{"packagetype": "bdist_wheel", "filename": f"{name}-{version}-py3-none-any.whl",
                  "url": f"https://files.example/{name}-{version}.whl",
                  "digests": {"sha256": hashlib.sha256(wheel_bytes).hexdigest()},
                  "_bytes": wheel_bytes}],
    }


class OverlayTest(unittest.TestCase):
    """The packaged app's download-and-import path."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.ytdlp = fake_wheel({
            "yt_dlp/__init__.py": "__version__ = 'overlay'\n",
            "yt_dlp/version.py": "__version__ = '2099.01.01'\n",
            "yt_dlp-2099.1.1.dist-info/METADATA": "Name: yt-dlp\n",
        })
        self.ejs = fake_wheel({"yt_dlp_ejs/__init__.py": "", "yt_dlp_ejs/x.js": "//"})
        self.releases = {
            ("yt-dlp", None): release("yt-dlp", "2099.1.1", self.ytdlp,
                                      ['yt-dlp-ejs==9.9.9; extra == "default"']),
            ("yt-dlp-ejs", "9.9.9"): release("yt-dlp-ejs", "9.9.9", self.ejs),
        }
        patches = [
            mock.patch.object(updater, "data_dir", lambda: self.home / "data"),
            mock.patch.object(updater, "cache_dir", lambda: self.home / "cache"),
            mock.patch.object(updater, "bundled_version", lambda: "2026.12.06"),
            mock.patch.object(updater, "_pypi", lambda name, timeout, version=None: self.releases[(name, version)]),
            mock.patch.object(updater.urllib.request, "urlopen", self.fake_urlopen),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("MIXKEEP_NO_UPDATE", None)

    def fake_urlopen(self, req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else req
        for rel in self.releases.values():
            if rel["urls"][0]["url"] == url:
                return io.BytesIO(rel["urls"][0]["_bytes"])
        raise AssertionError(f"unexpected URL {url}")

    def test_downloads_and_unpacks_newer_version(self):
        self.assertEqual(updater.refresh_overlay(log=lambda m: None), "2099.1.1")
        root = self.home / "data" / "yt-dlp"
        self.assertEqual((root / "current").read_text(), "2099.1.1")
        self.assertTrue((root / "2099.1.1" / "yt_dlp" / "__init__.py").is_file())
        self.assertTrue((root / "2099.1.1" / "yt_dlp_ejs" / "x.js").is_file())
        self.assertFalse((root / "2099.1.1" / "yt_dlp-2099.1.1.dist-info").exists())  # only the packages
        self.assertIsNone(updater.refresh_overlay(log=lambda m: None))  # daily at most

    def test_rejects_hash_mismatch(self):
        self.releases[("yt-dlp", None)]["urls"][0]["digests"]["sha256"] = "0" * 64
        logs = []
        self.assertIsNone(updater.refresh_overlay(log=logs.append))
        self.assertIn("ValueError", logs[-1])
        self.assertFalse((self.home / "data" / "yt-dlp" / "current").exists())

    def test_rejects_path_traversal(self):
        bad = fake_wheel({"yt_dlp/../../evil.py": "x"})
        with self.assertRaises(ValueError):
            updater._extract(bad, self.home / "dest")

    def _activate_in_subprocess(self):
        """Activation must run before yt-dlp is imported, so test it in a fresh interpreter."""
        code = textwrap.dedent(f"""
            import sys
            from pathlib import Path
            from mixkeep import updater
            updater.data_dir = lambda: Path({str(self.home / "data")!r})
            used = updater.activate_overlay(log=lambda m: print("LOG", m))
            import yt_dlp
            print("USED", used)
            print("FILE", yt_dlp.__file__)
        """)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                             cwd=Path(__file__).resolve().parent.parent).stdout
        return dict(line.split(" ", 1) for line in out.splitlines())

    def test_activation_uses_overlay(self):
        updater.refresh_overlay(log=lambda m: None)
        result = self._activate_in_subprocess()
        self.assertEqual(result["USED"], "2099.1.1")
        self.assertIn(str(self.home / "data"), result["FILE"])

    def test_broken_overlay_falls_back_to_bundled(self):
        self.ytdlp = fake_wheel({"yt_dlp/__init__.py": "raise ImportError('broken')\n"})
        self.releases[("yt-dlp", None)] = release("yt-dlp", "2099.1.1", self.ytdlp,
                                                  ['yt-dlp-ejs==9.9.9; extra == "default"'])
        updater.refresh_overlay(log=lambda m: None)
        result = self._activate_in_subprocess()
        self.assertNotEqual(result["USED"], "2099.1.1")
        self.assertNotIn(str(self.home / "data"), result["FILE"])
        self.assertIn("failed to load", result["LOG"])
        self.assertFalse((self.home / "data" / "yt-dlp" / "current").exists())


if __name__ == "__main__":
    unittest.main()
