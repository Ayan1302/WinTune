import tempfile
import threading
import unittest
from pathlib import Path

from wintune_next.bridge import Bridge, BridgeError, proof_lines
from wintune_next.hardening import (
    SingleInstanceLock, free_space_ok, is_cloud_placeholder,
    partial_copy_recovery, path_issues, preflight_files,
    undo_recovery_message, variance_message)

ROOT = Path(__file__).resolve().parent.parent


class TestHardening(unittest.TestCase):
    def test_single_instance_lock_blocks_second_and_releases(self):
        with tempfile.TemporaryDirectory() as td:
            a = SingleInstanceLock(Path(td))
            b = SingleInstanceLock(Path(td))
            self.assertTrue(a.acquire())
            self.assertFalse(b.acquire())
            a.release()
            self.assertTrue(b.acquire())
            b.release()

    def test_stale_lock_reclaimed(self):
        with tempfile.TemporaryDirectory() as td:
            lock = SingleInstanceLock(Path(td))
            lock.path.write_text("999999999")
            self.assertTrue(lock.acquire())
            lock.release()

    def test_long_path_and_emoji(self):
        long = "C:\\" + "a" * 270 + "\\file.txt"
        self.assertEqual(path_issues(long)[0]["code"], "long_path")
        self.assertEqual(path_issues("C:\\Users\\x\\🎮 game 🎮.txt"), [])
        self.assertTrue(path_issues("C:\\x\\name "))

    def test_placeholder_attrs(self):
        self.assertTrue(is_cloud_placeholder(Path("x"), attrs=0x400000))
        self.assertFalse(is_cloud_placeholder(Path("x"), attrs=0x20))

    def test_preflight_skips_long_continues_rest(self):
        with tempfile.TemporaryDirectory() as td:
            good = Path(td) / "ok.txt"
            good.write_text("hi")
            out = preflight_files([str(good), "C:\\" + "a" * 270])
            self.assertEqual(out["ready"], [str(good)])
            self.assertEqual(len(out["skipped"]), 1)

    def test_free_space(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertFalse(free_space_ok(Path(td), 10**18)["ok"])
            self.assertTrue(free_space_ok(Path(td), 1)["ok"])

    def test_undo_recovery_messages(self):
        # Pester contract: missing journal error starts 'Journal not found'
        self.assertIn("Journal not found", undo_recovery_message(
            "backups/x.json", False))
        ps = (ROOT / "lib" / "Hardening.ps1").read_text()
        self.assertIn("Journal not found:", ps)
        self.assertIn("renamed", undo_recovery_message(
            "backups/x.json", True, False, "D:\\gone"))
        self.assertIsNone(undo_recovery_message("j", True, True))

    def test_partial_and_variance_copy(self):
        self.assertIn("partial copy", partial_copy_recovery(
            "j.json", "C:\\a", "D:\\a"))
        self.assertIn("vary", variance_message("B", "C"))
        lines = proof_lines({"overall_grade": "B"},
                            {"overall_grade": "C"}, [])
        self.assertTrue(any("vary" in line for line in lines))

    def test_bridge_double_apply_guard(self):
        bridge = Bridge(Path(tempfile.mkdtemp()), "<html></html>",
                        executor=lambda req: {"ok": True})
        bridge._apply_lock.acquire()
        try:
            with self.assertRaises(BridgeError) as ctx:
                bridge.handle({"action": "undo", "phase": "apply",
                               "confirm": True, "kind": "storage",
                               "journal_path": "x/backups/y.json"})
            self.assertEqual(ctx.exception.status, 409)
            self.assertIn("already applying", ctx.exception.message)
        finally:
            bridge._apply_lock.release()

    def test_ps_and_dashboard_guards_present(self):
        hardening = (ROOT / "lib/Hardening.ps1").read_text()
        for needle in ("Test-WTCloudPlaceholder", "Test-WTFileLocked",
                       "Start-WTSleepGuard", "SetThreadExecutionState",
                       "Get-WTUndoRecoveryMessage",
                       "Write-WTPartialCopyRecovery"):
            self.assertIn(needle, hardening)
        storage = (ROOT / "lib/Storage.ps1").read_text()
        self.assertIn("Get-WTPreflightSkip", storage)
        self.assertIn("'skipped'", storage)
        relocate = (ROOT / "lib/Relocate.ps1").read_text()
        self.assertIn("Start-WTSleepGuard", relocate)
        self.assertIn("Write-WTPartialCopyRecovery", relocate)
        dash = (ROOT / "dashboard.html").read_text()
        self.assertIn("bridgeApplyInProgress", dash)
        commands = (ROOT / "commands.ps1").read_text()
        self.assertIn("commands.ps1", commands)
        self.assertIn("Move-WTFolder", commands)


if __name__ == "__main__":
    unittest.main()
