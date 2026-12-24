"""v1.26-v1.28: measure, undo discovery, boot culprits, drift,
support bundle. All read-only except measure bookkeeping + the
local support zip; nothing here touches a real system."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from wintune_next.boot import aggregate_culprits, analyse_boot
from wintune_next.measure import (MeasureError, compare,
                                  record_sample)
from wintune_next.support_bundle import (build_support_data,
                                         write_support_bundle)
from wintune_next.undo_discovery import discover_journals, undo_plan


def sample(boot, sec=80, ram=6000, procs=250):
    return {"boot_time": boot, "boot_seconds": sec,
            "available_ram_mb": ram, "process_count": procs,
            "username": "should-not-be-stored",
            "path": r"C:\Users\someone\secret.txt"}


class MeasureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_dedupes_same_boot_and_strips_identity(self):
        record_sample(self.work, sample("2026-12-20T09:00"),
                      label="before")
        out = record_sample(self.work, sample("2026-12-20T09:00",
                                              sec=70),
                            label="before")
        self.assertTrue(out["updated"])
        self.assertEqual(out["count"], 1)
        text = (self.work / "backups/measure/measure.json") \
            .read_text()
        self.assertNotIn("someone", text)
        self.assertNotIn("username", text)

    def test_compare_needs_three_boots_each_side(self):
        for i, sec in enumerate((90, 88, 92)):
            record_sample(self.work, sample(f"b{i}", sec=sec),
                          label="before")
        record_sample(self.work, sample("a0", sec=60), label="after")
        from wintune_next.measure import load_measure
        result = compare(load_measure(self.work)["entries"])
        self.assertFalse(result["enough"])
        self.assertEqual(
            result["metrics"]["boot_seconds"]["verdict"],
            "not enough data")
        for i, sec in enumerate((62, 58), start=1):
            record_sample(self.work, sample(f"a{i}", sec=sec),
                          label="after")
        result = compare(load_measure(self.work)["entries"])
        self.assertTrue(result["enough"])
        boot = result["metrics"]["boot_seconds"]
        self.assertEqual((boot["before_median"],
                          boot["after_median"]), (90, 60))
        self.assertEqual(boot["verdict"], "better")

    def test_empty_sample_refused_and_corrupt_store_untouched(self):
        with self.assertRaises(MeasureError):
            record_sample(self.work, {"boot_time": "x"})
        path = self.work / "backups/measure/measure.json"
        path.parent.mkdir(parents=True)
        path.write_text("{broken")
        with self.assertRaises(MeasureError):
            record_sample(self.work, sample("b1"))
        self.assertEqual(path.read_text(), "{broken")


class UndoDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        backups = self.work / "backups"
        (backups / "network").mkdir(parents=True)
        (backups / "merge").mkdir()
        (backups / "history").mkdir()
        (backups / "mystery").mkdir()
        (backups / "network" / "network-1.json").write_text(
            json.dumps({"status": "applied"}))
        (backups / "merge" / "merge-1.json").write_text(
            json.dumps({"status": "undone"}))
        (backups / "history" / "history.json").write_text("{}")
        (backups / "mystery" / "x.json").write_text("{}")

    def tearDown(self):
        self.tmp.cleanup()

    def test_discovers_known_skips_done_and_unknown(self):
        found = discover_journals(self.work)
        self.assertEqual([j["kind"] for j in found["undoable"]],
                         ["network"])
        self.assertEqual(found["undoable"][0]["undo_function"],
                         "Undo-WTNetworkApply")
        reasons = " ".join(s["reason"] for s in found["skipped"])
        self.assertIn("already undone", reasons)
        self.assertIn("unknown fix type", reasons)

    def test_last_and_all_plan(self):
        self.assertEqual(len(undo_plan(self.work, "last")["items"]), 1)
        self.assertEqual(len(undo_plan(self.work, "all")["items"]), 1)
        with self.assertRaises(ValueError):
            undo_plan(self.work, "everything")


class BootCulpritTests(unittest.TestCase):
    def test_frequency_beats_one_off_spike(self):
        culprits = (
            [{"name": "RepeatApp", "degradation_ms": 2000}] * 5
            + [{"name": "OneOff", "degradation_ms": 9000}])
        rows = aggregate_culprits(culprits, boot_count=14)
        self.assertEqual(rows[0]["name"], "RepeatApp")
        self.assertEqual(rows[0]["frequency"], "5 of 14 boots")
        self.assertEqual(rows[0]["median_added_sec"], 2.0)
        self.assertIn("typically +2.0s", rows[0]["plain"])

    def test_analyse_boot_includes_culprits(self):
        result = analyse_boot({
            "boot_history": [{"boot_time_ms": 80000}],
            "degradation_culprits": [
                {"name": "Svc", "degradation_ms": 3100}],
            "startup_entries": []})
        self.assertEqual(result["boot_culprits"][0]["name"], "Svc")


class SupportBundleTests(unittest.TestCase):
    def test_bundle_redacts_and_caps(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "results.txt").write_text(
                "Error at C:\\Users\\ayan\\file.txt for "
                "ayan@example.com\n" + "failed line\n" * 100)
            data = build_support_data(work, system_info={
                "windows_version": "Windows 11", "ram_total_mb": 16384,
                "username": "ayan", "ssid": "HomeWiFi"})
            text = json.dumps(data)
            self.assertNotIn("ayan@example.com", text)
            self.assertNotIn("HomeWiFi", text)
            self.assertLessEqual(len(data["recent_errors"]), 60)
            dest = write_support_bundle(work)
            with zipfile.ZipFile(dest) as zf:
                self.assertEqual(sorted(zf.namelist()),
                                 ["README.txt", "support.json"])


if __name__ == "__main__":
    unittest.main()
