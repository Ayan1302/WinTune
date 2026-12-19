import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wintune_next.network import (
    MYTHS, analyse_bufferbloat, analyse_network, bufferbloat_grade,
    compare_ab, generate_network_demo, grade_gaming,
    is_forbidden_recommendation, jitter_ms, parse_ping_text,
    parse_traceroute_text, percentile, read_probes, recommend_network,
    required_samples, summarise_samples,
)


def samples(endpoint, rtts, load="idle", medium="wifi"):
    return [{"time": None, "endpoint": endpoint, "rtt_ms": r,
             "load": load, "medium": medium} for r in rtts]


class TestParsing(unittest.TestCase):
    def test_windows_ping(self):
        text = """Pinging 1.1.1.1 with 32 bytes of data:
Reply from 1.1.1.1: bytes=32 time=14ms TTL=55
Reply from 1.1.1.1: bytes=32 time<1ms TTL=55
Request timed out.
Reply from 1.1.1.1: bytes=32 time=18ms TTL=55

Ping statistics for 1.1.1.1:
    Packets: Sent = 4, Received = 3, Lost = 1 (25% loss)"""
        got = parse_ping_text(text, "cloudflare-dns")
        self.assertEqual([s["rtt_ms"] for s in got], [14.0, 0.5, None, 18.0])

    def test_linux_ping(self):
        text = """64 bytes from 8.8.8.8: icmp_seq=1 ttl=117 time=12.3 ms
64 bytes from 8.8.8.8: icmp_seq=2 ttl=117 time=13.1 ms"""
        got = parse_ping_text(text, "google-dns")
        self.assertEqual([s["rtt_ms"] for s in got], [12.3, 13.1])

    def test_traceroute_windows_and_timeout_hop(self):
        text = """Tracing route to 1.1.1.1 over a maximum of 30 hops
  1     2 ms     2 ms     3 ms  192.168.1.1
  2     *        *        *     Request timed out.
  3    14 ms    13 ms    15 ms  203.0.113.1"""
        hops = parse_traceroute_text(text)
        self.assertEqual(len(hops), 3)
        self.assertFalse(hops[0]["timeout"])
        self.assertTrue(hops[1]["timeout"])  # ICMP filtered != fault
        self.assertEqual(hops[2]["ip"], "203.0.113.1")
        self.assertEqual(hops[2]["times_ms"], [14.0, 13.0, 15.0])


class TestStats(unittest.TestCase):
    def test_percentile_and_jitter(self):
        self.assertEqual(percentile([10, 20, 30, 40], 50), 25)
        self.assertAlmostEqual(jitter_ms([10, 12, 10, 20]), 14 / 3)
        self.assertIsNone(jitter_ms([10]))

    def test_summary_loss_and_spikes(self):
        s = summarise_samples(samples("gateway", [4, 5, 4, None, 90] * 4))
        self.assertEqual(s["samples"], 20)
        self.assertEqual(s["loss_pct"], 20.0)
        self.assertGreater(s["spike_rate_pct"], 0)

    def test_grade_punishes_jitter_over_median(self):
        steady = grade_gaming(45, 52, 2, 0)
        spiky = grade_gaming(25, 130, 25, 1.5)
        self.assertLess("ABCDEF".index(steady), "ABCDEF".index(spiky))

    def test_bufferbloat_grades(self):
        self.assertEqual(bufferbloat_grade(3), "A")
        self.assertEqual(bufferbloat_grade(20), "C")
        self.assertEqual(bufferbloat_grade(90), "F")
        idle = samples("valorant-mumbai", [19, 20, 18, 21] * 10, "idle")
        loaded = samples("valorant-mumbai", [95, 130, 80, 160] * 10, "up")
        result = analyse_bufferbloat(idle + loaded)
        self.assertEqual(result["worst"]["grade"], "F")
        self.assertGreater(result["worst"]["delta_p95_ms"], 60)


class TestDemoStory(unittest.TestCase):
    """Planted: evening bufferbloat + Wi-Fi jitter + upload hog."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.paths = generate_network_demo(Path(cls.tmp.name) / "net")
        cls.samples, cls.skipped = read_probes(cls.paths["probes"])
        audit = json.loads(Path(cls.paths["audit"]).read_text())
        background = json.loads(Path(cls.paths["background"]).read_text())
        cls.analysis = analyse_network(cls.samples, audit, background)

    def test_no_rows_skipped(self):
        self.assertEqual(self.skipped, 0)
        self.assertGreater(len(self.samples), 1000)

    def test_bufferbloat_found_grade_f(self):
        worst = self.analysis["bufferbloat"]["worst"]
        self.assertIsNotNone(worst)
        self.assertEqual(worst["grade"], "F")
        self.assertIn("Bufferbloat", self.analysis["verdict"])

    def test_top_recommendations_are_the_planted_fixes(self):
        titles = [r["title"] for r in self.analysis["recommendations"]]
        joined = " ".join(titles).lower()
        self.assertIn("sqm", titles[0].lower())
        self.assertTrue(any("ethernet" in t.lower() for t in titles[:3]))
        self.assertIn("gameupdater", joined)
        # Idle loss is clean, so no ISP-blaming recommendation.
        self.assertNotIn("isp evidence pack", joined)

    def test_evening_degradation_detected(self):
        evening = self.analysis["degradation"]["evening"]
        self.assertIsNotNone(evening)
        self.assertGreater(evening["p95_delta_ms"], 25)

    def test_singapore_is_geography_not_top_problem(self):
        eps = self.analysis["endpoints"]
        self.assertGreater(eps["valorant-singapore"]["idle"]["median_ms"],
                           eps["valorant-mumbai"]["idle"]["median_ms"] + 20)


class TestMythFilter(unittest.TestCase):
    def test_placebos_forbidden(self):
        for text in [
            "Set TcpAckFrequency to 1 to disable Nagle",
            "Set NetworkThrottlingIndex to 0xffffffff",
            "Install a TCP optimizer for lower ping",
            "Disable firewall while gaming",
            "Turn off Defender for lower ping",
            "Disable IPv6 to reduce latency",
        ]:
            self.assertTrue(is_forbidden_recommendation(text), text)

    def test_negated_warnings_allowed(self):
        self.assertFalse(is_forbidden_recommendation(
            "Cap the updater. Do not disable Windows Update/Defender "
            "for this; use bandwidth limits."))

    def test_recommender_never_suggests_placebos(self):
        # Adversarial audit: everything looks broken; output must stay clean.
        audit = {
            "wifi": {"connected": True, "band": "2.4 GHz"},
            "dns": {"servers": ["192.168.1.1"], "median_resolution_ms": 200},
            "mtu": 9000, "network_profile": "Public",
            "nic": {"allow_turn_off": True},
            "advanced": {"energy_efficient_ethernet": "Enabled"},
            "delivery_optimisation": {"peer_sharing": True},
            "ipv6": {"enabled": True, "has_global_address": False},
            "adapters": [{"status": "Up", "media_type": "802.11ax",
                          "link_speed_mbps": 54}],
        }
        idle = samples("gateway", [30, 90, 25, 120] * 10)
        loaded = samples("gateway", [200, 300, 180, 400] * 10, "up")
        game = samples("valorant-mumbai", [20, 25, 22, 90] * 10)
        recs = recommend_network(
            analyse_network(idle + loaded + game, audit,
                            [{"process": "Updater", "upload_mbps": 30}]),
            audit, [{"process": "Updater", "upload_mbps": 30}])
        for r in recs:
            self.assertFalse(
                is_forbidden_recommendation(r.title + ". " + r.action),
                r.title)
            self.assertTrue(r.evidence and r.expected_impact
                            and r.reversibility)

    def test_myths_cover_the_classics(self):
        text = " ".join(m["claim"] + m["why"] for m in MYTHS).lower()
        for needle in ("nagle", "networkthrottlingindex", "dns",
                       "mtu", "cgnat", "vpn", "ipv6", "sqm"):
            self.assertIn(needle, text)


class TestAB(unittest.TestCase):
    def test_insufficient_data(self):
        self.assertEqual(compare_ab([20] * 5, [10] * 5)["verdict"],
                         "insufficient-data")

    def test_real_improvement_detected(self):
        before = [48, 52, 50, 55, 47, 53, 49, 51] * 20
        after = [28, 32, 30, 35, 27, 33, 29, 31] * 20
        result = compare_ab(before, after)
        self.assertEqual(result["verdict"], "helped")
        self.assertLess(result["median_diff_ms"], -10)

    def test_noise_is_not_a_win(self):
        # Same distribution, different draw: must not claim improvement.
        before = [20, 24, 18, 30, 22, 26, 19, 28] * 15
        after = [21, 23, 19, 29, 22, 25, 20, 27] * 15
        self.assertEqual(compare_ab(before, after)["verdict"],
                         "within-noise")

    def test_tiny_real_effect_below_practical_floor(self):
        before = [50.0] * 100
        after = [49.5] * 100
        self.assertEqual(compare_ab(before, after)["verdict"],
                         "within-noise")

    def test_hurt_detected(self):
        before = [20, 22, 21, 23] * 30
        after = [40, 42, 41, 43] * 30
        self.assertEqual(compare_ab(before, after)["verdict"], "hurt")

    def test_required_samples_shrinks_with_effect(self):
        self.assertGreater(required_samples(10, 2),
                           required_samples(10, 10))
        self.assertGreaterEqual(required_samples(10, 2), 100)


if __name__ == "__main__":
    unittest.main()
