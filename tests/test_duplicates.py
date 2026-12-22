"""Duplicate finder: keep-one logic, hash grouping, quarantine
plan reversibility, size floor, managed-folder refusal, myths and
static no-delete guards for the PowerShell side."""
import re
import unittest
from datetime import date
from pathlib import Path

from wintune_next.duplicates import (
    DUPLICATE_MYTHS, analyse_duplicates, choose_keep,
    copy_suffix_rank, duplicates_plan, format_duplicates_report,
    group_duplicate_files, is_managed_path)
from wintune_next.storage import is_forbidden_recommendation

ROOT = Path(__file__).resolve().parent.parent
MB = 1024 * 1024


def f(path, size_mb=100.0, digest="a"*64, age=100):
    return {"path": path, "size_mb": size_mb,
            "size_bytes": int(size_mb * MB), "hash": digest,
            "age_days": age}


class KeepChoiceTests(unittest.TestCase):
    def test_copy_suffix_rank(self):
        self.assertEqual(copy_suffix_rank(r"D:\Downloads\Photos.zip"), 0)
        self.assertEqual(
            copy_suffix_rank(r"D:\Downloads\Photos (1).zip"), 1)
        self.assertEqual(
            copy_suffix_rank(r"D:\Downloads\Photos (12).zip"), 1)
        self.assertEqual(
            copy_suffix_rank(r"D:\Downloads\Photos - Copy.zip"), 1)
        self.assertEqual(
            copy_suffix_rank(r"D:\Downloads\Copy of Photos.zip"), 0)

    def test_keep_prefers_no_copy_suffix(self):
        keep, reason = choose_keep([
            f(r"D:\Downloads\Photos (1).zip", age=500),
            f(r"D:\Downloads\Organised\Archives\2024\Photos.zip",
              age=10),
        ])
        self.assertTrue(keep["path"].endswith(r"\Photos.zip"))
        self.assertIn("(1)", reason)

    def test_keep_prefers_shortest_path_then_oldest(self):
        keep, _ = choose_keep([
            f(r"D:\Downloads\Organised\Archives\2024\Photos.zip"),
            f(r"D:\Downloads\Photos.zip"),
        ])
        self.assertEqual(keep["path"], r"D:\Downloads\Photos.zip")
        keep, reason = choose_keep([
            f(r"D:\Downloads\a\Photos.zip", age=10),
            f(r"D:\Downloads\b\Photos.zip", age=900),
        ])
        self.assertIn(r"\b\Photos.zip", keep["path"])
        self.assertIn("oldest", reason)


class GroupingTests(unittest.TestCase):
    def test_hash_grouping_requires_same_size_and_hash(self):
        result = group_duplicate_files([
            f(r"D:\Downloads\a.zip", digest="a"*64),
            f(r"D:\Downloads\a (1).zip", digest="a"*64),
            f(r"D:\Downloads\b.zip", digest="b"*64),
            f(r"D:\Downloads\c.zip", size_mb=200.0, digest="c"*64),
        ])
        self.assertEqual(len(result["groups"]), 1)
        self.assertEqual(len(result["groups"][0]["files"]), 2)

    def test_small_files_skipped_by_default(self):
        result = group_duplicate_files([
            f(r"D:\Downloads\tiny.txt", size_mb=0.5),
            f(r"D:\Downloads\tiny (1).txt", size_mb=0.5),
        ])
        self.assertEqual(result["groups"], [])
        self.assertEqual(len(result["skipped"]), 2)
        self.assertIn("floor", result["skipped"][0]["reason"])

    def test_min_size_configurable(self):
        result = group_duplicate_files([
            f(r"D:\Downloads\tiny.txt", size_mb=0.5),
            f(r"D:\Downloads\tiny (1).txt", size_mb=0.5),
        ], min_size_mb=0.1)
        self.assertEqual(len(result["groups"]), 1)

    def test_unhashed_never_planned(self):
        result = group_duplicate_files([
            f(r"D:\Downloads\a.zip", digest=""),
            f(r"D:\Downloads\a (1).zip", digest=""),
        ])
        self.assertEqual(result["groups"], [])
        self.assertIn("unverified", result["skipped"][0]["reason"])

    def test_overlapping_roots_dedupe_same_path(self):
        result = group_duplicate_files([
            f(r"D:\Downloads\Organised\Archives\2024\Photos.zip"),
            f(r"D:\Downloads\Organised\Archives\2024\Photos.zip"),
        ])
        self.assertEqual(result["groups"], [])

    def test_managed_folders_refused_organised_allowed(self):
        self.assertTrue(is_managed_path(
            r"D:\SteamLibrary\steamapps\common\game\data.pak"))
        self.assertTrue(is_managed_path(
            r"C:\Windows\System32\drivers\etc\hosts"))
        self.assertTrue(is_managed_path(r"D:\Users\file.zip"))
        self.assertFalse(is_managed_path(
            r"D:\Downloads\Organised\Archives\2024\Photos.zip"))
        self.assertFalse(is_managed_path(
            r"C:\Users\testuser\Downloads\setup.exe"))
        result = group_duplicate_files([
            f(r"D:\SteamLibrary\steamapps\common\a\data.pak"),
            f(r"D:\SteamLibrary\steamapps\common\b\data.pak"),
        ])
        self.assertEqual(result["groups"], [])
        self.assertIn("refused", result["skipped"][0]["reason"])


class PlanTests(unittest.TestCase):
    SCAN = {
        "roots": [r"D:\Downloads"],
        "min_size_mb": 1,
        "scanned_files": 2316,
        "groups": [{
            "hash": "a"*64, "size_mb": 8500.0,
            "size_bytes": int(8500 * MB),
            "files": [
                {"path": r"D:\Downloads\Organised\Archives\2024"
                         r"\Photos.zip", "age_days": 100},
                {"path": r"D:\Downloads\Organised\Archives\2024"
                         r"\Photos (1).zip", "age_days": 50},
                {"path": r"D:\Downloads\Photos (6).zip",
                 "age_days": 10},
            ],
        }],
    }

    def test_analyse_reclaimable(self):
        result = analyse_duplicates(self.SCAN)
        self.assertEqual(result["group_count"], 1)
        self.assertEqual(result["extra_copies"], 2)
        self.assertEqual(result["reclaimable_mb"], 17000.0)
        self.assertTrue(result["groups"][0]["keep"]
                        .endswith(r"\Photos.zip"))

    def test_plan_quarantine_same_drive_and_reversible(self):
        plan = duplicates_plan(self.SCAN, today=date(2026, 12, 19))
        self.assertEqual(plan["count"], 2)
        for move in plan["plan"]:
            self.assertEqual(move["action"], "quarantine")
            self.assertTrue(move["to"].startswith(
                "D:\\WinTune-Quarantine\\2026-12-19\\"), move["to"])
            self.assertIn("SHA256", move["reason"])
            self.assertTrue(move["keep_path"].endswith(r"\Photos.zip"))
        # Simulate apply + undo on a path set: every extra ends up
        # back exactly where it started, keep never moves.
        state = {m["from"] for m in plan["plan"]}
        state.add(plan["plan"][0]["keep_path"])
        original = set(state)
        for move in plan["plan"]:
            state.discard(move["from"])
            state.add(move["to"])
        for move in reversed(plan["plan"]):
            state.discard(move["to"])
            state.add(move["from"])
        self.assertEqual(state, original)

    def test_plan_destination_collisions_suffixed(self):
        scan = {"groups": [{
            "hash": "b"*64, "size_mb": 10.0,
            "size_bytes": int(10 * MB),
            "files": [
                {"path": r"D:\Downloads\a\keep.zip", "age_days": 9},
                {"path": r"D:\Downloads\x\same.zip", "age_days": 8},
                {"path": r"D:\Downloads\y\same.zip", "age_days": 7},
                {"path": r"D:\Downloads\x\same (1).zip",
                 "age_days": 6},
            ]}]}
        # Force same parent name for two extras via quarantine root.
        plan = duplicates_plan(scan, quarantine_root=r"D:\Q",
                               today=date(2026, 12, 19))
        dests = [m["to"].lower() for m in plan["plan"]]
        self.assertEqual(len(dests), len(set(dests)))

    def test_report_shows_keep_and_quarantine(self):
        analysis = analyse_duplicates(self.SCAN)
        text = format_duplicates_report(
            analysis, duplicates_plan(self.SCAN))
        self.assertIn("KEEP", text)
        self.assertIn("QUARANTINE", text)
        self.assertIn("Nothing is deleted", text)

    def test_myths_not_forbidden_recommendations(self):
        for myth in DUPLICATE_MYTHS:
            self.assertFalse(is_forbidden_recommendation(
                myth["truth"]), myth["myth"])


class PowerShellStaticTests(unittest.TestCase):
    def test_no_delete_anywhere_in_duplicates_surface(self):
        for rel in ("lib/Duplicates.ps1", "collect-duplicates.ps1"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("Remove-Item", text, rel)
            self.assertNotIn("Clear-RecycleBin", text, rel)

    def test_scan_hashes_sample_then_full(self):
        text = (ROOT / "lib/Duplicates.ps1").read_text(
            encoding="utf-8")
        self.assertIn("Get-WTSampleHash", text)
        self.assertIn("Get-FileHash", text)
        self.assertIn("SHA256", text)
        self.assertIn("AllowOrganised", text)

    def test_collector_is_read_only_and_scope_safe(self):
        text = (ROOT / "collect-duplicates.ps1").read_text(
            encoding="utf-8")
        self.assertIn("Get-WTDuplicateScan", text)
        self.assertNotIn("-Apply", text.split("After review")[0]
                         .replace("BEFORE applying", ""))
        # Dot-source at top level, not inside a function/scriptblock.
        self.assertRegex(text, r"(?m)^\. \(Join-Path \$repoRoot "
                               r"'lib\\Duplicates\.ps1'\)")

    def test_scan_is_root_relative_and_reports_stats(self):
        # v1.4.1: whole-path managed check could refuse the
        # organised tree the scan was pointed at (first laptop
        # run found 1 group). Scan must judge below-root
        # segments and report per-root counts.
        text = (ROOT / "lib/Duplicates.ps1").read_text(
            encoding="utf-8")
        self.assertIn("-Root $root", text)
        self.assertIn("root_stats", text)
        self.assertIn("candidate_files", text)

    def test_format_strings_parenthesised_before_f(self):
        # ("a {0}" + "b {1}" -f x, y) formats only the second
        # literal in PowerShell; concatenation must be
        # parenthesised first. Header shipped literal {0} once.
        text = (ROOT / "lib/Duplicates.ps1").read_text(
            encoding="utf-8")
        self.assertIn('(("Scanned {0}', text)
        self.assertNotRegex(text, r"(?<!\()\(\"Scanned \{0\}")

    def test_phantom_group_same_path_twice_dropped(self):
        # v1.4.2: overlapping roots listed each organised file
        # twice, forming phantom groups with keep-only plan lines.
        scan = {"groups": [{"hash": "a"*64, "size_mb": 10.0,
                            "size_bytes": 10 * MB,
                            "files": [
                                {"path": r"D:\Downloads\Organised\a.zip"},
                                {"path": r"D:\Downloads\Organised\a.zip"},
                            ]}]}
        analysis = analyse_duplicates(scan)
        self.assertEqual(analysis["group_count"], 0)
        self.assertEqual(analysis["extra_copies"], 0)
        self.assertEqual(analysis["reclaimable_mb"], 0)

    def test_scan_dedupes_canonical_paths_across_roots(self):
        text = (ROOT / "lib/Duplicates.ps1").read_text(
            encoding="utf-8")
        self.assertIn("$seenPaths", text)
        self.assertIn("overlap_files", text)
        self.assertIn("distinctSeen", text)
        # Export/plan must never emit a keep-only group.
        self.assertIn("never export a keep-only group", text)
        self.assertIn("No quarantine line, no group", text)

    def test_storage_allow_organised_switch(self):
        text = (ROOT / "lib/Storage.ps1").read_text(encoding="utf-8")
        self.assertIn("[switch]$AllowOrganisedSources", text)
        self.assertIn("-AllowOrganised:$AllowOrganisedSources", text)


if __name__ == "__main__":
    unittest.main()
