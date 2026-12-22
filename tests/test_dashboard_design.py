"""v1.14.0: editorial dashboard design adoption guards.

The design (light warm report-card theme, Bricolage Grotesque +
IBM Plex, giant grade letter, module rows, sticky tab nav,
collapsible catalogue) must never cost a feature: summary,
Fix what's safe, bridge buttons, catalogue, demo/embedded/
drag-drop all stay. Safety guards live in test_bridge /
test_fix_safe and are not weakened here.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DASH = (ROOT / "dashboard.html").read_text(encoding="utf-8")


class DesignSystemTests(unittest.TestCase):
    def test_editorial_tokens_and_fonts_with_offline_fallback(self):
        for needle in ("--bg:#f4f5f2", "Bricolage Grotesque",
                       "IBM Plex Sans", "IBM Plex Mono",
                       "prefers-color-scheme:dark"):
            self.assertIn(needle, DASH)
        # Offline exe: system stacks behind every webfont.
        self.assertIn('"IBM Plex Sans",system-ui', DASH)
        self.assertIn('"Bricolage Grotesque","IBM Plex Sans",system-ui',
                      DASH)
        self.assertNotIn("Rajdhani", DASH)
        self.assertNotIn("JetBrains", DASH)

    def test_giant_grade_and_module_rows(self):
        self.assertIn(".ring .grade b", DASH)
        self.assertIn("150px", DASH)
        self.assertIn(".mod{display:grid", DASH)

    def test_tab_nav_overview_keeps_summary_and_fix_safe(self):
        self.assertIn('aria-label="Views"', DASH)
        for href in ("#overview", "#recs", "#catalogue", "#network",
                     "#how"):
            self.assertIn('href="%s"' % href, DASH)
        self.assertIn('el.id==="sec-summary"', DASH)
        self.assertIn('el.id==="sec-fix-safe"', DASH)
        self.assertIn("aria-current", DASH)

    def test_catalogue_collapsible_with_aria(self):
        self.assertIn(".catalogue-card:not(.open)>dl", DASH)
        self.assertIn('setAttribute("aria-expanded"', DASH)

    def test_mom_test_refinements(self):
        self.assertIn("min-height:44px", DASH)          # tap targets
        self.assertIn("prefers-reduced-motion", DASH)
        self.assertIn(":focus-visible", DASH)
        self.assertIn("@media print", DASH)              # print summary
        self.assertIn(".summary-panel", DASH)
        self.assertIn(".fixsafe-panel", DASH)

    def test_no_feature_regression(self):
        for needle in ('id="shortSummary"', 'id="copySummaryBtn"',
                       'id="sec-fix-safe"', 'id="fixSafeBody"',
                       'id="recList"', 'id="catalogueList"',
                       'id="dropZone"', 'id="fileInput"',
                       "Preview plan (changes nothing)",
                       "Advanced: command instead of buttons",
                       "Demo data"):
            self.assertIn(needle, DASH)


if __name__ == "__main__":
    unittest.main()
