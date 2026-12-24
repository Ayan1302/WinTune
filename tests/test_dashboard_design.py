"""Dashboard design guards.

The v1.26.1 design is a PC inspection report: one sheet, ruled
rows, restrained type and colour, no generic dashboard decoration.
It must never cost a feature: summary,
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
        for needle in ("--bg:#e9eae5", "prefers-color-scheme:dark",
                       "PC health report", ".simple-report"):
            self.assertIn(needle, DASH)
        # Fully offline: no webfonts, system stacks only (privacy).
        self.assertNotIn("fonts.googleapis.com", DASH)
        self.assertIn("system-ui,sans-serif", DASH)
        self.assertNotIn("Rajdhani", DASH)

    def test_report_grade_and_module_rows(self):
        self.assertIn(".ring .grade b", DASH)
        self.assertIn("font-size:76px", DASH)
        self.assertIn(".simple-grade strong", DASH)
        self.assertIn(".mod{display:grid", DASH)

    def test_no_generic_dashboard_decoration(self):
        # The redesign deliberately removes the visual shortcuts that
        # made the page look generated: emoji status labels, coloured
        # panel tops in the active design layer, gradients and glass.
        for emoji in ("\U0001f7e2", "\U0001f7e1", "\U0001f535"):
            self.assertNotIn(emoji, DASH)
        active = DASH.split("v1.26.1 design", 1)[1]
        self.assertNotIn("linear-gradient", active)
        self.assertNotIn("backdrop-filter", active)
        self.assertNotIn("border-top:4px", active)
        self.assertIn("border-radius:4px", active)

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


    def test_long_text_wraps_inside_cards(self):
        # Real-hardware find: a long mono technical-details line
        # (cross-drive relocate refusal with full paths) overflowed
        # its card horizontally. pre/code/details and the other
        # long-text areas must wrap, and flex/grid children must be
        # allowed to shrink below their content width.
        for needle in (
                "pre{white-space:pre-wrap}",
                "details pre{",
                "overflow-wrap:anywhere",
                "word-break:break-word",
                ".bridge-result,.short-summary{overflow-wrap:anywhere",
                ".cmd code{min-width:0;overflow-wrap:anywhere}",
                ".bridge-panel input,.bridge-panel select{min-width:0",
                ".grid2{grid-template-columns:repeat(2,minmax(0,1fr))}",
                ".grid2>*,.hero>*,.steps>*{min-width:0}",
                ".filechip,.tag{overflow-wrap:anywhere",
        ):
            self.assertIn(needle, DASH)


if __name__ == "__main__":
    unittest.main()
