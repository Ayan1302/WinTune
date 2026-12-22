"""Guided first run (v1.18.0): 3-screen dashboard welcome.

Guards: plain-language screens in order, Skip/Back/Next + progress
dots, Don't-show-again persistence that survives the bridge's
random port (localStorage + port-independent cookie), reopen from
Help/About, demo-vs-real copy, non-blocking inline panel (results
render first, focus never stolen on auto-show), keyboard/reduced
motion/responsive/print, and bridge independence (no new bridge
action, no token use in the welcome script).
"""
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DASH = (ROOT / "dashboard.html").read_text(encoding="utf-8")


class _ScriptCollector(HTMLParser):
    """Collect <script> bodies with a real HTML parser.

    (No regex HTML filtering -- CodeQL "Bad HTML filtering regexp",
    and a parser cannot be fooled by `</script >`-style variants.)
    """

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.scripts = []
        self._current = None

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self._current = []

    def handle_data(self, data):
        if self._current is not None:
            self._current.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._current is not None:
            self.scripts.append("".join(self._current))
            self._current = None


def welcome_script():
    parser = _ScriptCollector()
    parser.feed(DASH)
    parser.close()
    for block in parser.scripts:
        if "guided first run" in block:
            return block
    raise AssertionError("welcome script not found")


class WelcomeContentTests(unittest.TestCase):
    def test_three_screens_in_order_plain_language(self):
        self.assertEqual(DASH.count("data-welcome-screen="), 3)
        i1 = DASH.index("A health check for your Windows PC")
        i2 = DASH.index("Nothing is deleted")
        i3 = DASH.index("You approve every change")
        self.assertLess(i1, i2)
        self.assertLess(i2, i3)
        for needle in ("Welcome · 1 of 3", "Welcome · 2 of 3",
                       "Welcome · 3 of 3", "Measurement first",
                       "never auto-deletes", "quarantine",
                       "1 · Preview", "2 · Do it", "3 · Undo",
                       "Previewing changes nothing"):
            self.assertIn(needle, DASH)

    def test_controls_skip_back_next_dots_dont_show(self):
        for needle in ('id="welcomeSkip"', 'id="welcomeBack"',
                       'id="welcomeNext"', 'id="welcomeDont"',
                       "Don&rsquo;t show this again",
                       'data-welcome-dot="0"', 'data-welcome-dot="2"',
                       'aria-label="Screen 1 of 3',
                       'aria-current", "step"'):
            self.assertIn(needle, DASH)
        # Don't-show-again is pre-ticked: finishing/skip = first-run
        # only unless the user deliberately unticks to see it again.
        self.assertIn('id="welcomeDont" checked', DASH)

    def test_reopen_from_help_about_top_and_footer(self):
        self.assertIn('id="helpBtn"', DASH)
        self.assertIn('id="helpBtnFooter"', DASH)
        self.assertIn("Help / About — replay the welcome", DASH)
        self.assertIn('aria-controls="sec-welcome"', DASH)


class WelcomeBehaviourTests(unittest.TestCase):
    def test_persistence_localstorage_plus_cookie_fallback(self):
        js = welcome_script()
        self.assertIn("wintune.welcome.dismissed.v1", js)
        self.assertIn("localStorage.getItem", js)
        self.assertIn("localStorage.setItem", js)
        # Bridge port is random => new origin per run; cookies ignore
        # ports, so the cookie is what makes Don't-show-again stick
        # across WinTune.exe/.bat runs. Value is just "1".
        self.assertIn("document.cookie", js)
        self.assertIn("SameSite=Lax", js)
        self.assertIn("max-age=", js)
        # Storage refusal (private mode / file://) must not break it.
        self.assertIn("catch(e)", js)
        self.assertIn("readDismissed()) open(null, false)", js)

    def test_bridge_independent(self):
        js = welcome_script()
        for forbidden in ("bridgeCall", "WINTUNE_BRIDGE", "fetch(",
                          "XMLHttpRequest"):
            self.assertNotIn(forbidden, js)

    def test_demo_vs_real_copy_and_final_button(self):
        js = welcome_script()
        self.assertIn("You are looking at demo data", js)
        self.assertIn("not your PC", js)
        self.assertIn("Your results are already below", js)
        self.assertIn("Explore the demo", js)
        self.assertIn("See my results", js)
        self.assertIn('getElementById("modeText")', js)

    def test_non_blocking_inline_results_first_no_focus_steal(self):
        # Inline section above the summary, not a modal/dialog, and
        # the auto-show path passes focusHeading=false.
        self.assertLess(DASH.index('id="sec-welcome"'),
                        DASH.index('id="sec-summary"'))
        self.assertNotIn("<dialog", DASH)
        js = welcome_script()
        self.assertIn("open(null, false)", js)
        # Welcome belongs to the Overview tab view.
        self.assertIn('el.id==="sec-welcome"', DASH)
        # Hidden until JS decides (no flash for returning users,
        # nothing at all with JS off -- results still show).
        self.assertIn('<section id="sec-welcome" hidden', DASH)

    def test_keyboard_and_live_announcements(self):
        js = welcome_script()
        for needle in ('"Escape"', '"ArrowRight"', '"ArrowLeft"',
                       "welcomeLive", "lastOpener.focus()"):
            self.assertIn(needle, js)
        self.assertIn('id="welcomeLive" aria-live="polite"', DASH)
        self.assertIn('tabindex="-1"', DASH)  # focusable headings


class WelcomeDesignTests(unittest.TestCase):
    def test_editorial_responsive_reduced_motion_print(self):
        for needle in (".welcome{border-top:4px solid var(--accent)",
                       ".welcome-dots button[aria-current=\"step\"]",
                       "@media (prefers-reduced-motion:reduce)",
                       ".welcome-screen{animation:none}",
                       "@media (max-width:560px)",
                       "#sec-welcome{display:none!important}"):
            self.assertIn(needle, DASH)
        # Tap targets stay >=44px like the rest of the dashboard.
        self.assertIn(".welcome-dots button{width:44px;height:44px;",
                      DASH)
        self.assertIn(".welcome-dont input{width:22px;height:22px;",
                      DASH)

    def test_no_feature_regression(self):
        for needle in ('id="shortSummary"', 'id="sec-fix-safe"',
                       'id="recList"', 'id="catalogueList"',
                       'id="sec-history"', 'id="dropZone"',
                       "Preview plan (changes nothing)"):
            self.assertIn(needle, DASH)


if __name__ == "__main__":
    unittest.main()
