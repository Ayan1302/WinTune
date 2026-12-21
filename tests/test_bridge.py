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
    ACTIONS, Bridge, BridgeError, calm_error,
    elevated_relaunch_command, make_handler, normalise_result,
    validate_journal_path, validate_params, validate_target_path)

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


class TestAdminElevationUx(unittest.TestCase):
    """v1.12.1: network apply without admin must be mom-calm."""

    def _bridge(self, elevated=False, relaunch=None, executor=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Bridge(Path(tmp.name), DASHBOARD,
                      executor=executor or FakeExecutor(Path(tmp.name)),
                      elevated=elevated, relaunch_elevated=relaunch)

    def test_raw_cim_and_profile_errors_map_calm(self):
        for raw in (
                "Access to a CIM resource was not available to the client.",
                "Unable to set the NetworkCategory due to one of the "
                "following possible reasons: not running PowerShell "
                "elevated; Set-NetConnectionProfile failed",
                "Access is denied. (0x80041003)"):
            message, code = calm_error(raw)
            self.assertEqual(code, "admin_required")
            self.assertIn("needs administrator permission", message)
            self.assertIn("Nothing was changed", message)
            self.assertNotIn("CIM", message)
            self.assertNotIn("NetworkCategory", message)
        message, code = calm_error(
            "Controlled Folder Access blocked the move")
        self.assertEqual(code, "controlled_folder_access")
        self.assertIn("do not turn it or Defender off", message)

    def test_normalise_result_keeps_raw_only_as_details(self):
        out = normalise_result({"ok": False, "message":
            "Stopped: Access to a CIM resource was not available"})
        self.assertTrue(out["requires_admin"])
        self.assertNotIn("CIM", out["message"])
        self.assertIn("CIM", out["details"])

    def test_network_preview_warns_and_apply_never_calls_executor(self):
        calls = []
        def executor(req):
            calls.append(req)
            return {"ok": True, "message": "Preview only.",
                    "summary": {"count": 1, "total_mb": 0,
                                "destination": "x", "preview": [],
                                "more": 0}, "plan": {}}
        bridge = self._bridge(relaunch=lambda: None, executor=executor)
        plan = bridge.handle({"action": "network", "phase": "plan",
                              "params": {"change": "DnsServers"}})
        self.assertTrue(plan["requires_admin"])
        self.assertTrue(plan["can_elevate"])
        self.assertIn("Reopen WinTune with permission",
                      plan["message"])
        applied = bridge.handle({"action": "network", "phase": "apply",
                                 "confirm": True,
                                 "plan_id": plan["plan_id"]})
        self.assertFalse(applied["ok"])
        self.assertTrue(applied["requires_admin"])
        self.assertIn("Nothing was changed", applied["message"])
        # Executor saw preview only -- no doomed raw-error apply.
        self.assertEqual([c["phase"] for c in calls], ["plan"])

    def test_elevate_relaunch_and_declined_uac_are_calm(self):
        launched = []
        bridge = self._bridge(relaunch=lambda: launched.append(True))
        out = bridge.handle({"action": "elevate", "phase": "apply",
                             "confirm": True})
        self.assertTrue(out["ok"] and out["finish"])
        self.assertEqual(launched, [True])
        self.assertIn("preview the fix there and confirm again",
                      out["message"])

        def declined():
            raise RuntimeError(
                "The operation was canceled by the user.")
        bridge = self._bridge(relaunch=declined)
        out = bridge.handle({"action": "elevate", "phase": "apply",
                             "confirm": True})
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_code"], "uac_declined")
        self.assertIn("nothing was changed", out["message"].lower())
        self.assertIn("canceled", out["details"])

    def test_no_relaunch_falls_back_to_right_click_instructions(self):
        bridge = self._bridge(relaunch=None)
        out = bridge.handle({"action": "elevate", "phase": "apply",
                             "confirm": True})
        self.assertFalse(out["ok"])
        self.assertIn("Run as administrator", out["message"])

    def test_elevated_session_applies_normally(self):
        bridge = self._bridge(elevated=True)
        plan = bridge.handle({"action": "network", "phase": "plan",
                              "params": {
                                  "change": "NetworkProfilePrivate"}})
        self.assertFalse(plan["requires_admin"])

    def test_relaunch_command_quoting_and_runas(self):
        cmd = elevated_relaunch_command(
            [r"C:\Program Files\WinTune\WinTune.exe", "--bridge-only",
             "--work-dir", r"C:\Users\A B\WinTune-results",
             "--dashboard", r"C:\Users\A B\WinTune-Results.html"],
            cwd=r"C:\Users\A B\WinTune-results")
        script = cmd[-1]
        self.assertIn("-Verb RunAs", script)
        self.assertIn(r"'C:\Program Files\WinTune\WinTune.exe'", script)
        self.assertIn(r'"C:\Users\A B\WinTune-results"', script)

    def test_dashboard_admin_copy_and_details_toggle(self):
        for needle in ("Reopen WinTune with permission",
                       "Advanced: technical details",
                       "data-bridge-elevate",
                       "Use the buttons below"):
            self.assertIn(needle, DASHBOARD)
        self.assertNotIn("Calm card copies the preview command",
                         DASHBOARD)
        script = (ROOT / "bridge-actions.ps1").read_text(
            encoding="utf-8")
        self.assertIn("ConvertTo-WTBridgeCalmError", script)
        self.assertIn("details = $raw", script)
        self.assertNotIn('message = "Stopped: $($_.Exception.Message)',
                         script)

    def test_relocate_refusals_specific_calm_not_generic(self):
        """v1.12.2 Ayan find: C:\\games -> D:\\games\\ refusal
        showed only the generic stopped message."""
        cases = [
            ("Relocation refused: Cross-drive relocation refused "
             "by default: C:\\games -> D:\\games is a real copy. "
             "Nothing moved.",
             "different drives", "Steam/Epic library settings"),
            ("Destination already exists: D:\\games\\games -- "
             "refusing to merge or overwrite.",
             "already exists", "different destination"),
            ("Source is (or is inside) a system/app/game folder: "
             "D:\\SteamLibrary\\game",
             "game, app or Windows system folder",
             "Steam/Epic library settings"),
            ("Source 'D:\\' is a drive root or empty",
             "whole drive", "Desktop archive"),
        ]
        for raw, bit, suggestion in cases:
            message, code = calm_error(raw)
            self.assertEqual(code, "relocate_refused", raw)
            self.assertIn("WinTune will not move this folder",
                          message)
            self.assertIn(bit, message)
            self.assertIn(suggestion, message)
            self.assertIn("Nothing was moved", message)
            self.assertNotIn("stopped before finishing", message)
        # Structured result from bridge-actions passes through with
        # refusals + raw details for Advanced intact.
        out = normalise_result({
            "ok": False, "error_code": "relocate_refused",
            "refusals": [{"code": "cross_drive",
                          "calm": "different drives",
                          "suggestion": "Steam/Epic",
                          "message": "Cross-drive..."}],
            "message": "WinTune will not move this folder. Those "
                       "folders are on different drives. Nothing "
                       "was moved.",
            "details": "Cross-drive relocation refused..."})
        self.assertEqual(out["error_code"], "relocate_refused")
        self.assertEqual(out["refusals"][0]["code"], "cross_drive")
        self.assertIn("Cross-drive", out["details"])
        self.assertIn("different drives", out["message"])
        # Protected path validation is specific too.
        with self.assertRaises(BridgeError) as ctx:
            validate_target_path(r"D:\SteamLibrary\steamapps\common\game",
                                 what="folder to move")
        self.assertIn("Steam/Epic", ctx.exception.message)


if __name__ == "__main__":
    unittest.main()
