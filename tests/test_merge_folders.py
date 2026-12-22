"""v1.23.0 merge folders: plan rules, bridge wiring, PS contract.

Python planner is exercised on a real temp filesystem; the
PowerShell apply/undo surface is guarded statically (no Windows
here) for journal-first, never-overwrite, quarantine-never-delete
and empty-folder restore.
"""
import tempfile
import unittest
from pathlib import Path

from wintune_next.bridge import ACTIONS, UNDO_KINDS, validate_params
from wintune_next.cli import main as cli_main
from wintune_next.merge_folders import (build_merge_plan,
                                        format_merge_report,
                                        validate_merge)

ROOT = Path(__file__).resolve().parent.parent


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class MergePlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.p2 = self.base / "Photos 2"
        self.p3 = self.base / "Photos 3"
        self.dest = self.base / "Photos"

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, **kw):
        return build_merge_plan([self.p2, self.p3], self.dest, **kw)

    def test_photos_merge_renames_conflicts_keeps_both(self):
        write(self.p2 / "img.jpg", b"aaaa")
        write(self.p3 / "img.jpg", b"bbbb")  # same name, different
        write(self.p3 / "2024" / "trip.jpg", b"trip!")
        plan = self.plan()
        self.assertTrue(plan["ok"], plan["refusals"])
        moves = [e for e in plan["entries"] if e["action"] == "move"]
        self.assertEqual(len(moves), 3)
        renamed = [e for e in moves if e["renamed"]]
        self.assertEqual(len(renamed), 1)
        self.assertTrue(renamed[0]["to"].endswith("img (2).jpg"))
        self.assertTrue(any(e["to"].endswith("2024/trip.jpg")
                            or e["to"].endswith("2024\\trip.jpg")
                            for e in moves))
        self.assertEqual(plan["summary"]["renamed_count"], 1)

    def test_exact_duplicates_quarantined_never_deleted(self):
        write(self.dest / "img.jpg", b"same-bytes")
        write(self.p2 / "img.jpg", b"same-bytes")
        write(self.p3 / "copy.jpg", b"same-bytes")
        write(self.p3 / "unique.jpg", b"unique!!")
        plan = self.plan()
        dups = [e for e in plan["entries"]
                if e["action"] == "duplicate"]
        self.assertEqual(len(dups), 2)
        for dup in dups:
            self.assertIn("WinTune-Quarantine", dup["to"])
            self.assertIn("never deleted", dup["reason"])
        self.assertEqual(plan["summary"]["duplicate_count"], 2)
        self.assertEqual(plan["summary"]["move_count"], 1)

    def test_same_size_different_content_is_not_duplicate(self):
        write(self.p2 / "a.jpg", b"1234")
        write(self.p3 / "b.jpg", b"5678")
        plan = self.plan()
        self.assertEqual(plan["summary"]["duplicate_count"], 0)
        self.assertEqual(plan["summary"]["move_count"], 2)

    def test_shortcuts_and_system_files_skipped(self):
        self.p3.mkdir(parents=True)
        write(self.p2 / "real.jpg", b"real")
        write(self.p2 / "link.lnk", b"shortcut")
        write(self.p2 / "desktop.ini", b"[.ShellClassInfo]")
        plan = self.plan()
        skips = [e for e in plan["entries"] if e["action"] == "skip"]
        self.assertEqual(len(skips), 2)
        self.assertEqual(plan["summary"]["skipped_count"], 2)
        self.assertEqual(plan["summary"]["move_count"], 1)

    def test_destination_may_already_exist(self):
        self.p3.mkdir(parents=True)
        write(self.dest / "old.jpg", b"old")
        write(self.p2 / "new.jpg", b"new!")
        plan = self.plan()
        self.assertTrue(plan["ok"])
        self.assertTrue(plan["destination_exists"])

    def test_refusals_overlap_destination_inside_missing(self):
        write(self.p2 / "a.jpg", b"a")
        nested = self.p2 / "inner"
        nested.mkdir(parents=True)
        plan = build_merge_plan([self.p2, nested], self.dest)
        self.assertFalse(plan["ok"])
        self.assertTrue(any("overlap" in r
                            for r in plan["refusals"]))
        plan = build_merge_plan([self.p2], self.p2 / "merged")
        self.assertFalse(plan["ok"])
        plan = build_merge_plan([self.base / "nope"], self.dest)
        self.assertFalse(plan["ok"])
        self.assertTrue(any("does not exist" in r
                            for r in plan["refusals"]))
        # Calm copy travels with every refusal.
        for detail in plan["refusal_details"]:
            self.assertTrue(detail["calm"])
            self.assertTrue(detail["suggestion"])

    def test_cross_drive_needs_acknowledgement(self):
        check = validate_merge(
            [r"C:\Photos 2", r"D:\Photos 3"], r"D:\Photos",
            source_exists=[True, True])
        self.assertFalse(check["ok"])
        self.assertTrue(check["cross_drive"])
        self.assertTrue(check["requires_acknowledgement"])
        check = validate_merge(
            [r"C:\Photos 2"], r"D:\Photos",
            source_exists=[True], allow_cross_drive=True,
            move_bytes=10, destination_free_bytes=5)
        self.assertFalse(check["ok"])
        self.assertTrue(any("free space" in r
                            for r in check["refusals"]))

    def test_protected_and_drive_root_refused(self):
        check = validate_merge([r"C:\Windows\Photos"], r"D:\Photos",
                               source_exists=[True],
                               allow_cross_drive=True)
        self.assertFalse(check["ok"])
        check = validate_merge(["C:\\"], r"D:\Photos",
                               source_exists=[True],
                               allow_cross_drive=True)
        self.assertFalse(check["ok"])

    def test_report_is_dry_run_and_honest(self):
        write(self.p2 / "img.jpg", b"aaaa")
        text = format_merge_report(self.plan())
        self.assertIn("DRY-RUN", text)
        self.assertIn("never deleted", text)

    def test_cli_merge_plan(self):
        write(self.p2 / "img.jpg", b"aaaa")
        code = cli_main(["merge-plan", "--source", str(self.p2),
                         "--destination", str(self.dest)])
        self.assertEqual(code, 0)


class MergeWiringTests(unittest.TestCase):
    def test_bridge_allowlist_and_params(self):
        self.assertIn("merge", ACTIONS)
        self.assertIn("merge", UNDO_KINDS)
        out = validate_params("merge", {
            "sources": [r"D:\Photos 2", r"D:\Photos 3"],
            "destination": r"D:\Photos"})
        self.assertEqual(len(out["sources"]), 2)
        with self.assertRaises(Exception):
            validate_params("merge", {
                "sources": [r"D:\Photos 2", r"d:\photos 2"],
                "destination": r"D:\Photos"})
        with self.assertRaises(Exception):
            validate_params("merge", {"sources": [],
                                      "destination": r"D:\Photos"})

    def test_dashboard_card_inputs_and_command(self):
        html = (ROOT / "dashboard.html").read_text(encoding="utf-8")
        self.assertIn('data-bridge-action="merge"', html)
        self.assertIn("Merge folders into one", html)
        self.assertIn('data-bridge-field="sources"', html)
        self.assertIn("one per line", html)
        self.assertIn("-Action merge", html)
        self.assertIn("Merge folders", html)

    def test_powershell_contract(self):
        lib = (ROOT / "lib" / "MergeFolders.ps1").read_text(
            encoding="utf-8")
        for needle in ("function Get-WTMergePlan",
                       "function Merge-WTFolders",
                       "function Invoke-WTMergePlan",
                       "function Undo-WTMergeFolders",
                       "Journal FIRST",
                       "WinTune-Quarantine",
                       "never overwrites",
                       "Get-FileHash",
                       "Start-WTSleepGuard",
                       "Get-WTPreflightSkip",
                       "removed_directories",
                       "folder-merge"):
            self.assertIn(needle, lib, needle)
        # No file deletion anywhere: only empty-folder Remove-Item
        # guarded by an emptiness count check.
        self.assertNotIn("Remove-Item -LiteralPath $entry", lib)
        bridge = (ROOT / "bridge-actions.ps1").read_text(
            encoding="utf-8")
        self.assertIn("Invoke-WTBridgeMerge", bridge)
        self.assertIn("Undo-WTMergeFolders", bridge)
        self.assertIn("'merge' { Invoke-WTBridgeMerge $req }",
                      bridge)
        actions = (ROOT / "actions.ps1").read_text(encoding="utf-8")
        self.assertIn("Invoke-WTMergeAction", actions)
        self.assertIn("'merge' { Invoke-WTMergeAction }", actions)
        commands = (ROOT / "commands.ps1").read_text(
            encoding="utf-8")
        self.assertIn("MergeFolders.ps1", commands)
        self.assertIn("Merge-WTFolders", commands)

    def test_no_sort_unique_by_length(self):
        # Regression (v1.23.0 Pester failure): Sort-Object
        # { $_.Length } -Unique dedupes BY LENGTH, so equal-length
        # paths ('Photos 2' / 'Photos 3') collapsed to one and an
        # empty source folder survived apply (and undo cleanup).
        lib = (ROOT / "lib" / "MergeFolders.ps1").read_text(
            encoding="utf-8")
        self.assertNotIn("-Descending -Unique", lib)
        self.assertEqual(lib.count("Select-Object -Unique"), 2)

    def test_payload_includes_merge_files(self):
        launcher = (ROOT / "packaging" /
                    "wintune_launcher.py").read_text(
                        encoding="utf-8")
        self.assertIn('"lib/MergeFolders.ps1"', launcher)
        self.assertIn('"collect-merge.ps1"', launcher)


if __name__ == "__main__":
    unittest.main()
