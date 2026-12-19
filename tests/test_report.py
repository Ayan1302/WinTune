"""Tests for the unified health report, evidence pack, profiles, and
bundle round-trip polish (Phases 2-4 workstream). Stdlib only."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from wintune_next import __version__
from wintune_next.bundle import (BundleError, build_bundle, export_bundle,
                                 import_bundle, round_trip_validate,
                                 validate_bundle)
from wintune_next.cli import main
from wintune_next.evidence import (build_evidence_pack,
                                   render_evidence_markdown,
                                   traceroute_highlights,
                                   write_evidence_pack)
from wintune_next.profiles import (ProfileError, apply_profile_to_config,
                                   get_profile, list_profiles,
                                   profile_diff, validate_profile)
from wintune_next.report import (build_health_report, demo_health_report,
                                 drift_summary, load_data_dir,
                                 render_health_dashboard,
                                 write_health_report)

ROOT = Path(__file__).resolve().parent.parent


def probes(endpoint, rtts, load="idle", hour=15, medium="ethernet"):
    return [{"time": f"2026-12-05T{hour:02d}:{i % 60:02d}:00",
             "endpoint": endpoint, "rtt_ms": rtt, "load": load,
             "medium": medium} for i, rtt in enumerate(rtts)]


def run_cli(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = main(argv)
    return rc, out.getvalue()


class TestHealthReport(unittest.TestCase):
    def test_demo_report_structure_verdict_first(self):
        report = demo_health_report(generated="2026-12-19T10:00:00")
        self.assertEqual(report["kind"], "wintune-health-report")
        self.assertEqual(report["tool_version"], __version__)
        self.assertTrue(report["redacted"])
        verdict = report["verdict"]
        self.assertIn(verdict["status"],
                      ("healthy", "attention", "critical", "no-data"))
        self.assertTrue(verdict["headline"])
        self.assertTrue(verdict["issues"])  # planted story has issues
        severities = [i["severity"] for i in verdict["issues"]]
        order = ["critical", "high", "medium", "low"]
        self.assertEqual(severities,
                         sorted(severities, key=order.index))
        for section in ("boot", "memory", "network", "idle", "budgets",
                        "drift", "recommendations", "data_quality"):
            self.assertIn(section, report)
        self.assertEqual(
            set(report["data_quality"]["sections"].values()),
            {"measured"})
        self.assertIn("ChatApp", report["memory"]["leaking"])
        self.assertTrue(report["budgets"]["breaches"])
        json.dumps(report)  # must be JSON-serialisable as-is

    def test_empty_report_is_no_data_not_healthy(self):
        report = build_health_report()
        self.assertEqual(report["verdict"]["status"], "no-data")
        self.assertEqual(report["network"]["status"], "no-data")
        self.assertEqual(report["idle"]["status"], "no-data")
        self.assertEqual(report["drift"]["status"], "no-data")
        html = render_health_dashboard(report)
        self.assertIn("no-data", html)

    def test_redaction_no_usernames_paths_or_addresses_leak(self):
        report = build_health_report(
            boots=[{"Time": "2026-12-01T08:00:00", "TotalSec": 55.0,
                    "MainPathSec": 25.0, "PostBootSec": 30.0,
                    "Culprits": r"C:\Users\ayan\ChatApp.exe +9.0s",
                    "Flag": ""}] * 6,
            startup=[{"Name": "ChatApp",
                      "Command": r"C:\Users\ayan\AppData\ChatApp.exe",
                      "Enabled": True, "Source": "HKCU Run"}],
            config={"startup": {"disable": ["*ChatApp*"], "keep": []},
                    "network": {"endpoints":
                                ["valorant-mumbai=203.0.113.55"]}},
            audit={"wifi": {"connected": True, "ssid": "AyanHomeWiFi",
                            "band": "5 GHz", "signal_dbm": -60},
                   "gateway": "192.168.1.1",
                   "dns": {"servers": ["192.168.1.1"]}},
            network_samples=probes("gateway", [3.0] * 20)
            + probes("valorant-mumbai", [20.0] * 20),
            desired={"network": {"dns": ["1.1.1.1"]}},
            current={"network": {"dns": ["192.168.1.1"]}},
            usernames=["ayan"], computer_names=["AYAN-PC"])
        blob = json.dumps(report)
        html = render_health_dashboard(report)
        for secret in ("ayan", "AYAN-PC", "AyanHomeWiFi", "203.0.113.55",
                       "192.168.1.1", r"C:\Users", "AppData"):
            self.assertNotIn(secret, blob)
            self.assertNotIn(secret, html)
        # Numbers and labels survive redaction.
        self.assertIn("valorant-mumbai", blob)
        self.assertIn("ChatApp", blob)

    def test_dashboard_self_contained_light_dark(self):
        html = render_health_dashboard(demo_health_report())
        self.assertIn("prefers-color-scheme:dark", html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("<script", html)
        self.assertIn("WinTune health report", html)

    def test_write_health_report_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_health_report(demo_health_report(), tmp)
            self.assertEqual(paths["json"].name, "health-report.json")
            self.assertEqual(paths["html"].name, "dashboard.html")
            loaded = json.loads(paths["json"].read_text(
                encoding="utf-8"))
            self.assertEqual(loaded["kind"], "wintune-health-report")
            self.assertIn("<!doctype html>",
                          paths["html"].read_text(encoding="utf-8"))

    def test_load_data_dir_sample_data(self):
        kwargs = load_data_dir(ROOT / "sample-data")
        self.assertTrue(kwargs["boots"])
        self.assertTrue(kwargs["network_samples"])
        report = build_health_report(**kwargs)
        self.assertEqual(report["data_quality"]["sections"]["boot"],
                         "measured")
        with self.assertRaises(FileNotFoundError):
            load_data_dir(ROOT / "does-not-exist")


class TestDriftSeverity(unittest.TestCase):
    def test_severity_levels(self):
        desired = {
            "defender": {"disable": True},            # refused: critical
            "network": {"dns": ["1.1.1.1"], "profile": "Private"},
            "power": {"plan": "balanced"},            # medium
            "maintenance": {"tempOlderThanDays": 7},  # low (missing)
        }
        current = {"network": {"dns": ["192.168.1.1"],
                               "profile": "Public"},
                   "power": {"plan": "high-performance"}}
        drift = drift_summary(desired, current)
        self.assertEqual(drift["by_severity"]["critical"], 1)
        self.assertGreaterEqual(drift["by_severity"]["high"], 2)
        self.assertEqual(drift["by_severity"]["medium"], 1)
        self.assertEqual(drift["by_severity"]["low"], 1)
        self.assertFalse(drift["converged"])
        self.assertEqual(drift["items"][0]["severity"], "critical")

    def test_converged_and_no_data(self):
        state = {"power": {"plan": "balanced"}}
        self.assertTrue(drift_summary(state, dict(state))["converged"])
        self.assertEqual(drift_summary(None, None)["status"], "no-data")

    def test_startup_drift_derived_from_config(self):
        report = build_health_report(
            startup=[{"Name": "ChatApp", "Command": "chat.exe",
                      "Enabled": True, "Source": "HKCU Run"},
                     {"Name": "OneDrive", "Command": "onedrive.exe",
                      "Enabled": False, "Source": "HKCU Run"}],
            config={"startup": {"disable": ["*ChatApp*"],
                                "keep": ["OneDrive"]}})
        self.assertEqual(report["drift"]["drift_count"], 2)
        self.assertEqual(report["drift"]["by_severity"]["high"], 2)


class TestEvidencePack(unittest.TestCase):
    def test_loaded_only_is_home_queueing_not_isp_fault(self):
        samples = (probes("gateway", [3.0] * 60)
                   + probes("valorant-mumbai", [20.0] * 60)
                   + probes("valorant-mumbai", [180.0] * 60, load="up"))
        pack = build_evidence_pack(
            samples, background=[{"process": "GameUpdater",
                                  "upload_mbps": 17.5,
                                  "download_mbps": 2.0,
                                  "when": "evenings"}])
        verdict = pack["verdict"]
        self.assertEqual(verdict["primary_suspect"], "home-queueing")
        self.assertFalse(verdict["isp_escalation_warranted"])
        self.assertEqual(pack["idle_vs_loaded"]["worst"]["grade"], "F")
        markdown = render_evidence_markdown(pack)
        self.assertIn("NOT claiming", markdown)
        self.assertIn("not presented as an ISP fault", markdown)
        self.assertIn("SQM", markdown)
        self.assertIn("GameUpdater", markdown)

    def test_evening_idle_degradation_is_escalation_grade(self):
        samples = (probes("gateway", [3.0] * 80, hour=15)
                   + probes("gateway", [3.0] * 80, hour=21)
                   + probes("valorant-mumbai", [20.0] * 80, hour=15)
                   # Evening idle: slower AND lossy, gateway clean.
                   + probes("valorant-mumbai",
                            [65.0] * 70 + [None] * 10, hour=21))
        pack = build_evidence_pack(samples)
        self.assertEqual(pack["verdict"]["primary_suspect"],
                         "isp-or-routing")
        self.assertTrue(pack["verdict"]["isp_escalation_warranted"])
        self.assertTrue(pack["gateway_check"]["clean"])
        evening = pack["evening_degradation"]["evening"]
        self.assertGreater(evening["median_delta_ms"], 10)

    def test_bad_gateway_localises_inside_house(self):
        samples = (probes("gateway", [3.0, 60.0] * 40, medium="wifi")
                   + probes("valorant-mumbai", [20.0, 90.0] * 40,
                            medium="wifi"))
        pack = build_evidence_pack(samples)
        self.assertEqual(pack["verdict"]["primary_suspect"], "local-link")
        self.assertFalse(pack["verdict"]["isp_escalation_warranted"])

    def test_insufficient_data_says_so(self):
        pack = build_evidence_pack(probes("valorant-mumbai", [20.0] * 5))
        self.assertEqual(pack["verdict"]["primary_suspect"],
                         "inconclusive")
        self.assertFalse(pack["verdict"]["isp_escalation_warranted"])
        self.assertTrue(pack["collect_next"])

    def test_traceroute_highlights_and_private_masking(self):
        from wintune_next.network import parse_traceroute_text
        hops = parse_traceroute_text(
            " 1  2 ms  3 ms  2 ms  192.168.1.1\n"
            " 2  * * * Request timed out.\n"
            " 3  40 ms  41 ms  40 ms  isp-hop.example (203.0.113.9)\n")
        result = traceroute_highlights(hops)
        self.assertEqual(result["hops"][0]["host"], "<gateway>")
        self.assertGreaterEqual(result["biggest_step"]["delta_ms"], 15)
        self.assertTrue(any("rate-limiting" in n
                            for n in result["notes"]))

    def test_write_evidence_pack_files(self):
        pack = build_evidence_pack(
            probes("gateway", [3.0] * 60)
            + probes("valorant-mumbai", [20.0] * 60), synthetic=True)
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_evidence_pack(pack, tmp)
            markdown = paths["markdown"].read_text(encoding="utf-8")
            self.assertIn("SYNTHETIC DEMO DATA", markdown)
            loaded = json.loads(paths["json"].read_text(
                encoding="utf-8"))
            self.assertEqual(loaded["kind"],
                             "wintune-isp-evidence-pack")


class TestProfiles(unittest.TestCase):
    BASE = {"power": {"plan": "balanced"},
            "memory": {"alertAppMB": 2500},
            "startup": {"disable": [], "keep": ["OneDrive"]},
            "safety": {"createRestorePoint": True}}

    def test_list_and_show(self):
        names = [p["name"] for p in list_profiles()]
        self.assertEqual(names, ["balanced", "battery", "gaming"])
        gaming = get_profile("gaming")
        self.assertIn("power.plan", gaming["keys"])
        self.assertEqual(validate_profile("gaming"), [])
        with self.assertRaises(ProfileError):
            get_profile("turbo")

    def test_diff_preview_and_apply_desired_state(self):
        diff = profile_diff(self.BASE, "gaming")
        self.assertTrue(diff["valid"])
        self.assertFalse(diff["converged"])
        paths = [c["path"] for c in diff["changes"]]
        self.assertIn("power.plan", paths)
        desired = apply_profile_to_config(self.BASE, "gaming")
        self.assertEqual(desired["power"]["plan"], "high-performance")
        # Keep-list and safety net survive every profile untouched.
        self.assertEqual(desired["startup"]["keep"], ["OneDrive"])
        self.assertTrue(desired["safety"]["createRestorePoint"])
        self.assertEqual(self.BASE["power"]["plan"], "balanced")

    def test_balanced_converges_gaming_keys_back(self):
        gaming = apply_profile_to_config(self.BASE, "gaming")
        balanced = apply_profile_to_config(gaming, "balanced")
        self.assertEqual(balanced["power"]["plan"], "balanced")
        self.assertEqual(balanced["gameMode"]["powerPlan"], "")
        self.assertTrue(profile_diff(balanced, "balanced")["converged"])

    def test_protected_keys_refused(self):
        for delta in ({"defender": {"disable": True}},
                      {"firewall": {"enabled": False}},
                      {"startup": {"keep": []}},
                      {"safety": {"createRestorePoint": False}},
                      {"apps": {"install": ["Git.Git"]}}):
            with self.assertRaises(ProfileError):
                apply_profile_to_config(self.BASE, delta)
            diff = profile_diff(self.BASE, delta)
            self.assertFalse(diff["valid"])
            self.assertTrue(diff["refused_protected"])
            self.assertTrue(validate_profile(delta))


class TestBundlePolish(unittest.TestCase):
    def bundle(self):
        return build_bundle(
            config={"power": {"plan": "balanced"}},
            apps=["Git.Git", "Valve.Steam"],
            settings={"gaming": {"gameMode": True}},
            profiles=["gaming"])

    def test_version_fields_and_validation(self):
        bundle = self.bundle()
        self.assertEqual(bundle["bundle_version"],
                         bundle["schema_version"])
        self.assertEqual(bundle["version"], bundle["schema_version"])
        self.assertEqual(bundle["wintune_next_version"], __version__)
        self.assertEqual(validate_bundle(bundle), [])
        bad = json.loads(json.dumps(bundle))
        bad["setings"] = {}
        bad["bundle_version"] = 99
        problems = " ".join(validate_bundle(bad))
        self.assertIn("unknown top-level key 'setings'", problems)
        self.assertIn("disagrees with schema_version", problems)

    def test_export_import_round_trip(self):
        bundle = self.bundle()
        self.assertTrue(round_trip_validate(bundle)["ok"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bundle.json"
            export_bundle(bundle, path)
            self.assertEqual(import_bundle(path), bundle)

    def test_invalid_bundle_refused_with_clear_errors(self):
        bad = self.bundle()
        bad["apps"] = ["not-a-winget-id"]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(BundleError) as ctx:
                export_bundle(bad, Path(tmp) / "bundle.json")
            self.assertIn("winget", str(ctx.exception))
            with self.assertRaises(BundleError):
                import_bundle(Path(tmp) / "missing.json")
            junk = Path(tmp) / "junk.json"
            junk.write_text("{not json", encoding="utf-8")
            with self.assertRaises(BundleError) as ctx:
                import_bundle(junk)
            self.assertIn("not valid JSON", str(ctx.exception))


class TestCliSmoke(unittest.TestCase):
    def test_version_flag(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn(__version__, out.getvalue())

    def test_report_demo_writes_json_and_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = run_cli(["report", "--demo", "--out", tmp])
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmp) / "health-report.json").is_file())
            self.assertTrue((Path(tmp) / "dashboard.html").is_file())
            self.assertIn("Health report written", out)

    def test_report_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, _ = run_cli(["report", str(ROOT / "sample-data"),
                             "--out", tmp])
            self.assertEqual(rc, 0)
            report = json.loads((Path(tmp) / "health-report.json")
                                .read_text(encoding="utf-8"))
            self.assertEqual(report["data_quality"]["sections"]["boot"],
                             "measured")

    def test_report_legacy_json_export_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "report.json"
            rc, _ = run_cli([
                "report", "--boots", str(ROOT / "sample-data/boots.csv"),
                "--memory", str(ROOT / "sample-data/memory.csv"),
                "--startup", str(ROOT / "sample-data/startup.json"),
                "--config", str(ROOT / "sample-data/wintune.json"),
                "--redact", "--out", str(out_path)])
            self.assertEqual(rc, 0)
            self.assertIn("boot", json.loads(
                out_path.read_text(encoding="utf-8")))

    def test_evidence_demo_and_profile_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = run_cli(["evidence", "--demo", "--out", tmp])
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmp) / "evidence-pack.md").is_file())
            self.assertIn("ISP escalation warranted: no", out)
        rc, out = run_cli(["profile", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("gaming", out)
        rc, out = run_cli(["profile", "show", "battery"])
        self.assertEqual(rc, 0)
        self.assertIn("power-saver", out)
        config = str(ROOT / "sample-data/wintune.json")
        rc, out = run_cli(["profile", "diff", "gaming",
                           "--config", config])
        self.assertEqual(rc, 0)
        self.assertIn("power.plan", out)
        # Legacy form from the README keeps working.
        rc, out = run_cli(["profile", "--config", config,
                           "--name", "gaming"])
        self.assertEqual(rc, 0)
        self.assertIn("would change", out)


if __name__ == "__main__":
    unittest.main()
