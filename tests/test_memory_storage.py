import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wintune_next import cli
from wintune_next.memory_audit import (
    MEMORY_MYTHS, analyse_memory, filter_recommendations,
    format_memory_report,
)
from wintune_next.memory_audit import (
    is_forbidden_recommendation as memory_forbidden,
)
from wintune_next.storage import (
    STORAGE_MYTHS, analyse_storage, format_storage_report,
    is_system_path, organisation_plan, quarantine_plan,
)
from wintune_next.storage import (
    is_forbidden_recommendation as storage_forbidden,
)

TODAY = date(2026, 12, 19)


def memory_audit(**overrides):
    audit = {
        "total_mb": 16384, "available_mb": 1200,
        "commit_used_mb": 21000, "commit_limit_mb": 24000,
        "pagefile": {"allocated_mb": 4096, "system_managed": False},
        "memory_compression": {"enabled": True, "size_mb": 800},
        "processes": [
            {"name": "MsMpEng", "copies": 1, "working_set_mb": 450,
             "private_mb": 400, "publisher": "Microsoft"},
            {"name": "chrome", "copies": 42, "working_set_mb": 5200,
             "private_mb": 4800},
            {"name": "Discord", "copies": 5, "working_set_mb": 900,
             "private_mb": 800},
            {"name": "MysteryUpdater", "copies": 2,
             "working_set_mb": 350, "private_mb": 300},
            {"name": "BigUnknown", "copies": 1, "working_set_mb": 700,
             "private_mb": 650},
        ],
        "startup": [
            {"name": "Discord", "command": "discord.exe", "ram_mb": 600},
            {"name": "TinyTray", "command": "tiny.exe", "ram_mb": 30},
        ],
    }
    audit.update(overrides)
    return audit


def storage_scan(**overrides):
    scan = {
        "drives": [{"name": "C:", "free_gb": 18, "total_gb": 476},
                   {"name": "D:", "free_gb": 400, "total_gb": 931}],
        "folders": [{"path": "C:\\Users\\a\\Downloads",
                     "size_gb": 60, "files": 900},
                    {"path": "C:\\Users\\a\\Videos",
                     "size_gb": 120, "files": 40}],
        "old_installers": [
            {"path": "C:\\Users\\a\\Downloads\\setup.exe",
             "size_mb": 1024, "age_days": 400},
            {"path": "C:\\Users\\a\\Downloads\\old.msi",
             "size_mb": 512, "age_days": 300},
        ],
        "duplicates": [
            {"hash": "abc", "size_mb": 500,
             "paths": ["C:\\a\\movie.mkv", "D:\\b\\movie.mkv",
                       "D:\\c\\movie.mkv"]},
            {"hash": "def", "size_mb": 100,
             "paths": ["C:\\a\\only-one.bin"]},
        ],
        "caches": [{"name": "Browser cache", "path": "C:\\cache",
                    "size_mb": 2048}],
        "recycle_bin_mb": 1024,
        "large_files": [
            {"path": "C:\\Users\\a\\Videos\\trip.mp4",
             "size_mb": 4096, "age_days": 800},
            {"path": "C:\\Users\\a\\Videos\\recent.mp4",
             "size_mb": 4096, "age_days": 10},
        ],
        "apps": [
            {"name": "Huge Game", "publisher": "Studio",
             "size_mb": 60000, "install_date": "2025-06-01"},
            {"name": "OldTool 1.2", "publisher": "Acme",
             "size_mb": 300, "install_date": "2022-01-15"},
            {"name": "OldTool 2.0", "publisher": "Acme",
             "size_mb": 350, "install_date": "2026-11-01"},
            {"name": "Fresh Small", "publisher": "Acme",
             "size_mb": 50, "install_date": "2026-12-01"},
        ],
    }
    scan.update(overrides)
    return scan


class TestMemoryPressure(unittest.TestCase):
    def test_critical_from_available_and_commit(self):
        result = analyse_memory(memory_audit())
        # 1200/16384 = 7.3% available; commit 87.5%.
        self.assertEqual(result["pressure"]["level"], "critical")
        self.assertAlmostEqual(
            result["pressure"]["available_ratio_pct"], 7.3, places=1)
        self.assertAlmostEqual(
            result["pressure"]["commit_ratio_pct"], 87.5, places=1)

    def test_tight_moderate_comfortable_unknown(self):
        tight = analyse_memory(memory_audit(
            available_mb=2600, commit_used_mb=12000))
        self.assertEqual(tight["pressure"]["level"], "tight")
        moderate = analyse_memory(memory_audit(
            available_mb=4500, commit_used_mb=12000))
        self.assertEqual(moderate["pressure"]["level"], "moderate")
        comfy = analyse_memory(memory_audit(
            available_mb=9000, commit_used_mb=9000))
        self.assertEqual(comfy["pressure"]["level"], "comfortable")
        unknown = analyse_memory({})
        self.assertEqual(unknown["pressure"]["level"], "unknown")

    def test_commit_alone_can_make_critical(self):
        result = analyse_memory(memory_audit(
            total_mb=32768, available_mb=16000,
            commit_used_mb=60000, commit_limit_mb=62000))
        self.assertEqual(result["pressure"]["level"], "critical")

    def test_category_totals_reuse_idle_categorise(self):
        result = analyse_memory(memory_audit())
        cats = result["by_category"]
        self.assertEqual(cats["essential"]["working_set_mb"], 450)
        self.assertEqual(result["essential_floor_mb"], 450)
        self.assertEqual(cats["user-chosen"]["working_set_mb"], 6100)
        self.assertEqual(cats["background-helper"]["working_set_mb"], 350)
        self.assertEqual(cats["unknown"]["working_set_mb"], 700)
        self.assertEqual(result["top_processes"][0]["name"], "chrome")

    def test_recommendations_shape_and_content(self):
        result = analyse_memory(memory_audit())
        titles = " ".join(r["title"] for r in result["recommendations"])
        self.assertIn("Delay heavy autostart: Discord", titles)
        self.assertIn("browser", titles.lower())
        self.assertIn("pagefile", titles.lower())
        self.assertIn("Essential Windows floor", titles)
        for r in result["recommendations"]:
            for key in ("title", "evidence", "impact", "risk",
                        "reversibility", "confidence"):
                self.assertTrue(r[key], (r["title"], key))
            self.assertFalse(memory_forbidden(
                r["title"] + ". " + r.get("action", "")), r["title"])
        scores = [r["score"] for r in result["recommendations"]]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_pagefile_rec_only_when_not_system_managed(self):
        managed = analyse_memory(memory_audit(
            pagefile={"allocated_mb": 8192, "system_managed": True}))
        self.assertNotIn("pagefile", " ".join(
            r["title"].lower() for r in managed["recommendations"]))

    def test_report_renders(self):
        text = format_memory_report(analyse_memory(memory_audit()))
        self.assertIn("Memory audit", text)
        self.assertIn("Essential Windows floor", text)
        self.assertIn("chrome", text)


class TestRamUpgradeHonesty(unittest.TestCase):
    def _titles(self, **overrides):
        return " ".join(r["title"] for r in
                        analyse_memory(memory_audit(**overrides))
                        ["recommendations"])

    def test_16gb_under_pressure_gets_upgrade_honesty(self):
        self.assertIn("more RAM", self._titles())  # critical, 16 GB

    def test_16gb_comfortable_gets_no_upgrade_push(self):
        titles = self._titles(available_mb=9000, commit_used_mb=9000)
        self.assertNotIn("more RAM", titles)

    def test_32gb_under_pressure_gets_no_upgrade_push(self):
        titles = self._titles(total_mb=32768)
        self.assertNotIn("more RAM", titles)

    def test_8gb_tight_gets_upgrade_honesty(self):
        titles = self._titles(total_mb=8192, available_mb=1200,
                              commit_used_mb=10000,
                              commit_limit_mb=16000)
        self.assertIn("more RAM", titles)


class TestMemoryMythFilter(unittest.TestCase):
    def test_forbidden_suggestions_rejected(self):
        for text in [
            "Disable Defender to free RAM",
            "Turn off the firewall while gaming",
            "Disable Windows Update",
            "Stop the SysMain service",
            "Disable services you don't need",
            "Disable the pagefile to force RAM use",
            "Set the pagefile to 0",
            "Install a RAM cleaner",
            "Use a memory booster app",
            "Empty the standby list before gaming",
            "Run EmptyStandbyList on a schedule",
            "Set DisablePagingExecutive to 1",
            "Apply registry memory tweaks",
            "Don't worry, disable Defender",
            "Why not disable the pagefile?",
            "Do not hesitate to disable Defender",
        ]:
            self.assertTrue(memory_forbidden(text), text)

    def test_negated_warnings_allowed(self):
        for text in [
            "Do not disable Defender chasing RAM.",
            "Never disable the pagefile; leave it system-managed.",
            "Avoid RAM cleaners; they page out working sets.",
            "Delay the autostart entry. Do not disable services.",
        ]:
            self.assertFalse(memory_forbidden(text), text)

    def test_filter_drops_adversarial_recommendations(self):
        recs = [
            {"title": "Disable Defender", "action": "frees 450 MB",
             "evidence": "x", "impact": "x", "risk": "x",
             "reversibility": "x", "confidence": "high"},
            {"title": "Delay autostart", "action": "delay it",
             "evidence": "x", "impact": "x", "risk": "x",
             "reversibility": "x", "confidence": "high"},
        ]
        kept = filter_recommendations(recs)
        self.assertEqual([r["title"] for r in kept], ["Delay autostart"])

    def test_myths_cover_the_classics(self):
        text = " ".join(m["myth"] + m["truth"]
                        for m in MEMORY_MYTHS).lower()
        for needle in ("cleaner", "standby", "pagefile", "registry",
                       "free ram", "sysmain"):
            self.assertIn(needle, text)


class TestStorageReclaimMaths(unittest.TestCase):
    def test_reclaim_per_category_and_total(self):
        result = analyse_storage(storage_scan(), today=TODAY)
        mb = result["reclaimable_mb"]
        self.assertEqual(mb["old_installers"], 1536)
        # Duplicates: 500 MB x (3-1) keep-one + 100 x (1-1) = 1000.
        self.assertEqual(mb["duplicates_keep_one"], 1000)
        self.assertEqual(mb["caches"], 2048)
        self.assertEqual(mb["recycle_bin"], 1024)
        # Only the 800-day file counts as large-old, not the recent one.
        self.assertEqual(mb["large_old_files"], 4096)
        self.assertEqual(result["total_reclaimable_mb"],
                         1536 + 1000 + 2048 + 1024 + 4096)
        self.assertAlmostEqual(result["total_reclaimable_gb"],
                               result["total_reclaimable_mb"] / 1024,
                               places=2)
        self.assertEqual(result["reclaimable_gb"]["caches"], 2.0)

    def test_drive_pressure_worst_drive_wins(self):
        result = analyse_storage(storage_scan(), today=TODAY)
        # C: 18/476 = 3.8% free -> critical, despite roomy D:.
        self.assertEqual(result["drive_pressure"], "critical")
        comfy = analyse_storage(storage_scan(drives=[
            {"name": "C:", "free_gb": 200, "total_gb": 476}]),
            today=TODAY)
        self.assertEqual(comfy["drive_pressure"], "comfortable")

    def test_recommendations_safe_and_shaped(self):
        result = analyse_storage(storage_scan(), today=TODAY)
        titles = " ".join(r["title"] for r in result["recommendations"])
        self.assertIn("Quarantine old installers", titles)
        self.assertIn("keep one copy", titles)
        for r in result["recommendations"]:
            for key in ("title", "evidence", "impact", "risk",
                        "reversibility", "confidence"):
                self.assertTrue(r[key], (r["title"], key))
            self.assertFalse(storage_forbidden(
                r["title"] + ". " + r.get("action", "")), r["title"])

    def test_empty_scan_is_calm(self):
        result = analyse_storage({}, today=TODAY)
        self.assertEqual(result["total_reclaimable_mb"], 0)
        self.assertEqual(result["drive_pressure"], "unknown")
        self.assertIn("No storage action",
                      result["recommendations"][0]["title"])

    def test_report_renders(self):
        text = format_storage_report(
            analyse_storage(storage_scan(), today=TODAY))
        self.assertIn("Storage analysis", text)
        self.assertIn("duplicates_keep_one", text)
        self.assertIn("Huge Game", text)


class TestAppFlagging(unittest.TestCase):
    def test_huge_old_and_duplicate_versions_flagged(self):
        result = analyse_storage(storage_scan(), today=TODAY)
        by_name = {a["name"]: a for a in result["app_candidates"]}
        # Huge-but-current is context (largest_apps), not a candidate.
        self.assertNotIn("Huge Game", by_name)
        self.assertEqual(result["largest_apps"][0]["name"], "Huge Game")
        self.assertTrue(any("years ago" in r
                            for r in by_name["OldTool 1.2"]["reasons"]))
        # Only the older sibling is flagged; newest stays context.
        self.assertNotIn("OldTool 2.0", by_name)
        self.assertTrue(any("versions of the same app" in r
                            for r in by_name["OldTool 1.2"]["reasons"]))
        self.assertNotIn("Fresh Small", by_name)

    def test_candidates_are_human_decisions_with_review_commands(self):
        result = analyse_storage(storage_scan(), today=TODAY)
        for app in result["app_candidates"]:
            self.assertIn("last-used", app["note"])
            self.assertIn("winget list", app["review_command"])
            self.assertIn("winget uninstall",
                          app["uninstall_command_for_review"])


class TestOrganisationPlan(unittest.TestCase):
    def test_plan_shape_categories_and_year(self):
        plan = organisation_plan(storage_scan(), today=TODAY)
        for move in plan:
            for key in ("action", "from", "to", "reason", "size_mb"):
                self.assertIn(key, move)
            self.assertTrue(move["reversible"])
        installer = [m for m in plan if m["action"] == "quarantine"]
        self.assertEqual(len(installer), 2)
        self.assertTrue(all("Quarantine" in m["to"] for m in installer))
        trip = [m for m in plan if m["from"].endswith("trip.mp4")][0]
        # 800 days before 2026-12-19 is in 2024.
        self.assertIn("Videos\\2024\\trip.mp4", trip["to"])

    def test_unique_destinations_with_collision_suffix(self):
        scan = storage_scan(
            old_installers=[
                {"path": "C:\\a\\setup.exe", "size_mb": 10,
                 "age_days": 500},
                {"path": "D:\\b\\setup.exe", "size_mb": 10,
                 "age_days": 500},
                {"path": "E:\\c\\setup.exe", "size_mb": 10,
                 "age_days": 500},
            ],
            large_files=[
                {"path": "C:\\x\\setup.exe", "size_mb": 900,
                 "age_days": 500},
            ])
        plan = organisation_plan(scan, today=TODAY)
        dests = [m["to"].lower() for m in plan]
        self.assertEqual(len(dests), len(set(dests)))
        self.assertTrue(any("setup (2).exe" in d for d in dests))
        self.assertTrue(any("setup (3).exe" in d for d in dests))

    def test_never_plans_system_paths(self):
        scan = storage_scan(
            old_installers=[
                {"path": "C:\\Windows\\System32\\evil.exe",
                 "size_mb": 10, "age_days": 900},
                {"path": "C:\\Program Files\\App\\setup.exe",
                 "size_mb": 10, "age_days": 900},
                {"path": "C:\\Users\\a\\Downloads\\ok.exe",
                 "size_mb": 10, "age_days": 900},
            ],
            large_files=[
                {"path": "C:\\Windows\\WinSxS\\big.bin",
                 "size_mb": 5000, "age_days": 900},
                {"path": "C:\\pagefile.sys", "size_mb": 8000,
                 "age_days": 900},
            ])
        plan = organisation_plan(scan, today=TODAY)
        self.assertEqual([m["from"] for m in plan],
                         ["C:\\Users\\a\\Downloads\\ok.exe"])
        self.assertTrue(is_system_path("C:\\Windows\\System32\\x.dll"))
        self.assertFalse(is_system_path(
            "C:\\Users\\a\\Downloads\\setup.exe"))

    def test_quarantine_plan_is_installers_only(self):
        plan = quarantine_plan(storage_scan())
        self.assertEqual(len(plan), 2)
        self.assertTrue(all(m["action"] == "quarantine" for m in plan))
        self.assertTrue(all(m["from"].endswith((".exe", ".msi"))
                            for m in plan))


class TestStorageMythFilter(unittest.TestCase):
    def test_forbidden_suggestions_rejected(self):
        for text in [
            "Run a registry cleaner weekly",
            "Install a PC cleaner app",
            "Delete the WinSxS folder contents",
            "Clean out System32 leftovers",
            "Defrag the SSD for speed",
            "Auto-delete duplicate files",
            "Disable Defender while cleaning",
            "Delete pagefile.sys to reclaim space",
            "Never mind safety, auto-delete duplicates",
        ]:
            self.assertTrue(storage_forbidden(text), text)

    def test_negated_warnings_allowed(self):
        for text in [
            "Never auto-delete duplicates; quarantine extras.",
            "Do not delete WinSxS contents chasing space.",
            "Avoid registry cleaners; use Storage Sense.",
        ]:
            self.assertFalse(storage_forbidden(text), text)

    def test_myths_cover_the_classics(self):
        text = " ".join(m["myth"] + m["truth"]
                        for m in STORAGE_MYTHS).lower()
        for needle in ("registry cleaner", "pc-cleaner", "winsxs",
                       "system32", "defragmenting an ssd",
                       "auto-delete"):
            self.assertIn(needle, text)


class TestCli(unittest.TestCase):
    def test_memory_and_storage_commands_with_bom_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            audit_path = tmp / "audit.json"
            # BOM, as PowerShell likes to write.
            audit_path.write_bytes(
                b"\xef\xbb\xbf" + json.dumps(memory_audit()).encode())
            scan_path = tmp / "scan.json"
            scan_path.write_bytes(
                b"\xef\xbb\xbf" + json.dumps(storage_scan()).encode())

            out = tmp / "mem.json"
            self.assertEqual(cli.main(
                ["memory-audit", "--audit", str(audit_path),
                 "--json-out", str(out)]), 0)
            self.assertEqual(json.loads(out.read_text())
                             ["pressure"]["level"], "critical")

            out = tmp / "storage.json"
            self.assertEqual(cli.main(
                ["storage-analyze", "--scan", str(scan_path),
                 "--json-out", str(out)]), 0)
            self.assertGreater(json.loads(out.read_text())
                               ["total_reclaimable_mb"], 0)

            plan_path = tmp / "plan.json"
            self.assertEqual(cli.main(
                ["storage-plan", "--scan", str(scan_path),
                 "--out", str(plan_path)]), 0)
            plan = json.loads(plan_path.read_text())
            self.assertTrue(plan["organisation_plan"])
            self.assertTrue(plan["quarantine_plan"])

            self.assertEqual(cli.main(["memory-myths"]), 0)
            self.assertEqual(cli.main(["storage-myths"]), 0)
            self.assertEqual(cli.main(
                ["memory-audit", "--audit", str(tmp / "nope.json")]), 2)


if __name__ == "__main__":
    unittest.main()
