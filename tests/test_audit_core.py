"""Audit-core regression tests: protected segments, collision
seeding, strict validation and failure-honest results."""
import copy
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from wintune_next.declarative import (
    Action, Plan, apply_plan, drift, plan, undo, verify)
from wintune_next.declarative_profile import (
    ProfileError, apply_import, collect_current_state,
    example_profile, load_profile_text, plan_import,
    undo_import, validate_profile)
from wintune_next.duplicates import (
    duplicates_plan, group_duplicate_files, is_managed_path)
from wintune_next.journal import (
    CorruptJournalError, apply_changes, is_protected_path,
    read_journal, set_entry_state, write_journal)
from wintune_next.merge_folders import build_merge_plan
from wintune_next.relocate import validate_relocation
from wintune_next.storage import (
    analyse_storage, documents_plan, is_system_path,
    organisation_plan, sanitise_category)

HASH = "a" * 64


class RelocateTests(unittest.TestCase):
    def test_parent_equal_source_refused(self):
        result = validate_relocation(
            r"D:\Desktop\archive", r"D:\Desktop\archive")
        self.assertFalse(result["ok"])

    def test_appdata_and_system_segments_protected(self):
        for source, parent in (
                (r"C:\Users\ayan\AppData\Local\Thing", r"D:\Archive"),
                (r"D:\Desktop\archive",
                 r"C:\Users\ayan\AppData\Roaming"),
                (r"C:\Windows\System32\drivers", r"D:\Archive"),
                (r"D:\Desktop\archive", r"C:\Boot")):
            self.assertFalse(
                validate_relocation(source, parent)["ok"],
                (source, parent))
        self.assertTrue(validate_relocation(
            r"C:\Users\ayan\Documents\archive",
            r"C:\Users\ayan\Archive")["ok"])

    def test_appdata_temp_stays_protected(self):
        # v1.24.1: CI fixtures moved out of Pester TestDrive
        # (AppData\Local\Temp) instead of weakening this rule.
        temp = (r"C:\Users\runneradmin\AppData\Local\Temp"
                r"\Pester_x\archive")
        self.assertFalse(
            validate_relocation(temp, r"D:\Archive")["ok"])
        self.assertFalse(validate_relocation(
            r"D:\Desktop\archive",
            r"C:\Users\runneradmin\AppData\Local\Temp\Pester_x"
        )["ok"])
        self.assertTrue(is_system_path(temp + r"\file.txt"))
        self.assertTrue(is_managed_path(temp + r"\file.txt"))


class SharedProtectionTests(unittest.TestCase):
    def test_storage_and_duplicates_share_segments(self):
        self.assertTrue(is_system_path(
            r"C:\Users\ayan\AppData\Local\app\x.exe"))
        self.assertTrue(is_system_path(r"D:\SteamLibrary\g\x.dll"))
        self.assertFalse(is_system_path(
            r"C:\Users\ayan\Documents\x.pdf"))
        self.assertFalse(is_system_path(r"D:\Photos\windows.jpg"))
        self.assertTrue(is_managed_path(
            r"C:\Users\ayan\AppData\Roaming\x.bin"))
        self.assertFalse(is_managed_path(
            r"C:\Users\ayan\Documents\x.bin"))


class StorageTests(unittest.TestCase):
    def test_category_traversal_sanitised(self):
        self.assertNotIn("/", sanitise_category("../../etc"))
        self.assertNotIn("\\", sanitise_category(r"C:\Windows"))
        self.assertEqual(sanitise_category("CON"), "Other")
        self.assertEqual(sanitise_category(".."), "Other")
        result = documents_plan({
            "root": r"C:\Users\a\Documents",
            "loose_files": [{
                "path": r"C:\Users\a\Documents\a.pdf",
                "category": "../../evil"}]})
        self.assertNotIn("..", result["moves"][0]["to"])

    def test_existing_destination_seeded(self):
        result = documents_plan({
            "root": r"C:\Users\a\Documents",
            "loose_files": [{
                "path": r"C:\Users\a\Documents\a.pdf"}],
            "existing_files": [
                r"C:\Users\a\Documents\Organised\PDFs"
                r"\2026\a.pdf"]}, today=date(2026, 1, 1))
        self.assertTrue(
            result["moves"][0]["to"].endswith(r"a-1.pdf"))
        scan = {
            "old_installers": [],
            "large_files": [{
                "path": r"D:\trip.mp4", "size_mb": 900,
                "age_days": 10}],
            "existing_files": [
                r"Organised\Videos\2025\trip.mp4"]}
        moves = organisation_plan(scan, today=date(2026, 1, 1))
        self.assertIn("(2)", moves[0]["to"])

    def test_winget_single_quote_escape_and_older_sibling(self):
        scan = {"apps": [
            {"name": "O'Brien $(evil); x", "size_mb": 500,
             "install_date": "2020-01-01"},
            {"name": "O'Brien $(evil); x", "size_mb": 600,
             "install_date": "2026-01-01"}]}
        candidates = analyse_storage(
            scan, today=date(2026, 12, 22))["app_candidates"]
        self.assertEqual(len(candidates), 1)
        self.assertIn("'O''Brien $(evil); x'",
                      candidates[0]["review_command"])


class DuplicatesTests(unittest.TestCase):
    def test_hash_must_be_64_hex(self):
        result = group_duplicate_files([
            {"path": r"D:\a\x.bin", "hash": "abc", "size_mb": 5},
            {"path": r"D:\b\x.bin", "hash": "abc", "size_mb": 5}])
        self.assertEqual(result["groups"], [])
        self.assertEqual(len(result["skipped"]), 2)

    def test_size_consistency(self):
        same_hash_two_sizes = group_duplicate_files([
            {"path": r"D:\a\x.bin", "hash": HASH,
             "size_bytes": 5 * 1024 * 1024},
            {"path": r"D:\b\x.bin", "hash": HASH,
             "size_bytes": 6 * 1024 * 1024}])
        self.assertEqual(same_hash_two_sizes["groups"], [])
        inconsistent = group_duplicate_files([
            {"path": r"D:\a\x.bin", "hash": HASH, "size_mb": 5,
             "size_bytes": 50 * 1024 * 1024},
            {"path": r"D:\b\x.bin", "hash": HASH, "size_mb": 5,
             "size_bytes": 50 * 1024 * 1024}])
        self.assertEqual(inconsistent["groups"], [])
        nan = group_duplicate_files([
            {"path": r"D:\a\x.bin", "hash": HASH,
             "size_mb": float("nan")}])
        self.assertEqual(nan["groups"], [])

    def test_existing_quarantine_file_seeded(self):
        scan = {"groups": [{
            "hash": HASH, "size_mb": 5,
            "files": [{"path": r"D:\a\x.bin"},
                      {"path": r"D:\b\x.bin"}]}],
            "existing_files": [
                r"D:\WinTune-Quarantine\2026-12-22\b\x.bin"]}
        result = duplicates_plan(scan, today=date(2026, 12, 22))
        self.assertTrue(
            result["plan"][0]["to"].endswith(r"x-1.bin"))


class MergeTests(unittest.TestCase):
    def _tree(self, td):
        src, dst = Path(td) / "Photos 2", Path(td) / "Photos"
        src.mkdir()
        dst.mkdir()
        return src, dst

    def test_dest_symlink_and_dir_taken_quarantine_seeded(self):
        with tempfile.TemporaryDirectory() as td:
            src, dst = self._tree(td)
            (src / "link.jpg").write_bytes(b"abcd")
            os.symlink(Path(td) / "missing", dst / "link.jpg")
            (src / "dirfile").write_bytes(b"zz")
            (dst / "dirfile").mkdir()
            (src / "dup.jpg").write_bytes(b"same")
            (dst / "orig.jpg").write_bytes(b"same")
            quarantine = (Path(td) / "WinTune-Quarantine"
                          / "Photos 2")
            quarantine.mkdir(parents=True)
            (quarantine / "dup.jpg").write_bytes(b"old!")
            (quarantine / "dup (2).jpg").write_bytes(b"old2")
            result = build_merge_plan([str(src)], str(dst))
            by_rel = {e["rel"]: e for e in result["entries"]}
            self.assertIn("(2)", by_rel["link.jpg"]["to"])
            self.assertIn("(2)", by_rel["dirfile"]["to"])
            self.assertIn("(3)", by_rel["dup.jpg"]["to"])
            self.assertEqual(
                result["summary"]["quarantine_bytes"], 4)

    def test_walk_errors_and_unhashable_skip(self):
        with tempfile.TemporaryDirectory() as td:
            src, dst = self._tree(td)
            (src / "a.jpg").write_bytes(b"1234")
            (dst / "a.jpg").write_bytes(b"5678")
            with mock.patch(
                    "wintune_next.merge_folders._sha256",
                    return_value=None):
                result = build_merge_plan([str(src)], str(dst))
            self.assertEqual(result["entries"][0]["action"],
                             "skip")
            real_walk = os.walk

            def broken_walk(root, onerror=None):
                onerror(OSError("denied", str(root)))
                yield from real_walk(root)

            with mock.patch(
                    "wintune_next.merge_folders.os.walk",
                    broken_walk):
                result = build_merge_plan([str(src)], str(dst))
            self.assertFalse(result["ok"])
            self.assertTrue(result["errors"])

    def test_cross_drive_free_space_wired(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "Photos 2"
            src.mkdir()
            (src / "a.jpg").write_bytes(b"x" * 100)
            result = build_merge_plan(
                [str(src)], r"D:\Photos",
                allow_cross_drive=True,
                destination_free_bytes=10)
            self.assertFalse(result["ok"])
            self.assertTrue(any(
                "free space" in r for r in result["refusals"]))


class ProfileTests(unittest.TestCase):
    def test_validation_strictness(self):
        base = example_profile()
        cases = []
        prof = copy.deepcopy(base)
        prof["settings"]["organiser"]["categories"]["CON"] = [".xyz"]
        cases.append(prof)
        prof = copy.deepcopy(base)
        prof["settings"]["organiser"]["categories"]["pdfs"] = [".xyz"]
        cases.append(prof)
        prof = copy.deepcopy(base)
        prof["apps"] = {"winget_ids": ["a..b"]}
        cases.append(prof)
        prof = copy.deepcopy(base)
        prof["settings"]["network"]["dns_servers"] = [
            "2606:4700:4700:0:0:0:0:1111",
            "2606:4700:4700::1111"]
        cases.append(prof)
        prof = copy.deepcopy(base)
        prof["notes"] = "see C:/Users/ayan/secret.txt"
        cases.append(prof)
        prof = copy.deepcopy(base)
        prof["notes"] = "password=hunter2"
        cases.append(prof)
        for prof in cases:
            self.assertFalse(validate_profile(prof)["valid"], prof)

    def test_duplicate_json_keys_refused(self):
        with self.assertRaises(ProfileError):
            load_profile_text(
                '{"kind": "wintune-profile", "kind": "x"}')

    def test_collect_current_state_non_dict_guards(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / "data").mkdir()
            (work / "data" / "network-audit.json").write_text(
                json.dumps({"dns": ["1.1.1.1"], "nic": "x"}))
            (work / "data" / "boot-audit.json").write_text(
                json.dumps({"startup_entries": "nope"}))
            prefs = work / "backups" / "profile"
            prefs.mkdir(parents=True)
            (prefs / "applied-preferences.json").write_text(
                json.dumps({"settings": ["nope"]}))
            state = collect_current_state(
                work, which=lambda name: None)
            self.assertIn("settings", state)

    def test_dns_order_matters_in_plan(self):
        prof = example_profile()
        current = {"settings": {"network": {
            "dns_servers": ["9.9.9.9", "1.1.1.1"]}}, "apps": []}
        result = plan_import(prof, current)
        dns = [i for i in result["items"]
               if i["id"] == "network.dns_servers"][0]
        self.assertEqual(dns["status"], "change")

    def test_apply_ok_reflects_failures_and_corrupt_prefs(self):
        prof = example_profile()
        current = {"settings": {}, "apps": []}
        with tempfile.TemporaryDirectory() as td:
            out = apply_import(
                prof, current, ["network.dns_servers"], td,
                system_executor=lambda item: {"ok": False,
                                              "message": "no"})
            self.assertFalse(out["ok"])
            applied = apply_import(
                prof, current, ["network.dns_servers"], td,
                system_executor=lambda item: {"ok": True,
                                              "message": "done"})
            back = undo_import(
                applied["journal_path"], td,
                system_undo=lambda entry: {"ok": False,
                                           "message": "no"})
            self.assertFalse(back["ok"])
        with tempfile.TemporaryDirectory() as td:
            prefs = Path(td) / "backups" / "profile"
            prefs.mkdir(parents=True)
            (prefs / "applied-preferences.json").write_text(
                "{corrupt")
            with self.assertRaises(ProfileError):
                apply_import(prof, current,
                             ["organiser.rules"], td)

    def test_install_fewer_results_not_success(self):
        prof = example_profile()
        current = {"settings": {}, "apps": []}
        with tempfile.TemporaryDirectory() as td:
            out = apply_import(
                prof, current, ["apps.winget_ids"], td,
                acknowledge_apps=True,
                app_installer=lambda ids: [
                    {"id": ids[0], "ok": True}])
            self.assertFalse(out["ok"])
            self.assertEqual(out["results"][0]["status"],
                             "partial")


class JournalDeclarativeTests(unittest.TestCase):
    def test_protected_separator_bypasses(self):
        for path in ("windows_update.enabled", "fire_wall.enabled",
                     "services.x.start_mode", "defender.enabled"):
            self.assertTrue(is_protected_path(path), path)

    def test_type_sensitive_equality(self):
        self.assertEqual(
            plan({"a": 1}, {"a": True}).actions[0].kind, "update")
        state = {"a": True}
        journal = apply_changes(state, [{"path": "a", "after": 1}])
        self.assertEqual(journal["entries"][0]["state"],
                         "verified")
        self.assertIs(type(state["a"]), int)

    def test_strict_journal_states(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "journal.json"
            write_journal({
                "schema": 1, "status": "applied",
                "entries": [{
                    "path": "a", "kind": "update", "before": 1,
                    "after": 2, "before_exists": True,
                    "after_exists": True, "state": "bogus",
                    "landed": True, "verified": False,
                    "undo": {"path": "a", "value": 1,
                             "exists": True}}]}, path)
            with self.assertRaises(CorruptJournalError):
                read_journal(path)
        journal = {"entries": [{"path": "a", "state": "pending"}],
                   "updated": None}
        with self.assertRaises(Exception):
            set_entry_state(journal, 0, "verified")

    def test_converged_with_refused_and_scalar(self):
        result = plan({"defender": {"enabled": False}}, {})
        self.assertFalse(result.is_converged)
        self.assertFalse(
            drift({"defender": {"enabled": False}}, {})
            ["converged"])
        self.assertTrue(verify({"defender": 0}, {}))
        with self.assertRaises(TypeError):
            plan(5, {})
        state, journal = apply_plan(
            {"a": 5}, plan({"a": {"b": 1}}, {"a": 5}))
        self.assertEqual(state, {"a": {"b": 1}})
        restored, problems = undo(state, journal)
        self.assertEqual(restored, {"a": 5})
        self.assertEqual(problems, [])
        with self.assertRaises(ValueError):
            apply_plan({}, Plan([Action(
                "defender.enabled", "create", None, False)]))


if __name__ == "__main__":
    unittest.main()
