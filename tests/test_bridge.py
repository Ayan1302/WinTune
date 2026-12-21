"""Dashboard bridge: auth, allowlist, plan->apply->undo, degrade.

Runs the real HTTP server on 127.0.0.1 with a fake executor that
performs journalled file moves in a temp dir, proving the flow
logic end to end without Windows/PowerShell.
"""
import http.client
import json
import shutil
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from wintune_next.bridge import (
    ACTIONS, Bridge, BridgeError, make_handler, validate_journal_path,
    validate_params, validate_target_path)

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD = (ROOT / "dashboard.html").read_text(encoding="utf-8")


class FakeExecutor:
    """Organise-like executor: plan lists moves, apply moves +
    journals, undo moves back. Mirrors the lib/ contract."""

    def __init__(self, work: Path):
        self.work = work
        self.calls = []

    def __call__(self, request):
        self.calls.append(request)
        action, phase = request["action"], request["phase"]
        if action == "organise" and phase == "plan":
            folder = Path(request["params"]["path"])
            entries = [{"from": str(f), "to": str(folder / "Organised" / f.name),
                        "size_mb": 0.1}
                       for f in sorted(folder.iterdir()) if f.is_file()]
            return {"ok": True, "message": "Preview only.",
                    "summary": {"count": len(entries), "total_mb": 0.1,
                                "destination": "Organised",
                                "preview": entries[:10], "more": 0},
                    "plan": {"entries": entries}}
        if action == "organise" and phase == "apply":
            entries = request["plan"]["entries"]
            journal_dir = self.work / "backups" / "storage"
            journal_dir.mkdir(parents=True, exist_ok=True)
            journal = journal_dir / "storage-test.json"
            journal.write_text(json.dumps(entries))
            for e in entries:
                Path(e["to"]).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(e["from"], e["to"])
            return {"ok": True, "count": len(entries),
                    "journal_path": str(journal),
                    "undo_kind": "storage", "message": "Done."}
        if action == "undo":
            entries = json.loads(Path(
                request["params"]["journal_path"]).read_text())
            for e in entries:
                shutil.move(e["to"], e["from"])
            return {"ok": True, "message": "Undone."}
        return {"ok": True, "message": "ok",
                "summary": {"count": 1, "total_mb": 0,
                            "destination": "x", "preview": [],
                            "more": 0},
                "plan": {}}


class BridgeServerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        self.executor = FakeExecutor(self.work)
        self.bridge = Bridge(self.work, DASHBOARD,
                             executor=self.executor)
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(self.bridge))
        self.bridge.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, method, path, payload=None, token="valid",
                origin=None, host=None):
        conn = http.client.HTTPConnection(
            "127.0.0.1", self.bridge.port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if token == "valid":
            headers["X-WinTune-Token"] = self.bridge.token
        elif token:
            headers["X-WinTune-Token"] = token
        if origin:
            headers["Origin"] = origin
        if host:
            headers["Host"] = host
        conn.request(method, path,
                     body=json.dumps(payload) if payload else None,
                     headers=headers)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        conn.close()
        return resp.status, body, dict(resp.getheaders())


class TestAuth(BridgeServerCase):
    def test_no_token_refused(self):
        status, _, _ = self.request(
            "POST", "/api/action",
            {"action": "organise", "phase": "plan"}, token=None)
        self.assertEqual(status, 403)
        self.assertEqual(self.executor.calls, [])

    def test_wrong_token_refused(self):
        status, _, _ = self.request(
            "POST", "/api/action",
            {"action": "organise", "phase": "plan"}, token="nope")
        self.assertEqual(status, 403)

    def test_cross_origin_refused_even_with_token(self):
        status, _, _ = self.request(
            "POST", "/api/action",
            {"action": "organise", "phase": "plan"},
            origin="https://evil.example")
        self.assertEqual(status, 403)

    def test_bad_host_refused_dns_rebinding(self):
        status, _, _ = self.request("GET", "/api/health",
                                    host="evil.example")
        self.assertEqual(status, 403)

    def test_no_cors_headers_and_preflight_refused(self):
        status, _, headers = self.request("OPTIONS", "/api/action")
        self.assertEqual(status, 403)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_dashboard_page_embeds_token_file_does_not(self):
        status, body, _ = self.request("GET", "/", token=None)
        self.assertEqual(status, 200)
        self.assertIn(self.bridge.token, body)
        self.assertNotIn(self.bridge.token, DASHBOARD)
        self.assertIn("/*__WINTUNE_BRIDGE__*/null", DASHBOARD)


class TestAllowlistAndValidation(unittest.TestCase):
    def test_unknown_action_refused(self):
        with self.assertRaises(BridgeError):
            validate_params("run-command", {"cmd": "calc"})
        self.assertEqual(
            set(ACTIONS),
            {"organise", "duplicates", "relocate", "network"})

    def test_network_change_allowlist_and_dns_ips(self):
        with self.assertRaises(BridgeError):
            validate_params("network", {"change": "DisableFirewall"})
        with self.assertRaises(BridgeError):
            validate_params("network", {
                "change": "DnsServers",
                "dns_servers": ["1.1.1.1; rm -rf"]})
        ok = validate_params("network", {"change": "DnsServers"})
        self.assertEqual(ok["dns_servers"], ["1.1.1.1", "9.9.9.9"])

    def test_protected_and_root_paths_refused(self):
        for bad in (r"C:\Windows\System32", r"D:\SteamLibrary\steamapps",
                    "C:\\", r"C:\Program Files\App"):
            with self.assertRaises(BridgeError, msg=bad):
                validate_target_path(bad)
        self.assertEqual(validate_target_path(r"D:\Downloads"),
                         r"D:\Downloads")

    def test_journal_must_be_wintune_backups(self):
        work = Path(r"C:\tools\WinTune2")
        with self.assertRaises(BridgeError):
            validate_journal_path(r"C:\Users\a\evil.json", work)
        with self.assertRaises(BridgeError):
            validate_journal_path(
                r"C:\other\backups\storage\x.json", work)
        ok = validate_journal_path(
            r"C:\tools\WinTune2\backups\storage\x.json", work)
        self.assertTrue(ok.endswith("x.json"))


class TestPlanApplyUndoFlow(BridgeServerCase):
    def test_full_flow_moves_then_undo_restores(self):
        folder = self.work / "Downloads"
        folder.mkdir()
        (folder / "a.txt").write_text("a")
        (folder / "b.txt").write_text("b")

        status, body, _ = self.request("POST", "/api/action", {
            "action": "organise", "phase": "plan",
            "params": {"target": "custom", "path": str(folder)}})
        self.assertEqual(status, 200)
        plan = json.loads(body)
        self.assertEqual(plan["summary"]["count"], 2)
        self.assertNotIn("plan", plan)  # entries stay server-side
        # Preview moved nothing.
        self.assertTrue((folder / "a.txt").exists())

        # Apply without confirm / without plan_id is refused.
        for payload in (
                {"action": "organise", "phase": "apply",
                 "plan_id": plan["plan_id"]},
                {"action": "organise", "phase": "apply",
                 "confirm": True, "plan_id": "forged"}):
            status, _, _ = self.request("POST", "/api/action", payload)
            self.assertEqual(status, 400)
            self.assertTrue((folder / "a.txt").exists())

        status, body, _ = self.request("POST", "/api/action", {
            "action": "organise", "phase": "apply", "confirm": True,
            "plan_id": plan["plan_id"]})
        self.assertEqual(status, 200)
        applied = json.loads(body)
        self.assertTrue((folder / "Organised" / "a.txt").exists())

        # Plan is single-use.
        status, _, _ = self.request("POST", "/api/action", {
            "action": "organise", "phase": "apply", "confirm": True,
            "plan_id": plan["plan_id"]})
        self.assertEqual(status, 400)

        status, body, _ = self.request("POST", "/api/action", {
            "action": "undo", "phase": "apply", "confirm": True,
            "kind": applied["undo_kind"],
            "journal_path": applied["journal_path"]})
        self.assertEqual(status, 200)
        self.assertTrue((folder / "a.txt").exists())


class TestDashboardDegrade(unittest.TestCase):
    def test_buttons_only_with_bridge_copy_command_kept(self):
        # Shipped file: bridge null -> panels degrade to advanced
        # copy-command; button markup exists for bridge mode.
        self.assertIn("window.WINTUNE_BRIDGE = "
                      "/*__WINTUNE_BRIDGE__*/null", DASHBOARD)
        self.assertIn("data-bridge-preview", DASHBOARD)
        self.assertIn("Preview plan (changes nothing)", DASHBOARD)
        self.assertIn("Advanced: command instead of buttons",
                      DASHBOARD)
        self.assertIn("Copy preview command (changes nothing)",
                      DASHBOARD)
        for key in ("network:DnsServers",
                    "network:NetworkProfilePrivate",
                    "network:NicPowerSavingOff",
                    'data-bridge-action="organise"',
                    'data-bridge-action="duplicates"',
                    'data-bridge-action="relocate"'):
            self.assertIn(key, DASHBOARD)

    def test_bridge_script_and_payload_wired(self):
        script = (ROOT / "bridge-actions.ps1").read_text(
            encoding="utf-8")
        for needle in ("Invoke-WTStoragePlan", "Get-WTDuplicatePlan",
                       "Move-WTFolder", "Invoke-WTNetworkApply",
                       "Undo-WTStoragePlan", "WINTUNE-BRIDGE-JSON:"):
            self.assertIn(needle, script)
        launcher = (ROOT / "packaging" / "wintune_launcher.py") \
            .read_text(encoding="utf-8")
        self.assertIn('"bridge-actions.ps1"', launcher)
        self.assertIn("serve_bridge", launcher)
        bat = (ROOT / "WinTune.ps1").read_text(encoding="utf-8")
        self.assertIn("'bridge'", bat)
        self.assertIn("NoBridge", bat)


if __name__ == "__main__":
    unittest.main()
