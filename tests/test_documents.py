"""Documents organiser (v1.2.0): loose files only, app folders skipped."""
import unittest
from datetime import date
from pathlib import Path

from wintune_next.storage import (analyse_documents, app_managed_reason,
                                  document_category, documents_plan,
                                  format_documents_report,
                                  organiser_skip_reason)

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 19)


def inventory(**overrides):
    inv = {
        "root": r"C:\Users\a\Documents",
        "total_files": 7371, "total_mb": 5488,
        "loose_files": [
            {"name": "cv.pdf", "path": r"C:\Users\a\Documents\cv.pdf",
             "size_mb": 0.5, "age_days": 400},
            {"name": "budget.xlsx",
             "path": r"C:\Users\a\Documents\budget.xlsx",
             "size_mb": 0.1, "age_days": 10},
            {"name": "photo.jpg",
             "path": r"C:\Users\a\Documents\photo.jpg",
             "size_mb": 3.0, "age_days": 800},
            {"name": "setup.exe",
             "path": r"C:\Users\a\Documents\setup.exe",
             "size_mb": 50, "age_days": 900},
            {"name": "desktop.ini",
             "path": r"C:\Users\a\Documents\desktop.ini",
             "size_mb": 0.0, "age_days": 900},
        ],
        "subfolders": [
            {"name": "My Games", "files": 500, "size_mb": 2000},
            {"name": "SomeApp", "files": 50, "size_mb": 100,
             "sample_contents": ["profile.sav", "settings.ini"]},
            {"name": "Projects", "files": 100, "size_mb": 300},
        ],
        "subfolder_files": {
            "Projects": [
                {"name": "notes.md",
                 "path": r"C:\Users\a\Documents\Projects\notes.md",
                 "size_mb": 0.01, "age_days": 5}],
            "My Games": [
                {"name": "save1.sav",
                 "path": r"C:\Users\a\Documents\My Games\save1.sav",
                 "size_mb": 1, "age_days": 5}],
        },
    }
    inv.update(overrides)
    return inv


class TestDocuments(unittest.TestCase):
    def test_categories(self):
        self.assertEqual(document_category("a.pdf"), "PDFs")
        self.assertEqual(document_category("a.xlsx"), "Spreadsheets")
        self.assertEqual(document_category("a.pptx"), "Presentations")
        self.assertEqual(document_category("a.py"), "Code")
        self.assertEqual(document_category("a.exe"), "Installers")
        self.assertEqual(document_category("a.xyz"), "Other")

    def test_loose_files_planned_by_category_year(self):
        plan = documents_plan(inventory(), today=TODAY)
        dests = {m["from"].split("\\")[-1]: m["to"]
                 for m in plan["moves"]}
        self.assertIn(r"Organised\PDFs\2025\cv.pdf", dests["cv.pdf"])
        self.assertIn(r"Organised\Spreadsheets\2026\budget.xlsx",
                      dests["budget.xlsx"])
        self.assertIn(r"Organised\Images\2024\photo.jpg",
                      dests["photo.jpg"])
        self.assertNotIn("desktop.ini", dests)
        self.assertTrue(all(m["reversible"] for m in plan["moves"]))


    def test_shortcuts_and_system_files_never_planned(self):
        # v1.4.3: the organised folder may be the actual Desktop;
        # moving .lnk/.url shortcuts would break desktop icons.
        inv = inventory(loose_files=[
            {"name": "Game.lnk",
             "path": r"C:\Users\a\Documents\Game.lnk",
             "size_mb": 0.01, "age_days": 5},
            {"name": "Site.url",
             "path": r"C:\Users\a\Documents\Site.url",
             "size_mb": 0.01, "age_days": 5},
            {"name": "desktop.ini",
             "path": r"C:\Users\a\Documents\desktop.ini",
             "size_mb": 0.0, "age_days": 5},
            {"name": "cv.pdf",
             "path": r"C:\Users\a\Documents\cv.pdf",
             "size_mb": 0.5, "age_days": 5},
        ])
        plan = documents_plan(inv, today=TODAY)
        planned = [m["from"] for m in plan["moves"]]
        self.assertEqual(len(planned), 1)
        self.assertTrue(planned[0].endswith("cv.pdf"))
        skipped = {x["name"]: x["reason"] for x in plan["skipped"]}
        self.assertEqual(skipped["Game.lnk"],
                         "shortcut -- left in place")
        self.assertEqual(skipped["Site.url"],
                         "shortcut -- left in place")
        self.assertIn("desktop.ini", skipped)
        analysis = analyse_documents(inv)
        self.assertEqual(
            {x["name"] for x in analysis["skipped_files"]},
            {"Game.lnk", "Site.url", "desktop.ini"})
        self.assertEqual(organiser_skip_reason("a.LNK"),
                         "shortcut -- left in place")
        self.assertIsNone(organiser_skip_reason("a.pdf"))

    def test_app_folders_skipped_even_when_named(self):
        plan = documents_plan(inventory(),
                              include_subfolder="My Games",
                              today=TODAY)
        self.assertFalse(any("save1" in m["from"]
                             for m in plan["moves"]))
        self.assertTrue(plan["skipped"])
        self.assertIsNotNone(app_managed_reason(
            {"name": "SomeApp",
             "sample_contents": ["profile.sav"]}))

    def test_named_plain_subfolder_included(self):
        plan = documents_plan(inventory(),
                              include_subfolder="Projects",
                              today=TODAY)
        self.assertTrue(any("notes.md" in m["to"]
                            for m in plan["moves"]))

    def test_collisions_suffixed_never_overwrite(self):
        inv = inventory(
            loose_files=[
                {"name": "cv.pdf",
                 "path": r"C:\Users\a\Documents\cv.pdf",
                 "size_mb": 1, "age_days": 10}],
            subfolder_files={"Projects": [
                {"name": "cv.pdf",
                 "path": r"C:\Users\a\Documents\Projects\cv.pdf",
                 "size_mb": 1, "age_days": 10}]})
        plan = documents_plan(inv, include_subfolder="Projects",
                              today=TODAY)
        dests = [m["to"] for m in plan["moves"]]
        self.assertEqual(len(dests), len(set(dests)))
        self.assertTrue(any(d.endswith("cv-1.pdf") for d in dests))

    def test_analysis_summary_and_privacy(self):
        analysis = analyse_documents(inventory())
        self.assertEqual(analysis["loose_files"], 5)
        self.assertIn("PDFs", analysis["by_category"])
        skipped = {s["name"] for s in analysis["skipped_folders"]}
        self.assertEqual(skipped, {"My Games", "SomeApp"})
        text = format_documents_report(
            analysis, documents_plan(inventory(), today=TODAY))
        self.assertIn("Privacy", text)
        self.assertIn("left alone", text)


class TestDocumentsStaticGuards(unittest.TestCase):
    def test_no_remove_item_and_functions_exist(self):
        ps = (ROOT / "lib" / "Storage.ps1").read_text()
        self.assertNotIn("Remove-Item", ps)
        for fn in ("Get-WTDocumentsInventory", "Get-WTDocumentsPlan",
                   "Export-WTDocumentsPlan", "Test-WTAppManagedFolder",
                   "Get-WTDocumentCategory",
                   "Get-WTOrganiserSkipReason"):
            self.assertIn(f"function {fn}", ps)
        self.assertIn("shortcut -- left in place", ps)
        collector = (ROOT / "collect-documents.ps1").read_text()
        self.assertIn("PRIVACY", collector)
        self.assertIn("nothing", collector.lower())


if __name__ == "__main__":
    unittest.main()
