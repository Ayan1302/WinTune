"""Guards for the one-click seamless launcher (v1.8.0).

WinTune.bat -> WinTune.ps1 -> collectors -> WinTune-Results.html
(pre-loaded dashboard, auto-opened). These tests pin the embedding
escaping, the launcher safety lines, and the dashboard hooks.
"""
import json
import re
import unittest
from pathlib import Path

from wintune_next.results_dashboard import (
    PLACEHOLDER, build_results_dashboard, collect_embedded_files,
    escape_for_script)

ROOT = Path(__file__).resolve().parent.parent


class EmbeddingTests(unittest.TestCase):
    def test_embed_round_trip_and_escaping(self):
        evil = '</script><script>alert(1)</script><!-- x -->'
        html = build_results_dashboard(
            f"<script>window.WINTUNE_EMBEDDED = {PLACEHOLDER};</script>",
            [("results.txt", f"path C:\\Users\\demo {evil}")])
        self.assertNotIn("</script><script>alert", html)
        self.assertIn("<\\/script>", html)
        payload = html.split("= ", 1)[1].rsplit(";", 1)[0]
        data = json.loads(payload.replace("<\\/", "</").replace("<\\!--", "<!--"))  # JS \/ escape
        self.assertEqual(data["files"][0]["name"], "results.txt")
        self.assertIn("alert(1)", data["files"][0]["text"])

    def test_escape_line_separators(self):
        self.assertNotIn("\u2028", escape_for_script('"\u2028"'))

    def test_missing_placeholder_is_loud(self):
        with self.assertRaises(ValueError):
            build_results_dashboard("<html></html>", [("a.txt", "x")])

    def test_collect_skips_missing_and_dupes(self):
        files = collect_embedded_files(
            [ROOT / "README.md", ROOT / "nope.txt", ROOT / "README.md"])
        self.assertEqual([n for n, _ in files], ["README.md"])


class LauncherFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bat = (ROOT / "WinTune.bat").read_text(encoding="utf-8")
        cls.ps1 = (ROOT / "WinTune.ps1").read_text(encoding="utf-8")
        cls.dash = (ROOT / "dashboard.html").read_text(encoding="utf-8")

    def test_bat_double_click_entry(self):
        self.assertIn("%~dp0WinTune.ps1", self.bat)
        self.assertIn("-ExecutionPolicy Bypass", self.bat)
        self.assertIn("pause", self.bat)

    def test_launcher_runs_collectors_and_opens_dashboard(self):
        for script in ("collect-results.ps1",
                       "collect-memory-storage.ps1", "collect-boot.ps1"):
            self.assertIn(script, self.ps1)
        self.assertIn("make-results", self.ps1)
        self.assertIn("WinTune-Results.html", self.ps1)
        self.assertIn("Start-Process", self.ps1)
        # Continues past individual failures, reports them.
        self.assertIn("$failed", self.ps1)
        # Python guidance, no silent install.
        self.assertIn("Add python.exe to PATH", self.ps1)

    def test_launcher_safety_lines(self):
        # Measurement + presentation only: no apply path at all.
        self.assertNotIn("-Apply", self.ps1)
        self.assertNotIn("Invoke-WTNetworkApply", self.ps1)
        for banned in ("Disable-WindowsOptionalFeature", "Set-MpPreference",
                       "Stop-Service", "Remove-Item"):
            self.assertNotIn(banned, self.ps1)

    def test_dashboard_embedded_hooks(self):
        self.assertIn(PLACEHOLDER, self.dash)
        self.assertIn("loadEmbedded", self.dash)
        self.assertIn("sec-summary", self.dash)
        self.assertIn("Fix this first", self.dash)
        # Manual drag-drop still works.
        self.assertIn("handleFiles", self.dash)
        # v1.12.0 bridge: exactly one fetch, only to the local
        # token-authenticated bridge API; no upload path otherwise.
        self.assertEqual(self.dash.count("fetch("), 1)
        self.assertIn("fetch(window.WINTUNE_BRIDGE.api", self.dash)
        self.assertIn('"X-WinTune-Token": window.WINTUNE_BRIDGE.token',
                      self.dash)
        self.assertNotIn("XMLHttpRequest", self.dash)


if __name__ == "__main__":
    unittest.main()
