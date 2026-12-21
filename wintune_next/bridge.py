"""Local dashboard bridge: action buttons for non-technical users.

WinTune.exe (or WinTune.bat with Python) serves the results dashboard
from a tiny HTTP server bound to 127.0.0.1 on a random port, so the
calm cards / fix catalogue can offer real buttons:

    Preview plan  ->  plan summary in the page  ->  Apply  ->  Undo

instead of asking a beginner to copy PowerShell commands. The
copy-command path stays in the page as the advanced option, and is
the only path when the dashboard is opened as a plain file (demo /
drag-drop / GitHub Pages): no bridge, no buttons, nothing changes.

Security design (see docs/dashboard-bridge.md for the threat model):

* Binds 127.0.0.1 only, random ephemeral port. Never 0.0.0.0.
* One-time random token (256-bit) generated per session, embedded
  only in the dashboard HTML this server itself serves. Every API
  request must present it in the ``X-WinTune-Token`` header
  (constant-time compare). A random website cannot read the token
  (same-origin policy), and the custom header forces a CORS
  preflight that this server refuses -- no CORS headers are ever
  sent, so cross-origin pages cannot call the API at all.
* ``Origin`` (when sent) must be exactly this server's own origin;
  ``Host`` must be ``127.0.0.1:<port>`` (DNS-rebinding defence).
* Allowlisted actions only -- there is no "run this command" route:
  organise / duplicates / relocate / network fix, each plan then
  apply, plus undo by journal. Parameters are validated here and
  again by the PowerShell lib/ safety checks (protected paths,
  shortcuts, game/app/system folders refused).
* Apply requires a server-side ``plan_id`` issued by the plan phase
  plus explicit ``confirm: true`` from the UI after showing the
  summary. Plan details live server-side; the browser cannot tamper
  with the file list between preview and apply. Plans expire and
  are single-use.
* Journal-first apply and undo are the existing lib/ behaviour;
  quarantine never deletes. Nothing is uploaded, no telemetry.
* The server stops on idle timeout, on the dashboard's "finish"
  signal, or when the exe/console is closed.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import re
import secrets
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TOKEN_HEADER = "X-WinTune-Token"
BRIDGE_PLACEHOLDER = "/*__WINTUNE_BRIDGE__*/null"
PLAN_TTL_SECONDS = 15 * 60
IDLE_TIMEOUT_SECONDS = 30 * 60
MAX_BODY_BYTES = 64 * 1024

# The complete allowlist. Anything else is refused, always.
ACTIONS = ("organise", "duplicates", "relocate", "network")
NETWORK_CHANGES = ("DnsServers", "NetworkProfilePrivate",
                   "NicPowerSavingOff")
UNDO_KINDS = ("storage", "relocate", "network")

# Paths the bridge will never accept as an action target, mirroring
# the lib/ protected-path rules (defence in depth: PowerShell checks
# again before anything moves).
_PROTECTED_RE = re.compile(
    r"(?i)(^|[\\/])(\.git|windows|program files( \(x86\))?|programdata|"
    r"system volume information|\$recycle\.bin|recovery|boot|"
    r"steamapps|epic games|riot games|valorant|"
    r"appdata[\\/](local|roaming)[\\/](microsoft|google))([\\/]|$)")


class BridgeError(Exception):
    """Refusal with an HTTP status and a calm, user-facing message."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def validate_target_path(raw: object, *, what: str = "folder") -> str:
    """Validate a user-supplied folder path server-side.

    Existence/protected checks that need the real filesystem happen
    in PowerShell; here we refuse empty, relative-with-traversal,
    drive-root, and obviously protected/system locations.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise BridgeError(400, f"Please choose a {what} first.")
    path = raw.strip().strip('"')
    if len(path) > 1024 or "\x00" in path:
        raise BridgeError(400, f"That {what} path does not look valid.")
    if re.fullmatch(r"[A-Za-z]:[\\/]?", path) or path in ("/", "\\"):
        raise BridgeError(
            400, "WinTune will not act on a whole drive root. "
                 f"Choose a specific {what} inside it.")
    if _PROTECTED_RE.search(path):
        raise BridgeError(
            400, "That location is protected (system/app/game folder) "
                 "and WinTune refuses to touch it. Nothing was changed.")
    return path


def validate_params(action: str, params: object) -> dict:
    """Validate + normalise params for one allowlisted action."""
    if action not in ACTIONS:
        raise BridgeError(400, f"Unknown action '{action}'. "
                               "Nothing was changed.")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise BridgeError(400, "Invalid request. Nothing was changed.")
    out: dict = {}
    if action == "organise":
        target = params.get("target", "downloads")
        if target not in ("documents", "downloads", "custom"):
            raise BridgeError(400, "Choose Documents, Downloads, or a "
                                   "folder path.")
        out["target"] = target
        if target == "custom":
            out["path"] = validate_target_path(params.get("path"))
    elif action == "duplicates":
        out["path"] = validate_target_path(
            params.get("path") or "downloads-default", what="folder") \
            if params.get("path") else None
    elif action == "relocate":
        out["source"] = validate_target_path(params.get("source"),
                                             what="folder to move")
        out["destination_parent"] = validate_target_path(
            params.get("destination_parent"),
            what="destination folder")
    elif action == "network":
        change = params.get("change")
        if change not in NETWORK_CHANGES:
            raise BridgeError(400, "Unknown network fix. "
                                   "Nothing was changed.")
        out["change"] = change
        if change == "DnsServers":
            servers = params.get("dns_servers") or ["1.1.1.1", "9.9.9.9"]
            if (not isinstance(servers, list) or not 1 <= len(servers) <= 4
                    or any(not _is_ip(s) for s in servers)):
                raise BridgeError(400, "DNS servers must be 1-4 valid "
                                       "IP addresses.")
            out["dns_servers"] = list(servers)
    return out


def _is_ip(value: object) -> bool:
    try:
        ipaddress.ip_address(str(value))
        return True
    except ValueError:
        return False


def validate_journal_path(raw: object, work_dir: Path) -> str:
    """Undo only accepts journals under the WinTune work folder's
    backups/ tree -- the only place WinTune writes journals."""
    if not isinstance(raw, str) or not raw.strip():
        raise BridgeError(400, "No journal to undo from.")
    path = raw.strip().strip('"')
    normalised = path.replace("\\", "/").lower()
    work = str(work_dir).replace("\\", "/").lower().rstrip("/")
    if "/backups/" not in normalised or not normalised.endswith(".json"):
        raise BridgeError(400, "That is not a WinTune journal. "
                               "Nothing was changed.")
    # Windows paths compare case-insensitively; require the journal to
    # sit under this session's work folder when both look absolute.
    if re.match(r"^[a-z]:/", normalised) and re.match(r"^[a-z]:/", work):
        if not normalised.startswith(work + "/backups/"):
            raise BridgeError(
                400, "That journal is outside this WinTune folder. "
                     "Use the undo command printed when it was created.")
    return path


class PowerShellExecutor:
    """Runs bridge-actions.ps1 with structured JSON in/out.

    The request is written to a temp JSON file inside the work dir
    (never interpolated into a command line, so paths with quotes or
    spaces cannot inject anything) and the script prints one
    ``WINTUNE-BRIDGE-JSON:{...}`` line with the result.
    """

    def __init__(self, work_dir: Path, runner=subprocess.run):
        self.work_dir = Path(work_dir)
        self.runner = runner

    def __call__(self, request: dict) -> dict:
        script = self.work_dir / "bridge-actions.ps1"
        if not script.is_file():
            raise BridgeError(500, "bridge-actions.ps1 is missing from "
                                   "the WinTune folder; re-run "
                                   "WinTune.exe / WinTune.bat.")
        req_path = self.work_dir / ".bridge-request.json"
        req_path.write_text(json.dumps(request), encoding="utf-8")
        try:
            proc = self.runner(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy",
                 "Bypass", "-File", str(script),
                 "-RequestPath", str(req_path)],
                cwd=str(self.work_dir), capture_output=True, text=True,
                timeout=3600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BridgeError(500, f"The action could not run: {exc}. "
                                   "Nothing was changed by the bridge.")
        finally:
            try:
                req_path.unlink()
            except OSError:
                pass
        for line in reversed((proc.stdout or "").splitlines()):
            if line.startswith("WINTUNE-BRIDGE-JSON:"):
                try:
                    return json.loads(line.split(":", 1)[1])
                except json.JSONDecodeError:
                    break
        tail = (proc.stdout or proc.stderr or "").strip().splitlines()
        raise BridgeError(
            500, "WinTune could not complete that step"
                 + (f": {tail[-1]}" if tail else "")
                 + " Nothing was changed unless a journal was printed "
                   "in the WinTune window.")


class Bridge:
    """Session state: token, server-side plans, executor, dashboard."""

    def __init__(self, work_dir: Path, dashboard_html: str,
                 executor=None, idle_timeout: float = IDLE_TIMEOUT_SECONDS):
        self.work_dir = Path(work_dir)
        self.dashboard_html = dashboard_html
        self.executor = executor or PowerShellExecutor(self.work_dir)
        self.token = secrets.token_urlsafe(32)
        self.idle_timeout = idle_timeout
        self.last_activity = time.monotonic()
        self._plans: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.port: int | None = None

    # -- dashboard -------------------------------------------------
    def dashboard_page(self) -> str:
        """Dashboard HTML with the one-time bridge token embedded.

        Only ever served by this localhost server; the file on disk
        (WinTune-Results.html) never contains the token, so sharing
        the file cannot share bridge access.
        """
        config = {"token": self.token, "api": "/api/action"}
        encoded = json.dumps(config).replace("</", "<\\/")
        if BRIDGE_PLACEHOLDER in self.dashboard_html:
            return self.dashboard_html.replace(
                BRIDGE_PLACEHOLDER, encoded, 1)
        return self.dashboard_html

    # -- auth --------------------------------------------------------
    def check_auth(self, headers) -> None:
        host = headers.get("Host", "")
        if self.port is not None and host != f"127.0.0.1:{self.port}":
            raise BridgeError(403, "Refused: unexpected host.")
        origin = headers.get("Origin")
        if origin is not None and self.port is not None:
            if origin != f"http://127.0.0.1:{self.port}":
                raise BridgeError(403, "Refused: cross-origin request.")
        presented = headers.get(TOKEN_HEADER, "")
        if not presented or not hmac.compare_digest(presented,
                                                    self.token):
            raise BridgeError(403, "Refused: missing or invalid "
                                   "WinTune session token.")

    # -- actions -----------------------------------------------------
    def handle(self, payload: object) -> dict:
        """One API call: {action, phase, params?, plan_id?, confirm?}."""
        self.last_activity = time.monotonic()
        if not isinstance(payload, dict):
            raise BridgeError(400, "Invalid request.")
        action = payload.get("action")
        phase = payload.get("phase")
        if action == "finish" and phase == "apply":
            return {"ok": True, "finish": True,
                    "message": "Bridge closing. Nothing else changed."}
        if action == "undo":
            return self._undo(payload)
        if action not in ACTIONS:
            raise BridgeError(400, f"Unknown action '{action}'. "
                                   "Nothing was changed.")
        if phase == "plan":
            params = validate_params(action, payload.get("params"))
            result = self.executor({"action": action, "phase": "plan",
                                    "params": params})
            return self._store_plan(action, params, result)
        if phase == "apply":
            return self._apply(action, payload)
        raise BridgeError(400, "Phase must be 'plan' or 'apply'.")

    def _store_plan(self, action: str, params: dict,
                    result: dict) -> dict:
        if not result.get("ok", True):
            return result
        plan_id = secrets.token_urlsafe(24)
        with self._lock:
            self._prune_plans()
            self._plans[plan_id] = {
                "action": action, "params": params,
                "plan": result.get("plan"),
                "expires": time.monotonic() + PLAN_TTL_SECONDS,
            }
        public = {k: v for k, v in result.items() if k != "plan"}
        public["plan_id"] = plan_id
        public["ok"] = True
        return public

    def _apply(self, action: str, payload: dict) -> dict:
        if payload.get("confirm") is not True:
            raise BridgeError(
                400, "Apply needs your explicit confirmation after "
                     "seeing the plan. Nothing was changed.")
        plan_id = payload.get("plan_id")
        with self._lock:
            self._prune_plans()
            stored = self._plans.pop(plan_id, None) \
                if isinstance(plan_id, str) else None
        if stored is None or stored["action"] != action:
            raise BridgeError(
                400, "That preview has expired or was already used. "
                     "Preview the plan again -- nothing was changed.")
        result = self.executor({"action": action, "phase": "apply",
                                "params": stored["params"],
                                "plan": stored["plan"]})
        result.setdefault("ok", True)
        return result

    def _undo(self, payload: dict) -> dict:
        if payload.get("confirm") is not True:
            raise BridgeError(400, "Undo needs your explicit "
                                   "confirmation. Nothing was changed.")
        kind = payload.get("kind")
        if kind not in UNDO_KINDS:
            raise BridgeError(400, "Unknown undo type. "
                                   "Nothing was changed.")
        journal = validate_journal_path(payload.get("journal_path"),
                                        self.work_dir)
        result = self.executor({"action": "undo", "phase": "apply",
                                "params": {"kind": kind,
                                           "journal_path": journal}})
        result.setdefault("ok", True)
        return result

    def _prune_plans(self) -> None:
        now = time.monotonic()
        expired = [pid for pid, p in self._plans.items()
                   if p["expires"] < now]
        for pid in expired:
            del self._plans[pid]

    def idle_expired(self) -> bool:
        return (time.monotonic() - self.last_activity
                > self.idle_timeout)


def make_handler(bridge: Bridge):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # quiet; no request logging
            pass

        def _send(self, status: int, body: bytes,
                  content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            # No CORS headers, ever: cross-origin pages get nothing.
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj: dict) -> None:
            self._send(status, json.dumps(obj).encode("utf-8"),
                       "application/json; charset=utf-8")

        def do_GET(self):
            try:
                if self.path in ("/", "/index.html"):
                    # The page itself carries the token; it is only
                    # reachable on 127.0.0.1 during this session.
                    host = self.headers.get("Host", "")
                    if bridge.port is not None and \
                            host != f"127.0.0.1:{bridge.port}":
                        raise BridgeError(403, "Refused: unexpected host.")
                    bridge.last_activity = time.monotonic()
                    self._send(200,
                               bridge.dashboard_page().encode("utf-8"),
                               "text/html; charset=utf-8")
                elif self.path == "/api/health":
                    bridge.check_auth(self.headers)
                    self._json(200, {"ok": True, "bridge": True})
                else:
                    self._json(404, {"ok": False,
                                     "message": "Not found."})
            except BridgeError as exc:
                self._json(exc.status,
                           {"ok": False, "message": exc.message})

        def do_POST(self):
            try:
                if self.path != "/api/action":
                    self._json(404, {"ok": False,
                                     "message": "Not found."})
                    return
                bridge.check_auth(self.headers)
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > MAX_BODY_BYTES:
                    raise BridgeError(400, "Invalid request size.")
                payload = json.loads(
                    self.rfile.read(length).decode("utf-8"))
                result = bridge.handle(payload)
                self._json(200, result)
                if result.get("finish"):
                    threading.Thread(target=self.server.shutdown,
                                     daemon=True).start()
            except BridgeError as exc:
                self._json(exc.status,
                           {"ok": False, "message": exc.message})
            except (ValueError, UnicodeDecodeError):
                self._json(400, {"ok": False,
                                 "message": "Invalid request."})

        def do_OPTIONS(self):
            # CORS preflight from any other site: refuse, no headers.
            self._json(403, {"ok": False,
                             "message": "Cross-origin refused."})

    return Handler


def serve_bridge(work_dir: Path, dashboard_html: str,
                 executor=None, open_browser=None,
                 idle_timeout: float = IDLE_TIMEOUT_SECONDS) -> str:
    """Serve the dashboard + bridge until finish/idle/close.

    Returns the local URL. Blocks; callers run it as the final step
    of the launcher so closing the console ends the session.
    """
    bridge = Bridge(work_dir, dashboard_html, executor=executor,
                    idle_timeout=idle_timeout)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(bridge))
    bridge.port = server.server_address[1]
    url = f"http://127.0.0.1:{bridge.port}/"
    print(f"Dashboard with action buttons: {url}")
    print("Buttons work only in this browser tab, only while this "
          "WinTune window stays open. Close it to end the session.")
    if open_browser is not None:
        open_browser(url)

    def watchdog():
        while not bridge.idle_expired():
            time.sleep(5)
        server.shutdown()

    threading.Thread(target=watchdog, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return url
