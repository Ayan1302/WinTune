import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wintune_next import config as cfgmod
from wintune_next.dashboard import render_dashboard
from wintune_next.io import read_boots, read_memory
from wintune_next.memory import analyse_memory, theil_sen_slope
from wintune_next.recommend import recommend
from wintune_next.redact import redact_obj, redact_text
from wintune_next.sample import generate
from wintune_next.stats import (classify_boots, find_change_point, mad,
                                parse_culprits, robust_sigma, summarise_boots)


class TestRobustStats(unittest.TestCase):
    def test_mad_ignores_outliers(self):
        self.assertLess(mad([50, 51, 52, 53, 200]), 3)

    def test_sigma_floor_prevents_false_alarm(self):
        # Perfectly consistent boots: sigma must not collapse to ~0.
        self.assertGreaterEqual(robust_sigma([50.0] * 10), 2.0)

    def test_classify_needs_history(self):
        v = classify_boots([50, 51, 90])
        self.assertEqual(v[2].label, "insufficient-data")

    def test_regression_requires_z_and_seconds(self):
        totals = [50, 51, 49, 52, 50, 51, 50, 95]
        self.assertEqual(classify_boots(totals)[-1].label, "regression")
        # +4s on a consistent machine is not a regression.
        totals[-1] = 54
        self.assertIn(classify_boots(totals)[-1].label, ("normal", "slow"))

    def test_prior_regressions_do_not_raise_the_bar_forever(self):
        # After a genuine shift, the window adapts; new normal is normal.
        totals = [50] * 8 + [75] * 16
        labels = [v.label for v in classify_boots(totals)]
        self.assertEqual(labels[-1], "normal")

    def test_change_point_finds_shift(self):
        cp = find_change_point([50, 52, 49, 51, 50, 52, 49, 51] +
                               [72, 70, 74, 71, 73, 70, 72, 71])
        self.assertIsNotNone(cp)
        self.assertEqual(cp.index, 8)
        self.assertGreater(cp.shift_sec, 15)

    def test_change_point_none_when_stable(self):
        self.assertIsNone(find_change_point([50, 52, 49, 51] * 5))

    def test_parse_culprits(self):
        self.assertEqual(
            parse_culprits("Spotify +12.3s; Discord +4s; junk"),
            [("Spotify", 12.3), ("Discord", 4.0)])
        self.assertEqual(parse_culprits(""), [])


class TestSampleStory(unittest.TestCase):
    """The synthetic data has a planted shift + leak; analytics must find them."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.paths = generate(Path(cls.tmp.name) / "sample")
        cls.boots, cls.skipped = read_boots(cls.paths["boots"])
        cls.summary = summarise_boots(cls.boots)

    def test_no_rows_skipped(self):
        self.assertEqual(self.skipped, 0)
        self.assertEqual(len(self.boots), 45)

    def test_shift_detected_near_day_30(self):
        cp = self.summary["change_point"]
        self.assertIsNotNone(cp)
        self.assertTrue(26 <= cp["index"] <= 34, cp)
        self.assertGreater(cp["shift_sec"], 10)

    def test_culprits_rank_chatapp_first(self):
        names = [c["name"] for c in self.summary["culprits"]]
        self.assertEqual(names[0], "ChatApp")
        # Defender is background noise and must not outrank real culprits.
        self.assertLess(names.index("Windows Defender Antivirus Service"), 99)
        self.assertNotEqual(names[0], "Windows Defender Antivirus Service")

    def test_memory_leak_detected(self):
        rows, _ = read_memory(self.paths["memory"])
        trends = {t["app"]: t for t in analyse_memory(rows)}
        self.assertTrue(trends["ChatApp"]["verdict"].startswith("growing"))
        self.assertGreater(trends["ChatApp"]["slope_mb_per_day"], 150)
        self.assertEqual(trends["Browser"]["verdict"], "stable")

    def test_recommendations_respect_keep_and_protected(self):
        rows, _ = read_memory(self.paths["memory"])
        startup = json.loads(Path(self.paths["startup"]).read_text())
        config = json.loads(Path(self.paths["config"]).read_text())
        recs = recommend(self.summary, analyse_memory(rows), startup, config)
        text = " ".join(r.title + r.action for r in recs).lower()
        self.assertIn("chatapp", text)
        self.assertNotIn("disable onedrive", text)
        self.assertNotIn("securityhealth", text)
        self.assertNotIn("defender", text.replace("do not disable", ""))
        self.assertNotIn("windows services", text)
        for r in recs:  # every recommendation explains itself
            self.assertTrue(r.evidence and r.action and r.confidence)

    def test_dashboard_renders_offline(self):
        rows, _ = read_memory(self.paths["memory"])
        html = render_dashboard(self.boots, self.summary, rows,
                                analyse_memory(rows), [], generated="test")
        self.assertIn("<svg", html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertIn("viewport", html)


class TestConfig(unittest.TestCase):
    def test_valid_sample_config(self):
        with tempfile.TemporaryDirectory() as d:
            paths = generate(Path(d))
            cfg = json.loads(Path(paths["config"]).read_text())
        self.assertEqual(cfgmod.validate_config(cfg), [])

    def test_typo_key_is_loud(self):
        problems = cfgmod.validate_config({"stratup": {"disable": []}})
        self.assertTrue(any("stratup" in p for p in problems))
        problems = cfgmod.validate_config({"power": {"paln": "balanced"}})
        self.assertTrue(any("power.paln" in p for p in problems))

    def test_bad_values(self):
        problems = cfgmod.validate_config({
            "power": {"plan": "turbo", "fastStartup": "yes"},
            "boot": {"targetSec": 5},
            "startup": {"disable": ["*X*"], "keep": ["*X*"]},
        })
        joined = " ".join(problems)
        self.assertIn("turbo", joined)
        self.assertIn("fastStartup", joined)
        self.assertIn("targetSec", joined)
        self.assertIn("both", joined)

    def test_profile_diff(self):
        base = {"power": {"plan": "balanced"}, "memory": {"alertAppMB": 2500}}
        merged = cfgmod.apply_profile(base, "gaming")
        self.assertEqual(merged["power"]["plan"], "high-performance")
        self.assertEqual(base["power"]["plan"], "balanced")  # base untouched
        diff = cfgmod.diff_config(base, merged)
        self.assertTrue(any("power.plan" in d for d in diff))


class TestRedact(unittest.TestCase):
    def test_paths_and_names(self):
        out = redact_text(
            r"C:\Users\demo\AppData\Local\ChatApp\app.exe on DEMO-PC, "
            r"mail demo@example.com, \\DEMO-PC\share",
            usernames=["demo"], computer_names=["DEMO-PC"])
        self.assertNotIn("demo", out.lower().replace("<user>", ""))
        self.assertIn(r"C:\Users\<user>", out)
        self.assertIn("<email>", out)

    def test_deep_redact_keeps_numbers(self):
        out = redact_obj({"a": [r"C:\Users\bob\x", 42, {"b": "bob"}]},
                         usernames=["bob"])
        self.assertEqual(out["a"][1], 42)
        self.assertNotIn("bob", json.dumps(out))


class TestMemorySlope(unittest.TestCase):
    def test_theil_sen(self):
        self.assertAlmostEqual(theil_sen_slope([0, 1, 2, 3], [0, 10, 20, 30]), 10)
        # One outlier barely moves it.
        self.assertLess(theil_sen_slope([0, 1, 2, 3, 4], [0, 10, 20, 30, 900]), 30)


if __name__ == "__main__":
    unittest.main()
