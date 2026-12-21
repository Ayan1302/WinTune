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
import sys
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
# All three network fixes change machine-wide adapter/profile
# settings, so Windows requires an elevated (administrator) process
# to apply or undo them. Preview is read-only and works unelevated.
ADMIN_REQUIRED_NETWORK_CHANGES = NETWORK_CHANGES

ADMIN_MESSAGE = (
    "This one needs administrator permission. Nothing was changed. "
    "Choose \u201cReopen WinTune with permission\u201d and Windows will "
    "ask you to approve; WinTune then reopens this same results "
    "dashboard, and you preview and confirm again before anything "
    "changes.")
ADMIN_FALLBACK_MESSAGE = (
    "This one needs administrator permission. Nothing was changed. "
    "Close WinTune, right-click WinTune.exe and choose \u201cRun as "
    "administrator\u201d (for the .bat path, right-click WinTune.bat "
    "and choose \u201cRun as administrator\u201d), then use the buttons "
    "again. The advanced command is also available below.")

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

    def __init__(self, status: int, message: str,
                 details: str | None = None,
                 error_code: str | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.details = details
        self.error_code = error_code

    def payload(self) -> dict:
        out = {"ok": False, "message": self.message}
        if self.details:
            out["details"] = self.details
        if self.error_code:
            out["error_code"] = self.error_code
        return out



def is_elevated() -> bool:
    """True if this process already has administrator rights.

    Windows-only check via shell32; elsewhere (tests/dev) False, so
    admin-gated messaging can be exercised without Windows.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def calm_error(raw: object) -> tuple[str, str]:
    """Map a raw Windows/PowerShell error to (calm message, code).

    The raw text is preserved separately as ``details`` for the
    dashboard's Advanced/details toggle; it must never be the main
    message a non-technical user reads.
    """
    text = str(raw or "").strip()
    low = text.lower()
    if any(n in low for n in (
            "controlled folder access", "ransomware protection")):
        return (
            "Stopped before changing anything: Windows Controlled "
            "Folder Access is protecting this folder, and WinTune is "
            "not in its allowed list yet. That protection is doing "
            "its job -- do not turn it or Defender off. To allow "
            "WinTune: Windows Security > Virus & threat protection > "
            "Ransomware protection > Allow an app through Controlled "
            "folder access, add WinTune.exe (or powershell.exe for "
            "the .bat path), then preview again. Nothing was changed.",
            "controlled_folder_access")
    if any(n in low for n in (
            "cim resource", "access to a cim", "set-netconnectionprofile",
            "networkcategory", "not running powershell elevated",
            "requires elevation", "requested operation requires elevation",
            "administrator permission", "run as administrator",
            "0x80041003", "access denied", "access is denied",
            "unauthorizedaccess", "permission denied")):
        return (ADMIN_MESSAGE, "admin_required")
    # Relocate refusals (v1.12.2): specific calm reason + what to
    # do instead, never the generic failure. Defence in depth --
    # bridge-actions.ps1 normally sends structured refusals already.
    relocate_copy = (
        (("cross-drive", "different drives"),
         "WinTune will not move this folder. Those folders are on "
         "different drives, so this would copy every byte rather "
         "than being an instant move, and WinTune does not do that "
         "from the dashboard. For games, use Steam/Epic library "
         "settings to move them to the other drive. For a personal "
         "folder, pick a destination on the same drive, or use the "
         "Advanced command with -AllowCrossDrive after previewing. "
         "Nothing was moved."),
        (("destination already exists",),
         "WinTune will not move this folder. A folder with that "
         "name already exists at the destination, and WinTune will "
         "not merge or overwrite it. Rename or move the existing "
         "folder yourself first, or choose a different destination. "
         "Nothing was moved."),
        (("system/app/game", "protected (system/app/game"),
         "WinTune will not move this folder. That is a game, app "
         "or Windows system folder, and moving it by hand can break "
         "the game or app because launchers remember the old "
         "location. For games, move them inside Steam/Epic library "
         "settings instead. For personal files, pick a folder like "
         "a Desktop archive. Nothing was moved."),
        (("drive root", "whole drive"),
         "WinTune will not move this folder. That is a whole drive, "
         "and WinTune never moves a whole drive. Pick one personal "
         "folder inside it instead, like a Desktop archive folder. "
         "Nothing was moved."),
        (("inside the source", "move into itself",
          "inside the destination", "nested move",
          "destination is the source"),
         "WinTune will not move this folder. A folder cannot move "
         "into itself. Choose a destination outside the folder. "
         "Nothing was moved."),
        (("shortcut path already exists",),
         "WinTune will not move this folder. A shortcut with that "
         "name already exists where the folder is now, and WinTune "
         "will not overwrite it. Rename or remove that shortcut "
         "yourself, then preview again. Nothing was moved."),
        (("source folder does not exist",),
         "WinTune could not find that folder, so there is nothing "
         "to move. Check the path for typos, or pick the folder "
         "again. Nothing was moved."),
        (("relocation refused",),
         "WinTune will not move this folder: " + text +
         " Nothing was moved."),
    )
    for needles, message in relocate_copy:
        if any(n in low for n in needles):
            return (message, "relocate_refused")
    if any(n in low for n in (
            "operation was canceled by the user",
            "operation was cancelled by the user", "1223")):
        return (
            "No problem -- Windows permission was not approved, so "
            "WinTune did not reopen and nothing was changed. You can "
            "try again whenever you are ready.", "uac_declined")
    return (
        "WinTune stopped before finishing that step, so it did not "
        "apply the change. Nothing was changed unless an Undo button "
        "or journal is shown. You can preview again, or open the "
        "technical details below if you want help diagnosing it.",
        "action_failed")


def normalise_result(result: object) -> dict:
    """Ensure executor failures reach the page as calm copy.

    bridge-actions.ps1 already returns calm messages for known
    cases; this is defence in depth for raw PowerShell exceptions
    (CIM/elevation/access-denied) and any future script path.
    """
    if not isinstance(result, dict):
        message, code = calm_error(result)
        return {"ok": False, "message": message,
                "details": str(result), "error_code": code}
    out = dict(result)
    if out.get("ok", True):
        return out
    raw = str(out.get("message") or "")
    # Already-calm messages from bridge-actions.ps1 (CFA guidance,
    # folder-not-found, unknown action) pass through untouched.
    if raw.startswith(("Stopped before", "Folder not found",
                       "Unknown ", "Invalid bridge",
                       "I can't find", "Good news",
                       "WinTune will not move this folder",
                       "WinTune could not find that folder")):
        # Structured relocate refusals keep code + refusals list;
        # raw reason stays in details for Advanced.
        out.setdefault("error_code", "relocate_refused")
        return out
    message, code = calm_error(raw)
    out["message"] = message
    out.setdefault("details", raw)
    out.setdefault("error_code", code)
    if code == "admin_required":
        out["requires_admin"] = True
    return out


def _ps_quote(value: str) -> str:
    """Single-quote a string for PowerShell ('' escapes a quote)."""
    return "'" + value.replace("'", "''") + "'"


def _windows_arg(value: str) -> str:
    """Quote one argument for the Windows command line Start-Process
    builds from -ArgumentList (paths with spaces must be quoted)."""
    if value and not any(c in value for c in ' \t"'):
        return value
    return '"' + value.replace('"', '\\"') + '"'


def elevated_relaunch_command(argv: list[str],
                              cwd: str | Path | None = None) -> list[str]:
    """powershell.exe command that relaunches ``argv`` via UAC.

    Only ever built from WinTune's own fixed relaunch argv (exe /
    python + bridge args), never from browser-supplied data.
    """
    if not argv:
        raise ValueError("empty relaunch argv")
    args = ", ".join(_ps_quote(_windows_arg(a)) for a in argv[1:])
    script = f"Start-Process -FilePath {_ps_quote(argv[0])} -Verb RunAs"
    if args:
        script += f" -ArgumentList @({args})"
    if cwd:
        script += f" -WorkingDirectory {_ps_quote(str(cwd))}"
    return ["powershell.exe", "-NoProfile", "-Command", script]


def run_elevated_relaunch(argv: list[str], cwd: Path,
                          runner=subprocess.run) -> None:
    """Ask Windows (UAC) to reopen WinTune elevated.

    Blocks while the UAC prompt is answered. Raises RuntimeError
    with the raw reason (e.g. user declined) for calm mapping.
    """
    proc = runner(elevated_relaunch_command(argv, cwd),
                  capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raw = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(raw or "Windows did not reopen WinTune.")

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
            400, "WinTune will not move this folder. That location "
                 "is a game, app or Windows system folder, and "
                 "moving it by hand can break the game or app "
                 "because launchers remember the old location. For "
                 "games, move them inside Steam/Epic library "
                 "settings instead. For personal files, pick a "
                 "folder like a Desktop archive. Nothing was moved.",
            error_code="relocate_refused")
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
            message, code = calm_error(exc)
            raise BridgeError(500, message, details=str(exc),
                              error_code=code)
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
        raw = (proc.stdout or proc.stderr or "").strip()
        message, code = calm_error(raw)
        raise BridgeError(500, message, details=raw or None,
                          error_code=code)


class Bridge:
    """Session state: token, server-side plans, executor, dashboard."""

    def __init__(self, work_dir: Path, dashboard_html: str,
                 executor=None, idle_timeout: float = IDLE_TIMEOUT_SECONDS,
                 elevated: bool | None = None,
                 relaunch_elevated=None):
        self.work_dir = Path(work_dir)
        self.dashboard_html = dashboard_html
        self.executor = executor or PowerShellExecutor(self.work_dir)
        self.elevated = is_elevated() if elevated is None else elevated
        # Callable that UAC-relaunches WinTune (bridge-only, same
        # results dashboard). None -> calm right-click instructions.
        self.relaunch_elevated = relaunch_elevated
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
        config = {"token": self.token, "api": "/api/action",
                  "elevated": self.elevated,
                  "can_elevate": self.relaunch_elevated is not None}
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
        if action == "elevate":
            return self._elevate(payload)
        if action == "undo":
            return self._undo(payload)
        if action not in ACTIONS:
            raise BridgeError(400, f"Unknown action '{action}'. "
                                   "Nothing was changed.")
        if phase == "plan":
            params = validate_params(action, payload.get("params"))
            result = normalise_result(self.executor(
                {"action": action, "phase": "plan", "params": params}))
            if action == "network" and result.get("ok", True):
                result = self._annotate_admin(result)
            return self._store_plan(action, params, result)
        if phase == "apply":
            return self._apply(action, payload)
        raise BridgeError(400, "Phase must be 'plan' or 'apply'.")


    def _annotate_admin(self, result: dict) -> dict:
        """Network preview: warn calmly *before* Apply if this
        session lacks administrator rights."""
        out = dict(result)
        out["requires_admin"] = not self.elevated
        out["can_elevate"] = self.relaunch_elevated is not None
        if not self.elevated:
            note = (ADMIN_MESSAGE if self.relaunch_elevated
                    else ADMIN_FALLBACK_MESSAGE)
            msg = str(out.get("message") or "")
            # Drop any outdated "use admin PowerShell" sentence.
            msg = msg.split(" DNS/NIC changes need admin")[0]
            out["message"] = (msg + " " + note).strip()
        return out

    def _admin_refusal(self) -> dict:
        return {"ok": False, "requires_admin": True,
                "can_elevate": self.relaunch_elevated is not None,
                "error_code": "admin_required",
                "message": (ADMIN_MESSAGE if self.relaunch_elevated
                            else ADMIN_FALLBACK_MESSAGE)}

    def _elevate(self, payload: dict) -> dict:
        if payload.get("confirm") is not True:
            raise BridgeError(
                400, "Reopening with administrator permission needs "
                     "your explicit confirmation. Nothing was changed.")
        if self.elevated:
            return {"ok": True, "message":
                    "WinTune already has administrator permission. "
                    "Preview the fix and click Apply."}
        if self.relaunch_elevated is None:
            return self._admin_refusal()
        try:
            self.relaunch_elevated()
        except Exception as exc:  # UAC declined / launch failed
            message, code = calm_error(exc)
            return {"ok": False, "requires_admin": True,
                    "can_elevate": True, "error_code": code,
                    "message": message, "details": str(exc)}
        return {"ok": True, "finish": True,
                "elevated_relaunch": True,
                "message": "Windows permission approved. WinTune is "
                           "reopening with permission and this same "
                           "results dashboard will open in a new tab. "
                           "Nothing has changed yet -- preview the "
                           "fix there and confirm again to apply it. "
                           "You can close this tab."}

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
            peek = self._plans.get(plan_id) \
                if isinstance(plan_id, str) else None
            if (peek is not None and peek["action"] == action
                    and action == "network" and not self.elevated):
                # Do not consume the plan or call PowerShell at all:
                # Windows would only refuse with a raw CIM/elevation
                # error. The dashboard offers the UAC reopen instead.
                return self._admin_refusal()
            stored = self._plans.pop(plan_id, None) \
                if isinstance(plan_id, str) else None
        if stored is None or stored["action"] != action:
            raise BridgeError(
                400, "That preview has expired or was already used. "
                     "Preview the plan again -- nothing was changed.")
        result = normalise_result(self.executor(
            {"action": action, "phase": "apply",
             "params": stored["params"], "plan": stored["plan"]}))
        result.setdefault("ok", True)
        if result.get("error_code") == "admin_required":
            result["can_elevate"] = self.relaunch_elevated is not None
            if self.relaunch_elevated is None:
                result["message"] = ADMIN_FALLBACK_MESSAGE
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
        if kind == "network" and not self.elevated:
            return self._admin_refusal()
        result = normalise_result(self.executor(
            {"action": "undo", "phase": "apply",
             "params": {"kind": kind, "journal_path": journal}}))
        result.setdefault("ok", True)
        if result.get("error_code") == "admin_required":
            result["can_elevate"] = self.relaunch_elevated is not None
            if self.relaunch_elevated is None:
                result["message"] = ADMIN_FALLBACK_MESSAGE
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
                self._json(exc.status, exc.payload())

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
                self._json(exc.status, exc.payload())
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
                 idle_timeout: float = IDLE_TIMEOUT_SECONDS,
                 relaunch_argv: list[str] | None = None,
                 elevated: bool | None = None) -> str:
    """Serve the dashboard + bridge until finish/idle/close.

    Returns the local URL. Blocks; callers run it as the final step
    of the launcher so closing the console ends the session.
    """
    relaunch = None
    if relaunch_argv:
        def relaunch():
            run_elevated_relaunch(relaunch_argv, Path(work_dir))
    bridge = Bridge(work_dir, dashboard_html, executor=executor,
                    idle_timeout=idle_timeout, elevated=elevated,
                    relaunch_elevated=relaunch)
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
