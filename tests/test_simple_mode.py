"""v1.26 simple mode: one screen default, More reveals details,
no new tabs, plain words, mom test."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DASH = (ROOT / "dashboard.html").read_text(encoding="utf-8")


class SimpleModeTests(unittest.TestCase):
    def test_simple_is_default(self):
        self.assertIn('<body class="simple">', DASH)
        self.assertIn('id="sec-simple"', DASH)
        self.assertIn("PC health", DASH)
        self.assertIn('id="simpleGrade"', DASH)

    def test_three_big_actions_only(self):
        for label in ("Fix what&rsquo;s safe", "Undo last fix",
                      "More details"):
            self.assertIn(label, DASH)

    def test_details_hidden_behind_more_not_removed(self):
        self.assertIn('id="moreBtn"', DASH)
        self.assertIn("body.simple nav", DASH)
        self.assertIn("body.simple .hero", DASH)
        self.assertIn("body.simple #sec-fix-safe", DASH)
        # Existing tabs still exist for More/advanced users.
        for tab in ("history", "updates", "battery", "wifi",
                    "profile", "catalogue", "boot"):
            self.assertIn(f'href="#{tab}"', DASH)

    def test_no_new_tabs(self):
        nav = re.search(r'<nav aria-label="Views">(.*?)</nav>',
                        DASH, re.S).group(1)
        self.assertEqual(nav.count("<a href="), 14)

    def test_plain_words_nav(self):
        self.assertIn(">Home</a>", DASH)
        self.assertIn(">Check again</a>", DASH)

    def test_simplifying_helpers_inside_simple_screen(self):
        self.assertIn(r".\wintune-cli.ps1 support-bundle", DASH)
        self.assertIn(r".\wintune-cli.ps1 measure compare", DASH)
        self.assertIn(r"undo -Last -Apply", DASH)

    def test_entry_point_and_libs_exist_and_are_bundled(self):
        for rel in ("wintune-cli.ps1", "lib/Measure.ps1",
                    "lib/DriftWatch.ps1"):
            self.assertTrue((ROOT / rel).is_file(), rel)
        launcher = (ROOT / "packaging/wintune_launcher.py") \
            .read_text(encoding="utf-8")
        for rel in ("wintune-cli.ps1", "lib/Measure.ps1",
                    "lib/DriftWatch.ps1"):
            self.assertIn(f'"{rel}"', launcher)

    def test_entry_point_preview_first_and_no_forbidden(self):
        entry = (ROOT / "wintune-cli.ps1").read_text(encoding="utf-8")
        self.assertIn("Preview only", entry)
        self.assertIn("Type UNDO", entry)
        for forbidden in ("Disable-NetFirewallRule",
                          "Set-MpPreference", "Stop-Service",
                          "Set-Service"):
            self.assertNotIn(forbidden, entry)
        drift = (ROOT / "lib/DriftWatch.ps1").read_text(
            encoding="utf-8")
        self.assertIn("READ-ONLY", drift)
        self.assertIn("Dry-run by default", drift)


if __name__ == "__main__":
    unittest.main()
