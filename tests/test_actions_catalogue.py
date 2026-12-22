"""v1.11.0 guards: fix catalogue + organiser/duplicates actions.

The dashboard must show every fix (what/how/who/risk/undo) even
when not triggered, and the exe/bat actions menu must stay
plan-first with typed APPLY confirmation -- never silent moves,
never auto-delete.
"""
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_launcher():
    spec = importlib.util.spec_from_file_location(
        "wintune_launcher", ROOT / "packaging" / "wintune_launcher.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CatalogueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "dashboard.html").read_text(encoding="utf-8")

    def test_catalogue_section_and_filters(self):
        self.assertIn('id="sec-catalogue"', self.html)
        self.assertIn("What WinTune can fix", self.html)
        for area in ("Network", "Files", "Storage", "Boot",
                     "Memory", "Processes"):
            self.assertIn(f'data-cat-filter="{area}"', self.html)
            self.assertIn(f'data-cat="{area}"', self.html)

    def test_every_fix_present_with_who_risk_undo(self):
        for title in ("DNS servers", "Home network profile",
                      "NIC power saving", "Organise loose files",
                      "Duplicate finder", "Relocate a heavy folder",
                       "Merge folders into one",
                      "Storage quarantine", "Boot &amp; startup trims",
                      "Ethernet or 5 GHz", "Router SQM",
                      "Memory pressure", "Process count is normal"):
            self.assertIn(title, self.html, title)
        # Each catalogue card carries the five calm fields.
        self.assertGreaterEqual(self.html.count("Who fixes it"), 13)
        self.assertGreaterEqual(self.html.count("Risk + undo"), 13)
        for who in ("WinTune can do this safely",
                    "You do this manually", "No fix needed"):
            self.assertIn(who, self.html)

    def test_catalogue_never_promises_silent_or_destructive(self):
        self.assertIn("never a delete", self.html)
        self.assertIn("type APPLY", self.html)
        self.assertIn("disabling Defender", self.html)


class ActionsMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.actions = (ROOT / "actions.ps1").read_text(encoding="utf-8")
        cls.ps1 = (ROOT / "WinTune.ps1").read_text(encoding="utf-8")
        cls.launcher = load_launcher()

    def test_typed_apply_confirmation(self):
        self.assertIn("Type APPLY to go ahead", self.actions)
        self.assertIn("$answer -cne 'APPLY'", self.actions)
        self.assertIn("Cancelled -- nothing was moved", self.actions)

    def test_reuses_lib_plan_apply_undo(self):
        for fn in ("Get-WTDocumentsPlan", "Get-WTDrivePlan",
                   "Get-WTDuplicatePlan", "Invoke-WTStoragePlan",
                   "Undo-WTStoragePlan", "Move-WTFolder", "Merge-WTFolders",
                   "Undo-WTMergeFolders",
                   "Undo-WTFolderMove", "-AllowOrganisedSources",
                   "Get-WTStoragePlanPreflight"):
            self.assertIn(fn, self.actions, fn)
        # Apply only ever behind the confirmation helper.
        self.assertGreaterEqual(
            self.actions.count("Confirm-WTApply"), 5)

    def test_cfa_guidance_never_disable(self):
        self.assertIn("Controlled Folder Access", self.actions)
        self.assertIn("do NOT turn it or Defender off", self.actions)

    def test_bat_and_exe_offer_menu_enter_skips(self):
        self.assertIn("actions.ps1", self.ps1)
        self.assertIn("press Enter to finish", self.ps1)
        self.assertIn("[switch]$Actions", self.ps1)
        self.assertIn("actions.ps1", self.launcher.PAYLOAD_FILES)
        cmd = self.launcher.actions_command(pathlib.Path("C:/wt"))
        self.assertTrue(cmd[-1].endswith("actions.ps1"))
        self.assertIn("Bypass", cmd)

    def test_run_actions_failure_is_calm(self):
        def boom(*a, **k):
            raise OSError("no powershell")
        # Must not raise.
        self.launcher.run_actions(pathlib.Path("."), runner=boom)


if __name__ == "__main__":
    unittest.main()
