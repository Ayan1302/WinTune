"""Regression guards for dashboard v2 calm issue cards (v1.9.0).

Every finding must render as a calm card: what's wrong / why it
matters / how to fix / who fixes it (WinTune safely, you manually,
or no fix needed) / risk + undo, with severity in words. WinTune
cards may only copy a preview (dry-run) command -- never -Apply,
never direct execution from the browser.

Fixtures: the labelled demo data, a friend's grade-F 2.4 GHz
scenario, and an Ayan-like healthy B scenario (network grade A,
C: ~13% free, 244 processes, 75.6s median boot).
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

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

function pack(s) {
  const cards = buildIssueCards(s);
  return { cards, summary: summarizeCards(s, cards) };
}
const out = {};
out.demo = pack(demoData());

/* Friend scenario: grade-F network on 2.4 GHz, everything struggling. */
out.friend = pack({demo:false,
  network:{endpoints:[{name:'gateway',idle:18,loaded:140,jitter:14,loss:2.1}],
    wifiBand:'2.4 GHz',wifiSignal:55,profile:'Public',dnsMs:120,
    nicAllowTurnOff:true,bufferbloatGrade:'F',bufferbloatMs:122},
  memory:{totalMb:8192,usedMb:7600,commitUsedMb:15000,commitLimitMb:16384,
    pressure:'critical',top:[{name:'Browser',mb:3000}]},
  storage:{drives:[{name:'C:',freeGb:12,totalGb:256}],
    reclaim:[{label:'Old installers',gb:4}]},
  processes:{total:310,categories:[
    {name:'essential',instances:170,ramMb:2000},
    {name:'unknown',instances:40,ramMb:900}]},
  boot:{medianSec:null,note:'needs admin',history:[],culprits:[],
    startup:[{name:'Discord',enabled:true,verdict:'disable-candidate'}]},
  recommendations:[{module:'network',severity:'high',
    title:'Fix bufferbloat with SQM',detail:'grade F'}]});

/* Ayan-like scenario: healthy B machine, storage/boot worth doing. */
out.ayan = pack({demo:false,
  network:{endpoints:[
      {name:'gateway',idle:2,loaded:9,jitter:0.5,loss:0},
      {name:'cloudflare-dns',idle:5,loaded:12,jitter:0.8,loss:0}],
    wifiBand:'5 GHz',wifiSignal:80,profile:'Private',dnsMs:9,
    nicAllowTurnOff:false,bufferbloatGrade:'A',bufferbloatMs:7},
  memory:{totalMb:16384,usedMb:7300,availableMb:9000,commitUsedMb:10800,
    commitLimitMb:24576,pressure:'comfortable',
    top:[{name:'Brave',mb:1971}]},
  storage:{drives:[{name:'C:',freeGb:118,totalGb:930},
                   {name:'D:',freeGb:465,totalGb:930}],reclaim:[]},
  processes:{total:244,categories:[
    {name:'essential',instances:170,ramMb:2200},
    {name:'user apps',instances:74,ramMb:3800}]},
  boot:{medianSec:75.6,latest:102.1,history:[70,75.6,102.1],culprits:[],
    startup:[{name:'OneDrive',enabled:true,verdict:'caution'}]},
  recommendations:[]});

/* All-healthy machine: reassurance, zero action cards. */
out.healthy = pack({demo:false,
  network:{endpoints:[{name:'gateway',idle:2,loaded:8,jitter:0.4,loss:0}],
    wifiBand:'5 GHz',wifiSignal:85,profile:'Private',dnsMs:8,
    nicAllowTurnOff:true,bufferbloatGrade:'A',bufferbloatMs:6},
  memory:{totalMb:16384,usedMb:6000,commitUsedMb:9000,commitLimitMb:24576,
    pressure:'comfortable',top:[]},
  storage:{drives:[{name:'C:',freeGb:300,totalGb:500}],reclaim:[]},
  processes:{total:240,categories:[{name:'essential',instances:170,ramMb:2000}]},
  boot:{medianSec:45,latest:44,history:[45,44],startup:[],culprits:[]},
  recommendations:[]});

/* Real-format intake: network-audit.json + transcript lines. */
state = emptyState();
parseJSONFile({adapters:[{status:'Up',link_speed_mbps:144}],
  wifi:{connected:true,band:'2.4 GHz',signal_pct:60},
  network_profile:'Public',dns:{median_resolution_ms:95},
  nic:{allow_turn_off:true}}, 'network-audit.json');
parseTextFile('Wi-Fi: 2.4 GHz, channel 6, signal 60% -- Ethernet\n' +
  'Profile: Public\nNIC power saving (allow turn off): True\n',
  'results.txt');
out.parsedNetwork = state.network;
out.parsed = pack(state);
console.log(JSON.stringify(out));
"""


def by_id(packed):
    return {c["id"]: c for c in packed["cards"]}


@unittest.skipUnless(shutil.which("node"), "node not available")
class CalmCardTests(unittest.TestCase):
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

    def test_every_card_has_all_calm_fields(self):
        for scenario in ("demo", "friend", "ayan", "healthy", "parsed"):
            for card in self.out[scenario]["cards"]:
                for field in ("title", "wrong", "why", "fix", "risk",
                              "undo", "severityLabel", "whoLabel"):
                    self.assertTrue(card[field],
                                    f"{scenario}/{card['id']}/{field}")
                self.assertIn(card["severity"],
                              ("fix-first", "worth-doing", "ignore"))
                self.assertIn(card["who"], ("wintune", "you", "none"))
                # Severity in words, never alarm codes.
                self.assertIn(card["severityLabel"],
                              ("Fix first", "Worth doing", "Ignore"))

    def test_who_labels_are_plain_words(self):
        labels = {c["who"]: c["whoLabel"]
                  for c in self.out["friend"]["cards"]}
        self.assertEqual(labels["wintune"],
                         "WinTune can do this safely")
        self.assertEqual(labels["you"], "You do this manually")
        healthy = {c["who"]: c["whoLabel"]
                   for c in self.out["healthy"]["cards"]}
        self.assertEqual(healthy["none"],
                         "No fix needed — this is normal")

    def test_no_command_ever_applies(self):
        for scenario in ("demo", "friend", "ayan", "healthy", "parsed"):
            for card in self.out[scenario]["cards"]:
                if card["command"]:
                    self.assertNotIn("-Apply", card["command"],
                                     card["id"])
                    self.assertEqual(card["who"], "wintune")
                    # Next steps explain preview -> journal -> undo.
                    self.assertIn("preview", card["commandNote"].lower())
                    self.assertIn("journal", card["commandNote"].lower())
                    self.assertIn("undo", card["commandNote"].lower())
                if card["who"] == "wintune":
                    self.assertTrue(card["command"], card["id"])

    def test_demo_shows_cards(self):
        cards = by_id(self.out["demo"])
        for card_id in ("dns-slow", "bufferbloat", "storage-tight",
                        "startup-trims", "memory-pressure",
                        "processes-normal", "boot-slow"):
            self.assertIn(card_id, cards)
        self.assertEqual(cards["bufferbloat"]["who"], "you")
        self.assertEqual(cards["dns-slow"]["who"], "wintune")
        self.assertIn("DnsServers", cards["dns-slow"]["command"])
        self.assertEqual(cards["memory-pressure"]["severity"], "ignore")
        # Demo recommendations must not duplicate data-driven cards.
        ids = [c["id"] for c in self.out["demo"]["cards"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_friend_grade_f_24ghz_scenario(self):
        cards = by_id(self.out["friend"])
        wifi = cards["wifi-24ghz"]
        self.assertEqual((wifi["severity"], wifi["who"]),
                         ("fix-first", "you"))
        self.assertIn("2.4 GHz", wifi["title"])
        self.assertEqual(cards["bufferbloat"]["severity"], "fix-first")
        self.assertEqual(cards["bufferbloat"]["who"], "you")
        self.assertEqual(cards["network-profile-public"]["who"], "wintune")
        self.assertIn("NetworkProfilePrivate",
                      cards["network-profile-public"]["command"])
        self.assertIn("DnsServers", cards["dns-slow"]["command"])
        nic = cards["nic-power-saving"]
        self.assertEqual(nic["who"], "wintune")
        self.assertIn("NicPowerSavingOff", nic["command"])
        self.assertIn("disconnect", nic["risk"])  # honest adapter warning
        self.assertEqual(cards["storage-tight"]["severity"], "fix-first")
        self.assertIn("4% free", cards["storage-tight"]["title"])
        self.assertEqual(cards["memory-pressure"]["severity"], "fix-first")
        self.assertEqual(cards["boot-admin-needed"]["who"], "you")
        self.assertIn("collect-boot.ps1",
                      " ".join(cards["boot-admin-needed"]["fix"]))
        self.assertIn("startup-trims", cards)
        self.assertIn("Invoke-WTProcessReductionPlan",
                      cards["startup-trims"]["command"])
        summary = self.out["friend"]["summary"]
        self.assertGreaterEqual(summary["fixFirst"], 3)
        self.assertEqual(summary["healthy"], 0)

    def test_ayan_healthy_b_scenario(self):
        cards = by_id(self.out["ayan"])
        # Nothing urgent on a healthy machine.
        self.assertFalse([c for c in cards.values()
                          if c["severity"] == "fix-first"])
        self.assertEqual(cards["storage-tight"]["severity"], "worth-doing")
        self.assertIn("12% free", cards["storage-tight"]["title"])
        self.assertEqual(cards["boot-slow"]["severity"], "worth-doing")
        self.assertEqual(cards["bufferbloat"]["severity"], "ignore")
        self.assertEqual(cards["memory-pressure"]["who"], "none")
        self.assertEqual(cards["processes-normal"]["severity"], "ignore")
        self.assertIn("244 processes is normal",
                      cards["processes-normal"]["title"])
        summary = self.out["ayan"]["summary"]
        self.assertIn("healthy", summary["headline"].lower())
        self.assertEqual(summary["checked"], 5)
        self.assertEqual(summary["healthy"], 3)  # network/memory/processes

    def test_all_healthy_reassurance(self):
        summary = self.out["healthy"]["summary"]
        self.assertIn("Your PC is healthy", summary["headline"])
        self.assertEqual(summary["fixFirst"], 0)
        self.assertEqual(summary["worth"], 0)
        self.assertEqual(summary["healthy"], summary["checked"])
        for card in self.out["healthy"]["cards"]:
            self.assertEqual(card["severity"], "ignore")
            self.assertEqual(card["who"], "none")
            self.assertIsNone(card["command"])

    def test_real_format_parsing_feeds_cards(self):
        net = self.out["parsedNetwork"]
        self.assertEqual(net["wifiBand"], "2.4 GHz")
        self.assertEqual(net["profile"], "Public")
        self.assertIs(net["nicAllowTurnOff"], True)
        cards = by_id(self.out["parsed"])
        for card_id in ("wifi-24ghz", "network-profile-public", "dns-slow"):
            self.assertIn(card_id, cards)


class CalmCardStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "dashboard.html").read_text(encoding="utf-8")

    def test_card_section_and_copy_button_present(self):
        self.assertIn("What to do, calmly", self.html)
        self.assertIn("Copy preview command (changes nothing)", self.html)
        self.assertIn("checks healthy", self.html)
        # v1.12.0 bridge: exactly one fetch, only to the local
        # token-authenticated bridge API; no upload path otherwise.
        self.assertEqual(self.html.count("fetch("), 1)
        self.assertIn("fetch(window.WINTUNE_BRIDGE.api", self.html)
        self.assertIn('"X-WinTune-Token": window.WINTUNE_BRIDGE.token',
                      self.html)
        self.assertNotIn("XMLHttpRequest", self.html)


class CatalogueNoDeadCardsTests(unittest.TestCase):
    """Every catalogue card: bridge buttons or manual steps."""

    def test_every_card_has_action_or_manual_steps(self):
        import re
        html = (ROOT / "dashboard.html").read_text(encoding="utf-8")
        section = html.split('id="catalogueList"', 1)[1].split(
            "Never on this list", 1)[0]
        cards = re.findall(
            r'<article class="card catalogue-card".*?</article>',
            section, re.S)
        self.assertGreaterEqual(len(cards), 18)
        for card in cards:
            title = re.search(r"<h4[^>]*>(.*?)</h4>", card, re.S)
            name = title.group(1) if title else "?"
            has_bridge = "data-bridge-action=" in card
            has_manual = ("data-card-action" in card
                          and "Manual steps:" in card
                          and "data-goto=" in card)
            self.assertTrue(
                has_bridge or has_manual,
                f"dead catalogue card: {name}")
            if "WinTune can do this safely" in card:
                self.assertTrue(
                    has_bridge or has_manual,
                    f"claims safe fix, no action: {name}")
        # Boot/Storage must not claim one-click they do not have.
        for name in ("Boot &amp; startup trims",
                     "Storage quarantine"):
            card = next(c for c in cards if name in c)
            self.assertNotIn("WinTune can do this safely", card)
            self.assertIn("Manual steps:", card)


if __name__ == "__main__":
    unittest.main()
