"""Regression tests from Ayan's real-hardware v1.8.0 test (2026-12-22).

PowerShell 5.1 ``Set-Content -Encoding UTF8`` writes a UTF-8 BOM and
``Export-Csv`` quotes every field. The dashboard showed red
"could not parse" chips for every JSON WinTune itself generated
(JSON.parse rejects a leading BOM) and "no WinTune data found" for
the quoted network-probes.csv. Boot median also went missing.
These tests pin the fixes with real-format fixtures.
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from wintune_next.results_dashboard import (
    build_results_dashboard, collect_embedded_files)

ROOT = Path(__file__).resolve().parent.parent
BOM = "\ufeff"

HARNESS = r"""
const fs = require('fs');
const h = fs.readFileSync(process.argv[2], 'utf8');
const blocks = [...h.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const helpers = blocks.find(b => b.includes('function num'));
const parsers = blocks.find(b => b.includes('function parseJSONFile'));
global.state = null;
(0, eval)(helpers.replace('"use strict";', ''));
(0, eval)(parsers.split('/* ============ file intake')[0]
  .replace('"use strict";', ''));
const BOM = '\ufeff';
const out = {};
state = emptyState();
const files = {
  'network-audit.json': {adapters: [{status: 'Up', link_speed_mbps: 866}],
    wifi: {signal_pct: 80, band: '5 GHz'}, network_profile: 'Private'},
  'boot-audit.json': {last_boot: '2026-12-22T01:00:00', uptime_hours: 2.5,
    fast_startup: false,
    boot_history: [{boot_time_ms: 102100}, {boot_time_ms: 75600},
                   {boot_time_ms: 70000}],
    degradation_culprits: [{name: 'X', degradation_ms: 4300}],
    startup_entries: [{name: 'Discord', enabled: false,
                       category: 'chat', verdict: 'disable-candidate'}]},
  'memory-audit.json': {total_mb: 16252, available_mb: 8992,
    processes: [{name: 'Brave', working_set_mb: 1971}]},
  'storage-scan.json': {drives: [{name: 'C:\\', free_gb: 114, total_gb: 930}]},
  'process-census.json': {total_processes: 264,
    by_category: {essential: {instances: 170, ram_mb: 2000}}},
};
out.json = {};
for (const [name, obj] of Object.entries(files)) {
  out.json[name] = parseJSONFile(JSON.parse(stripBOM(BOM + JSON.stringify(obj))), name);
}
out.bootMedian = state.boot.medianSec;
out.bootLatest = state.boot.latest;
out.storageScore = scoreStorage(state.storage);
out.storageHeadline = headline('storage', state.storage);
state = emptyState();
const csv = BOM + '"Time","Endpoint","RttMs","Load","Medium"\r\n' +
  '"2026-12-22T03:00:00","gateway","2","idle","wifi"\r\n' +
  '"2026-12-22T03:00:01","gateway","","idle","wifi"\r\n' +
  '"2026-12-22T03:00:02","gateway","3","up","wifi"\r\n';
out.csv = parseCSVFile(csv, 'network-probes.csv');
out.csvEndpoints = state.network.endpoints;
state = emptyState();
out.bootTxt = parseTextFile(
  'Boot duration: latest 102.1s, median 75.6s over 14 recorded boot(s) ' +
  '(Diagnostics-Performance event 100)\nFast Startup: off (reported)\n',
  'boot-results.txt');
out.bootTxtMedian = state.boot.medianSec;
state = emptyState();
out.bootNote = parseTextFile(
  'Boot history: Diagnostics-Performance log unreadable. It often ' +
  'needs an admin shell\n  [on ] OneDrive (essential/protected) -- why\n',
  'boot-results.txt');
out.bootNoteHeadline = headline('boot', state.boot);
console.log(JSON.stringify(out));
"""


class BomEmbeddingTests(unittest.TestCase):
    def test_collect_strips_powershell_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "boot-audit.json"
            path.write_bytes(b"\xef\xbb\xbf" + b'{"boot_history": []}')
            files = collect_embedded_files([path])
            self.assertEqual(files[0][1], '{"boot_history": []}')
            json.loads(files[0][1])  # must not raise

    def test_build_strips_bom_for_direct_callers(self):
        html = build_results_dashboard(
            "<script>window.WINTUNE_EMBEDDED = "
            "/*__WINTUNE_EMBEDDED__*/null;</script>",
            [("memory-audit.json", BOM + '{"total_mb": 1}')])
        self.assertNotIn(BOM, html)


@unittest.skipUnless(shutil.which("node"), "node not available")
class DashboardParserRealFormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "harness.js"
            harness.write_text(HARNESS, encoding="utf-8")
            result = subprocess.run(
                ["node", str(harness), str(ROOT / "dashboard.html")],
                capture_output=True, text=True, timeout=60)
            if result.returncode != 0:
                raise AssertionError(result.stderr)
            cls.out = json.loads(result.stdout)

    def test_all_embedded_json_parse(self):
        self.assertEqual(self.out["json"], {
            "network-audit.json": ["network"],
            "boot-audit.json": ["boot"],
            "memory-audit.json": ["memory"],
            "storage-scan.json": ["storage"],
            "process-census.json": ["processes"],
        })

    def test_boot_median_and_latest_newest_first(self):
        self.assertEqual(self.out["bootMedian"], 75.6)
        self.assertEqual(self.out["bootLatest"], 102.1)

    def test_quoted_csv_with_bom(self):
        self.assertEqual(self.out["csv"], ["network"])
        gateway = self.out["csvEndpoints"][0]
        self.assertEqual(gateway["name"], "gateway")
        self.assertEqual(gateway["idle"], 2)
        self.assertEqual(gateway["loaded"], 3)
        self.assertEqual(gateway["loss"], 33.3)

    def test_boot_txt_median_and_admin_note(self):
        self.assertEqual(self.out["bootTxt"], ["boot"])
        self.assertEqual(self.out["bootTxtMedian"], 75.6)
        self.assertIn("re-run as admin", self.out["bootNoteHeadline"])

    def test_storage_grade_honest_at_12_percent_free(self):
        # 114/930 GB = 12.3% free: rubric score 48 = D, explained not fudged.
        self.assertEqual(self.out["storageScore"], 48)
        self.assertIn("12% free", self.out["storageHeadline"])
        self.assertIn("tight", self.out["storageHeadline"])


if __name__ == "__main__":
    unittest.main()
