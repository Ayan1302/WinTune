"""Live speed test (v1.27.0): engine, history, bridge, UI."""
import io
import json
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from wintune_next import speed
from wintune_next.bridge import Bridge, BridgeError

ROOT = Path(__file__).resolve().parents[1]
DASH = (ROOT / "dashboard.html").read_text(encoding="utf-8")


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def fake_opener_factory(down_bytes=2_000_000):
    calls = []

    def opener(url, data=None):
        calls.append((url, data))
        if "__down?bytes=0" in url:
            return FakeResp(b"")
        if "__down" in url:
            return FakeResp(b"\0" * down_bytes)
        if "__up" in url:
            while data.read(262144):
                pass
            return FakeResp(b"ok")
        raise AssertionError(url)

    opener.calls = calls
    return opener


class EndpointTests(unittest.TestCase):
    def test_default_is_cloudflare_https(self):
        self.assertEqual(speed.resolve_endpoint(),
                         "https://speed.cloudflare.com")

    def test_http_non_localhost_refused(self):
        with self.assertRaises(speed.SpeedError):
            speed.resolve_endpoint("http://example.com")

    def test_localhost_http_allowed_for_testing(self):
        self.assertEqual(
            speed.resolve_endpoint("http://127.0.0.1:9/"),
            "http://127.0.0.1:9")


class EngineTests(unittest.TestCase):
    def test_full_run_saves_history_and_verdict(self):
        with TemporaryDirectory() as td:
            opener = fake_opener_factory()
            events = []
            result = speed.run_speed_test(
                td, opener=opener, progress=events.append)
            self.assertGreater(result["download_mbps"], 0)
            self.assertGreater(result["upload_mbps"], 0)
            self.assertIn("gaming", result["verdict"])
            self.assertEqual(result["history"]["count"], 1)
            stages = [e["stage"] for e in events]
            self.assertIn("download", stages)
            self.assertIn("upload", stages)
            saved = json.loads(
                speed.speed_path(td).read_text())
            entry = saved["entries"][0]
            # numbers only: no SSID/username/path keys ever
            self.assertEqual(
                set(entry),
                {"when", "endpoint_host", "download_mbps",
                 "upload_mbps", "ping_ms", "jitter_ms"})

    def test_cancel_discards_and_saves_nothing(self):
        with TemporaryDirectory() as td:
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(speed.SpeedCancelled):
                speed.run_speed_test(
                    td, opener=fake_opener_factory(),
                    cancel=cancel)
            self.assertFalse(speed.speed_path(td).exists())

    def test_history_compare_uses_median(self):
        entries = [
            {"when": "2026-12-20T10:00:00+05:30",
             "download_mbps": 100.0, "upload_mbps": 50.0,
             "ping_ms": 10.0, "jitter_ms": 2.0},
            {"when": "2026-12-21T10:00:00+05:30",
             "download_mbps": 110.0, "upload_mbps": 50.0,
             "ping_ms": 12.0, "jitter_ms": 2.0},
            {"when": "2026-12-24T10:00:00+05:30",
             "download_mbps": 50.0, "upload_mbps": 20.0,
             "ping_ms": 40.0, "jitter_ms": 9.0},
        ]
        summary = speed.history_summary(entries)
        self.assertEqual(summary["count"], 3)
        self.assertIn("Slower than your usual",
                      summary["compare"]["words"])

    def test_verdict_plain_words(self):
        good = speed.verdict(200, 50, 8, 2)
        self.assertIn("Good for gaming", good["gaming"])
        bad = speed.verdict(5, 1, 120, 40)
        self.assertIn("Lag likely", bad["gaming"])
        self.assertIn("buffer", speed.verdict(
            15, 5, 20, 5)["streaming"])


class BridgeSpeedTests(unittest.TestCase):
    def make_bridge(self, td, runner):
        return Bridge(Path(td), "<html></html>",
                      executor=lambda req: {"ok": True},
                      elevated=False,
                      app_collector=lambda: {},
                      app_upgrader=lambda *a: {},
                      battery_collector=lambda: {},
                      wifi_sampler=lambda: {},
                      update_checker=lambda: {},
                      speed_runner=runner)

    def test_start_status_done_and_history(self):
        def runner(work_dir, cancel=None, progress=None):
            progress({"stage": "download", "done_bytes": 5,
                      "total_bytes": 10, "mbps": 42.0})
            return {"kind": "speed-test",
                    "download_mbps": 42.0,
                    "history": {"count": 1}}
        with TemporaryDirectory() as td:
            bridge = self.make_bridge(td, runner)
            out = bridge.handle({"action": "speed",
                                 "phase": "start"})
            self.assertEqual(out["status"], "running")
            for _ in range(100):
                status = bridge.handle(
                    {"action": "speed", "phase": "status"})
                if status["status"] == "done":
                    break
                time.sleep(0.02)
            self.assertEqual(status["status"], "done")
            self.assertEqual(
                status["result"]["download_mbps"], 42.0)
            hist = bridge.handle({"action": "speed",
                                  "phase": "history"})
            self.assertEqual(hist["count"], 0)

    def test_browser_cannot_choose_endpoint(self):
        with TemporaryDirectory() as td:
            bridge = self.make_bridge(td, lambda *a, **k: {})
            with self.assertRaises(BridgeError):
                bridge.handle(
                    {"action": "speed", "phase": "start",
                     "params": {"endpoint": "https://evil"}})

    def test_cancel(self):
        def runner(work_dir, cancel=None, progress=None):
            cancel.wait(5)
            raise speed.SpeedCancelled()
        with TemporaryDirectory() as td:
            bridge = self.make_bridge(td, runner)
            bridge.handle({"action": "speed", "phase": "start"})
            out = bridge.handle({"action": "speed",
                                 "phase": "cancel"})
            self.assertEqual(out["status"], "cancelling")
            for _ in range(100):
                status = bridge.handle(
                    {"action": "speed", "phase": "status"})
                if status["status"] == "cancelled":
                    break
                time.sleep(0.02)
            self.assertEqual(status["status"], "cancelled")
            self.assertIn("no result was saved",
                          status["message"])


class DashboardSpeedTests(unittest.TestCase):
    def test_simple_card_and_detail_exist(self):
        self.assertIn('id="simpleSpeed"', DASH)
        self.assertIn('id="speedBody"', DASH)
        self.assertIn("data-speed-start", DASH)
        self.assertIn("data-speed-cancel", DASH)
        self.assertIn("Test my speed", DASH)
        self.assertIn("35 MB of empty test data", DASH)
        self.assertIn(r".\\wintune-cli.ps1 speed", DASH)

    def test_cli_verb_wired(self):
        cli = (ROOT / "wintune-cli.ps1").read_text(
            encoding="utf-8")
        self.assertIn("'speed' {", cli)
        self.assertIn("speed -History", cli)


if __name__ == "__main__":
    unittest.main()
