"""Drive organiser tests (v1.3.0): loose ROOT files only.

Safety-critical: game/app/system folders must never be planned
inside, subfolder files are refused by the root-only rule, and
collisions suffix instead of overwriting.
"""
import pathlib
import unittest
from datetime import date

from wintune_next.storage import analyse_drive, drive_folder_reason, drive_plan

LIB = pathlib.Path(__file__).resolve().parent.parent / "lib"
ROOT = pathlib.Path(__file__).resolve().parent.parent

INVENTORY = {
    "root": "D:\\",
    "loose_files": [
        {"name": "movie.mkv", "path": "D:\\movie.mkv",
         "size_mb": 1400, "age_days": 400},
        {"name": "setup.exe", "path": "D:\\setup.exe",
         "size_mb": 80, "age_days": 10},
        {"name": "notes.txt", "path": "D:\\notes.txt",
         "size_mb": 0.1, "age_days": 5},
        {"name": "notes.txt", "path": "D:\\notes.txt",
         "size_mb": 0.2, "age_days": 5},
        # Not loose: inside a game folder. Must be refused.
        {"name": "game.exe",
         "path": "D:\\SteamLibrary\\steamapps\\common\\Game\\game.exe",
         "size_mb": 50, "age_days": 5},
        {"name": "deep.pdf",
         "path": "D:\\RandomFolder\\deep.pdf",
         "size_mb": 2, "age_days": 5},
    ],
    "folders": [
        {"name": "SteamLibrary", "files": 5000, "size_mb": 80000,
         "sample_contents": [], "subfolder_names": ["steamapps"]},
        {"name": "$RECYCLE.BIN", "files": 3, "size_mb": 10,
         "sample_contents": [], "subfolder_names": []},
        {"name": "System Volume Information", "files": 1,
         "size_mb": 1, "sample_contents": [], "subfolder_names": []},
        {"name": "SomeGame", "files": 200, "size_mb": 30000,
         "sample_contents": ["SomeGame.exe"],
         "subfolder_names": ["Binaries", "Content"]},
        {"name": "Photos", "files": 100, "size_mb": 2000,
         "sample_contents": ["a.jpg"], "subfolder_names": ["2024"]},
    ],
    "subfolder_files": {
        "Photos": [{"name": "a.jpg", "path": "D:\\Photos\\a.jpg",
                    "size_mb": 3, "age_days": 100}],
        "SteamLibrary": [{"name": "x.dll",
                          "path": "D:\\SteamLibrary\\x.dll",
                          "size_mb": 1, "age_days": 1}],
    },
}


class DrivePlanTests(unittest.TestCase):
    def test_root_only_planning(self):
        plan = drive_plan(INVENTORY, today=date(2026, 12, 19))
        sources = [m["from"] for m in plan["plan"]]
        self.assertIn("D:\\movie.mkv", sources)
        self.assertNotIn(
            "D:\\SteamLibrary\\steamapps\\common\\Game\\game.exe",
            sources)
        self.assertNotIn("D:\\RandomFolder\\deep.pdf", sources)
        for move in plan["plan"]:
            self.assertTrue(
                move["to"].startswith("D:\\Organised\\"), move["to"])


    def test_shortcuts_and_system_files_never_planned(self):
        # v1.4.3: D:\\Desktop may be the actual desktop; moving
        # .lnk/.url shortcuts would break desktop icons.
        inv = {
            "root": "D:\\Desktop",
            "loose_files": [
                {"name": "Game.lnk", "path": "D:\\Desktop\\Game.lnk",
                 "size_mb": 0.01, "age_days": 5},
                {"name": "Site.url", "path": "D:\\Desktop\\Site.url",
                 "size_mb": 0.01, "age_days": 5},
                {"name": "desktop.ini",
                 "path": "D:\\Desktop\\desktop.ini",
                 "size_mb": 0.0, "age_days": 5},
                {"name": "report.pdf",
                 "path": "D:\\Desktop\\report.pdf",
                 "size_mb": 1.0, "age_days": 5},
            ],
            "folders": [],
        }
        plan = drive_plan(inv, today=date(2026, 12, 19))
        planned = [m["from"] for m in plan["plan"]]
        self.assertEqual(planned, ["D:\\Desktop\\report.pdf"])
        skipped = {x["name"]: x["reason"] for x in plan["skipped"]}
        self.assertEqual(skipped["Game.lnk"],
                         "shortcut -- left in place")
        self.assertEqual(skipped["Site.url"],
                         "shortcut -- left in place")
        self.assertIn("desktop.ini", skipped)
        analysis = analyse_drive(inv)
        self.assertEqual(
            {x["name"] for x in analysis["skipped_files"]},
            {"Game.lnk", "Site.url", "desktop.ini"})

    def test_collision_suffixes_never_overwrites(self):
        plan = drive_plan(INVENTORY, today=date(2026, 12, 19))
        dests = [m["to"] for m in plan["plan"]
                 if m["to"].endswith("notes.txt")
                 or "notes-1.txt" in m["to"]]
        self.assertEqual(len(dests), 2)
        self.assertTrue(any("notes-1.txt" in d for d in dests))

    def test_game_and_system_folders_refused_even_when_named(self):
        for name in ("SteamLibrary", "$RECYCLE.BIN",
                     "System Volume Information", "SomeGame"):
            plan = drive_plan(INVENTORY, include_subfolder=name,
                              today=date(2026, 12, 19))
            self.assertTrue(
                any(s["name"] == name for s in plan["skipped"]), name)
            self.assertFalse(
                any(name in m["from"] for m in plan["plan"]), name)

    def test_plain_subfolder_opt_in(self):
        plan = drive_plan(INVENTORY, include_subfolder="Photos",
                          today=date(2026, 12, 19))
        self.assertTrue(any(m["from"] == "D:\\Photos\\a.jpg"
                            for m in plan["plan"]))

    def test_folder_reasons(self):
        reasons = {f["name"]: drive_folder_reason(f)
                   for f in INVENTORY["folders"]}
        self.assertIsNotNone(reasons["SteamLibrary"])
        self.assertIsNotNone(reasons["$RECYCLE.BIN"])
        self.assertIsNotNone(reasons["SomeGame"])
        self.assertIsNone(reasons["Photos"])

    def test_analyse_drive(self):
        analysis = analyse_drive(INVENTORY)
        self.assertEqual(analysis["loose_files"], 6)
        managed = [f for f in analysis["folders"] if f["app_managed"]]
        self.assertEqual(len(managed), 4)


class DrivePowerShellStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.storage = (LIB / "Storage.ps1").read_text(
            encoding="utf-8", errors="replace")
        cls.collect = (ROOT / "collect-drive.ps1").read_text(
            encoding="utf-8", errors="replace")

    def test_drive_functions_and_refusals_present(self):
        for needle in ("function Get-WTDriveInventory",
                       "function Get-WTDrivePlan",
                       "function Export-WTDrivePlan",
                       "function Test-WTSystemOrAppFolderName",
                       "steamlibrary", "$recycle.bin",
                       "system volume information",
                       "AllowedSourceRoots",
                       "Get-WTOrganiserSkipReason",
                       "shortcut -- left in place",
                       "skipped_loose_files",
                       "not a loose root file"):
            self.assertIn(needle, self.storage)

    def test_profile_users_container_not_refused(self):
        # v1.3.1 regression guard: the system/app segment check must
        # strip the profile prefix (and recognise the standard
        # <drive>:\\Users\\<name> shape), otherwise every profile
        # source is refused because 'users' is blocklisted.
        self.assertIn("UserProfileRoot", self.storage)
        fn = self.storage.split(
            "function Test-WTPathInSystemOrAppFolder", 1)[1]
        fn = fn.split("function Test-WTDriveFolderManaged", 1)[0]
        self.assertIn("Test-WTPathUnderRoot $normal $UserProfileRoot", fn)
        self.assertIn("'users'", fn)

    def test_no_delete_in_drive_path(self):
        self.assertNotIn("Remove-Item", self.storage)
        self.assertNotIn("Remove-Item", self.collect)

    def test_collector_is_read_only_and_defaults_d(self):
        self.assertIn("param([string]$Root = 'D:\\')", self.collect)
        self.assertIn("moves nothing", self.collect)
        self.assertIn("drive-plan.txt", self.collect)


if __name__ == "__main__":
    unittest.main()
