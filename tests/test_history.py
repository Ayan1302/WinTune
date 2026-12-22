"""History + drift watch (v1.17.0): local store, redaction, drift,
monthly summary, export/delete controls, bridge + launcher wiring.

Safety contract under test: history lives only at
backups/history/history.json, holds allowlisted metrics only (no
paths/usernames/IPs/startup names), demo data never records, delete
removes exactly that one file behind confirmation, and the bridge
allowlist gains only history export/delete.
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from wintune_next.bridge import Bridge, BridgeError
from wintune_next.history import (
    HistoryError, build_entry, delete_history, drift_report,
    embedded_history, export_history, history_path, load_history,
    monthly_summary, record_audit, record_fix_event, save_history)

ROOT = Path(__file__).resolve().parent.parent
DASH = (ROOT / "dashboard.html").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)


def write_audit(work: Path, *, dns=("1.1.1.1", "9.9.9.9"),
                dns_ms=15, profile="Private", nic=False,
                free_gb=118.0, startup=("Discord", "Steam"),
                boot=(70, 76, 80), commit_pct=44):
    data = work / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "network-audit.json").write_text(json.dumps({
        "adapters": [{"name": "Wi-Fi", "status": "Up",
                      "link_speed_mbps": 866}],
        "wifi": {"connected": True, "band": "5 GHz", "signal_pct": 80,
                 "ssid": "AyanHomeWiFi"},
        "dns": {"servers": list(dns), "median_resolution_ms": dns_ms},
        "network_profile": profile,
        "nic": {"allow_turn_off": nic},
        "gateway": "192.168.1.1",
    }), encoding="utf-8")
    (data / "memory-audit.json").write_text(json.dumps({
        "total_mb": 16384, "available_mb": 9000,
        "commit_used_mb": int(24576 * commit_pct / 100),
        "commit_limit_mb": 24576,
        "processes": [{"name": "Brave", "working_set_mb": 1971}],
    }), encoding="utf-8")
    (data / "storage-scan.json").write_text(json.dumps({
        "drives": [{"name": "C:", "free_gb": free_gb, "total_gb": 477},
                   {"name": "D:", "free_gb": 465, "total_gb": 931}],
        "folders": [{"path": "C:\\Users\\ayan\\Downloads",
                     "size_gb": 71.4}],
    }), encoding="utf-8")
    (data / "process-census.json").write_text(json.dumps({
        "total_processes": 244,
        "by_category": {
            "essential": {"groups": 90, "instances": 170,
                          "ram_mb": 2200},
            "user-apps": {"groups": 40, "instances": 74,
                          "ram_mb": 3800}},
    }), encoding="utf-8")
    (data / "boot-audit.json").write_text(json.dumps({
        "boot_history": [{"duration_sec": s} for s in boot],
        "fast_startup": False,
        "startup_entries": [
            {"name": name, "enabled": True,
             "command": f"C:\\Users\\ayan\\AppData\\{name}.exe",
             "verdict": "disable-candidate"} for name in startup],
    }), encoding="utf-8")
    (data / "network-probes.csv").write_text(
        "Time,Endpoint,RttMs,Load,Medium\n"
        "2026-12-22T10:00:00,gateway,2.0,idle,wifi\n"
        "2026-12-22T10:00:01,gateway,3.0,idle,wifi\n"
        "2026-12-22T10:00:02,cloudflare-dns,5.0,idle,wifi\n",
        encoding="utf-8")


class HistoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_creates_local_history_with_grades(self):
        write_audit(self.work)
        result = record_audit(self.work, when=NOW)
        self.assertTrue(result["recorded"])
        path = history_path(self.work)
        self.assertEqual(path, self.work / "backups" / "history"
                         / "history.json")
        store = load_history(self.work)
        entry = store["entries"][0]
        self.assertIn(entry["overall"]["grade"], "ABCDF")
        self.assertEqual(set(entry["modules"]),
                         {"network", "memory", "storage",
                          "processes", "boot"})
        self.assertEqual(entry["metrics"]["dns_kind"], "public-fast")
        self.assertEqual(entry["metrics"]["startup_enabled"], 2)

    def test_no_paths_usernames_ips_or_names_stored(self):
        write_audit(self.work)
        record_audit(self.work, when=NOW)
        text = history_path(self.work).read_text(encoding="utf-8")
        for forbidden in ("ayan", "AyanHomeWiFi", "192.168.1.1",
                          "1.1.1.1", "9.9.9.9", "Discord", "Steam",
                          "Downloads", "Brave", "C:\\\\Users"):
            self.assertNotIn(forbidden, text, forbidden)

    def test_demo_never_records(self):
        write_audit(self.work)
        with self.assertRaises(HistoryError):
            record_audit(self.work, when=NOW, demo=True)
        self.assertFalse(history_path(self.work).exists())

    def test_identical_rerun_within_10_minutes_dedupes(self):
        write_audit(self.work)
        record_audit(self.work, when=NOW)
        again = record_audit(self.work,
                             when=NOW + timedelta(minutes=3))
        self.assertFalse(again["recorded"])
        self.assertEqual(len(load_history(self.work)["entries"]), 1)
        later = record_audit(self.work, when=NOW + timedelta(days=1))
        self.assertTrue(later["recorded"])
        self.assertEqual(len(load_history(self.work)["entries"]), 2)

    def test_nothing_measured_records_nothing(self):
        result = record_audit(self.work, when=NOW)
        self.assertFalse(result["recorded"])
        self.assertFalse(history_path(self.work).exists())

    def test_corrupt_history_left_untouched(self):
        path = history_path(self.work)
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        write_audit(self.work)
        with self.assertRaises(HistoryError):
            record_audit(self.work, when=NOW)
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")

    def test_delete_removes_only_history_file(self):
        write_audit(self.work)
        record_audit(self.work, when=NOW)
        journal = (self.work / "backups" / "network"
                   / "network-1.json")
        journal.parent.mkdir(parents=True)
        journal.write_text("{}", encoding="utf-8")
        self.assertTrue(delete_history(self.work))
        self.assertFalse(history_path(self.work).exists())
        self.assertTrue(journal.exists())
        self.assertFalse(delete_history(self.work))

    def test_journal_fixes_since_previous_check_recorded(self):
        write_audit(self.work)
        record_audit(self.work, when=NOW - timedelta(days=7))
        journal_dir = self.work / "backups" / "network"
        journal_dir.mkdir(parents=True)
        journal = journal_dir / "network-20261220-100000.json"
        journal.write_text(json.dumps({
            "change": "DnsServers", "status": "applied",
            "before": {"servers": ["192.168.1.1"]},
            "path": "C:\\Users\\ayan\\secret"}), encoding="utf-8")
        result = record_audit(self.work, when=NOW)
        self.assertIn("Faster web-address lookup (DNS)",
                      result["entry"]["fixes_applied"])
        text = history_path(self.work).read_text(encoding="utf-8")
        self.assertNotIn("secret", text)
        self.assertNotIn("192.168", text)

    def test_bridge_fix_event_dedupes_with_journal_scan(self):
        write_audit(self.work)
        record_audit(self.work, when=NOW - timedelta(days=7))
        self.assertTrue(record_fix_event(
            self.work, "dns", "applied",
            journal_name="network-20261220-100000.json", when=NOW))
        journal_dir = self.work / "backups" / "network"
        journal_dir.mkdir(parents=True)
        (journal_dir / "network-20261220-100000.json").write_text(
            json.dumps({"change": "DnsServers", "status": "applied"}),
            encoding="utf-8")
        record_audit(self.work, when=NOW + timedelta(days=1))
        events = load_history(self.work)["fix_events"]
        self.assertEqual(len(events), 1)

    def test_export_is_redacted(self):
        write_audit(self.work)
        record_audit(self.work, when=NOW)
        exported = export_history(load_history(self.work))
        text = json.dumps(exported)
        for forbidden in ("fingerprint", "dedupe", "192.168",
                          "1.1.1.1", "ayan"):
            self.assertNotIn(forbidden, text, forbidden)
        self.assertEqual(exported["entries"][0]["overall"]["grade"],
                         load_history(self.work)["entries"][0]
                         ["overall"]["grade"])
        # Embedded copy (WinTune-Results.html) is the same redacted set.
        self.assertEqual(embedded_history(self.work), exported)

    def test_entry_cap(self):
        store = {"schema": 1, "entries": [
            {"timestamp": NOW.isoformat(),
             "overall": {"score": 80, "grade": "B"},
             "modules": {}, "metrics": {}}] * 600,
            "fix_events": []}
        save_history(self.work, store)
        self.assertEqual(len(load_history(self.work)["entries"]), 500)


def entry(days_ago, score=80, **metrics):
    stamp = NOW - timedelta(days=days_ago)
    grade = ("A" if score >= 90 else "B" if score >= 75 else
             "C" if score >= 60 else "D" if score >= 45 else "F")
    return {"timestamp": stamp.isoformat(), "version": "1.17.0",
            "source": "audit",
            "overall": {"score": score, "grade": grade},
            "modules": {}, "metrics": metrics, "fixes_applied": []}


class DriftTests(unittest.TestCase):
    def titles(self, entries):
        return [d["title"] for d in drift_report(entries)]

    def test_dns_changed_back(self):
        items = drift_report([
            entry(7, dns_kind="public-fast"),
            entry(0, dns_kind="other", dns_changed_since_prev=True)])
        self.assertIn("DNS changed back", [i["title"] for i in items])
        watch = [i for i in items if i["title"] == "DNS changed back"]
        self.assertEqual(watch[0]["severity"], "watch")

    def test_startup_creep_and_storage_filling(self):
        titles = self.titles([
            entry(7, startup_enabled=8,
                  drives=[{"drive": "C:", "free_gb": 140,
                           "total_gb": 477}]),
            entry(0, startup_enabled=12, startup_new_since_prev=4,
                  drives=[{"drive": "C:", "free_gb": 40,
                           "total_gb": 477}])])
        self.assertIn("Startup creep", titles)
        self.assertIn("Drive C: is filling up", titles)

    def test_grade_change_profile_and_nic_revert(self):
        titles = self.titles([
            entry(7, score=88, network_profile="Private",
                  nic_allow_turn_off=False),
            entry(0, score=70, network_profile="Public",
                  nic_allow_turn_off=True)])
        self.assertTrue(any("grade slipped" in t for t in titles))
        self.assertIn("Home network is Public again", titles)
        self.assertIn("Adapter napping is back on", titles)

    def test_steady_pc_reports_no_drift(self):
        same = dict(dns_kind="public-fast", startup_enabled=8,
                    boot_median_sec=60, commit_pct=50,
                    process_total=240,
                    drives=[{"drive": "C:", "free_gb": 120,
                             "total_gb": 477}])
        self.assertEqual(drift_report([entry(7, **same),
                                       entry(0, **same)]), [])

    def test_monthly_summary(self):
        store = {"schema": 1,
                 "entries": [entry(20, score=70), entry(0, score=82)],
                 "fix_events": [{
                     "timestamp": (NOW - timedelta(days=3)).isoformat(),
                     "fix": "Faster web-address lookup (DNS)",
                     "action": "applied"}]}
        summary = monthly_summary(store, now=NOW)
        self.assertEqual(summary["checks"], 2)
        self.assertEqual(summary["fixes_applied"], 1)
        joined = " ".join(summary["lines"])
        self.assertIn("last 30 days", joined)
        self.assertIn("DNS", joined)


class BridgeHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        write_audit(self.work)
        record_audit(self.work, when=NOW)
        self.bridge = Bridge(self.work, "<html></html>",
                             executor=lambda req: {"ok": True},
                             elevated=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_export_via_bridge_is_redacted(self):
        res = self.bridge.handle({"action": "history",
                                  "phase": "export"})
        self.assertTrue(res["ok"])
        self.assertNotIn("fingerprint", json.dumps(res["history"]))

    def test_delete_needs_confirm_then_deletes_only_history(self):
        with self.assertRaises(BridgeError):
            self.bridge.handle({"action": "history", "phase": "delete"})
        self.assertTrue(history_path(self.work).exists())
        res = self.bridge.handle({"action": "history",
                                  "phase": "delete", "confirm": True})
        self.assertTrue(res["deleted"])
        self.assertFalse(history_path(self.work).exists())

    def test_unknown_history_phase_refused(self):
        with self.assertRaises(BridgeError):
            self.bridge.handle({"action": "history",
                                "phase": "read-any-file",
                                "confirm": True})


class CliAndDashboardTests(unittest.TestCase):
    def test_cli_history_round_trip(self):
        from wintune_next.cli import main
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            write_audit(work)
            self.assertEqual(main(["history", "record",
                                   "--work-dir", str(work)]), 0)
            self.assertEqual(main(["history", "show",
                                   "--work-dir", str(work)]), 0)
            self.assertEqual(main(["history", "drift",
                                   "--work-dir", str(work)]), 0)
            out = work / "export.json"
            self.assertEqual(main(["history", "export",
                                   "--work-dir", str(work),
                                   "--out", str(out)]), 0)
            self.assertNotIn("fingerprint",
                             out.read_text(encoding="utf-8"))
            # Delete without --confirm refuses.
            self.assertEqual(main(["history", "delete",
                                   "--work-dir", str(work)]), 1)
            self.assertTrue(history_path(work).exists())
            self.assertEqual(main(["history", "delete", "--confirm",
                                   "--work-dir", str(work)]), 0)
            self.assertFalse(history_path(work).exists())

    def test_dashboard_history_surface(self):
        for needle in ('id="sec-history"', 'href="#history"',
                       "History &amp; drift watch", "demoHistory",
                       "Demo history", "historyDrift",
                       "DNS changed back", "Startup creep",
                       "Monthly health summary", "Grade over time",
                       "Per-module trend", "data-history-export",
                       "data-history-delete",
                       "backups\\\\history\\\\history.json",
                       "never saved"):
            self.assertIn(needle, DASH, needle)

    def test_launchers_record_history(self):
        ps1 = (ROOT / "WinTune.ps1").read_text(encoding="utf-8")
        self.assertIn("--record-history", ps1)
        launcher = (ROOT / "packaging" / "wintune_launcher.py") \
            .read_text(encoding="utf-8")
        self.assertIn("record_audit(work)", launcher)
        self.assertIn("embedded_history(work)", launcher)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_dashboard_js_drift_and_demo_separation(self):
        harness = r"""
const fs = require('fs');
const h = fs.readFileSync(process.argv[2], 'utf8');
const blocks = [...h.matchAll(/<script>([\s\S]*?)<\/script>/g)]
  .map(m => m[1]);
const helpers = blocks.find(b => b.includes('function num'));
global.state = {demo: true};
(0, eval)(helpers.replace('"use strict";', ''));
const histJs = h.slice(h.indexOf('/* ============ history'),
                       h.indexOf('function renderFiles'));
(0, eval)(histJs);
const demo = demoHistory();
const drift = historyDrift(demo.entries);
const monthly = historyMonthly(demo, demo.entries);
console.log(JSON.stringify({
  demoEntries: demo.entries.length,
  demoLabelled: demo.demo === true &&
    demo.entries.every(e => e.source === 'demo'),
  driftTitles: drift.map(d => d.title),
  monthly: monthly.join(' '),
}));
"""
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "harness.js"
            script.write_text(harness, encoding="utf-8")
            out = subprocess.run(
                ["node", str(script), str(ROOT / "dashboard.html")],
                capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertTrue(data["demoLabelled"])
        self.assertGreaterEqual(data["demoEntries"], 4)
        self.assertIn("last 30 days", data["monthly"])


if __name__ == "__main__":
    unittest.main()
