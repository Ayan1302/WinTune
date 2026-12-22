import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wintune_next.benchmark import compare_benchmarks, summarise_runs
from wintune_next.budgets import budget_report, evaluate_budgets
from wintune_next.bundle import (build_bundle, diff_bundles, import_plan,
                                 validate_bundle)
from wintune_next.declarative import apply_plan, drift, plan, undo, verify
from wintune_next.idle import audit_idle, categorise
from wintune_next.vision_demo import run_vision_demo, synthetic_state


class TestDeclarative(unittest.TestCase):
    def setUp(self):
        self.desired, self.current = synthetic_state()

    def test_plan_diff_and_protected_refusal(self):
        p = plan(self.desired, self.current)
        paths = [a.path for a in p.changes]
        self.assertIn("power.plan", paths)
        self.assertIn("network.dns", paths)
        self.assertEqual([a.path for a in p.refused], ["defender.disable"])
        self.assertFalse(p.is_converged)

    def test_apply_verify_idempotent(self):
        p = plan(self.desired, self.current)
        state, journal = apply_plan(self.current, p)
        self.assertEqual(journal.status, "applied")
        self.assertEqual(verify(self.desired, state), ["defender.disable: protected; desired state cannot be verified as applied"])
        # Idempotency: planning again yields zero changes.
        again=plan(self.desired, state); self.assertEqual(again.changes, []); self.assertFalse(again.is_converged)  # protected refusal remains
        # Unmanaged state untouched.
        self.assertEqual(state["unmanaged"], {"leave": "me alone"})
        # Original not mutated.
        self.assertEqual(self.current["power"]["plan"], "high-performance")

    def test_crash_rolls_back_from_journal(self):
        p = plan(self.desired, self.current)
        state, journal = apply_plan(self.current, p, fail_at=2)
        self.assertEqual(journal.status, "rolled-back")
        self.assertEqual(state, self.current)

    def test_undo_restores_and_verifies(self):
        p = plan(self.desired, self.current)
        state, journal = apply_plan(self.current, p)
        restored, problems = undo(state, journal)
        self.assertEqual(problems, [])
        self.assertEqual(restored, self.current)

    def test_drift_severity(self):
        report = drift(self.desired, self.current)
        self.assertFalse(report["converged"])
        self.assertGreaterEqual(report["high"], 2)  # startup/dns/profile/power
        self.assertEqual(report["refused_protected"], ["defender.disable"])


class TestBudgets(unittest.TestCase):
    def test_breach_with_culprit_and_compliance(self):
        series = {"boot_sec": [{"value": 50}, {"value": 52},
                               {"value": 95, "culprit": "ChatApp"},
                               {"value": 98, "culprit": "ChatApp"}] * 3}
        [result] = [r for r in evaluate_budgets(series)
                    if r.metric == "boot_sec"]
        self.assertEqual(result.status, "breach")
        self.assertEqual(result.culprits, ["ChatApp"])
        self.assertLess(result.compliance_pct, 100)

    def test_no_data_is_honest(self):
        report = budget_report({})
        self.assertEqual(report["measured"], 0)
        self.assertIn("no budgets", report["score"])


class TestBundle(unittest.TestCase):
    def setUp(self):
        self.bundle = build_bundle(
            config={"power": {"plan": "balanced", "fastStartup": False}},
            apps=["Git.Git", "Valve.Steam"],
            settings={"gaming": {"gameMode": True}})

    def test_valid_bundle(self):
        self.assertEqual(validate_bundle(self.bundle), [])

    def test_secrets_and_bad_ids_rejected(self):
        bad = json.loads(json.dumps(self.bundle))
        bad["apps"] = ["not-a-winget-id"]
        bad["settings"]["password"] = "hunter2"
        problems = " ".join(validate_bundle(bad))
        self.assertIn("winget", problems)
        self.assertIn("secrets", problems)

    def test_diff_and_import_plan_idempotent(self):
        v2 = json.loads(json.dumps(self.bundle))
        v2["apps"].append("Microsoft.PowerToys")
        diff = diff_bundles(self.bundle, v2)
        self.assertEqual(diff["apps_added"], ["Microsoft.PowerToys"])
        fresh = import_plan(self.bundle, {}, installed_apps=["Git.Git"])
        self.assertTrue(fresh["valid"])
        self.assertEqual(fresh["apps_to_install"], ["Valve.Steam"])
        converged = import_plan(
            self.bundle,
            {"config": self.bundle["config"],
             "settings": self.bundle["settings"]},
            installed_apps=self.bundle["apps"])
        self.assertTrue(converged["converged"])


class TestBenchmark(unittest.TestCase):
    def test_helped_hurt_noise(self):
        result = compare_benchmarks(
            before={"boot_sec": [70, 72, 71, 73, 70, 72, 71, 74],
                    "idle_ram_mb": [7000, 7100, 7050, 6950, 7000, 7100, 7050, 7000],
                    "fps_p1_low": [90, 92, 91, 93, 90, 92, 91, 90] * 4},
            after={"boot_sec": [52, 54, 53, 52, 54, 53, 52, 53],
                   "idle_ram_mb": [7050, 7000, 7100, 7000, 7050, 6950, 7000, 7100],
                   "fps_p1_low": [105, 107, 106, 108, 105, 107, 106, 105] * 4})
        self.assertEqual(result["metrics"]["boot_sec"]["verdict"], "helped")
        self.assertEqual(result["metrics"]["idle_ram_mb"]["verdict"],
                         "within-noise")
        self.assertEqual(result["metrics"]["fps_p1_low"]["verdict"], "helped")

    def test_repeatability_flag(self):
        self.assertTrue(summarise_runs([50, 51, 49, 50])["repeatable"])
        self.assertFalse(summarise_runs([20, 90, 30, 120])["repeatable"])


class TestIdle(unittest.TestCase):
    def test_categories_and_safety(self):
        self.assertEqual(categorise("MsMpEng"), "essential")
        self.assertEqual(categorise("ChatAppUpdater"), "background-helper")
        self.assertEqual(categorise("Discord"), "user-chosen")
        self.assertEqual(categorise("MysteryProcess"), "unknown")
        result = audit_idle([
            {"name": "MsMpEng (Defender)", "ram_mb": 340, "cpu_pct": 0.4},
            {"name": "svchost (services)", "ram_mb": 1400, "cpu_pct": 0.8},
            {"name": "ChatAppUpdater", "ram_mb": 180, "cpu_pct": 0.9},
            {"name": "Discord", "ram_mb": 620, "cpu_pct": 0.5},
        ])
        self.assertGreater(result["essential_floor_mb"], 1000)
        self.assertEqual(result["actionable_bloat_mb"], 180)
        text = " ".join(f["suggestion"] for f in result["findings"]).lower()
        self.assertNotIn("uninstall defender", text)
        self.assertNotIn("disable service", text.replace(
            "do not uninstall or disable services", ""))


class TestVisionDemo(unittest.TestCase):
    def test_demo_story(self):
        with tempfile.TemporaryDirectory() as d:
            report = run_vision_demo(Path(d) / "vision")
            decl = report["declarative"]
            self.assertEqual(len(decl["verify_after_apply"]), 1)  # protected refusal is honest, not converged
            self.assertEqual(decl["idempotent_replan_changes"], 0)
            self.assertTrue(decl["undo_restores_original"])
            self.assertTrue(decl["crash_rollback_restores_original"])
            self.assertIn("defender.disable", decl["refused_protected"])
            self.assertTrue(report["budgets"]["breaches"])
            self.assertTrue(report["bundle"]["valid"])
            self.assertIn("boot_sec", report["benchmark"]["helped"])
            self.assertTrue((Path(d) / "vision" / "VISION-DEMO.md").exists())


if __name__ == "__main__":
    unittest.main()
