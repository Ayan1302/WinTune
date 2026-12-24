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
* The dashboard page itself is gated, not just the API: the
  launcher opens a one-time launch URL (``/?t=<launch-token>``,
  a random token distinct from the API token and consumed on
  first use), which exchanges for an ``HttpOnly; SameSite=Strict``
  session cookie and redirects to plain ``/`` so the launch token
  leaves the address bar. ``GET /`` without that cookie (or a
  still-unused launch token) is 403 -- a process that merely
  finds/scans the port no longer receives the page with the API
  token embedded in it. Refresh/second tab works via the cookie;
  the dashboard's same-origin fetch sends it automatically, and
  the ``X-WinTune-Token`` header (constant-time compare) still
  works as before. A random website cannot read either token
  (same-origin policy), and the custom header forces a CORS
  preflight that this server refuses -- no CORS headers are ever
  sent, so cross-origin pages cannot call the API at all.
* Local-process trust boundary, stated plainly: this defends
  against websites, DNS rebinding, other network hosts, and
  local processes/users who do not have the launch URL. It does
  NOT defend against malware already running as the same Windows
  user (or as administrator): such a process can read this
  process's memory, the browser profile/history, the console
  output containing the launch URL, or simply act directly --
  no localhost token scheme can change that, and WinTune does
  not claim otherwise. Treat the printed launch URL like a
  password for the session: do not share/post it. One cookie
  caveat follows from the same boundary: cookies ignore ports,
  so the session cookie is also sent to other 127.0.0.1 services
  the browser visits during the session; it dies with the
  session (idle timeout / finish / window close), which is why
  sessions stay short.
* ``Origin`` (when sent) must be exactly this server's own origin;
  ``Host`` must be ``127.0.0.1:<port>`` (DNS-rebinding defence).
* Allowlisted actions only -- there is no "run this command" route:
  organise / duplicates / relocate / merge folders / photos /
  network
  fix, each plan then
  apply, plus undo by journal. History (v1.17.0) adds exactly two
  more: export the redacted local history, and delete that one
  history file (backups/history/history.json) after explicit
  confirmation -- no other file can be named or reached. App
  updates (v1.19.0) add one more: a read-only winget preview whose
  plan lives server-side, then per-app ``winget upgrade --id``
  for IDs from that preview only (unknown/pinned excluded, never
  --all/--silent, honestly NOT undoable -- a note is kept, no
  Undo is offered). Battery + Wi-Fi (v1.20.0) add exactly two
  read-only checks: a battery health audit (CIM/powercfg, no
  serials collected) and a live Wi-Fi sample (one fixed
  ``netsh wlan show interfaces`` argv, rate-limited server-side;
  the SSID is returned for local display only and never stored).
  Neither accepts parameters, and neither can change anything.
  Declarative profile (v1.21.0) adds export (read-only, redacted
  wintune.json download), import preview (strict schema, diff vs
  this PC, plan stored server-side), apply of ticked items only
  (journal-first, admin items grouped/skipped calmly when this
  session is not elevated, winget app installs opt-in behind an
  acknowledgement and honestly not undoable), and undo by the
  profile journal under backups/profile only. Update check
  (v1.22.0) adds exactly one more: an opt-in, parameter-free
  "is a newer release published?" question to GitHub (the only
  outbound call WinTune makes, cached 24 h on this PC, offline-
  calm, banner-link only -- it never downloads or installs).
  Parameters are validated here and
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
import os
import json
import re
import secrets
import sys
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from .hardening import (APPLY_IN_PROGRESS_MESSAGE,
                        ALREADY_RUNNING_MESSAGE, SingleInstanceLock,
                        undo_recovery_message, variance_message)

TOKEN_HEADER = "X-WinTune-Token"
COOKIE_NAME = "wintune_bridge"
BRIDGE_PLACEHOLDER = "/*__WINTUNE_BRIDGE__*/null"
UNDO_ALL_MAX_ITEMS = 50
PLAN_TTL_SECONDS = 15 * 60
IDLE_TIMEOUT_SECONDS = 30 * 60
# 256 KB: a profile import file rides in the JSON body; the
# profile validator enforces the same cap on the file itself.
MAX_BODY_BYTES = 256 * 1024
# Wi-Fi walk-around polling floor: the dashboard polls every ~3 s;
# samples younger than this are served from cache (v1.20.0).
WIFI_MIN_INTERVAL = 1.5

# The complete allowlist. Anything else is refused, always.
ACTIONS = ("organise", "duplicates", "relocate", "merge",
           "photos", "network")
# "Fix what's safe" (v1.13.0): only measured, journalled, undoable
# fixes. Duplicates/relocate/boot/manual fixes are deliberately NOT
# in this allowlist -- they need a human decision per folder/app.
SAFE_FIXES = {
    "dns": ("network", {"change": "DnsServers",
                        "dns_servers": ["1.1.1.1", "9.9.9.9"]},
            "Faster web-address lookup (DNS)", True),
    "profile": ("network", {"change": "NetworkProfilePrivate"},
                "Home network profile: Public to Private", True),
    "nic": ("network", {"change": "NicPowerSavingOff"},
            "Stop the network adapter napping", True),
    "organise-downloads": ("organise", {"target": "downloads"},
                           "Organise loose files in Downloads", False),
    "organise-documents": ("organise", {"target": "documents"},
                           "Organise loose files in Documents", False),
}
SAFE_FIX_EXCLUSIONS = [
    "Duplicate quarantine and relocating a heavy folder are left " 
    "out: which copies/folders matter is your decision, so they " 
    "keep their own Preview buttons in the catalogue.",
    "Boot/startup trims and storage quarantine are left out: they " 
    "need you to review the specific apps/files first.",
    "Ethernet/5 GHz and router SQM are manual fixes WinTune can " 
    "measure but cannot click for you.",
    "App updates are left out: they are NOT undoable by WinTune, "
    "so they keep their own preview + confirmation in the App "
    "updates tab and are never batched here.",
]
NETWORK_CHANGES = ("DnsServers", "NetworkProfilePrivate",
                   "NicPowerSavingOff")
UNDO_KINDS = ("storage", "relocate", "merge", "photos",
              "network")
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
    r"(?i)(^|[\\/])(\.git|\.ssh|windows|program files( \(x86\))?|"
    r"programdata|appdata|"
    r"system volume information|\$recycle\.bin|recovery|boot|"
    r"steamapps|epic games|riot games|valorant)([\\/]|$)")
# Segment names that are protected once Windows' trailing dot/space
# stripping is accounted for ("AppData.", ".ssh ", "Windows...").
_PROTECTED_SEGMENTS = frozenset({
    ".git", ".ssh", "windows", "program files",
    "program files (x86)", "programdata", "appdata",
    "system volume information", "$recycle.bin", "recovery",
    "boot", "steamapps", "epic games", "riot games", "valorant"})


def _token_matches(presented: object, expected: str) -> bool:
    """Constant-time token compare that never raises on junk.

    ``hmac.compare_digest`` on str raises TypeError for non-ASCII,
    which would turn a forged header/cookie/query into a 500 (and
    a distinguishable oracle). Reject non-str / oversized /
    non-ASCII first, then compare as bytes.
    """
    if not isinstance(presented, str) or not presented \
            or len(presented) > 512:
        return False
    try:
        presented_bytes = presented.encode("ascii")
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(presented_bytes,
                               expected.encode("ascii"))


def powershell_exe(environ: dict | None = None) -> str:
    """Absolute path to Windows PowerShell -- never a PATH lookup.

    A bare ``powershell.exe`` is resolved through the process PATH
    / current directory, so a planted powershell.exe next to the
    results folder (or earlier on PATH) would run instead, with
    WinTune's arguments and, after elevation, administrator
    rights. ``%SystemRoot%`` is set by Windows itself; validate
    its shape and fall back to the standard location.
    """
    env = os.environ if environ is None else environ
    root = ""
    for key in ("SystemRoot", "SYSTEMROOT", "WINDIR", "windir"):
        if env.get(key):
            root = str(env[key]).strip()
            break
    if not re.fullmatch(r"[A-Za-z]:[\\/][^\\/][^\"<>|?*\x00-\x1f]*",
                        root) \
            or ".." in re.split(r"[\\/]", root):
        root = r"C:\Windows"
    return (root.rstrip("\\/")
            + r"\System32\WindowsPowerShell\v1.0\powershell.exe")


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
    if "not enough free space" in low:
        return (
            "Not enough free space on the destination drive for "
            "this folder, so WinTune will not start a copy it "
            "cannot finish. Free up space on that drive yourself, "
            "or choose a destination drive with more room, then "
            "preview again. Nothing was moved.",
            "insufficient_space")
    # Relocate refusals (v1.12.2): specific calm reason + what to
    # do instead, never the generic failure. Defence in depth --
    # bridge-actions.ps1 normally sends structured refusals already.
    relocate_copy = (
        (("cross-drive", "different drives"),
         "WinTune will not move this folder yet. Those folders "
         "are on different drives, so this would copy every byte "
         "rather than being an instant move, and it can take a "
         "long time. Preview the plan in the dashboard and tick "
         "\u201cI understand this copies every byte and can take "
         "a long time\u201d before Apply unlocks. For games "
         "managed by Steam/Epic, their library settings may be "
         "safer. Nothing was moved."),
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
                       "WinTune could not find that folder",
                       "Not enough free space",
                       "The move did not finish")):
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
    return [powershell_exe(), "-NoProfile", "-Command", script]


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

def _path_segments(path: str) -> list[str]:
    return [seg for seg in re.split(r"[\\/]+", path) if seg != ""]


def validate_target_path(raw: object, *, what: str = "folder") -> str:
    """Validate a user-supplied folder path server-side.

    Only drive-absolute Windows paths (``D:\\Downloads``; POSIX
    absolute on dev/test hosts) are accepted. Relative and
    drive-relative paths (``Downloads``, ``C:Downloads``,
    ``\\Downloads``), UNC/device paths (``\\\\server\\share``,
    ``\\\\?\\...``), ``..``/``.`` segments, 8.3 short-name aliases
    (``PROGRA~1``, ``APPDAT~1`` -- they bypass name-based protected
    checks), alternate-data-stream colons, wildcards, environment
    expansions, drive roots, and protected segments (AppData,
    .ssh, Windows, game/app folders, incl. trailing-dot/space
    spellings Windows strips) are all refused. Existence checks
    that need the real filesystem happen again in PowerShell.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise BridgeError(400, f"Please choose a {what} first.")
    path = raw.strip().strip('"')
    invalid = BridgeError(
        400, f"That {what} path does not look valid. Use a full "
             "path like D:\\Downloads (copy it from Explorer's "
             "address bar). Nothing was changed.")
    if len(path) > 1024 or any(ord(c) < 32 for c in path) \
            or any(c in path for c in '<>|?*"') \
            or "%" in path or path.startswith("~"):
        raise invalid
    if path.startswith(("\\\\", "//")):
        raise BridgeError(
            400, "WinTune will not act on a network (UNC) path. "
                 f"Choose a {what} on a drive in this PC. "
                 "Nothing was changed.")
    is_windows = re.match(r"^[A-Za-z]:[\\/]", path) is not None
    is_posix = path.startswith("/") and "\\" not in path
    if not (is_windows or is_posix):
        # Relative, drive-relative (C:foo), root-relative (\foo),
        # or a bare drive: where it lands depends on the process
        # working directory / per-drive cwd, so it is never the
        # folder the user can see in the preview.
        raise invalid
    segments = _path_segments(path)
    if is_windows:
        segments = segments[1:]  # drop "C:" drive segment
    if not segments:
        raise BridgeError(
            400, "WinTune will not act on a whole drive root. "
                 f"Choose a specific {what} inside it.")
    for segment in segments:
        if segment in (".", "..") or ":" in segment:
            raise invalid
        if re.fullmatch(r"[^.\\/]{1,6}~\d{1,2}(?:\.[^.\\/]{1,3})?",
                        segment, re.IGNORECASE):
            raise BridgeError(
                400, "WinTune will not use a shortened (8.3) path "
                     "like PROGRA~1, because it can hide which "
                     "folder it really is. Use the full folder "
                     "name from Explorer. Nothing was changed.")
    normalised = [seg.rstrip(". ").lower() for seg in segments]
    if any(seg in _PROTECTED_SEGMENTS for seg in normalised) \
            or _PROTECTED_RE.search(path):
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
    elif action == "merge":
        sources = params.get("sources")
        if (not isinstance(sources, list)
                or not 1 <= len(sources) <= 50):
            raise BridgeError(
                400, "Add the folders to merge, one per line "
                     "(up to 50). Nothing was changed.")
        out["sources"] = [
            validate_target_path(s, what="folder to merge")
            for s in sources]
        if len({s.lower() for s in out["sources"]}) != \
                len(out["sources"]):
            raise BridgeError(
                400, "The same folder is listed twice. Remove "
                     "the repeated line, then preview again. "
                     "Nothing was changed.")
        out["destination"] = validate_target_path(
            params.get("destination"),
            what="destination folder")
    elif action == "photos":
        out["source"] = validate_target_path(
            params.get("source"), what="photo folder")
        out["destination"] = validate_target_path(
            params.get("destination"),
            what="destination folder")
        fallback = params.get("fallback_modified", False)
        if not isinstance(fallback, bool):
            raise BridgeError(
                400, "The modified-date fallback choice was not "
                     "understood. Nothing was changed.")
        out["fallback_modified"] = fallback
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
    backups/ tree -- the only place WinTune writes journals.

    Containment is checked on the *resolved* path, so a symlink /
    junction inside backups/ pointing outside is refused, and
    relative, drive-relative, UNC/device and ``..`` spellings are
    refused before resolution. Windows drive paths are compared
    case-insensitively; on a non-Windows host (tests) a Windows
    work dir + Windows journal pair is checked lexically, since
    there is no Windows filesystem to resolve against.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise BridgeError(400, "No journal to undo from.")
    path = raw.strip().strip('"')
    refused = BridgeError(
        400, "That is not a WinTune journal in this WinTune "
             "folder's backups folder. Nothing was changed. Use "
             "the undo command printed when it was created.")
    if len(path) > 1024 or any(ord(c) < 32 for c in path) \
            or any(c in path for c in '<>|?*"') \
            or not path.lower().endswith(".json"):
        raise refused
    if path.startswith(("\\\\", "//")):
        raise refused  # UNC / device namespace
    segments = _path_segments(path)
    if any(seg in (".", "..") for seg in segments):
        raise refused
    work_text = str(work_dir)
    cand_windows = re.match(r"^[A-Za-z]:[\\/]", path) is not None
    work_windows = re.match(r"^[A-Za-z]:[\\/]", work_text) is not None
    if cand_windows or work_windows:
        if not (cand_windows and work_windows):
            raise refused
        # Any colon past the drive letter is an ADS / junk spelling.
        if any(":" in seg for seg in segments[1:]):
            raise refused
        cand = "/".join(segments).lower()
        work = "/".join(_path_segments(work_text)).lower()
        if sys.platform == "win32":
            # Real resolution: junctions/symlinks inside backups/
            # must not smuggle the journal outside the work tree.
            try:
                resolved = Path(path).resolve()
                backups = (Path(work_dir) / "backups").resolve()
                resolved.relative_to(backups)
            except (OSError, ValueError):
                raise refused
            if resolved.suffix.lower() != ".json":
                raise refused
            return path
        if not cand.startswith(work + "/backups/"):
            raise refused
        return path
    # POSIX absolute only; backslashes are not separators here and
    # a relative journal could land anywhere the cwd points.
    if not path.startswith("/") or "\\" in path:
        raise refused
    try:
        resolved = Path(path).resolve()
        backups = (Path(work_dir) / "backups").resolve()
        resolved.relative_to(backups)
    except (OSError, ValueError):
        raise refused
    if resolved.suffix.lower() != ".json":
        raise refused
    return path


class PowerShellExecutor:
    """Runs bridge-actions.ps1 with structured JSON in/out.

    The request is written to a temp JSON file inside the work dir
    (never interpolated into a command line, so paths with quotes or
    spaces cannot inject anything) and the script prints one
    ``WINTUNE-BRIDGE-JSON:{...}`` line with the result.

    Each call gets its OWN uniquely-named request file (mkstemp,
    O_EXCL) and calls are serialised with a lock: concurrent
    plan/apply/job threads can never overwrite each other's
    request, read another call's plan, or delete a file another
    PowerShell process is still reading -- the old shared
    ``.bridge-request.json`` allowed all three.
    """

    def __init__(self, work_dir: Path, runner=subprocess.run):
        self.work_dir = Path(work_dir)
        self.runner = runner
        self._lock = threading.Lock()

    def __call__(self, request: dict, progress=None) -> dict:
        with self._lock:
            return self._call_locked(request, progress=progress)

    def _call_locked(self, request: dict, progress=None) -> dict:
        script = self.work_dir / "bridge-actions.ps1"
        if not script.is_file():
            raise BridgeError(500, "bridge-actions.ps1 is missing from "
                                   "the WinTune folder; re-run "
                                   "WinTune.exe / WinTune.bat.")
        fd, req_name = tempfile.mkstemp(
            dir=str(self.work_dir), prefix=".bridge-request-",
            suffix=".json")
        req_path = Path(req_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(request, fh)
                fh.flush()
                os.fsync(fh.fileno())
            argv = [powershell_exe(), "-NoProfile",
                    "-ExecutionPolicy", "Bypass", "-File",
                    str(script), "-RequestPath", str(req_path)]
            if progress is not None and \
                    self.runner is subprocess.run:
                proc = self._run_streaming(argv, progress)
            else:
                proc = self.runner(
                    argv, cwd=str(self.work_dir),
                    capture_output=True, text=True, timeout=3600)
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

    def _run_streaming(self, argv, progress):
        """Run PowerShell, forwarding WINTUNE-PROGRESS lines live.

        Progress payloads are re-validated here (ints + short
        basename/stage strings) so a crafted filename cannot inject
        markup or paths into the dashboard.
        """
        proc = subprocess.Popen(
            argv, cwd=str(self.work_dir), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace")
        timer = threading.Timer(3600, proc.kill)
        timer.daemon = True
        timer.start()
        lines = []
        try:
            for line in proc.stdout:
                lines.append(line)
                if line.startswith("WINTUNE-PROGRESS:"):
                    try:
                        event = json.loads(
                            line.split(":", 1)[1])
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    def _int(key):
                        value = event.get(key)
                        return value if isinstance(value, int) \
                            and 0 <= value <= 10_000_000 else 0
                    current = event.get("current")
                    stage = event.get("stage")
                    progress({
                        "done": _int("done"),
                        "total": _int("total"),
                        "current": (str(current)[:120]
                                    if isinstance(current, str)
                                    else None),
                        "stage": (str(stage)[:80]
                                  if isinstance(stage, str)
                                  else "Working"),
                    })
            proc.wait()
        finally:
            timer.cancel()
            if proc.stdout:
                proc.stdout.close()
        return subprocess.CompletedProcess(
            argv, proc.returncode, stdout="".join(lines),
            stderr="")



_SAFE_RISK = {
    "dns": "Low. Only name lookups change; in-game ping does not.",
    "profile": "Low. Home network only; firewall stays on.",
    "nic": "Low, with a brief possible Wi-Fi disconnect as the "
           "adapter resets.",
    "organise-downloads": "Low. Files are filed, never deleted or "
                          "overwritten; shortcuts/subfolders untouched.",
    "organise-documents": "Low. Files are filed, never deleted or "
                          "overwritten; shortcuts/subfolders untouched.",
}
_METRIC_KEYS = ("dns_ms", "gateway_jitter_ms", "gateway_loss_pct",
                "profile", "nic_allow_turn_off", "loose_downloads",
                "loose_documents", "overall_grade", "healthy_checks",
                "checked_checks")


def _clean_metrics(raw) -> dict:
    """Only known, scalar metrics; no paths/usernames/IPs can ride in."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key in _METRIC_KEYS:
        value = raw.get(key)
        if isinstance(value, bool) or isinstance(value, (int, float)):
            out[key] = value
        elif key in ("profile", "overall_grade") \
                and isinstance(value, str) and len(value) <= 20 \
                and re.fullmatch(r"[A-Za-z ]+", value):
            out[key] = value
    return out


def _checks_for(ids) -> set:
    checks = set()
    if "dns" in ids:
        checks.add("dns")
    if "profile" in ids:
        checks.add("profile")
    if "nic" in ids:
        checks.update(("nic", "gateway"))
    return checks


def _fmt_num(value):
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)


def proof_lines(before: dict, after: dict, ids) -> list:
    """Plain before -> after, honest about variance/no improvement."""
    lines = []
    if "dns" in ids and before.get("dns_ms") is not None \
            and after.get("dns_ms") is not None:
        b, a = before["dns_ms"], after["dns_ms"]
        verdict = ("faster" if a < b * 0.8 else
                   "about the same in this quick re-check -- DNS "
                   "timings vary, and menus/browsing are the test"
                   if a <= b * 1.2 else
                   "not faster in this quick re-check; timings vary "
                   "and Undo is available if browsing feels worse")
        lines.append(f"Web addresses: {_fmt_num(b)} ms -> "
                     f"{_fmt_num(a)} ms ({verdict}).")
    if "profile" in ids and after.get("profile"):
        lines.append(f"Home network profile: "
                     f"{before.get('profile') or 'Public'} -> "
                     f"{after['profile']}.")
    if "nic" in ids:
        if after.get("nic_allow_turn_off") is not None:
            lines.append("Adapter napping: "
                         + ("allowed -> off." if before.get(
                             "nic_allow_turn_off") else "off."))
        b, a = before.get("gateway_jitter_ms"), \
            after.get("gateway_jitter_ms")
        if b is not None and a is not None:
            verdict = ("steadier" if a < b * 0.8 else
                       "about the same in this short re-check -- "
                       "jitter varies minute to minute"
                       if a <= b * 1.2 else
                       "not steadier in this short re-check; jitter "
                       "varies, so judge over a few games")
            lines.append(f"Ping steadiness (jitter to router): "
                         f"{_fmt_num(b)} ms -> {_fmt_num(a)} ms "
                         f"({verdict}).")
        b, a = before.get("gateway_loss_pct"), \
            after.get("gateway_loss_pct")
        if b is not None and a is not None:
            lines.append(f"Packet loss to router: {_fmt_num(b)}% -> "
                         f"{_fmt_num(a)}%.")
    for fid, key, label in (
            ("organise-downloads", "loose_downloads", "Downloads"),
            ("organise-documents", "loose_documents", "Documents")):
        if fid in ids and before.get(key) is not None \
                and after.get(key) is not None:
            lines.append(f"Loose files in {label}: "
                         f"{_fmt_num(before[key])} -> "
                         f"{_fmt_num(after[key])}.")
    bg, ag = before.get("overall_grade"), after.get("overall_grade")
    order = "FDCBA"
    if isinstance(bg,str) and isinstance(ag,str) and bg in order and ag in order and order.index(ag) < order.index(bg):
        lines.append(variance_message(bg, ag, "Overall grade"))
    return lines


def _dir_size(path) -> int | None:
    """Bytes currently under a folder (copy-progress estimate).

    Read-only; unreadable entries are skipped. None when the
    folder does not exist yet (copy not landed) -- progress then
    shows elapsed time only, never a fake percentage.
    """
    if not path or not os.path.isdir(path):
        return None
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


def _read_relocate_journal(path: str) -> dict:
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class Bridge:
    """Session state: token, server-side plans, executor, dashboard."""

    def __init__(self, work_dir: Path, dashboard_html: str,
                 executor=None, idle_timeout: float = IDLE_TIMEOUT_SECONDS,
                 elevated: bool | None = None,
                 relaunch_elevated=None,
                 app_collector=None, app_upgrader=None,
                 battery_collector=None, wifi_sampler=None,
                 update_checker=None, speed_runner=None):
        self.work_dir = Path(work_dir)
        self.dashboard_html = dashboard_html
        self.executor = executor or PowerShellExecutor(self.work_dir)
        self.elevated = is_elevated() if elevated is None else elevated
        # Callable that UAC-relaunches WinTune (bridge-only, same
        # results dashboard). None -> calm right-click instructions.
        self.relaunch_elevated = relaunch_elevated
        # App updates (v1.19.0) run in Python, not PowerShell:
        # winget argv is built by app_updates from the server-side
        # preview plan only. Injectable for tests (no Windows).
        if app_collector is None or app_upgrader is None:
            from .app_updates import collect_app_updates, run_upgrades
            app_collector = app_collector or collect_app_updates
            app_upgrader = app_upgrader or run_upgrades
        self.app_collector = app_collector
        self.app_upgrader = app_upgrader
        # Battery + Wi-Fi (v1.20.0) are read-only Python checks:
        # fixed argv inside battery.py / wifi.py, no parameters
        # accepted from the browser. Injectable for tests.
        if battery_collector is None or wifi_sampler is None:
            from .battery import collect_battery
            from .wifi import collect_wifi_sample
            battery_collector = battery_collector or collect_battery
            wifi_sampler = wifi_sampler or collect_wifi_sample
        self.battery_collector = battery_collector
        self.wifi_sampler = wifi_sampler
        # Walk-around polling is expected every few seconds; the
        # cache keeps a misbehaving page (or a second tab) from
        # spawning netsh in a tight loop.
        self._wifi_cache: tuple[float, dict] | None = None
        # Update check (v1.22.0): injectable so tests mock the
        # network; default is update_check.check_for_update with
        # its on-PC 24 h cache under backups/update-check/.
        if update_checker is None:
            from .update_check import check_for_update
            update_checker = lambda: check_for_update(  # noqa: E731
                work_dir=self.work_dir)
        self.update_checker = update_checker
        # Speed test (v1.27.0): read-only, empty test data only,
        # endpoint fixed server-side (env override only, never
        # from the browser). Injectable for tests.
        if speed_runner is None:
            from .speed import run_speed_test
            speed_runner = run_speed_test
        self.speed_runner = speed_runner
        self._speed = None  # {status, progress, result, cancel}
        self.token = secrets.token_urlsafe(32)
        # Distinct one-time launch token for the URL the launcher
        # opens: exchanging it sets the session cookie, after
        # which the URL is worthless (browser history / a copied
        # console line cannot reopen the dashboard). The API token
        # above never appears in any URL.
        self.launch_token = secrets.token_urlsafe(32)
        self._launch_used = False
        self.idle_timeout = idle_timeout
        self.last_activity = time.monotonic()
        self._plans: dict[str, dict] = {}
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._apply_lock = threading.Lock()
        self._instance_lock = None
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
    def launch_url(self) -> str:
        """One-time URL the launcher opens in the browser.

        Contains the launch token, so treat it as a session
        secret: never log it anywhere shareable or send it out.
        """
        return (f"http://127.0.0.1:{self.port}/"
                f"?t={quote(self.launch_token, safe='')}")

    def cookie_header(self) -> str:
        """Set-Cookie value exchanging a launch for a session.

        HttpOnly (page JS cannot read it; it does not need to --
        the API token rides in the page config as before),
        SameSite=Strict (cross-site requests never carry it, so
        cookie auth cannot be CSRF'd), Path=/, session lifetime.
        No Secure flag: the origin is plain http on 127.0.0.1.
        """
        return (f"{COOKIE_NAME}={self.token}; HttpOnly; "
                "SameSite=Strict; Path=/")

    def _cookie_valid(self, headers) -> bool:
        raw = headers.get("Cookie") or ""
        if not isinstance(raw, str) or len(raw) > 4096:
            return False
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE_NAME:
                return _token_matches(value.strip().strip('"'),
                                      self.token)
        return False

    def exchange_launch_token(self, presented: object) -> bool:
        """Consume the one-time launch token; True exactly once."""
        with self._lock:
            if self._launch_used:
                return False
            if not _token_matches(presented, self.launch_token):
                return False
            self._launch_used = True
            return True

    def check_host_origin(self, headers) -> None:
        host = headers.get("Host", "")
        if self.port is not None and host != f"127.0.0.1:{self.port}":
            raise BridgeError(403, "Refused: unexpected host.")
        origin = headers.get("Origin")
        if origin is not None and self.port is not None:
            if origin != f"http://127.0.0.1:{self.port}":
                raise BridgeError(403, "Refused: cross-origin request.")

    def check_auth(self, headers) -> None:
        """API auth: token header, or the session cookie.

        The dashboard sends both (header explicitly, cookie
        automatically on same-origin fetch). Cookie-only requests
        still pass Host + Origin checks above, and SameSite=Strict
        keeps the cookie off cross-site requests entirely.
        """
        self.check_host_origin(headers)
        if _token_matches(headers.get(TOKEN_HEADER, ""), self.token):
            return
        if self._cookie_valid(headers):
            return
        raise BridgeError(403, "Refused: missing or invalid "
                               "WinTune session token.")

    def _job_running(self) -> bool:
        with self._lock:
            return any(j["status"] == "running"
                       for j in self._jobs.values())

    def _refuse_if_job_running(self, what: str) -> None:
        if self._job_running():
            raise BridgeError(
                409,
                "WinTune is still working on a copy or update, so "
                f"it will not {what} yet -- closing now could "
                "interrupt it and leave a partial copy. Wait for "
                "it to finish in this tab, then try again. "
                "Nothing else was changed.",
                error_code="job_in_progress")

    # -- actions -----------------------------------------------------
    def handle(self, payload: object) -> dict:
        """One API call: {action, phase, params?, plan_id?, confirm?}."""
        self.last_activity = time.monotonic()
        if not isinstance(payload, dict):
            raise BridgeError(400, "Invalid request.")
        action = payload.get("action")
        phase = payload.get("phase")
        if action == "finish" and phase == "apply":
            # Finishing shuts the server down; a running copy /
            # app-update job is a daemon thread and would be
            # interrupted mid-write. Refuse until it lands.
            self._refuse_if_job_running("close")
            with self._lock:
                if self._speed and \
                        self._speed["status"] == "running":
                    raise BridgeError(
                        409, "A speed test is still running. "
                        "Press Stop on the test first, then "
                        "close. Nothing was changed.",
                        error_code="job_in_progress")
            return {"ok": True, "finish": True,
                    "message": "Bridge closing. Nothing else changed."}
        if action == "job-status":
            return self._job_status(payload)
        if action == "elevate":
            return self._elevate(payload)
        if action == "history":
            return self._history(payload)
        if action == "app-updates" and phase == "plan":
            return self._app_updates_plan(payload)
        if action == "battery":
            return self._battery_check(payload)
        if action == "wifi":
            return self._wifi_sample(payload)
        if action == "speed":
            return self._speed_test(payload)
        if action == "update-check":
            return self._update_check(payload)
        if action == "profile" and phase in ("export", "plan"):
            return self._profile_read(payload)
        # Mutating phases: one at a time, ever (double-click /
        # refresh / second tab cannot double-apply; v1.16.0).
        if phase == "apply" or action in ("undo", "undo-all") \
                or (action == "profile" and phase == "undo"):
            with self._lock:
                job_running = any(j["status"] == "running"
                                  for j in self._jobs.values())
            if job_running:
                raise BridgeError(409, APPLY_IN_PROGRESS_MESSAGE,
                                  error_code="apply_in_progress")
            if not self._apply_lock.acquire(blocking=False):
                raise BridgeError(409, APPLY_IN_PROGRESS_MESSAGE,
                                  error_code="apply_in_progress")
            try:
                return self._handle_mutating(action, phase, payload)
            finally:
                self._apply_lock.release()
        if action == "undo":
            return self._undo(payload)
        if action == "fix-safe":
            if phase == "plan":
                return self._fix_safe_plan(payload)
            if phase == "apply":
                return self._fix_safe_apply(payload)
            raise BridgeError(400, "Phase must be 'plan' or 'apply'.")
        if action == "undo-all":
            return self._undo_all(payload)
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



    # -- history (v1.17.0): export redacted / delete one file -------
    def _record_fix(self, fix_id, action="applied", journal_path=None):
        """Best-effort history bookkeeping; never breaks a fix."""
        try:
            from .history import record_fix_event
            record_fix_event(
                self.work_dir, fix_id, action=action,
                journal_name=(Path(str(journal_path)).name
                              if journal_path else None))
        except Exception:
            pass

    def _history(self, payload):
        phase = payload.get("phase")
        from .history import (HistoryError, delete_history,
                              export_history, load_history)
        if phase == "export":
            try:
                store = load_history(self.work_dir)
            except HistoryError as exc:
                raise BridgeError(400, str(exc))
            return {"ok": True, "history": export_history(store),
                    "message": "Redacted history export ready -- "
                               "grades, metrics and fix names only. "
                               "No paths, usernames or IP addresses."}
        if phase == "delete":
            if payload.get("confirm") is not True:
                raise BridgeError(
                    400, "Deleting history needs your explicit "
                         "confirmation. Nothing was deleted.")
            with self._apply_lock:
                try:
                    gone = delete_history(self.work_dir)
                except HistoryError as exc:
                    raise BridgeError(400, str(exc))
            return {"ok": True, "deleted": gone,
                    "message": ("History deleted. Future checks "
                                "start a fresh history; nothing else "
                                "was touched." if gone else
                                "No history file found -- nothing "
                                "to delete.")}
        raise BridgeError(400, "History phase must be 'export' or "
                               "'delete'. Nothing was changed.")

    def _handle_mutating(self, action, phase, payload):
        if action == "undo":
            return self._undo(payload)
        if action == "undo-all":
            return self._undo_all(payload)
        if action == "fix-safe":
            return self._fix_safe_apply(payload)
        if action == "app-updates":
            return self._app_updates_apply(payload)
        if action == "profile":
            return self._profile_mutating(payload)
        if action in ACTIONS:
            return self._apply(action, payload)
        raise BridgeError(400, "Unknown action. Nothing was changed.")

    # -- fix what's safe (v1.13.0) --------------------------------
    def _measure(self, checks):
        try:
            result = normalise_result(self.executor(
                {"action": "measure", "phase": "plan",
                 "params": {"checks": sorted(checks)}}))
        except Exception:
            return {}
        metrics = result.get("metrics") if isinstance(result, dict) else None
        return metrics if isinstance(metrics, dict) else {}

    def _fix_safe_plan(self, payload):
        raw = payload.get("fixes")
        if not isinstance(raw, list) or not raw:
            raise BridgeError(400, "No safe fixes were offered. "
                                   "Nothing was changed.")
        ids = []
        for item in raw:
            fid = item.get("id") if isinstance(item, dict) else item
            if fid not in SAFE_FIXES:
                raise BridgeError(
                    400, "That fix is not in the safe list, so "
                         "WinTune will not batch it. Use its own "
                         "Preview button instead. Nothing was changed.")
            if fid not in ids:
                ids.append(fid)
        # Organise first, NIC last (adapter reset may disconnect).
        order = ["organise-downloads", "organise-documents",
                 "profile", "dns", "nic"]
        ids.sort(key=order.index)
        before = _clean_metrics(payload.get("before"))
        checks = _checks_for(ids)
        measured = self._measure(checks) if checks else {}
        before.update({k: v for k, v in measured.items()
                       if v is not None})
        fixes, excluded = [], []
        for fid in ids:
            action, params, title, needs_admin = SAFE_FIXES[fid]
            result = normalise_result(self.executor(
                {"action": action, "phase": "plan",
                 "params": dict(params)}))
            summary = result.get("summary") or {}
            if not result.get("ok", True):
                excluded.append({"id": fid, "title": title,
                                 "message": result.get("message")})
                continue
            if action == "organise" and not summary.get("count"):
                excluded.append({"id": fid, "title": title,
                                 "message": "Already tidy -- no loose "
                                            "files found, so nothing "
                                            "to do."})
                continue
            if fid.startswith("organise-"):
                key = "loose_downloads" if fid.endswith("downloads") \
                    else "loose_documents"
                before[key] = summary.get("count")
            fixes.append({"id": fid, "action": action,
                          "params": dict(params), "title": title,
                          "needs_admin": needs_admin,
                          "summary": summary,
                          "plan": result.get("plan"),
                          "message": result.get("message"),
                          "risk": _SAFE_RISK[fid],
                          "undo": "Undo button after applying; "
                                  "journal written first."})
        requires_admin = any(f["needs_admin"] for f in fixes) \
            and not self.elevated
        plan_id = None
        if fixes:
            plan_id = secrets.token_urlsafe(24)
            with self._lock:
                self._prune_plans()
                self._plans[plan_id] = {
                    "action": "fix-safe", "fixes": fixes,
                    "before": before,
                    "expires": time.monotonic() + PLAN_TTL_SECONDS}
        public = [{k: v for k, v in f.items() if k != "plan"}
                  for f in fixes]
        return {"ok": True, "plan_id": plan_id, "fixes": public,
                "excluded": excluded,
                "exclusions": SAFE_FIX_EXCLUSIONS,
                "before": before,
                "requires_admin": requires_admin,
                "can_elevate": self.relaunch_elevated is not None,
                "message": (
                    "Preview only -- nothing has changed. "
                    + (f"{len(fixes)} safe fix(es) are ready to apply "
                       "together, each with its own undo journal."
                       if fixes else
                       "No safe fixes need applying right now.")
                    + (" Some need administrator permission: reopen "
                       "WinTune with permission once, then preview "
                       "again." if requires_admin else ""))}

    def _fix_safe_apply(self, payload):
        if payload.get("confirm") is not True:
            raise BridgeError(400, "Applying the safe fixes needs "
                                   "your explicit confirmation after "
                                   "seeing the preview. Nothing was "
                                   "changed.")
        plan_id = payload.get("plan_id")
        with self._lock:
            self._prune_plans()
            peek = self._plans.get(plan_id) \
                if isinstance(plan_id, str) else None
            if (peek is not None and peek["action"] == "fix-safe"
                    and not self.elevated
                    and any(f["needs_admin"] for f in peek["fixes"])):
                return self._admin_refusal()
            stored = self._plans.pop(plan_id, None) \
                if isinstance(plan_id, str) else None
        if stored is None or stored["action"] != "fix-safe":
            raise BridgeError(400, "That preview has expired or was "
                                   "already used. Preview again -- "
                                   "nothing was changed.")
        results = []
        for fix in stored["fixes"]:
            try:
                result = normalise_result(self.executor(
                    {"action": fix["action"], "phase": "apply",
                     "params": fix["params"], "plan": fix["plan"]}))
            except BridgeError as exc:
                result = exc.payload()
            except Exception as exc:  # keep going, hide nothing
                message, code = calm_error(exc)
                result = {"ok": False, "message": message,
                          "details": str(exc), "error_code": code}
            result.setdefault("ok", True)
            results.append({"id": fix["id"], "title": fix["title"],
                            "ok": bool(result.get("ok")),
                            "message": result.get("message"),
                            "details": result.get("details"),
                            "journal_path": result.get("journal_path"),
                            "undo_kind": result.get("undo_kind"),
                            "count": result.get("count")})
        for fix, res in zip(stored["fixes"], results):
            if res["ok"]:
                self._record_fix(fix["id"], "applied",
                                 res.get("journal_path"))
        ids = [f["id"] for f in stored["fixes"]]
        after = self._measure(_checks_for(ids)) if ids else {}
        # Loose-file after-counts come from a fresh read-only plan.
        for fid in ids:
            if fid.startswith("organise-"):
                action, params, _, _ = SAFE_FIXES[fid]
                try:
                    again = normalise_result(self.executor(
                        {"action": action, "phase": "plan",
                         "params": dict(params)}))
                    key = "loose_downloads" if fid.endswith("downloads") \
                        else "loose_documents"
                    after[key] = (again.get("summary") or {}).get("count")
                except Exception:
                    pass
        proof = proof_lines(stored["before"], after, ids)
        done = [r for r in results if r["ok"]]
        failed = [r for r in results if not r["ok"]]
        summary = [f"Safe fixes: {len(done)} of {len(results)} done."]
        summary += [f"Done: {r['title']}." for r in done]
        summary += [f"Not done: {r['title']} -- see its message; "
                    "the others were not affected." for r in failed]
        summary += proof
        return {"ok": True, "results": results, "before": stored["before"],
                "after": after, "proof": proof,
                "summary_lines": summary,
                "message": " ".join(summary)}

    def _undo_all(self, payload):
        """Undo a batch, per-item: one bad journal / failing undo
        is reported in its own result and never aborts (or hides)
        the rest, duplicates of the same journal undo once, and
        the batch is capped so one request cannot queue unbounded
        executor work."""
        if payload.get("confirm") is not True:
            raise BridgeError(400, "Undo-all needs your explicit "
                                   "confirmation. Nothing was changed.")
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise BridgeError(400, "Nothing to undo.")
        if len(items) > UNDO_ALL_MAX_ITEMS:
            raise BridgeError(
                400, f"Undo-all takes at most {UNDO_ALL_MAX_ITEMS} "
                     "items at a time. Undo them in smaller "
                     "batches. Nothing was changed.")
        results = []
        seen: set[tuple[str, str]] = set()
        for item in reversed(items):
            if not isinstance(item, dict):
                results.append({"ok": False, "title": None,
                                "message": "That undo item was "
                                           "not readable, so it "
                                           "was skipped. Nothing "
                                           "was changed for it."})
                continue
            title = item.get("title")
            title = title[:200] if isinstance(title, str) else None
            kind = item.get("kind")
            if kind not in UNDO_KINDS:
                results.append({"ok": False, "title": title,
                                "message": "Unknown undo type."})
                continue
            try:
                journal = validate_journal_path(
                    item.get("journal_path"), self.work_dir)
            except BridgeError as exc:
                results.append({"ok": False, "title": title,
                                "message": exc.message,
                                "error_code": exc.error_code})
                continue
            key = (kind, journal.replace("\\", "/").lower())
            if key in seen:
                # Same journal listed twice (double-click / merged
                # result cards): undoing it twice would fail or,
                # worse, re-move files. One undo, one result.
                continue
            seen.add(key)
            if kind == "network" and not self.elevated:
                refusal = self._admin_refusal()
                refusal["title"] = title
                results.append(refusal)
                continue
            try:
                result = normalise_result(self.executor(
                    {"action": "undo", "phase": "apply",
                     "params": {"kind": kind,
                                "journal_path": journal}}))
            except BridgeError as exc:
                result = exc.payload()
            except Exception as exc:  # keep going, hide nothing
                message, code = calm_error(exc)
                result = {"ok": False, "message": message,
                          "details": str(exc), "error_code": code}
            result.setdefault("ok", True)
            result["title"] = title
            if result.get("ok"):
                self._record_fix(kind, "undone", journal)
            results.append(result)
        return {"ok": True, "results": results,
                "message": "Undo finished: "
                           f"{sum(1 for r in results if r.get('ok'))} "
                           f"of {len(results)} undone."}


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
        # Relaunching finishes this session (server shutdown);
        # never do that under a running copy/update job.
        self._refuse_if_job_running("reopen with permission")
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
        summary = result.get("summary") or {}
        with self._lock:
            self._prune_plans()
            self._plans[plan_id] = {
                "action": action, "params": params,
                "plan": result.get("plan"),
                # Cross-drive acknowledgement gate (v1.15.0): the
                # flag lives in the server-side single-use plan;
                # the browser must also send the acknowledgement
                # it ticked, and cannot invent a cross-drive plan.
                "cross_drive": bool(summary.get("cross_drive")),
                "total_bytes": summary.get("total_bytes"),
                "total_files": next(
                    (summary[k] for k in
                     ("count", "move_count", "duplicate_count",
                      "file_count", "files")
                     if isinstance(summary.get(k), int)), None),
                "source": summary.get("source"),
                "destination": summary.get("destination"),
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
                    and action in ("relocate", "merge", "photos")
                    and peek.get("cross_drive")
                    and payload.get("acknowledge_cross_drive")
                    is not True):
                # Do not consume the plan: Apply stays locked
                # until the acknowledgement box is ticked.
                return {
                    "ok": False,
                    "error_code": "acknowledgement_required",
                    "requires_acknowledgement": True,
                    "message": "This move copies every byte to "
                               "another drive and can take a long "
                               "time. Tick \u201cI understand this "
                               "copies every byte and can take a "
                               "long time\u201d, then click Apply "
                               "again. Nothing was moved."}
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
        if action in ("organise", "duplicates", "relocate",
                      "merge", "photos"):
            # Every file-moving apply is a polled job (v1.25.1):
            # same-drive moves used to block with a static
            # "Applying journal-first" line and no progress.
            cross = bool(stored.get("cross_drive"))
            labels = {
                "organise": "Organising files",
                "duplicates": "Keeping duplicate copies aside",
                "relocate": "Moving folder",
                "merge": "Merging folders",
                "photos": "Organising photos",
            }
            label = labels[action] + (
                " across drives -- copying every byte"
                if cross else "")
            return self._start_job(
                {"action": action, "phase": "apply",
                 "params": stored["params"], "plan": stored["plan"]},
                total_bytes=stored.get("total_bytes"),
                total_files=stored.get("total_files"),
                cross_drive=cross,
                watch_path=stored.get("destination"),
                label=label)
        result = normalise_result(self.executor(
            {"action": action, "phase": "apply",
             "params": stored["params"], "plan": stored["plan"]}))
        result.setdefault("ok", True)
        if result.get("error_code") == "admin_required":
            result["can_elevate"] = self.relaunch_elevated is not None
            if self.relaunch_elevated is None:
                result["message"] = ADMIN_FALLBACK_MESSAGE
        elif result.get("ok"):
            params = stored.get("params") or {}
            self._record_fix(params.get("change") or action,
                             "applied", result.get("journal_path"))
        return result

    # -- long-running jobs (cross-drive copy progress, v1.15.0) --
    def _start_job(self, request: dict, *, total_bytes,
                   watch_path, label: str, total_files=None,
                   cross_drive=False) -> dict:
        job_id = secrets.token_urlsafe(24)
        job = {"status": "running", "label": label,
               "started": time.monotonic(),
               "total_bytes": total_bytes,
               "total_files": total_files,
               "cross_drive": cross_drive,
               "progress": {"done": 0, "total": total_files or 0,
                            "current": None,
                            "stage": "Starting"},
               "watch_path": watch_path, "result": None}
        with self._lock:
            self._prune_jobs()
            self._jobs[job_id] = job

        def run():
            # A running job is activity: it blocks idle shutdown
            # (see idle_expired) and refreshes the clock when it
            # lands, so the result/Undo stays reachable for a
            # full idle window after a long copy.
            self.last_activity = time.monotonic()
            def _progress(event):
                with self._lock:
                    merged = dict(job.get("progress") or {})
                    merged.update(event)
                    if not merged.get("total") and total_files:
                        merged["total"] = total_files
                    job["progress"] = merged
            try:
                try:
                    import inspect as _inspect
                    takes_progress = "progress" in \
                        _inspect.signature(
                            self.executor).parameters
                except (TypeError, ValueError):
                    takes_progress = False
                raw = (self.executor(request, progress=_progress)
                       if takes_progress
                       else self.executor(request))
                result = normalise_result(raw)
                result.setdefault("ok", True)
            except BridgeError as exc:
                result = exc.payload()
            except Exception as exc:  # calm, journal named by PS
                message, code = calm_error(exc)
                result = {"ok": False, "message": message,
                          "details": str(exc), "error_code": code}
            if result.get("ok"):
                if request.get("action") == "undo":
                    self._record_fix(
                        (request.get("params") or {}).get("kind"),
                        "undone",
                        (request.get("params") or {}).get(
                            "journal_path"))
                else:
                    self._record_fix(request.get("action"),
                                     "applied",
                                     result.get("journal_path"))
            with self._lock:
                job["status"] = "done"
                job["finished"] = time.monotonic()
                job["result"] = result
            self.last_activity = time.monotonic()

        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "job_id": job_id, "status": "running",
                "cross_drive": cross_drive,
                "total_bytes": total_bytes,
                "total_files": total_files,
                "progress": job["progress"],
                "message": label + ". Keep this tab and the "
                           "WinTune window open. Closing the tab "
                           "does not cancel it; closing the "
                           "WinTune window interrupts it and may "
                           "leave a partial result -- nothing is "
                           "auto-deleted and the journal records "
                           "the state."}

    def _job_status(self, payload: dict) -> dict:
        job_id = payload.get("job_id")
        with self._lock:
            self._prune_jobs()
            job = self._jobs.get(job_id) \
                if isinstance(job_id, str) else None
            snapshot = dict(job) if job else None
        if snapshot is None:
            raise BridgeError(400, "That copy job is unknown or "
                                   "has finished and expired. "
                                   "Check the dashboard result and "
                                   "both folders before retrying.")
        elapsed = int(time.monotonic() - snapshot["started"])
        if snapshot["status"] == "done":
            out = dict(snapshot["result"] or {})
            out["status"] = "done"
            out["elapsed_seconds"] = elapsed
            out["percent"] = 100 if out.get("ok") else None
            return out
        if snapshot.get("kind") == "app-updates":
            prog = snapshot.get("progress") or {}
            total = prog.get("total") or 0
            idx = prog.get("index") or 0
            return {"ok": True, "status": "running",
                    "label": snapshot["label"],
                    "elapsed_seconds": elapsed,
                    "progress": prog,
                    "percent": (int(100 * idx / total)
                                if total else None),
                    "message": prog.get("message") or
                    "Updating apps... keep this tab and the WinTune "
                    "window open. An app installer or Windows "
                    "permission prompt may appear."}
        copied = _dir_size(snapshot.get("watch_path"))
        total = snapshot.get("total_bytes")
        prog = snapshot.get("progress") or {}
        done_files = prog.get("done") or 0
        total_files = prog.get("total") or \
            snapshot.get("total_files") or 0
        percent = None
        if total_files:
            percent = min(99, int(100 * done_files / total_files))
        elif copied is not None and total:
            percent = min(99, int(100 * copied / total))
        stage = prog.get("stage") or "Working"
        bits = [stage + "\u2026"]
        if total_files:
            bits.append(f"{done_files} of {total_files} files")
        if prog.get("current"):
            bits.append(str(prog["current"]))
        bits.append(f"{elapsed}s elapsed")
        return {"ok": True, "status": "running",
                "label": snapshot["label"],
                "elapsed_seconds": elapsed,
                "progress": prog,
                "done_files": done_files,
                "total_files": total_files or None,
                "current_file": prog.get("current"),
                "copied_bytes": copied, "total_bytes": total,
                "percent": percent,
                "message": " \u00b7 ".join(bits) +
                           ". Keep this tab and the WinTune "
                           "window open. Closing the tab does "
                           "not cancel; closing the WinTune "
                           "window interrupts it (journalled, "
                           "never auto-deleted)."}

    def _prune_jobs(self) -> None:
        # Prune from *finish* time: a copy that ran longer than
        # the idle timeout must still report its result/Undo.
        now = time.monotonic()
        expired = [jid for jid, j in self._jobs.items()
                   if j["status"] == "done"
                   and now - j.get("finished", j["started"])
                   > IDLE_TIMEOUT_SECONDS]
        for jid in expired:
            del self._jobs[jid]

    # -- app updates (v1.19.0): winget preview -> confirm -> per-app
    def _app_updates_plan(self, payload):
        """Read-only winget audit; plan stored server-side.

        The browser receives the list to display/tick, but apply
        re-validates every ID against this stored audit, so an
        invented or excluded (unknown/pinned) ID cannot be upgraded.
        """
        try:
            audit = self.app_collector()
        except Exception as exc:
            message, code = calm_error(exc)
            raise BridgeError(500, message, details=str(exc),
                              error_code=code)
        if not isinstance(audit, dict):
            raise BridgeError(500, "The app-updates check did not "
                                   "return a readable list. Nothing "
                                   "was changed.")
        plan_id = None
        selectable = [u for u in audit.get("updates") or []
                      if u.get("selectable")]
        if selectable:
            plan_id = secrets.token_urlsafe(24)
            with self._lock:
                self._prune_plans()
                self._plans[plan_id] = {
                    "action": "app-updates", "audit": audit,
                    "expires": time.monotonic() + PLAN_TTL_SECONDS}
        out = dict(audit)
        out.update({"ok": True, "plan_id": plan_id,
                    "can_elevate": self.relaunch_elevated is not None,
                    "elevated": self.elevated})
        return out

    def _app_updates_apply(self, payload):
        if payload.get("confirm") is not True:
            raise BridgeError(
                400, "Updating apps needs your explicit confirmation "
                     "after seeing the preview list. Nothing was "
                     "changed.")
        plan_id = payload.get("plan_id")
        with self._lock:
            self._prune_plans()
            peek = self._plans.get(plan_id) \
                if isinstance(plan_id, str) else None
            if (peek is not None and peek["action"] == "app-updates"
                    and payload.get("acknowledge_not_undoable")
                    is not True):
                # Do not consume the plan: the honest warning must
                # be ticked first (mirrors cross-drive ack gate).
                from .app_updates import NOT_UNDOABLE
                return {"ok": False,
                        "error_code": "acknowledgement_required",
                        "requires_acknowledgement": True,
                        "message": NOT_UNDOABLE + " Tick \u201cI "
                                   "understand app updates cannot "
                                   "be undone by WinTune\u201d, "
                                   "then click Update again. "
                                   "Nothing was updated."}
            stored = self._plans.pop(plan_id, None) \
                if isinstance(plan_id, str) else None
        if stored is None or stored["action"] != "app-updates":
            raise BridgeError(
                400, "That preview has expired or was already used. "
                     "Preview the app updates again -- nothing was "
                     "changed.")
        from .app_updates import build_plan
        try:
            plan = build_plan(
                stored["audit"],
                selected_ids=payload.get("selected_ids"),
                all_safe=payload.get("all_safe") is True)
        except ValueError as exc:
            raise BridgeError(400, str(exc))
        return self._start_app_update_job(plan)

    def _start_app_update_job(self, plan):
        job_id = secrets.token_urlsafe(24)
        job = {"status": "running", "kind": "app-updates",
               "label": "Updating apps with winget",
               "started": time.monotonic(), "result": None,
               "progress": {"index": 0,
                            "total": len(plan["updates"]),
                            "status": "starting",
                            "message": "Starting app updates..."}}
        with self._lock:
            self._prune_jobs()
            self._jobs[job_id] = job

        def progress(event):
            with self._lock:
                job["progress"] = dict(event)
            self.last_activity = time.monotonic()

        def run():
            self.last_activity = time.monotonic()
            try:
                result = self.app_upgrader(
                    plan, self.work_dir, progress=progress)
                result.setdefault("ok", True)
            except Exception as exc:
                message, code = calm_error(exc)
                result = {"ok": False, "message": message,
                          "details": str(exc), "error_code": code}
            if result.get("requires_admin"):
                result["can_elevate"] = \
                    self.relaunch_elevated is not None
            if result.get("ok") and result.get("updated"):
                self._record_fix("app-updates", "applied",
                                 result.get("journal_path"))
            with self._lock:
                job["status"] = "done"
                job["finished"] = time.monotonic()
                job["result"] = result
            self.last_activity = time.monotonic()

        threading.Thread(target=run, daemon=True).start()
        from .app_updates import NOT_UNDOABLE
        return {"ok": True, "job_id": job_id, "status": "running",
                "app_updates": True,
                "total": len(plan["updates"]),
                "message": "Updating " +
                           f"{len(plan['updates'])} app(s) one by "
                           "one. Keep this tab and the WinTune "
                           "window open; an app installer or a "
                           "Windows permission prompt may appear. "
                           + NOT_UNDOABLE}


    # -- battery + Wi-Fi (v1.20.0): read-only, no parameters -------
    def _refuse_params(self, payload, what):
        params = payload.get("params")
        if params not in (None, {}):
            raise BridgeError(
                400, f"The {what} check takes no parameters. "
                     "Nothing was changed.")

    def _battery_check(self, payload):
        if payload.get("phase") != "check":
            raise BridgeError(
                400, "Battery phase must be 'check' (read-only). "
                     "Nothing was changed.")
        self._refuse_params(payload, "battery")
        try:
            audit = self.battery_collector()
        except Exception as exc:
            message, code = calm_error(exc)
            raise BridgeError(500, message, details=str(exc),
                              error_code=code)
        if not isinstance(audit, dict):
            raise BridgeError(500, "The battery check did not "
                                   "return a readable result. "
                                   "Nothing was changed.")
        out = dict(audit)
        out["ok"] = True
        return out


    def _speed_test(self, payload):
        """Live speed test: start/status/cancel/history.

        Read-only. The browser can never choose the endpoint
        (no params at all); only the server-side default or
        WINTUNE_SPEED_ENDPOINT applies.
        """
        phase = payload.get("phase")
        self._refuse_params(payload, "speed")
        if phase == "history":
            from .speed import (SpeedError, history_summary,
                                load_history)
            try:
                summary = history_summary(
                    load_history(self.work_dir)["entries"])
            except SpeedError as exc:
                raise BridgeError(500, str(exc))
            return {"ok": True, "kind": "speed-history",
                    **summary}
        if phase == "status":
            with self._lock:
                state = dict(self._speed) if self._speed else None
            if state is None:
                return {"ok": True, "kind": "speed",
                        "status": "idle"}
            out = {"ok": True, "kind": "speed",
                   "status": state["status"],
                   "progress": state.get("progress")}
            if state["status"] == "done":
                out["result"] = state.get("result")
            if state["status"] in ("error", "cancelled"):
                out["message"] = state.get("message")
            return out
        if phase == "cancel":
            with self._lock:
                if self._speed and \
                        self._speed["status"] == "running":
                    self._speed["cancel"].set()
                    return {"ok": True, "kind": "speed",
                            "status": "cancelling",
                            "message": "Stopping the speed "
                            "test. Nothing was changed and no "
                            "result will be saved."}
            return {"ok": True, "kind": "speed",
                    "status": "idle",
                    "message": "No speed test was running."}
        if phase != "start":
            raise BridgeError(
                400, "Speed phase must be start, status, "
                "cancel or history. Nothing was changed.")
        with self._lock:
            if self._speed and \
                    self._speed["status"] == "running":
                raise BridgeError(
                    409, "A speed test is already running. "
                    "Wait for it or press Stop.",
                    error_code="job_in_progress")
            cancel = threading.Event()
            state = {"status": "running", "progress": None,
                     "result": None, "message": None,
                     "cancel": cancel}
            self._speed = state

        def _progress(event):
            self.last_activity = time.monotonic()
            clean = {k: event.get(k) for k in
                     ("stage", "done_bytes", "total_bytes",
                      "mbps", "ping_ms", "jitter_ms")
                     if event.get(k) is not None}
            with self._lock:
                state["progress"] = clean

        def _run():
            from .speed import SpeedCancelled, SpeedError
            try:
                result = self.speed_runner(
                    self.work_dir, cancel=cancel,
                    progress=_progress)
                with self._lock:
                    state["status"] = "done"
                    state["result"] = result
            except SpeedCancelled:
                with self._lock:
                    state["status"] = "cancelled"
                    state["message"] = (
                        "Speed test stopped. Nothing was "
                        "changed and no result was saved.")
            except SpeedError as exc:
                with self._lock:
                    state["status"] = "error"
                    state["message"] = str(exc)
            except Exception as exc:  # calm, never a traceback
                message, _code = calm_error(exc)
                with self._lock:
                    state["status"] = "error"
                    state["message"] = message
            self.last_activity = time.monotonic()

        threading.Thread(target=_run, daemon=True).start()
        return {"ok": True, "kind": "speed",
                "status": "running",
                "message": "Testing speed: ping, then "
                "download, then upload. Only empty test data "
                "(about 35 MB). You can stop any time."}

    def _wifi_sample(self, payload):
        if payload.get("phase") != "sample":
            raise BridgeError(
                400, "Wi-Fi phase must be 'sample' (read-only). "
                     "Nothing was changed.")
        self._refuse_params(payload, "Wi-Fi")
        now = time.monotonic()
        with self._lock:
            cached = self._wifi_cache
        if cached is not None and now - cached[0] < WIFI_MIN_INTERVAL:
            out = dict(cached[1])
            out["cached"] = True
            return out
        try:
            sample = self.wifi_sampler()
        except Exception as exc:
            message, code = calm_error(exc)
            raise BridgeError(500, message, details=str(exc),
                              error_code=code)
        if not isinstance(sample, dict):
            raise BridgeError(500, "The Wi-Fi check did not return "
                                   "a readable sample. Nothing was "
                                   "changed.")
        out = dict(sample)
        out["ok"] = True
        out["cached"] = False
        with self._lock:
            self._wifi_cache = (time.monotonic(), dict(out))
        return out


    def _update_check(self, payload):
        if payload.get("phase") != "check":
            raise BridgeError(
                400, "Update-check phase must be 'check' "
                     "(read-only). Nothing was changed.")
        self._refuse_params(payload, "update")
        try:
            result = self.update_checker()
        except Exception:
            # The checker is offline-calm by design; even an
            # unexpected failure must read calmly, not as a 500.
            result = {
                "status": "offline", "update_available": False,
                "message": "Couldn't check for updates just now. "
                           "Nothing was changed; try again later.",
                "release_url":
                    "https://github.com/Ayan1302/WinTune/releases"}
        if not isinstance(result, dict):
            raise BridgeError(500, "The update check did not "
                                   "return a readable result. "
                                   "Nothing was changed.")
        out = dict(result)
        out["ok"] = True
        return out

    # -- declarative profile (v1.21.0): export / import / undo ----
    def _profile_current(self, include_apps=False):
        from .declarative_profile import (collect_current_state,
                                          merge_live_state)
        current = collect_current_state(
            self.work_dir, include_apps=include_apps)
        try:
            live = normalise_result(self.executor(
                {"action": "profile", "phase": "state",
                 "params": {}}))
        except Exception:
            live = None
        if isinstance(live, dict) and live.get("ok", True) \
                and isinstance(live.get("state"), dict):
            current = merge_live_state(current, live["state"])
        elif isinstance(live, dict) and live.get("message"):
            current.setdefault("warnings", []).append(
                "Live settings could not be read just now, so "
                "the last audit's verified values were used.")
        return current

    def _profile_read(self, payload):
        from .declarative_profile import (ProfileError,
                                          build_profile,
                                          load_profile_text,
                                          plan_import,
                                          profile_to_text)
        phase = payload.get("phase")
        if phase == "export":
            params = payload.get("params") or {}
            if not isinstance(params, dict) or \
                    set(params) - {"include_apps",
                                   "include_private_dns"}:
                raise BridgeError(
                    400, "Unknown export option. Nothing was "
                         "changed.")
            for key in ("include_apps", "include_private_dns"):
                if key in params and \
                        not isinstance(params[key], bool):
                    raise BridgeError(
                        400, f"Export option '{key}' must be "
                             "true or false.")
            include_apps = params.get("include_apps") is True
            current = self._profile_current(
                include_apps=include_apps)
            try:
                out = build_profile(
                    current, include_apps=include_apps,
                    include_private_dns=params.get(
                        "include_private_dns") is True)
            except ProfileError as exc:
                raise BridgeError(400, str(exc))
            return {"ok": True, "filename": "wintune.json",
                    "profile": out["profile"],
                    "profile_text": profile_to_text(out["profile"]),
                    "included": out["included"],
                    "omitted": out["omitted"],
                    "warnings": out["warnings"],
                    "sources": out["sources"],
                    "message": out["message"]}
        # plan: validate strictly, diff vs this PC, store server-side
        text = payload.get("profile_text")
        if text is None and isinstance(payload.get("profile"), dict):
            text = json.dumps(payload["profile"])
        if not isinstance(text, str):
            raise BridgeError(
                400, "Choose a wintune.json profile file first. "
                     "Nothing was changed.")
        try:
            profile, warnings = load_profile_text(text)
        except ProfileError as exc:
            raise BridgeError(400, str(exc))
        has_apps = bool((profile.get("apps") or {})
                        .get("winget_ids"))
        current = self._profile_current(include_apps=has_apps)
        plan = plan_import(profile, current)
        if not plan["valid"]:
            raise BridgeError(400, plan["message"])
        plan_id = None
        if plan["change_count"]:
            plan_id = secrets.token_urlsafe(24)
            with self._lock:
                self._prune_plans()
                self._plans[plan_id] = {
                    "action": "profile", "profile": profile,
                    "current": current, "plan": plan,
                    "expires": time.monotonic() + PLAN_TTL_SECONDS}
        default_admin = any(
            i["needs_admin"] and i["default_selected"]
            for i in plan["items"])
        out = dict(plan)
        out.update({
            "ok": True, "plan_id": plan_id,
            "warnings": warnings,
            "elevated": self.elevated,
            "can_elevate": self.relaunch_elevated is not None,
            "admin_blocked": bool(default_admin
                                  and not self.elevated),
        })
        if out["admin_blocked"]:
            out["message"] += (
                " Some ticked items need administrator "
                "permission: reopen WinTune with permission "
                "first (then preview again), or untick them "
                "and apply the rest now -- admin items are "
                "skipped calmly, never half-applied.")
        return out

    def _profile_system_executor(self, item):
        result = normalise_result(self.executor({
            "action": "profile", "phase": "apply-item",
            "params": {"id": item["id"], "after": item["after"]}}))
        result.setdefault("ok", True)
        if result.get("error_code") == "admin_required":
            result["requires_admin"] = True
        return result

    def _profile_mutating(self, payload):
        from .declarative_profile import (ProfileError,
                                          apply_import,
                                          undo_import)
        phase = payload.get("phase")
        if payload.get("confirm") is not True:
            raise BridgeError(
                400, "That needs your explicit confirmation "
                     "after seeing the preview. Nothing was "
                     "changed.")
        if phase == "undo":
            journal = validate_journal_path(
                payload.get("journal_path"), self.work_dir)
            if "/backups/profile/" not in \
                    journal.replace("\\", "/").lower():
                raise BridgeError(
                    400, "That is not a profile journal. "
                         "Nothing was changed.")
            admin_ids = {"network.dns_servers",
                         "network.network_profile",
                         "network.nic_allow_turn_off",
                         "power.fast_startup"}

            def system_undo(entry):
                if entry["id"] in admin_ids and not self.elevated:
                    refusal = self._admin_refusal()
                    refusal["requires_admin"] = True
                    return refusal
                result = normalise_result(self.executor({
                    "action": "profile", "phase": "undo-item",
                    "params": {
                        "id": entry["id"],
                        "journal_path": entry.get(
                            "system_journal_path")}}))
                result.setdefault("ok", True)
                if result.get("error_code") == "admin_required":
                    result["requires_admin"] = True
                return result
            try:
                out = undo_import(journal, self.work_dir,
                                  system_undo=system_undo)
            except ProfileError as exc:
                raise BridgeError(400, str(exc))
            out["can_elevate"] = \
                self.relaunch_elevated is not None
            if any(r.get("ok") for r in out.get("results") or []):
                self._record_fix("declarative-profile", "undone",
                                 journal)
            return out
        if phase != "apply":
            raise BridgeError(
                400, "Profile phase must be 'export', 'plan', "
                     "'apply' or 'undo'. Nothing was changed.")
        plan_id = payload.get("plan_id")
        selected = payload.get("selected_ids")
        if not isinstance(selected, list) or not selected or \
                not all(isinstance(s, str) for s in selected):
            raise BridgeError(
                400, "Tick at least one item to apply. "
                     "Nothing was changed.")
        with self._lock:
            self._prune_plans()
            peek = self._plans.get(plan_id) \
                if isinstance(plan_id, str) else None
            if peek is None or peek["action"] != "profile":
                raise BridgeError(
                    400, "That preview has expired or was "
                         "already used. Preview again -- "
                         "nothing was changed.")
            by_id = {i["id"]: i for i in peek["plan"]["items"]}
            unknown = [s for s in selected if s not in by_id]
            if unknown:
                raise BridgeError(
                    400, "Unknown profile item(s): "
                         + ", ".join(unknown)
                         + ". Preview again -- nothing was "
                           "changed.")
            admin_selected = [s for s in selected
                              if by_id[s]["needs_admin"]
                              and by_id[s]["status"] != "already"]
            if admin_selected and not self.elevated and \
                    len(admin_selected) == len(
                        [s for s in selected
                         if by_id[s]["status"] != "already"]):
                # Only admin items ticked: refuse without
                # consuming the preview, offer UAC reopen.
                refusal = self._admin_refusal()
                refusal["admin_skipped"] = [
                    by_id[s]["title"] for s in admin_selected]
                return refusal
            stored = self._plans.pop(plan_id)
        skipped_admin = []
        apply_ids = list(selected)
        if admin_selected and not self.elevated:
            skipped_admin = [by_id[s] for s in admin_selected]
            apply_ids = [s for s in selected
                         if s not in admin_selected]
        try:
            out = apply_import(
                stored["profile"], stored["current"], apply_ids,
                self.work_dir,
                system_executor=self._profile_system_executor,
                acknowledge_apps=payload.get(
                    "acknowledge_apps") is True)
        except ProfileError as exc:
            raise BridgeError(400, str(exc))
        if skipped_admin:
            for item in skipped_admin:
                out["results"].append({
                    "id": item["id"], "title": item["title"],
                    "kind": item["kind"], "group": "admin",
                    "ok": False, "status": "needs-admin",
                    "requires_admin": True, "undoable": True,
                    "message": item["title"] + " needs "
                               "administrator permission, so "
                               "it was skipped -- not "
                               "half-applied. Reopen WinTune "
                               "with permission, preview the "
                               "profile again, and apply it "
                               "there."})
            out["requires_admin"] = True
            out["admin_skipped"] = [i["title"]
                                    for i in skipped_admin]
            out["message"] += (
                " Skipped (needs administrator permission): "
                + "; ".join(out["admin_skipped"]) + ".")
            out["summary_lines"] = out.get("summary_lines") or []
            out["summary_lines"].append(
                "Skipped (needs administrator permission): "
                + "; ".join(out["admin_skipped"]) + ".")
        out["can_elevate"] = self.relaunch_elevated is not None
        if any(r.get("ok") for r in out.get("results") or []):
            self._record_fix("declarative-profile", "applied",
                             out.get("journal_path"))
        return out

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
        if not Path(journal).is_file() and \
                str(self.work_dir) in journal:
            raise BridgeError(
                400, undo_recovery_message(journal, False),
                error_code="journal_missing")
        if kind == "network" and not self.elevated:
            return self._admin_refusal()
        if kind in ("relocate", "merge", "photos"):
            info = _read_relocate_journal(journal)
            cross = (info.get("same_drive") is False
                     or info.get("cross_drive") is True)
            if cross and payload.get("acknowledge_cross_drive") \
                    is not True:
                total = info.get("total_bytes")
                size = (f" ({total / 1e9:.2f} GB)"
                        if isinstance(total, (int, float)) else "")
                return {
                    "ok": False,
                    "error_code": "acknowledgement_required",
                    "requires_acknowledgement": True,
                    "cross_drive": True, "total_bytes": total,
                    "message": "Undo copies every byte back to "
                               f"the original drive{size} and can "
                               "take a long time. Confirm you "
                               "understand, then click Undo again. "
                               "Nothing was moved."}
            return self._start_job(
                {"action": "undo", "phase": "apply",
                 "params": {"kind": kind,
                            "journal_path": journal}},
                total_bytes=info.get("total_bytes"),
                cross_drive=cross,
                watch_path=(info.get("destination")
                            if kind in ("merge", "photos")
                            else info.get("source")),
                label=("Copying every byte back to the "
                       "original drive" if cross
                       else "Undoing from the journal"))
        if kind == "storage":
            return self._start_job(
                {"action": "undo", "phase": "apply",
                 "params": {"kind": kind,
                            "journal_path": journal}},
                total_bytes=None, watch_path=None,
                label="Undoing from the journal")
        result = normalise_result(self.executor(
            {"action": "undo", "phase": "apply",
             "params": {"kind": kind, "journal_path": journal}}))
        result.setdefault("ok", True)
        if result.get("error_code") == "admin_required":
            result["can_elevate"] = self.relaunch_elevated is not None
            if self.relaunch_elevated is None:
                result["message"] = ADMIN_FALLBACK_MESSAGE
        elif result.get("ok"):
            self._record_fix(kind, "undone", journal)
        return result

    def _prune_plans(self) -> None:
        now = time.monotonic()
        expired = [pid for pid, p in self._plans.items()
                   if p["expires"] < now]
        for pid in expired:
            del self._plans[pid]

    def idle_expired(self) -> bool:
        # A running job blocks idle shutdown outright, however
        # long the copy/update takes and even if the tab that
        # started it was closed (polling is not what keeps it
        # alive; the work itself is).
        if self._job_running():
            return False
        return (time.monotonic() - self.last_activity
                > self.idle_timeout)


CLIENT_DISCONNECT_ERRORS = (ConnectionAbortedError, BrokenPipeError,
                            ConnectionResetError)


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    """Threading server that stays calm when a tab goes away.

    Closing or refreshing the dashboard mid-response aborts the
    socket (WinError 10053 on Windows). That is normal user
    behaviour, not an error worth a traceback in the console.
    """

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], CLIENT_DISCONNECT_ERRORS):
            return  # browser tab closed/refreshed; nothing to report
        super().handle_error(request, client_address)


def make_handler(bridge: Bridge):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # quiet; no request logging
            pass

        def _send(self, status: int, body: bytes,
                  content_type: str,
                  extra_headers: dict | None = None) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                # No CORS headers, ever: cross-origin pages get nothing.
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                for name, value in (extra_headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)
            except CLIENT_DISCONNECT_ERRORS:
                # Tab closed/refreshed mid-response. The action (if
                # any) already ran journal-first; just stop quietly.
                self.close_connection = True

        def _json(self, status: int, obj: dict) -> None:
            self._send(status, json.dumps(obj).encode("utf-8"),
                       "application/json; charset=utf-8")

        def do_GET(self):
            try:
                parsed = urlsplit(self.path)
                if parsed.path in ("/", "/index.html"):
                    # The page embeds the API token, so it is
                    # gated like the API: session cookie (set by
                    # the one-time launch exchange) or that
                    # still-unused launch token. Bare GET / --
                    # e.g. a local process scanning ports -- is
                    # 403 and learns nothing.
                    bridge.check_host_origin(self.headers)
                    if bridge._cookie_valid(self.headers):
                        bridge.last_activity = time.monotonic()
                        self._send(
                            200,
                            bridge.dashboard_page().encode("utf-8"),
                            "text/html; charset=utf-8")
                        return
                    launch = parse_qs(parsed.query).get("t", [None])[0]
                    if launch is not None and \
                            bridge.exchange_launch_token(launch):
                        bridge.last_activity = time.monotonic()
                        # Redirect to plain / so the one-time
                        # token leaves the address bar/history;
                        # the cookie carries the session from
                        # here (refresh, second tab, fetch).
                        self._send(
                            303, b"",
                            "text/html; charset=utf-8",
                            {"Location": "/",
                             "Set-Cookie": bridge.cookie_header()})
                        return
                    raise BridgeError(
                        403,
                        "This dashboard link has expired or was "
                        "already used. Open WinTune again from its "
                        "window (or run WinTune.exe / WinTune.bat "
                        "again) to get a fresh link, and allow "
                        "cookies for 127.0.0.1 if your browser "
                        "asks. Nothing was changed.")
                elif parsed.path == "/api/health":
                    bridge.check_auth(self.headers)
                    self._json(200, {"ok": True, "bridge": True})
                else:
                    self._json(404, {"ok": False,
                                     "message": "Not found."})
            except BridgeError as exc:
                self._json(exc.status, exc.payload())
            except CLIENT_DISCONNECT_ERRORS:
                self.close_connection = True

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
            except CLIENT_DISCONNECT_ERRORS:
                self.close_connection = True

        def do_OPTIONS(self):
            # CORS preflight from any other site: refuse, no headers.
            self._json(403, {"ok": False,
                             "message": "Cross-origin refused."})

    return Handler


def serve_bridge(work_dir: Path, dashboard_html: str,
                 executor=None, open_browser=None,
                 idle_timeout: float = IDLE_TIMEOUT_SECONDS,
                 relaunch_argv: list[str] | None = None,
                 elevated: bool | None = None,
                 lock_wait_seconds: float = 10.0) -> str:
    """Serve the dashboard + bridge until finish/idle/close.

    Returns the one-time launch URL (contains the launch token;
    treat it as a session secret). Blocks; callers run it as the
    final step of the launcher so closing the console ends the
    session.

    ``lock_wait_seconds``: how long to retry the single-instance
    lock before giving up. Elevation relaunches a fresh
    bridge-only process while the old session still holds the
    lock and is shutting down; without a retry the elevated
    window would race its predecessor, see "already running",
    and exit -- the exact moment the user approved UAC. The
    bridge-only launcher passes a generous wait; 0 restores
    fail-fast for tests / a deliberate second launch.
    """
    relaunch = None
    if relaunch_argv:
        def relaunch():
            run_elevated_relaunch(relaunch_argv, Path(work_dir))
    instance = SingleInstanceLock(Path(work_dir))
    deadline = time.monotonic() + max(0.0, lock_wait_seconds)
    while not instance.acquire():
        if time.monotonic() >= deadline:
            print(ALREADY_RUNNING_MESSAGE)
            return ""
        time.sleep(0.2)
    bridge = Bridge(work_dir, dashboard_html, executor=executor,
                    idle_timeout=idle_timeout, elevated=elevated,
                    relaunch_elevated=relaunch)
    bridge._instance_lock = instance
    server = QuietThreadingHTTPServer(("127.0.0.1", 0),
                                      make_handler(bridge))
    bridge.port = server.server_address[1]
    url = bridge.launch_url()
    print(f"Dashboard with action buttons: {url}")
    print("That link works once and only in this browser session; "
          "do not share it. Buttons work only while this WinTune "
          "window stays open. Close it to end the session.")
    if open_browser is not None:
        open_browser(url)

    def watchdog():
        while not bridge.idle_expired():
            time.sleep(1)
        server.shutdown()

    threading.Thread(target=watchdog, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        instance.release()
    return url
