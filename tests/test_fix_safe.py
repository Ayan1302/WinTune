"""v1.13.0: Fix what's safe + before/after proof + short summary."""
import json
import tempfile
import unittest
from pathlib import Path

from wintune_next.bridge import (
    SAFE_FIXES, Bridge, BridgeError, proof_lines)

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD = (ROOT / "dashboard.html").read_text(encoding="utf-8")


class FakeSafeExecutor:
    def __init__(self, fail_dns=False):
        self.calls = []
        self.fail_dns = fail_dns
        self.measured = 0
        self.organised = False

    def __call__(self, request):
        self.calls.append(request)
        action, phase = request["action"], request["phase"]
        if action == "measure":
            self.measured += 1
            if self.measured == 1:
                return {"ok": True, "metrics": {
                    "dns_ms": 68, "profile": "Public",
                    "nic_allow_turn_off": True,
                    "gateway_jitter_ms": 12, "gateway_loss_pct": 1}}
            return {"ok": True, "metrics": {
                "dns_ms": 9, "profile": "Private",
                "nic_allow_turn_off": False,
                "gateway_jitter_ms": 3, "gateway_loss_pct": 0}}
        if action == "organise" and phase == "plan":
            count = 0 if self.organised else (
                5 if request["params"]["target"] == "downloads" else 0)
            return {"ok": True, "message": "Preview only.",
                    "summary": {"count": count, "total_mb": 1,
                                "destination": "Organised",
                                "preview": [], "more": 0},
                    "plan": {"entries": [1] * count}}
        if action == "organise" and phase == "apply":
            self.organised = True
            return {"ok": True, "count": 5, "message": "Done.",
                    "journal_path": "x/backups/storage/a.json",
                    "undo_kind": "storage"}
        if action == "network" and phase == "plan":
            return {"ok": True, "message": "Preview only.",
                    "summary": {"count": 1, "total_mb": 0,
                                "destination": "x", "preview": [],
                                "more": 0}, "plan": {}}
        if action == "network" and phase == "apply":
            if self.fail_dns and \
                    request["params"]["change"] == "DnsServers":
                return {"ok": False, "message": "Stopped before "
                        "changing anything: test failure."}
            return {"ok": True, "message": "Done.",
                    "journal_path": "x/backups/network/a.json",
                    "undo_kind": "network"}
        if action == "undo":
            return {"ok": True, "message": "Undone."}
        return {"ok": True, "message": "ok"}


def make_bridge(executor, elevated=True, relaunch=None):
    tmp = tempfile.TemporaryDirectory()
    bridge = Bridge(Path(tmp.name), DASHBOARD, executor=executor,
                    elevated=elevated, relaunch_elevated=relaunch)
    bridge._tmp = tmp
    return bridge


class TestFixSafe(unittest.TestCase):
    def test_allowlist_excludes_bulk_decisions(self):
        self.assertEqual(set(SAFE_FIXES), {
            "dns", "profile", "nic", "organise-downloads",
            "organise-documents"})
        bridge = make_bridge(FakeSafeExecutor())
        for bad in ("duplicates", "relocate", "boot", "custom-path"):
            with self.assertRaises(BridgeError):
                bridge.handle({"action": "fix-safe", "phase": "plan",
                               "fixes": [bad]})

    def test_combined_preview_excludes_tidy_and_apply_proves(self):
        executor = FakeSafeExecutor()
        bridge = make_bridge(executor)
        plan = bridge.handle({
            "action": "fix-safe", "phase": "plan",
            "fixes": ["dns", "profile", "nic",
                      "organise-downloads", "organise-documents"],
            "before": {"dns_ms": 999, "evil_path": r"C:\Users\ayan",
                       "profile": "Public"}})
        ids = [f["id"] for f in plan["fixes"]]
        self.assertEqual(ids, ["organise-downloads", "profile",
                               "dns", "nic"])  # NIC last
        self.assertEqual([e["id"] for e in plan["excluded"]],
                         ["organise-documents"])
        self.assertNotIn("plan", json.dumps(plan["fixes"]))
        self.assertNotIn("evil_path", plan["before"])
        self.assertTrue(plan["exclusions"])
        # Apply needs confirm + single-use plan.
        with self.assertRaises(BridgeError):
            bridge.handle({"action": "fix-safe", "phase": "apply",
                           "plan_id": plan["plan_id"]})
        result = bridge.handle({"action": "fix-safe", "phase": "apply",
                                "confirm": True,
                                "plan_id": plan["plan_id"]})
        self.assertTrue(all(r["ok"] for r in result["results"]))
        proof = "\n".join(result["proof"])
        self.assertIn("Web addresses: 68 ms -> 9 ms (faster)", proof)
        self.assertIn("Loose files in Downloads: 5 -> 0", proof)
        self.assertIn("Home network profile: Public -> Private", proof)
        self.assertIn("Ping steadiness", proof)
        self.assertIn("Safe fixes: 4 of 4 done",
                      result["summary_lines"][0])
        with self.assertRaises(BridgeError):
            bridge.handle({"action": "fix-safe", "phase": "apply",
                           "confirm": True,
                           "plan_id": plan["plan_id"]})

    def test_partial_failure_continues_and_is_honest(self):
        bridge = make_bridge(FakeSafeExecutor(fail_dns=True))
        plan = bridge.handle({"action": "fix-safe", "phase": "plan",
                              "fixes": ["dns", "organise-downloads"]})
        result = bridge.handle({"action": "fix-safe", "phase": "apply",
                                "confirm": True,
                                "plan_id": plan["plan_id"]})
        by_id = {r["id"]: r for r in result["results"]}
        self.assertFalse(by_id["dns"]["ok"])
        self.assertTrue(by_id["organise-downloads"]["ok"])
        self.assertIn("3 of", result["message"]) if False else \
            self.assertIn("1 of 2 done", result["message"])
        self.assertIn("Not done", result["message"])

    def test_admin_grouped_once_and_apply_blocked_unelevated(self):
        executor = FakeSafeExecutor()
        bridge = make_bridge(executor, elevated=False,
                             relaunch=lambda: None)
        plan = bridge.handle({"action": "fix-safe", "phase": "plan",
                              "fixes": ["dns", "profile",
                                        "organise-downloads"]})
        self.assertTrue(plan["requires_admin"])
        self.assertTrue(plan["can_elevate"])
        calls = len(executor.calls)
        refused = bridge.handle({"action": "fix-safe",
                                 "phase": "apply", "confirm": True,
                                 "plan_id": plan["plan_id"]})
        self.assertFalse(refused["ok"])
        self.assertTrue(refused["requires_admin"])
        self.assertEqual(len(executor.calls), calls)  # nothing applied

    def test_undo_all_reverse_partial(self):
        bridge = make_bridge(FakeSafeExecutor())
        work = Path(bridge._tmp.name)
        result = bridge.handle({
            "action": "undo-all", "phase": "apply", "confirm": True,
            "items": [
                {"title": "A", "kind": "storage",
                 "journal_path": str(work / "backups/storage/a.json")},
                {"title": "B", "kind": "network",
                 "journal_path": str(work / "backups/network/b.json")}]})
        self.assertEqual([r["title"] for r in result["results"]],
                         ["B", "A"])
        self.assertIn("2 of 2 undone", result["message"])

    def test_proof_honest_about_variance(self):
        lines = proof_lines({"dns_ms": 20, "gateway_jitter_ms": 5},
                            {"dns_ms": 21, "gateway_jitter_ms": 9},
                            ["dns", "nic"])
        text = "\n".join(lines)
        self.assertIn("about the same", text)
        self.assertIn("not steadier", text)
        self.assertNotIn("faster)", text)


class TestDashboardSummaryAndDegrade(unittest.TestCase):
    def test_short_summary_and_fix_safe_ui_present(self):
        for needle in ("Short summary", "Copy short summary "
                       "(safe to share)", "redactSummaryText",
                       "[path removed]", "[address removed]",
                       "Fix what&rsquo;s safe",
                       "Preview safe fixes (changes nothing)",
                       "data-fix-safe-apply", "data-fix-safe-undo-all",
                       "before &rarr; after proof",
                       "deliberately left out"):
            self.assertIn(needle, DASHBOARD)

    def test_no_bridge_degrades_and_demo_explains(self):
        self.assertIn("Buttons need WinTune.exe", DASHBOARD)
        self.assertIn("nothing to fix here", DASHBOARD)
        self.assertIn("window.WINTUNE_BRIDGE = "
                      "/*__WINTUNE_BRIDGE__*/null", DASHBOARD)

    def test_measure_action_wired_in_ps(self):
        script = (ROOT / "bridge-actions.ps1").read_text(
            encoding="utf-8")
        for needle in ("Invoke-WTBridgeMeasure", "Resolve-DnsName",
                       "gateway_jitter_ms", "nic_allow_turn_off",
                       "'measure' { Invoke-WTBridgeMeasure $req }"):
            self.assertIn(needle, script)


if __name__ == "__main__":
    unittest.main()
