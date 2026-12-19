"""Relocation plan validation + static safety guards (v1.5.0)."""
import unittest
from pathlib import Path

from wintune_next.relocate import (format_relocate_report, same_drive,
                                   validate_relocation)

ROOT = Path(__file__).resolve().parent.parent


class RelocateTests(unittest.TestCase):
    def test_same_drive_archive_move_ok(self):
        plan = validate_relocation(r"D:\Desktop\2025\archive",
                                   r"D:\Archive\2025",
                                   leave_shortcut=True)
        self.assertTrue(plan["ok"], plan["refusals"])
        self.assertEqual(plan["destination"],
                         r"D:\Archive\2025\archive")
        self.assertEqual(plan["shortcut_path"],
                         r"D:\Desktop\2025\archive.lnk")
        self.assertTrue(plan["same_drive"])
        self.assertIn("safe to apply", format_relocate_report(plan))

    def test_cross_drive_refused_unless_allowed(self):
        plan = validate_relocation(r"D:\Desktop\archive", r"E:\Archive")
        self.assertFalse(plan["ok"])
        self.assertTrue(any("Cross-drive" in r
                            for r in plan["refusals"]))
        allowed = validate_relocation(r"D:\Desktop\archive",
                                      r"E:\Archive",
                                      allow_cross_drive=True)
        self.assertTrue(allowed["ok"])
        self.assertTrue(any("CROSS-DRIVE" in w
                            for w in allowed["warnings"]))

    def test_destination_exists_refused(self):
        plan = validate_relocation(r"D:\Desktop\archive", r"D:\Archive",
                                   destination_exists=True)
        self.assertFalse(plan["ok"])

    def test_nested_and_self_refused(self):
        into_self = validate_relocation(r"D:\Desktop\archive",
                                        r"D:\Desktop\archive\sub")
        self.assertFalse(into_self["ok"])
        same = validate_relocation(r"D:\Desktop\archive", r"D:\Desktop")
        self.assertFalse(same["ok"])

    def test_system_and_game_folders_refused(self):
        for source, parent in [
                (r"D:\SteamLibrary\game", r"D:\Archive"),
                (r"D:\Desktop\archive", r"C:\Windows\Temp"),
                (r"C:\Users\someone\node_modules", r"D:\Archive")]:
            plan = validate_relocation(source, parent,
                                       allow_cross_drive=True)
            self.assertFalse(plan["ok"], (source, parent))

    def test_drive_root_and_missing_source_refused(self):
        self.assertFalse(validate_relocation("D:\\", r"D:\Archive")["ok"])
        self.assertFalse(validate_relocation(
            r"D:\nope", r"D:\Archive", source_exists=False)["ok"])

    def test_shortcut_collision_refused(self):
        plan = validate_relocation(r"D:\Desktop\archive", r"D:\Archive",
                                   leave_shortcut=True,
                                   shortcut_exists=True)
        self.assertFalse(plan["ok"])

    def test_same_drive_pure_logic(self):
        self.assertTrue(same_drive(r"D:\a", r"d:\b"))
        self.assertFalse(same_drive(r"D:\a", r"E:\b"))
        self.assertFalse(same_drive(r"relative\a", r"D:\b"))

    def test_powershell_journal_first_and_guarded_delete(self):
        ps = (ROOT / "lib" / "Relocate.ps1").read_text(encoding="utf-8")
        journal_at = ps.index(
            "Write-WTRelocateJournal -Journal $journal")
        move_at = ps.index("Move-Item -LiteralPath $plan.source")
        self.assertLess(journal_at, move_at,
                        "journal must be written before moving")
        # Exactly one Remove-Item: journalled .lnk shortcut cleanup.
        self.assertEqual(ps.count("Remove-Item -LiteralPath"), 1)
        self.assertIn(r"'\.lnk$'", ps)
        self.assertIn("AllowCrossDrive", ps)
        self.assertIn("WScript.Shell", ps)

    def test_collector_is_dry_run_only(self):
        script = (ROOT / "collect-relocate.ps1").read_text(
            encoding="utf-8")
        # Apply appears only in printed instructions for the human.
        executed = [line for line in script.splitlines()
                    if "Move-WTFolder" in line
                    and "Write-Host" not in line
                    and "-Apply" in line]
        self.assertEqual(executed, [])


if __name__ == "__main__":
    unittest.main()
