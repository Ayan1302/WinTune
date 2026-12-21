"""Guards for the shipped single-file dashboard (dashboard.html).

The dashboard is the beginner-facing analysis step: collectors write
results files, the dashboard turns them into grades and ranked fixes
entirely client-side. These tests pin the parsers that real collector
output depends on, and keep personal data out of the shipped file.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DASH = ROOT / "dashboard.html"


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = DASH.read_text(encoding="utf-8")

    def test_dashboard_exists_and_is_self_contained(self):
        self.assertTrue(DASH.is_file())
        self.assertIn("WinTune Dashboard", self.html)
        # Demo data must stay labelled synthetic.
        self.assertIn("synthetic, not your machine", self.html)
        # v1.12.0 bridge: exactly one fetch, only to the local
        # token-authenticated bridge API; no upload path otherwise.
        self.assertEqual(self.html.count("fetch("), 1)
        self.assertIn("fetch(window.WINTUNE_BRIDGE.api", self.html)
        self.assertIn('"X-WinTune-Token": window.WINTUNE_BRIDGE.token',
                      self.html)
        self.assertNotIn("XMLHttpRequest", self.html)

    def test_processes_and_ranked_fixes_parsers_present(self):
        # PowerShell census block + Python category lines, de-duplicated.
        self.assertIn("groups?\\s+(\\d+)\\s+instances?", self.html)
        self.assertIn("processes\\s+in\\s+", self.html)
        # A total-only file must not wipe categories.
        self.assertIn("must not wipe categories", self.html)
        # Ranked fixes with Do: lines surface as recommendations.
        self.assertIn("Ranked fixes:", self.html)

    def test_footer_leads_with_exe_and_no_literal_unicode_escapes(self):
        # v1.10.1: footer showed literal \u201c escapes and old ZIP steps.
        self.assertNotIn(r"\u201c", self.html)
        self.assertNotIn(r"\u201d", self.html)
        self.assertIn("Download WinTune.exe", self.html)
        self.assertIn("Double-click WinTune.exe", self.html)
        self.assertIn("More info", self.html)

    def test_no_personal_data_in_dashboard(self):
        for pattern in (r"@gmail\.com", r"C:\\\\Users\\\\", r"\b192\.168\.",
                        r"\b10\.\d+\.\d+\.\d+\b"):
            self.assertIsNone(re.search(pattern, self.html), pattern)


if __name__ == "__main__":
    unittest.main()
