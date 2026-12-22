"""Audit fixes: bridge/launcher security hardening.

Pins the launch-token cookie gate, executor request-file race,
lock ownership/liveness, resolved path containment, job guards,
undo-all batching, update-cache validation, history export
allowlist, and launcher staging/shim/self-test/freshness rules.
No Windows, PowerShell or network: executors/runners are fakes.
"""
import http.client
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))

_spec = importlib.util.spec_from_file_location(
    "wintune_launcher_audit", ROOT / "packaging" / "wintune_launcher.py")
launcher = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launcher)

from wintune_next import hardening  # noqa: E402
from wintune_next.bridge import (  # noqa: E402
    Bridge, BridgeError, PowerShellExecutor, make_handler,
    powershell_exe, serve_bridge, validate_journal_path,
    validate_target_path)
from wintune_next.hardening import SingleInstanceLock  # noqa: E402
from wintune_next.history import export_history  # noqa: E402
from wintune_next.update_check import (  # noqa: E402
    check_for_update, parse_release_payload)

DASH = "<html><script>window.WINTUNE_BRIDGE = " \
       "/*__WINTUNE_BRIDGE__*/null;</script></html>"


def make_bridge(work, **kw):
    kw.setdefault("executor", lambda req: {"ok": True})
    kw.setdefault("battery_collector", lambda: {"kind": "battery"})
    kw.setdefault("wifi_sampler", lambda: {"signal_pct": 50})
    kw.setdefault("app_collector", lambda: {"updates": []})
    kw.setdefault("app_upgrader", lambda *a, **k: {"ok": True})
    kw.setdefault("update_checker", lambda: {"status": "up-to-date"})
    return Bridge(Path(work), DASH, **kw)


class ExecutorTests(unittest.TestCase):
    def test_unique_request_file_per_call_and_serialised(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "bridge-actions.ps1").write_text("# fake")
            seen, active, peak = [], [], []

            class Proc:
                def __init__(self, out):
                    self.stdout, self.stderr = out, ""
                    self.returncode = 0

            def runner(cmd, **kw):
                active.append(1)
                peak.append(len(active))
                req = Path(cmd[cmd.index("-RequestPath") + 1])
                seen.append((cmd, req,
                             json.loads(req.read_text())))
                time.sleep(0.03)
                active.pop()
                return Proc("WINTUNE-BRIDGE-JSON:"
                            + json.dumps({"ok": True,
                                          "n": seen[-1][2]["n"]}))

            executor = PowerShellExecutor(work, runner=runner)
            results, errors = {}, []

            def call(n):
                try:
                    results[n] = executor({"n": n})
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=call, args=(n,))
                       for n in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            self.assertEqual([results[n]["n"] for n in range(4)],
                             list(range(4)))
            paths = [str(req) for _cmd, req, _body in seen]
            self.assertEqual(len(set(paths)), 4)  # unique per call
            self.assertEqual(max(peak), 1)        # lock serialises
            for cmd, req, _body in seen:
                self.assertFalse(req.exists())    # cleaned up
                self.assertTrue(cmd[0].endswith(
                    r"System32\WindowsPowerShell\v1.0\powershell.exe"))
                self.assertNotEqual(cmd[0], "powershell.exe")

    def test_powershell_exe_absolute_from_systemroot(self):
        self.assertEqual(
            powershell_exe({"SystemRoot": r"D:\Windows"}),
            r"D:\Windows\System32\WindowsPowerShell\v1.0"
            r"\powershell.exe")
        # Junk / UNC / traversal SystemRoot falls back, never PATH.
        for junk in (r"\\evil\share", r"C:\Windows\..\evil",
                     "relative", ""):
            out = powershell_exe({"SystemRoot": junk})
            self.assertTrue(out.startswith(r"C:\Windows\System32"),
                            junk)
        self.assertEqual(launcher.powershell_exe(
            {"SystemRoot": r"E:\WinNT"}),
            r"E:\WinNT\System32\WindowsPowerShell\v1.0"
            r"\powershell.exe")
        for cmd in (launcher.collector_command(Path("x.ps1")),
                    launcher.actions_command(Path("C:/wt"))):
            self.assertIn(r"\System32\WindowsPowerShell\v1.0"
                          r"\powershell.exe", cmd[0])


class CookieGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bridge = make_bridge(self.tmp.name)
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(self.bridge))
        self.bridge.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, payload=None, headers=None):
        conn = http.client.HTTPConnection(
            "127.0.0.1", self.bridge.port, timeout=5)
        conn.request(method, path,
                     body=json.dumps(payload) if payload else None,
                     headers=headers or {})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        out = (resp.status, body, dict(resp.getheaders()))
        conn.close()
        return out

    def test_bare_get_refused_launch_exchange_cookie_then_page(self):
        status, body, _ = self.request("GET", "/")
        self.assertEqual(status, 403)
        self.assertNotIn(self.bridge.token, body)
        status, _, _ = self.request("GET", "/?t=wrong")
        self.assertEqual(status, 403)
        # The API token itself is not a launch token.
        status, _, _ = self.request(
            "GET", f"/?t={self.bridge.token}")
        self.assertEqual(status, 403)

        status, _, headers = self.request(
            "GET", f"/?t={self.bridge.launch_token}")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/")
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertIn("Path=/", cookie)
        pair = cookie.split(";")[0]

        # Launch token is one-time: reuse without cookie fails.
        status, _, _ = self.request(
            "GET", f"/?t={self.bridge.launch_token}")
        self.assertEqual(status, 403)
        # Cookie carries refresh / second tab, and the page the
        # cookie unlocks embeds the API token as before.
        status, body, _ = self.request(
            "GET", "/", headers={"Cookie": pair})
        self.assertEqual(status, 200)
        self.assertIn(self.bridge.token, body)
        # Dashboard fetch is same-origin, so the cookie rides
        # automatically; cookie-only API auth works...
        status, body, _ = self.request(
            "POST", "/api/action",
            {"action": "battery", "phase": "check"},
            headers={"Cookie": pair,
                     "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])
        # ...and the token header still works on its own.
        status, _, _ = self.request(
            "POST", "/api/action",
            {"action": "battery", "phase": "check"},
            headers={"X-WinTune-Token": self.bridge.token,
                     "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        # Neither credential: refused, executor never reached.
        status, _, _ = self.request(
            "POST", "/api/action",
            {"action": "battery", "phase": "check"},
            headers={"Content-Type": "application/json"})
        self.assertEqual(status, 403)

    def test_non_ascii_token_is_403_not_crash(self):
        headers = {"Host": f"127.0.0.1:{self.bridge.port}",
                   "X-WinTune-Token": "tökén-✓"}
        with self.assertRaises(BridgeError) as ctx:
            self.bridge.check_auth(headers)
        self.assertEqual(ctx.exception.status, 403)
        headers = {"Host": f"127.0.0.1:{self.bridge.port}",
                   "Cookie": "wintune_bridge=tökén"}
        with self.assertRaises(BridgeError):
            self.bridge.check_auth(headers)
        self.assertFalse(
            self.bridge.exchange_launch_token("tökén"))


class ServeBridgeLockWaitTests(unittest.TestCase):
    def test_lock_wait_retries_until_predecessor_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            held = SingleInstanceLock(Path(tmp))
            self.assertTrue(held.acquire())
            # Fail-fast when asked.
            self.assertEqual(
                serve_bridge(Path(tmp), DASH, lock_wait_seconds=0),
                "")
            threading.Timer(0.4, held.release).start()
            opened = []
            with redirect_stdout(io.StringIO()):
                url = serve_bridge(
                    Path(tmp), DASH, open_browser=opened.append,
                    idle_timeout=0.2, lock_wait_seconds=10)
            self.assertIn("/?t=", url)
            self.assertEqual(opened, [url])

    def test_launcher_bridge_only_passes_lock_wait(self):
        text = (ROOT / "packaging" / "wintune_launcher.py") \
            .read_text(encoding="utf-8")
        self.assertIn("lock_wait_seconds=30.0", text)


class HardeningLockTests(unittest.TestCase):
    def test_empty_fresh_lock_not_stale_old_empty_reclaimed(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = SingleInstanceLock(Path(tmp))
            lock.path.write_text("")  # owner mid-create
            self.assertFalse(lock.acquire())
            old = time.time() - 3600
            os.utime(lock.path, (old, old))
            self.assertTrue(lock.acquire())
            lock.release()
            self.assertFalse(lock.path.exists())

    def test_release_never_unlinks_successors_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = SingleInstanceLock(Path(tmp))
            self.assertTrue(lock.acquire())
            # A successor replaced the lock file.
            lock.path.write_text("424242 successor-token\n")
            lock.release()
            self.assertTrue(lock.path.exists())
            self.assertIn("successor-token",
                          lock.path.read_text())

    def test_windows_liveness_never_uses_os_kill(self):
        # On win32 os.kill(pid, 0) would TerminateProcess. With
        # no ctypes.windll (this host) the answer must be
        # "unknown" (None -> age-only), never a kill probe.
        with mock.patch.object(hardening.sys, "platform", "win32"):
            self.assertIsNone(hardening._pid_alive(999999999))
            self.assertTrue(hardening._pid_alive(os.getpid()))


class PathValidationTests(unittest.TestCase):
    def test_target_path_drive_absolute_only(self):
        self.assertEqual(validate_target_path(r"D:\Downloads"),
                         r"D:\Downloads")
        for bad in ("Downloads", r"C:Downloads", r"\Downloads",
                    r"\\server\share\folder", "//server/share",
                    r"C:\Users\a\..\Windows", r"C:\Users\a\.\x",
                    r"C:\PROGRA~1\App", r"C:\Users\a\APPDAT~1",
                    r"C:\Users\a\AppData\Local\Temp",
                    r"C:\Users\a\.ssh", r"C:\Users\a\AppData.\x",
                    r"C:\Users\a\.ssh ", "C:\\", r"D:\a:b",
                    r"%USERPROFILE%\Downloads", "~/Downloads"):
            with self.assertRaises(BridgeError, msg=bad):
                validate_target_path(bad)

    def test_journal_resolved_containment(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            journal = work / "backups" / "storage" / "x.json"
            journal.parent.mkdir(parents=True)
            journal.write_text("{}")
            self.assertEqual(
                validate_journal_path(str(journal), work),
                str(journal))
            for bad in ("backups/storage/x.json",
                        str(work / "backups" / ".." / "evil.json"),
                        r"\\server\share\backups\x.json",
                        str(Path(tmp) / "backups" / "x.json"),
                        str(journal) + ":ads"):
                with self.assertRaises(BridgeError, msg=bad):
                    validate_journal_path(bad, work)
            # Symlink inside backups/ pointing outside: the
            # resolved path escapes, so it is refused.
            outside = Path(tmp) / "outside.json"
            outside.write_text("{}")
            link = work / "backups" / "storage" / "link.json"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            with self.assertRaises(BridgeError):
                validate_journal_path(str(link), work)
        # Windows spellings against a Windows work dir.
        work = Path(r"C:\tools\WinTune2")
        self.assertTrue(validate_journal_path(
            r"C:\tools\WinTune2\backups\storage\x.json",
            work).endswith("x.json"))
        for bad in (r"C:\tools\WinTune2\backups\..\evil.json",
                    r"backups\storage\x.json",
                    r"C:tools\WinTune2\backups\x.json",
                    r"\\srv\share\backups\x.json"):
            with self.assertRaises(BridgeError, msg=bad):
                validate_journal_path(bad, work)


class JobGuardTests(unittest.TestCase):
    def test_finish_and_elevate_refused_while_job_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            relaunched = []
            bridge = make_bridge(
                tmp, elevated=False,
                relaunch_elevated=lambda: relaunched.append(True))
            bridge._jobs["j"] = {"status": "running",
                                 "started": time.monotonic()}
            bridge.last_activity = time.monotonic() - 100000
            self.assertFalse(bridge.idle_expired())
            with self.assertRaises(BridgeError) as ctx:
                bridge.handle({"action": "finish",
                               "phase": "apply"})
            self.assertEqual(ctx.exception.status, 409)
            with self.assertRaises(BridgeError) as ctx:
                bridge.handle({"action": "elevate",
                               "phase": "apply", "confirm": True})
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(relaunched, [])

    def test_job_completion_refreshes_activity(self):
        with tempfile.TemporaryDirectory() as tmp:
            release = threading.Event()

            def executor(req):
                release.wait(5)
                return {"ok": True, "journal_path": None}

            bridge = make_bridge(tmp, executor=executor)
            started = bridge._start_job(
                {"action": "relocate", "phase": "apply",
                 "params": {}, "plan": {}},
                total_bytes=1, watch_path=tmp, label="copy")
            bridge.last_activity = time.monotonic() - 100000
            self.assertFalse(bridge.idle_expired())
            release.set()
            for _ in range(100):
                if bridge._jobs[started["job_id"]]["status"] \
                        == "done":
                    break
                time.sleep(0.02)
            self.assertEqual(
                bridge._jobs[started["job_id"]]["status"], "done")
            self.assertGreater(bridge.last_activity,
                               time.monotonic() - 60)


class UndoAllTests(unittest.TestCase):
    def test_per_item_errors_dedupe_and_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            calls = []

            def executor(req):
                calls.append(req)
                if "bad" in req["params"]["journal_path"]:
                    raise RuntimeError("disk said no")
                return {"ok": True, "message": "Undone."}

            bridge = make_bridge(work, executor=executor)
            good = str(work / "backups" / "storage" / "good.json")
            bad = str(work / "backups" / "storage" / "bad.json")
            out = bridge.handle({
                "action": "undo-all", "phase": "apply",
                "confirm": True,
                "items": [
                    {"kind": "storage", "journal_path": good,
                     "title": "good"},
                    {"kind": "storage", "journal_path": good,
                     "title": "dupe"},
                    {"kind": "storage", "journal_path": bad,
                     "title": "bad"},
                    {"kind": "storage",
                     "journal_path": "/etc/passwd.json",
                     "title": "escape"},
                    {"kind": "nope", "journal_path": good},
                    "not-a-dict",
                ]})
            # Duplicate undone once; failures are per-item and
            # the good undo still happened.
            self.assertEqual(len(calls), 2)
            oks = [r["ok"] for r in out["results"]]
            self.assertEqual(oks.count(True), 1)
            self.assertEqual(len(out["results"]), 5)
            with self.assertRaises(BridgeError):
                bridge.handle({
                    "action": "undo-all", "phase": "apply",
                    "confirm": True,
                    "items": [{"kind": "storage",
                               "journal_path": good}] * 51})


class UpdateCacheTests(unittest.TestCase):
    RELEASE = {"tag_name": "v9.9.9",
               "html_url": "https://github.com/Ayan1302/WinTune"
                           "/releases/tag/v9.9.9",
               "published_at": "2027-01-01T00:00:00Z",
               "draft": False, "prerelease": False}

    def test_future_cache_epoch_rejected_and_refetched(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            cache = work / "backups" / "update-check" / "cache.json"
            cache.parent.mkdir(parents=True)
            cache.write_text(json.dumps({
                "version": "1.0.0", "tag": "v1.0.0",
                "url": self.RELEASE["html_url"],
                "published_at": "not a date <script>",
                "checked_at_epoch": 10_000_000_000}))
            calls = []

            def fetcher():
                calls.append(1)
                return self.RELEASE

            out = check_for_update(current="1.22.0", work_dir=work,
                                   fetcher=fetcher,
                                   now_epoch=1_000_000)
            self.assertEqual(len(calls), 1)
            self.assertEqual(out["latest_version"], "9.9.9")
            self.assertFalse(out["cached"])

    def test_published_at_validated(self):
        for bad in ("not a date", "2027-01-01", 12345,
                    "2027-13-40T99:99:99Z", None):
            out = parse_release_payload(
                {**self.RELEASE, "published_at": bad})
            self.assertIsNone(out["published_at"], bad)
        out = parse_release_payload(self.RELEASE)
        self.assertEqual(out["published_at"],
                         "2027-01-01T00:00:00Z")


class HistoryExportTests(unittest.TestCase):
    def test_export_rebuilt_from_allowlist(self):
        store = {
            "schema": 1,
            "entries": [{
                "timestamp": "2026-12-20T10:00:00+00:00",
                "version": "1.22.0", "source": "audit",
                "overall": {"score": 83, "grade": "B",
                            "path": r"C:\Users\ayan\secret"},
                "modules": {"network": {"score": 90, "grade": "A"},
                            "evil": {"score": 1, "grade": "F"}},
                "metrics": {
                    "dns_ms": 12.5, "dns_kind": "public-fast",
                    "dns_fingerprint": "deadbeef",
                    "ssid": "HomeWifi", "dns_servers": ["1.1.1.1"],
                    "drives": [{"drive": "C:", "free_gb": 10,
                                "total_gb": 100,
                                "label": "ayan"}],
                    "startup_fingerprints": ["abc"]},
                "fixes_applied": ["Organise loose files",
                                  r"C:\Users\ayan\secret"],
                "username": "ayan",
            }, {"timestamp": "junk", "overall": {}}],
            "fix_events": [{
                "timestamp": "2026-12-20T11:00:00+00:00",
                "fix": "Organise loose files", "action": "applied",
                "dedupe": "journal:abc", "path": r"C:\secret"},
                {"timestamp": "2026-12-20T11:00:00+00:00",
                 "fix": r"C:\Users\ayan", "action": "applied"}],
        }
        exported = export_history(store)
        text = json.dumps(exported)
        for forbidden in ("ayan", "secret", "deadbeef", "HomeWifi",
                          "1.1.1.1", "fingerprint", "dedupe",
                          "evil", "ssid"):
            self.assertNotIn(forbidden, text, forbidden)
        self.assertEqual(len(exported["entries"]), 1)
        entry = exported["entries"][0]
        self.assertEqual(entry["overall"],
                         {"score": 83, "grade": "B"})
        self.assertEqual(entry["metrics"]["dns_ms"], 12.5)
        self.assertEqual(entry["metrics"]["drives"],
                         [{"drive": "C:", "free_gb": 10,
                           "total_gb": 100}])
        self.assertEqual(entry["fixes_applied"],
                         ["Organise loose files"])
        self.assertEqual(len(exported["fix_events"]), 1)


class LauncherAuditTests(unittest.TestCase):
    def _symlink(self, link, target):
        try:
            Path(link).symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")

    def test_stage_payload_refuses_symlinked_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            outside = Path(tmp) / "outside.html"
            outside.write_text("mine")
            self._symlink(work / "dashboard.html", outside)
            with self.assertRaises(PermissionError):
                launcher.stage_payload(ROOT, work)
            # Preflight: nothing at all was written.
            self.assertFalse((work / "actions.ps1").exists())
            self.assertEqual(outside.read_text(), "mine")

    def test_stage_payload_refuses_linked_dir_and_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            elsewhere = Path(tmp) / "elsewhere"
            elsewhere.mkdir()
            self._symlink(work / "lib", elsewhere)
            with self.assertRaises(PermissionError):
                launcher.stage_payload(ROOT, work)
            self.assertEqual(list(elsewhere.iterdir()), [])
            linked_work = Path(tmp) / "linked-work"
            self._symlink(linked_work, elsewhere)
            with self.assertRaises(PermissionError):
                launcher.stage_payload(ROOT, linked_work)

    def test_stage_payload_refuses_symlinked_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bundle"
            for rel in launcher.PAYLOAD_FILES:
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x")
            outside = Path(tmp) / "evil.ps1"
            outside.write_text("evil")
            (root / "actions.ps1").unlink()
            self._symlink(root / "actions.ps1", outside)
            with self.assertRaises(PermissionError):
                launcher.stage_payload(root, Path(tmp) / "work")

    def test_shim_strips_only_leading_u(self):
        import wintune_next.cli as cli
        seen = []
        original = cli.main
        cli.main = lambda argv: seen.append(list(argv)) or 0
        try:
            code = launcher.dispatch_python_shim(
                ["-u", "-m", "wintune_next", "demo", "-u"])
        finally:
            cli.main = original
        self.assertEqual(code, 0)
        self.assertEqual(seen, [["demo", "-u"]])

    def test_shim_systemexit_string_code(self):
        import wintune_next.cli as cli
        original = cli.main

        def boom(argv):
            raise SystemExit("cli said no")

        cli.main = boom
        try:
            err = io.StringIO()
            with redirect_stderr(err):
                code = launcher.dispatch_python_shim(
                    ["-u", "-m", "wintune_next", "demo"])
        finally:
            cli.main = original
        self.assertEqual(code, 1)
        self.assertIn("cli said no", err.getvalue())

    def test_self_test_imports_cli_and_checks_placeholder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in launcher.PAYLOAD_FILES:
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x")
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(launcher.self_test(root), 1)
            self.assertIn("placeholder", out.getvalue())
            (root / "dashboard.html").write_text(
                "/*__WINTUNE_BRIDGE__*/null "
                "/*__WINTUNE_EMBEDDED__*/null")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(launcher.self_test(root), 0)

    def test_build_dashboard_only_fresh_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            launcher.stage_payload(ROOT, work)
            stale = work / "results.txt"
            stale.write_text("Ranked fixes:\n1. STALE FIX\n")
            old = time.time() - 86400
            os.utime(stale, (old, old))
            self.assertIsNone(launcher.build_dashboard(
                work, fresh_since=time.time()))
            fresh = work / "memory-storage-results.txt"
            fresh.write_text("FRESH DATA")
            out = launcher.build_dashboard(
                work, fresh_since=time.time() - 60)
            self.assertIsNotNone(out)
            html = out.read_text(encoding="utf-8")
            self.assertIn("FRESH DATA", html)
            self.assertNotIn("STALE FIX", html)

    def test_bat_absolute_powershell_quoted_args(self):
        bat = (ROOT / "WinTune.bat").read_text(encoding="utf-8")
        self.assertIn(
            r'"%SystemRoot%\System32\WindowsPowerShell\v1.0'
            r'\powershell.exe"', bat)
        self.assertIn('"%~dp0WinTune.ps1"', bat)
        self.assertIn('"%~1"', bat)       # per-arg re-quoting
        self.assertNotIn(" %*\n", bat)    # no verbatim forwarding


if __name__ == "__main__":
    unittest.main()
