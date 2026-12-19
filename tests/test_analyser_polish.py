"""v1.1.3 analyser polish regressions, from a real laptop run.

Five noise/inconsistency bugs: category disagreement between
analysers, startup "0 MB" dishonesty, runtime-redistributable
candidate spam + huge games as candidates, zero-impact recycle-bin
recommendation + wrong cache evidence, and the "244-244" target.
Plus: README SVG assets must be valid self-contained XML.
"""
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

from wintune_next.categories import categorise
from wintune_next.idle import audit_idle
from wintune_next.memory_audit import analyse_memory, format_memory_report
from wintune_next.processes import analyse_processes, format_process_report
from wintune_next.storage import (analyse_storage, format_storage_report,
                                  is_runtime_app)

TODAY = date(2026, 12, 19)
ROOT = Path(__file__).resolve().parent.parent


class TestSharedCategories(unittest.TestCase):
    def test_real_run_names_agree_everywhere(self):
        expected = {
            "brave": "user-chosen",
            "NVIDIA Overlay": "driver-hardware",
            "powershell": "user-chosen",
            "RuntimeBroker": "essential",
            "Medal": "user-chosen",
        }
        for name, category in expected.items():
            self.assertEqual(categorise(name), category, name)
        # Memory, idle and census must all report the same category.
        memory = analyse_memory({
            "total_mb": 16384, "available_mb": 4000,
            "processes": [{"name": n, "copies": 1,
                           "working_set_mb": 600}
                          for n in expected]})
        self.assertEqual(
            {p["name"]: p["category"] for p in memory["top_processes"]},
            expected)
        idle = audit_idle([{"name": n, "ram_mb": 600, "cpu_pct": 0.1}
                           for n in expected])
        self.assertEqual(
            {f["name"]: f["category"] for f in idle["findings"]},
            expected)
        census = analyse_processes({
            "total_processes": len(expected),
            "groups": [{"name": n, "instances": 1,
                        "working_set_mb": 600} for n in expected]})
        self.assertEqual(
            {g["name"]: g["category"] for g in census["top_by_ram"]},
            expected)

    def test_brave_never_unknown_recommendation(self):
        result = analyse_memory({
            "total_mb": 16384, "available_mb": 4000,
            "processes": [{"name": "brave", "copies": 16,
                           "working_set_mb": 1971}]})
        titles = " ".join(r["title"] for r in result["recommendations"])
        self.assertNotIn("Identify heavy unknown", titles)
        self.assertIn("browser", titles.lower())


class TestStartupHonesty(unittest.TestCase):
    def test_not_running_is_not_zero_mb(self):
        result = analyse_memory({
            "total_mb": 16384, "available_mb": 8000,
            "processes": [{"name": "Discord", "copies": 5,
                           "working_set_mb": 600}],
            "startup": [
                {"name": "Discord",
                 "command": r'"C:\x\Update.exe" --processStart Discord.exe',
                 "ram_mb": None},
                {"name": "Steam", "command": r'"C:\Steam\steam.exe"',
                 "ram_mb": None},
                {"name": "OneDrive", "command": "", "ram_mb": 0},
            ]})
        by_name = {s["name"]: s for s in result["startup"]}
        self.assertEqual(by_name["Discord"]["ram_mb"], 600)
        self.assertTrue(by_name["Discord"]["running"])
        for name in ("Steam", "OneDrive"):
            self.assertIsNone(by_name[name]["ram_mb"])
            self.assertFalse(by_name[name]["running"])
            self.assertEqual(by_name[name]["status"],
                             "not currently running")
        text = format_memory_report(result)
        self.assertIn("Steam: not currently running", text)
        self.assertNotIn("Steam: 0 MB", text)


class TestStorageCandidates(unittest.TestCase):
    def _scan(self):
        apps = [{"name": "Microsoft Visual C++ 2015-2022 "
                         f"Redistributable (x64) - 14.{i}",
                 "size_mb": 25, "install_date": "2020-01-01"}
                for i in range(12)]
        apps += [
            {"name": "Microsoft .NET Runtime 8.0", "size_mb": 90,
             "install_date": "2021-01-01"},
            {"name": "Microsoft Edge WebView2 Runtime",
             "size_mb": 500, "install_date": "2021-01-01"},
            {"name": "Steam", "size_mb": 77619,
             "install_date": "2025-01-01"},
            {"name": "VALORANT", "size_mb": 33923,
             "install_date": "2025-06-01"},
            {"name": "OldTool", "size_mb": 300,
             "install_date": "2022-01-01"},
        ]
        return {"apps": apps, "recycle_bin_mb": 1.2,
                "caches": [{"name": "Chrome cache", "size_mb": 0},
                           {"name": "Brave Code Cache",
                            "size_mb": 651},
                           {"name": "Edge cache", "size_mb": 900}]}

    def test_runtimes_never_flagged(self):
        self.assertTrue(is_runtime_app(
            "Microsoft Visual C++ 2013 Redistributable (x86)"))
        self.assertTrue(is_runtime_app("Microsoft .NET Runtime 6.0"))
        result = analyse_storage(self._scan(), today=TODAY)
        names = [a["name"] for a in result["app_candidates"]]
        self.assertEqual(names, ["OldTool"])
        self.assertEqual(result["runtime_apps_kept"], 14)

    def test_huge_games_are_largest_not_candidates(self):
        result = analyse_storage(self._scan(), today=TODAY)
        self.assertEqual(
            [a["name"] for a in result["largest_apps"][:2]],
            ["Steam", "VALORANT"])
        text = format_storage_report(result)
        self.assertIn("Largest apps (context, not a removal list",
                      text)

    def test_zero_impact_recycle_bin_suppressed(self):
        result = analyse_storage(self._scan(), today=TODAY)
        titles = " ".join(r["title"]
                          for r in result["recommendations"])
        self.assertNotIn("recycle bin", titles.lower())

    def test_cache_evidence_names_actual_largest(self):
        result = analyse_storage(self._scan(), today=TODAY)
        cache_rec = [r for r in result["recommendations"]
                     if "cache" in r["title"].lower()][0]
        self.assertIn("Edge cache", cache_rec["evidence"])
        self.assertIn("Brave Code Cache", cache_rec["evidence"])
        self.assertNotIn("Chrome", cache_rec["evidence"])


class TestProcessTarget(unittest.TestCase):
    def test_zero_reducible_reads_sensibly(self):
        groups = [{"name": "svchost", "instances": 80,
                   "working_set_mb": 800, "category": "essential"},
                  {"name": "brave", "instances": 16,
                   "working_set_mb": 1900, "category": "user-chosen"}]
        result = analyse_processes(
            {"total_processes": 244, "groups": groups})
        # Pad to 244 via essential instances for realism of wording.
        self.assertIn("already at the realistic target",
                      result["verdict"])
        self.assertNotIn("244-244", result["verdict"])
        text = format_process_report(result)
        self.assertIn("already there -- nothing safe to trim", text)
        self.assertNotIn("244-244", text)


class TestReadmeSvgAssets(unittest.TestCase):
    def test_svgs_valid_self_contained(self):
        assets = sorted((ROOT / "docs" / "assets").glob("*.svg"))
        self.assertGreaterEqual(len(assets), 3)
        for path in assets:
            text = path.read_text(encoding="utf-8")
            root = ET.fromstring(text)  # raises if invalid XML
            self.assertTrue(root.tag.endswith("svg"), path.name)
            self.assertIn("viewBox", root.attrib, path.name)
            self.assertNotIn("http://", text.replace(
                "http://www.w3.org/2000/svg", ""), path.name)
            self.assertNotIn("https://", text, path.name)
            self.assertNotIn("<image", text, path.name)
            self.assertNotIn("@font-face", text, path.name)

    def test_readme_embeds_assets_with_alt_text(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for name in ("banner.svg", "loop.svg", "grades.svg"):
            self.assertIn(f"docs/assets/{name}", readme)
        self.assertIn("![WinTune", readme)


if __name__ == "__main__":
    unittest.main()
