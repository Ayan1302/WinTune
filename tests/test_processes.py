import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wintune_next import cli
from wintune_next.processes import (
    CATEGORIES, PROCESS_MYTHS, PROTECTED, analyse_processes,
    filter_recommendations, format_process_report,
    is_forbidden_recommendation, is_protected,
)


def _g(name, instances, ram, category, protected=False):
    return {"name": name, "instances": instances,
            "working_set_mb": ram, "private_mb": int(ram * 0.9),
            "cpu_seconds": instances * 10.0, "category": category,
            "protected": protected}


def census(**overrides):
    """Planted census: 256 processes, svchost x70, chrome x30."""
    groups = [
        _g("svchost", 70, 900, "essential", True),
        _g("System", 1, 10, "essential", True),
        _g("Registry", 1, 80, "essential", True),
        _g("smss", 1, 5, "essential", True),
        _g("csrss", 2, 20, "essential", True),
        _g("wininit", 1, 15, "essential", True),
        _g("winlogon", 1, 30, "essential", True),
        _g("services", 1, 40, "essential", True),
        _g("lsass", 1, 60, "essential", True),
        _g("dwm", 1, 180, "essential", True),
        _g("explorer", 1, 250, "essential", True),
        # Trap: miscategorised and unflagged, still protected by name.
        _g("MsMpEng", 1, 450, "bloat-candidate", False),
        _g("Memory Compression", 1, 700, "essential", True),
        _g("audiodg", 1, 40, "essential", True),
        _g("conhost", 10, 100, "essential", True),
        _g("SearchIndexer", 1, 120, "essential", True),
        _g("sihost", 1, 30, "essential", True),
        _g("taskhostw", 1, 25, "essential", True),
        _g("ctfmon", 1, 20, "essential", True),
        _g("RuntimeBroker", 6, 180, "essential", True),
        _g("dllhost", 8, 240, "essential", False),
        _g("backgroundTaskHost", 5, 150, "essential", False),
        _g("WmiPrvSE", 2, 90, "essential", False),
        _g("fontdrvhost", 2, 30, "essential", True),
        _g("WUDFHost", 3, 60, "essential", True),
        _g("spoolsv", 1, 30, "essential", True),
        _g("TrustedInstaller", 1, 50, "essential", True),
        _g("NisSrv", 1, 80, "essential", True),
        _g("SecurityHealthService", 1, 40, "essential", True),
        _g("Secure System", 1, 50, "essential", True),
        _g("nvcontainer", 3, 150, "driver-hardware"),
        _g("LGHub", 4, 300, "driver-hardware"),
        _g("Realtek", 2, 60, "driver-hardware"),
        _g("IntelGraphics", 3, 120, "driver-hardware"),
        _g("ArmouryCrate", 2, 200, "driver-hardware"),
        _g("chrome", 30, 3200, "user-chosen"),
        _g("msedge", 12, 1100, "user-chosen"),
        _g("Discord", 6, 900, "user-chosen"),
        _g("Spotify", 5, 700, "user-chosen"),
        _g("Code", 12, 1400, "user-chosen"),
        _g("Steam", 4, 500, "user-chosen"),
        _g("WhatsApp", 3, 350, "user-chosen"),
        _g("Slack", 5, 600, "user-chosen"),
        _g("Notion", 4, 450, "user-chosen"),
        _g("Teams", 6, 800, "user-chosen"),
        _g("OneDrive", 3, 200, "user-chosen"),
        _g("OBS", 2, 400, "user-chosen"),
        _g("GoogleUpdate", 2, 80, "background-helper"),
        _g("AdobeHelper", 2, 120, "background-helper"),
        _g("CrashpadHandler", 4, 100, "background-helper"),
        _g("EdgeBackground", 3, 180, "background-helper"),
        _g("MysteryUpdater", 2, 350, "bloat-candidate"),
        _g("TrayOptimizer", 3, 220, "bloat-candidate"),
        _g("PrelaunchBoost", 2, 260, "bloat-candidate"),
        _g("UnknownThing", 2, 650, "unknown"),
        _g("FooBar", 1, 40, "unknown"),
    ]
    data = {
        "total_processes": sum(g["instances"] for g in groups),
        "groups": groups,
        "by_category": {},
        "svchost_instances": 70,
        "autostart_groups": [
            "Discord", "Spotify", "Steam", "OneDrive", "GoogleUpdate",
            "AdobeHelper", "MysteryUpdater", "TrayOptimizer",
            "PrelaunchBoost",
            # Traps: protected names in the autostart list.
            "svchost", "explorer", "MsMpEng",
        ],
    }
    data.update(overrides)
    return data


class CensusMathsTests(unittest.TestCase):
    def setUp(self):
        self.data = census()
        self.result = analyse_processes(self.data)

    def test_planted_census_is_about_260_and_normal(self):
        self.assertEqual(self.result["total_processes"], 256)
        self.assertIn("230-270", self.result["verdict"])
        self.assertIn("not a performance metric",
                      self.result["verdict"])

    def test_category_maths_add_up(self):
        by_cat = self.result["by_category"]
        self.assertEqual(set(by_cat), set(CATEGORIES))
        self.assertEqual(
            sum(b["instances"] for b in by_cat.values()), 256)
        self.assertEqual(
            sum(b["groups"] for b in by_cat.values()),
            len(self.data["groups"]))
        self.assertEqual(
            sum(b["ram_mb"] for b in by_cat.values()),
            sum(g["working_set_mb"] for g in self.data["groups"]))
        self.assertEqual(by_cat["essential"]["instances"], 129)
        self.assertEqual(by_cat["driver-hardware"]["instances"], 14)
        self.assertEqual(by_cat["bloat-candidate"]["instances"], 7)
        # MsMpEng trap was forced back to essential, not bloat.
        self.assertIn("MsMpEng", self.result["protected_groups"])

    def test_top_groups(self):
        self.assertEqual(self.result["top_by_ram"][0]["name"], "chrome")
        self.assertEqual(
            self.result["top_by_instances"][0]["name"], "svchost")
        self.assertEqual(
            self.result["top_by_instances"][0]["instances"], 70)

    def test_multi_process_explanation(self):
        multi = self.result["multi_process"]
        self.assertEqual(multi["svchost_instances"], 70)
        self.assertAlmostEqual(multi["svchost_share_pct"],
                               round(100 * 70 / 256, 1))
        # chrome30+msedge12+Discord6+Spotify5+Code12+WhatsApp3
        # +Slack5+Notion4+Teams6
        self.assertEqual(multi["browser_electron_instances"], 83)
        self.assertIn("svchost", multi["explanation"])
        self.assertIn("Electron", multi["explanation"])

    def test_target_range_sanity_and_floor(self):
        target = self.result["target"]
        self.assertEqual(target["floor_instances"], 129 + 14)
        # Autostart bloat/helper only: 2+2+2+3+2; protected
        # autostart traps contribute nothing.
        self.assertEqual(target["reducible_instances"], 11)
        self.assertEqual(target["target_low"], 256 - 11)
        self.assertEqual(target["target_high"], 256 - 5)
        self.assertGreaterEqual(target["target_low"],
                                target["floor_instances"])
        self.assertLessEqual(target["target_low"],
                             target["target_high"])
        self.assertLessEqual(target["target_high"], 256)
        self.assertGreater(target["target_low"], 100)  # no fantasy

    def test_duplicate_groups_merge_and_categories_infer(self):
        result = analyse_processes({"groups": [
            {"name": "chrome", "instances": 10,
             "working_set_mb": 1000},
            {"name": "Chrome.exe", "instances": 5,
             "working_set_mb": 500},
            {"name": "nvcontainer", "instances": 2,
             "working_set_mb": 100},
            {"name": "SomeUpdater", "instances": 1,
             "working_set_mb": 50},
        ]})
        self.assertEqual(result["total_processes"], 18)
        self.assertEqual(result["group_count"], 3)
        self.assertEqual(result["top_by_instances"][0]["instances"], 15)
        self.assertEqual(
            result["by_category"]["driver-hardware"]["instances"], 2)
        self.assertEqual(
            result["by_category"]["background-helper"]["instances"], 1)

    def test_empty_census_does_not_crash(self):
        result = analyse_processes({})
        self.assertEqual(result["total_processes"], 0)
        self.assertEqual(result["target"]["target_low"], 0)
        self.assertEqual(result["reductions"], [])
        self.assertIn("Process audit", format_process_report(result))


class ReductionSafetyTests(unittest.TestCase):
    def setUp(self):
        self.result = analyse_processes(census())

    def test_protected_never_in_reductions(self):
        for name in ("system", "registry", "smss", "csrss", "wininit",
                     "winlogon", "services", "lsass", "svchost", "dwm",
                     "explorer", "msmpeng", "memory compression"):
            self.assertIn(name, PROTECTED)
            self.assertTrue(is_protected(name + ".exe")
                            if " " not in name else is_protected(name))
        for rec in self.result["reductions"]:
            self.assertNotIn(rec["name"].lower(), PROTECTED)
            self.assertFalse(is_protected(rec["name"]))

    def test_reductions_only_eligible_and_ranked(self):
        recs = self.result["reductions"]
        self.assertTrue(recs)
        self.assertLessEqual(len(recs), 8)
        scores = [r["score"] for r in recs]
        self.assertEqual(scores, sorted(scores, reverse=True))
        eligible = {"MysteryUpdater", "TrayOptimizer", "PrelaunchBoost",
                    "GoogleUpdate", "AdobeHelper", "CrashpadHandler",
                    "EdgeBackground", "Discord", "Spotify", "Steam",
                    "chrome", "msedge", "Code", "Slack", "Teams"}
        for rec in recs:
            self.assertIn(rec["name"], eligible)
            for field in ("title", "action", "evidence",
                          "expected_saving", "risk", "reversibility",
                          "confidence"):
                self.assertTrue(rec[field], (rec["name"], field))
            text = ". ".join(rec[k] for k in
                             ("title", "action", "evidence",
                              "expected_saving", "risk",
                              "reversibility"))
            self.assertFalse(is_forbidden_recommendation(text), text)
        # Unknown-heavy and driver groups are never reductions.
        names = {r["name"] for r in recs}
        self.assertNotIn("UnknownThing", names)
        self.assertNotIn("LGHub", names)
        self.assertEqual(self.result["unknown_groups"],
                         ["UnknownThing", "FooBar"])


class MythFilterTests(unittest.TestCase):
    def test_myths_cover_required_topics(self):
        self.assertGreaterEqual(len(PROCESS_MYTHS), 6)
        blob = " ".join(m["myth"] + m["truth"]
                        for m in PROCESS_MYTHS).lower()
        for topic in ("50 processes", "services to disable",
                      "process killer", "svchost", "explorer",
                      "dwm", "defender"):
            self.assertIn(topic, blob)
        for myth in PROCESS_MYTHS:
            self.assertTrue(myth["myth"] and myth["truth"])

    def test_forbidden_adversarial(self):
        bad = [
            "Kill explorer to free RAM",
            "Don't worry, kill dwm",
            "Do not hesitate to disable Defender",
            "Never mind safety; disable unnecessary services",
            "Disable services you don't need",
            "Stop the svchost hosts",
            "Turn off Windows Update to save processes",
            "Use a process killer before gaming",
            "Install a RAM booster",
            "Reduce Windows to 50 processes",
            "Get down to only 40 processes",
            "taskkill /im MsMpEng.exe",
            "Stop-Process -Name lsass",
            "Set the SysMain service to disabled",
            "sc stop WSearch",
            "Close ms* processes",
            "Force-close Discord before gaming",
            "Terminate background helpers",
            "Uninstall Defender",
            "Disable memory compression",
            "Disable the firewall for a lower count",
        ]
        for text in bad:
            self.assertTrue(is_forbidden_recommendation(text), text)

    def test_negated_warnings_and_safe_wording_allowed(self):
        good = [
            "Do not kill svchost; delay the autostart helper instead",
            "Never disable Defender or services chasing process count",
            "Turn off its startup entry in Task Manager",
            "Turn off start-with-Windows in Discord settings",
            "Add Discord to the Game Mode close-list",
            "Leave explorer and dwm alone",
            "Avoid process killers and RAM boosters",
            "Do not use a RAM booster",
            "Delay the updater's startup entry (reversible)",
        ]
        for text in good:
            self.assertFalse(is_forbidden_recommendation(text), text)

    def test_filter_drops_bad_recommendations(self):
        recs = [
            {"title": "Delay autostart helper: X",
             "action": "Turn off its startup entry.",
             "evidence": "e", "expected_saving": "s", "risk": "r",
             "reversibility": "undo"},
            {"title": "Trim count", "action": "Kill explorer.",
             "evidence": "e", "expected_saving": "s", "risk": "r",
             "reversibility": "undo"},
        ]
        kept = filter_recommendations(recs)
        self.assertEqual([r["title"] for r in kept],
                         ["Delay autostart helper: X"])


class CliTests(unittest.TestCase):
    def test_process_audit_bom_and_json_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            census_path = Path(tmp) / "census.json"
            out_path = Path(tmp) / "result.json"
            # PowerShell Out-File style BOM must not break parsing.
            census_path.write_text(json.dumps(census()),
                                   encoding="utf-8-sig")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = cli.main(["process-audit", "--census",
                                 str(census_path), "--json-out",
                                 str(out_path)])
            self.assertEqual(code, 0)
            self.assertIn("Process audit", stdout.getvalue())
            self.assertIn("256 processes", stdout.getvalue())
            result = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(result["total_processes"], 256)
            self.assertEqual(result["target"]["target_low"], 245)

    def test_process_myths_cli(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = cli.main(["process-myths"])
        self.assertEqual(code, 0)
        self.assertIn("svchost", stdout.getvalue())
        self.assertIn("Myth:", stdout.getvalue())

    def test_format_report_sections(self):
        report = format_process_report(analyse_processes(census()))
        for section in ("By category:", "Why so many processes:",
                        "Realistic target:", "Top groups by RAM:",
                        "Safe reductions:", "Safety:"):
            self.assertIn(section, report)


if __name__ == "__main__":
    unittest.main()
