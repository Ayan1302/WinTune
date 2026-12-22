"""Relocation plan validation + static safety guards (v1.5.0)."""
import unittest
from pathlib import Path

from wintune_next.relocate import (format_relocate_report,
                                   looks_like_game_folder, same_drive,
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

    def test_leaf_protected_folder_refused_both_sides(self):
        # v1.24.2 CI: destination parent IS the protected folder
        # (leaf segment), not merely inside one. The PowerShell
        # twin used a trailing "\." dummy that the path
        # normaliser drops, un-checking the leaf.
        for source, parent in [
                (r"D:\Desktop\archive", r"D:\node_modules"),
                (r"D:\node_modules", r"D:\Archive"),
                (r"D:\SteamLibrary", r"D:\Archive")]:
            plan = validate_relocation(source, parent)
            self.assertFalse(plan["ok"], (source, parent))
        for name in ("Relocate.ps1", "MergeFolders.ps1"):
            ps = (ROOT / "lib" / name).read_text(encoding="utf-8")
            self.assertNotIn('\\."', ps, name)
            self.assertIn("wintune-leaf-check", ps, name)

    def test_merge_console_format_parenthesised(self):
        # "a {0}" + "b {1}" -f x, y formats only the second
        # string in PowerShell (-f binds tighter than +), leaving
        # literal {0} {1} in merge console output (v1.24.2).
        ps = (ROOT / "lib" / "MergeFolders.ps1").read_text(
            encoding="utf-8")
        self.assertIn('(("  move {0} file(s)', ps)
        self.assertIn('(("Merged and verified: {0}', ps)
        self.assertIn('(("Undone: {0}', ps)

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

    def test_refusal_details_calm_codes_and_suggestions(self):
        """v1.12.2: every refusal is specific + actionable."""
        cases = [
            (validate_relocation("C:\\games", "D:\\games\\"),
             "cross_drive", "different drives", "Steam/Epic"),
            (validate_relocation(r"D:\SteamLibrary\game",
                                 r"D:\Archive"),
             "source_protected", "game, app or Windows",
             "Steam/Epic library settings"),
            (validate_relocation(r"D:\Desktop\archive",
                                 r"C:\Windows\Temp",
                                 allow_cross_drive=True),
             "destination_protected", "will not put files there",
             "personal destination"),
            (validate_relocation(r"D:\Desktop\archive",
                                 r"D:\Archive",
                                 destination_exists=True),
             "destination_exists", "already exists",
             "different destination"),
            (validate_relocation("D:\\", r"D:\Archive"),
             "drive_root", "whole drive", "Desktop archive"),
            (validate_relocation(r"D:\nope", r"D:\Archive",
                                 source_exists=False),
             "source_missing", "could not find", "typos"),
            (validate_relocation(r"D:\Desktop\archive",
                                 r"D:\Desktop\archive\sub"),
             "destination_inside_source", "cannot move into itself",
             "outside the folder"),
            (validate_relocation(r"D:\Desktop\archive",
                                 r"D:\Archive", leave_shortcut=True,
                                 shortcut_exists=True),
             "shortcut_exists", "shortcut", "preview again"),
        ]
        for plan, code, calm_bit, suggestion_bit in cases:
            self.assertFalse(plan["ok"], code)
            details = {d["code"]: d
                       for d in plan["refusal_details"]}
            self.assertIn(code, details)
            self.assertIn(calm_bit, details[code]["calm"])
            self.assertIn(suggestion_bit,
                          details[code]["suggestion"])
            self.assertTrue(details[code]["message"])

    def test_powershell_refusal_details_propagate(self):
        ps = (ROOT / "lib" / "Relocate.ps1").read_text(
            encoding="utf-8")
        self.assertIn("Get-WTRelocateCalmRefusal", ps)
        self.assertIn("refusal_details", ps)
        for code in ("cross_drive", "source_protected",
                     "destination_protected", "destination_exists",
                     "drive_root", "shortcut_exists"):
            self.assertIn(code, ps)
        # Throw carries the specific reasons, not "(see above)".
        self.assertIn("Relocation refused: ", ps)
        self.assertNotIn("Relocation refused (see above)", ps)
        bridge = (ROOT / "bridge-actions.ps1").read_text(
            encoding="utf-8")
        self.assertIn("Get-WTRelocatePlan", bridge)
        self.assertIn("relocate_refused", bridge)
        self.assertIn("refusals = $details", bridge)
        self.assertIn("WinTune will not move this folder", bridge)

    def test_cross_drive_dashboard_plan_flags_and_free_space(self):
        """v1.15.0: cross-drive preview is a warned plan, not a
        dead-end refusal; insufficient space still refuses."""
        plan = validate_relocation(
            r"C:\games\ELDEN.RING.v1.12.3.Incl.ALL.DLC", r"D:\games",
            allow_cross_drive=True,
            source_bytes=66_240_000_000,
            destination_free_bytes=200_000_000_000)
        self.assertTrue(plan["ok"], plan["refusals"])
        self.assertTrue(plan["cross_drive"])
        self.assertFalse(plan["same_drive"])
        self.assertTrue(plan["requires_acknowledgement"])
        self.assertTrue(any("games folder" in w
                            for w in plan["warnings"]))
        self.assertTrue(looks_like_game_folder(
            r"C:\games\ELDEN.RING", r"D:\games"))
        short = validate_relocation(
            r"C:\games\ELDEN.RING", r"D:\games",
            allow_cross_drive=True, source_bytes=1000,
            destination_free_bytes=999)
        self.assertFalse(short["ok"])
        details = {d["code"]: d for d in short["refusal_details"]}
        self.assertIn("insufficient_space", details)
        self.assertIn("not enough free space",
                      details["insufficient_space"]["calm"].lower())
        self.assertIn("Free up space",
                      details["insufficient_space"]["suggestion"])
        # Same-drive never requires acknowledgement.
        same = validate_relocation(r"D:\Desktop\archive",
                                   r"D:\Archive")
        self.assertFalse(same["cross_drive"])
        self.assertFalse(same["requires_acknowledgement"])

    def test_powershell_cross_drive_free_space_and_undo_guards(self):
        ps = (ROOT / "lib" / "Relocate.ps1").read_text(
            encoding="utf-8")
        for needle in ("Get-WTDestinationFreeBytes",
                       "insufficient_space",
                       "requires_acknowledgement",
                       "Test-WTLooksLikeGameFolder",
                       "Undo is also a cross-drive copy",
                       "Not enough free space on the original drive",
                       "destination_free_bytes_before"):
            self.assertIn(needle, ps)
        # Free-space re-check happens before journal/move in apply.
        check_at = ps.index("Re-validate free space")
        journal_at = ps.index(
            "Write-WTRelocateJournal -Journal $journal")
        self.assertLess(check_at, journal_at)
        bridge = (ROOT / "bridge-actions.ps1").read_text(
            encoding="utf-8")
        for needle in ("allow_cross_drive",
                       "requires_acknowledgement",
                       "destination_free_gb",
                       "partial copy may exist",
                       "Nothing was auto-deleted",
                       "Tick the "):
            self.assertIn(needle, bridge)


if __name__ == "__main__":
    unittest.main()
