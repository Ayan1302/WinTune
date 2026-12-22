"""Declarative profile file ``wintune.json`` (v1.21.0).

One human-readable, schema-versioned file that carries a PC's
*verified WinTune settings* to a new laptop:

* network: chosen DNS servers, network profile, NIC power saving;
* power / gaming preferences that are safely declarative (power
  plan, Fast Startup, Game Mode, Game Bar capture);
* startup disable/keep *patterns* (names only, never paths);
* organiser folder rules (targets + category -> extensions);
* WinTune thresholds (memory alert, boot target, probe toggles);
* optionally, an app list as winget IDs.

Deliberately NOT in a profile: files, passwords, licence keys,
browser data, Wi-Fi names (SSIDs) or passwords, IP addresses other
than the chosen DNS servers, usernames, computer names, or folder
paths. Export redacts by construction -- it only ever copies the
allowlisted fields above out of the audit/config state, and drops
private/router DNS unless explicitly opted in. A profile is a
*settings recipe*, not a clone of the whole PC.

Import is the usual WinTune loop: strict schema validation
(unknown keys are refused, never silently ignored), a preview
diff against this PC's current state grouped by "needs
administrator permission" / not / preferences / optional apps,
then apply only the ticked items, journal-first, with undo.
Partial failure is calm: items that landed stay landed (and
undoable), items that failed say why, nothing pretends.
App installs are the one honest exception, like app updates:
winget installs are NOT undoable by WinTune, so they are a
separate opt-in section, unticked by default, behind an explicit
acknowledgement, and Undo lists them as not undone.

The legacy ``wintune.json`` config format (examples/balanced.json)
is still understood on import: it is converted to a profile with
a warning, so an old config file keeps working. Export always
writes the new schema-versioned profile.
"""
from __future__ import annotations

import copy
import fnmatch
import ipaddress
import json
import re
import shutil
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

from . import __version__
from .bundle import _is_winget_id
from .storage import DOCUMENT_CATEGORIES

SCHEMA_VERSION = 1
KIND = "wintune-profile"
MAX_PROFILE_BYTES = 256 * 1024
PREFERENCES_REL = Path("backups") / "profile" / "applied-preferences.json"
JOURNAL_DIR_REL = Path("backups") / "profile"

NOT_A_CLONE = (
    "A WinTune profile carries settings only -- not your files, "
    "passwords, Wi-Fi passwords, browser data or app data. "
    "Back those up separately; this file recreates how the PC "
    "was set up, not what was on it.")
APPS_NOT_UNDOABLE = (
    "Installing apps with winget is NOT undoable by WinTune: "
    "Undo restores settings and preferences, but it does not "
    "uninstall apps. Installers and Windows permission prompts "
    "may appear; nothing installs silently.")

POWER_PLANS = ("balanced", "high-performance", "power-saver")
POWER_PLAN_GUIDS = {
    "balanced": "381b4222-f694-41f0-9685-ff5bb260df2e",
    "high-performance": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
    "power-saver": "a1841308-3541-4fab-bc81-f71556f20b4a",
}
ORGANISER_LAYOUT = "Organised/<Category>/<Year>"
ORGANISER_TARGETS = ("downloads", "documents")

_TOP_KEYS = {"schema_version", "kind", "name", "exported_by",
             "exported_at", "notes", "settings", "apps"}
_SETTINGS_KEYS = {"network", "power", "gaming", "startup",
                  "organiser", "preferences"}
_SECTION_KEYS = {
    "network": {"dns_servers", "network_profile",
                "nic_allow_turn_off"},
    "power": {"plan", "fast_startup"},
    "gaming": {"game_mode", "disable_game_bar_capture"},
    "startup": {"disable_patterns", "keep_patterns"},
    "organiser": {"targets", "layout", "categories",
                  "skip_shortcuts", "skip_system_files"},
    "preferences": {"memory_alert_app_mb", "boot_target_sec",
                    "network_probes_enabled", "bufferbloat_test",
                    "dns_benchmark", "create_restore_point"},
}
_APPS_KEYS = {"winget_ids"}
_LEGACY_KEYS = {"startup", "power", "memory", "gaming", "gameMode",
                "boot", "drift", "delayedLaunch", "maintenance",
                "health", "apps", "safety", "network"}

# Startup patterns a profile may never disable: the WinTune safety
# line, as name patterns. Matched case-insensitively against the
# pattern itself and against known protected names, so a wildcard
# that *could* catch a protected entry is refused too.
_PROTECTED_STARTUP = (
    "securityhealth*", "*defender*", "*firewall*",
    "*windowsupdate*", "*windows update*", "*wuauserv*",
    "*trustedinstaller*", "msmpeng*", "*securityhealthservice*",
)
_PROTECTED_NAMES = (
    "SecurityHealthSystray", "Windows Security tray",
    "Microsoft Defender", "Windows Firewall", "Windows Update",
)
_SECRET_KEY_RE = re.compile(
    r"(?i)password|passwd|secret|token|api[_-]?key|licen[cs]e[_-]?key"
    r"|private[_-]?key|credential|ssid|wifi[_-]?key")
_PATH_RE = re.compile(
    r"(?i)([a-z]:[\\/]|\\\\[^\\\s]+[\\/]|/(?:home|users)/[^/\s]+/"
    r"|%userprofile%|%appdata%|%localappdata%|~[\\/])")
_SECRET_VALUE_RE = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|"
    r"licen[cs]e[_-]?key|private[_-]?key|credential|"
    r"wifi[_-]?key)\s*[:=]\s*\S+"
    r"|bearer\s+[A-Za-z0-9._~+/=-]{8,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_SID_RE = re.compile(r"S-1-5-21-[\d-]+")
_CATEGORY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 -]{0,29}$")
_RESERVED_CATEGORIES = {"con", "prn", "aux", "nul"} | \
    {f"com{i}" for i in range(1, 10)} | \
    {f"lpt{i}" for i in range(1, 10)} | {"other"}
_WINGET_SEGMENT_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9+_-]*$")


def _is_strict_winget_id(app) -> bool:
    """Publisher.Package, ASCII, no empty/odd segments.

    Stricter than the bundle charset check: 'a..b', '1.2',
    '_._', 'a.-b', unicode lookalikes and trailing separators
    are not winget IDs a profile should carry.
    """
    if not isinstance(app, str) or not 3 <= len(app) <= 128:
        return False
    segments = app.split(".")
    if len(segments) < 2:
        return False
    for seg in segments:
        if not _WINGET_SEGMENT_RE.match(seg) \
                or seg.endswith(("-", "_")) \
                or not any(c.isalpha() for c in seg):
            return False
    return True
_EXTENSION_RE = re.compile(r"^\.[a-z0-9]{1,10}$")
_PATTERN_BAD_RE = re.compile(r"[\\/:\"<>|\x00-\x1f]|\.\.")


class ProfileError(ValueError):
    """A profile was refused; the message lists every problem."""


# ------------------------------------------------------------------
# validation
# ------------------------------------------------------------------

def _is_bool(v) -> bool:
    return isinstance(v, bool)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _dns_problems(value) -> tuple[list[str], list[str]]:
    problems, warnings = [], []
    if value == "automatic":
        return problems, warnings
    if not isinstance(value, list) or not 1 <= len(value) <= 4:
        return (["settings.network.dns_servers must be "
                 "\"automatic\" or a list of 1-4 IP addresses"], [])
    seen = set()
    for server in value:
        if not isinstance(server, str) or "%" in server:
            problems.append(
                f"settings.network.dns_servers: {server!r} is not "
                "a valid IP address")
            continue
        try:
            ip = ipaddress.ip_address(server.strip())
        except ValueError:
            problems.append(
                f"settings.network.dns_servers: {server!r} is not "
                "a valid IP address")
            continue
        # Canonical form: expanded/uppercase IPv6 spellings of
        # the same server are duplicates too.
        canonical = ip.compressed.lower()
        if canonical in seen:
            problems.append(
                f"settings.network.dns_servers: duplicate {server}")
        seen.add(canonical)
        if ip.is_loopback or ip.is_multicast or ip.is_unspecified:
            problems.append(
                f"settings.network.dns_servers: {server} cannot "
                "be a DNS server for a new laptop")
        elif ip.is_private or ip.is_link_local or ip.is_reserved:
            warnings.append(
                f"DNS server {server} is a private/local address "
                "(e.g. a router or Pi-hole). It will only work on "
                "a network where that address answers -- check "
                "before applying on a new laptop.")
    return problems, warnings


def _pattern_problems(patterns, field: str) -> list[str]:
    problems = []
    if not isinstance(patterns, list):
        return [f"{field} must be a list of name patterns"]
    if len(patterns) > 100:
        problems.append(f"{field} has more than 100 patterns; "
                        "a profile is a recipe, not an inventory")
    for pat in patterns:
        if not isinstance(pat, str) or not pat.strip():
            problems.append(f"{field}: patterns must be non-empty "
                            f"strings, got {pat!r}")
            continue
        if len(pat) > 80 or _PATTERN_BAD_RE.search(pat):
            problems.append(
                f"{field}: {pat!r} is not a plain app-name "
                "pattern (no paths, drives or quotes -- names "
                "only, so the profile stays portable and private)")
    return problems


def _protected_disable(pattern: str) -> bool:
    low = pattern.strip().lower()
    if any(fnmatch.fnmatch(low, p) for p in _PROTECTED_STARTUP):
        return True
    return any(fnmatch.fnmatch(name.lower(), low)
               for name in _PROTECTED_NAMES)


def validate_profile(profile) -> dict:
    """Strict validation. Returns {valid, problems, warnings}.

    Unknown keys anywhere are problems (refused), never warnings:
    a typo'd key in a file that changes settings on a new laptop
    must fail loudly here, not silently do nothing there.
    """
    problems: list[str] = []
    warnings: list[str] = []
    if not isinstance(profile, dict):
        return {"valid": False, "warnings": [],
                "problems": ["profile root must be a JSON object"]}
    for key in sorted(set(profile) - _TOP_KEYS):
        problems.append(
            f"unknown top-level key '{key}' (known: "
            f"{', '.join(sorted(_TOP_KEYS))}). Unknown keys are "
            "refused, not ignored -- fix the typo or remove it.")
    if profile.get("kind") != KIND:
        problems.append(
            f"kind must be \"{KIND}\", got {profile.get('kind')!r} "
            "-- this does not look like a WinTune profile file")
    version = profile.get("schema_version")
    if version != SCHEMA_VERSION or isinstance(version, bool):
        problems.append(
            f"schema_version must be {SCHEMA_VERSION}, got "
            f"{version!r} -- this WinTune cannot import that "
            "profile format; export again with a matching version")
    for field, limit in (("name", 80), ("exported_by", 60),
                         ("notes", 500), ("exported_at", 30)):
        value = profile.get(field)
        if value is not None and (not isinstance(value, str)
                                  or len(value) > limit):
            problems.append(f"{field} must be a string of at most "
                            f"{limit} characters")
    settings = profile.get("settings")
    if settings is None:
        settings = {}
    if not isinstance(settings, dict):
        problems.append("settings must be an object")
        settings = {}
    for key in sorted(set(settings) - _SETTINGS_KEYS):
        problems.append(
            f"unknown settings section '{key}' (known: "
            f"{', '.join(sorted(_SETTINGS_KEYS))})")
    for section, values in settings.items():
        if section not in _SECTION_KEYS:
            continue
        if not isinstance(values, dict):
            problems.append(f"settings.{section} must be an object")
            continue
        for key in sorted(set(values) - _SECTION_KEYS[section]):
            problems.append(
                f"unknown key 'settings.{section}.{key}' (known: "
                f"{', '.join(sorted(_SECTION_KEYS[section]))})")

    net = settings.get("network") or {}
    if isinstance(net, dict):
        if "dns_servers" in net:
            p, w = _dns_problems(net["dns_servers"])
            problems += p
            warnings += w
        if "network_profile" in net and \
                net["network_profile"] not in ("Private", "Public"):
            problems.append(
                "settings.network.network_profile must be "
                "\"Private\" or \"Public\", got "
                f"{net['network_profile']!r}")
        elif net.get("network_profile") == "Private":
            warnings.append(
                "Network profile Private is for a trusted home "
                "network only. On café/airport/hotel Wi-Fi keep "
                "Public -- the preview leaves this unticked so "
                "you choose it deliberately on the new laptop.")
        if "nic_allow_turn_off" in net and \
                not _is_bool(net["nic_allow_turn_off"]):
            problems.append("settings.network.nic_allow_turn_off "
                            "must be true or false")
    power = settings.get("power") or {}
    if isinstance(power, dict):
        if "plan" in power and power["plan"] not in POWER_PLANS:
            problems.append(
                "settings.power.plan must be one of "
                f"{list(POWER_PLANS)}, got {power['plan']!r}")
        if "fast_startup" in power and \
                not _is_bool(power["fast_startup"]):
            problems.append("settings.power.fast_startup must be "
                            "true or false")
    gaming = settings.get("gaming") or {}
    if isinstance(gaming, dict):
        for key in ("game_mode", "disable_game_bar_capture"):
            if key in gaming and not _is_bool(gaming[key]):
                problems.append(f"settings.gaming.{key} must be "
                                "true or false")
    startup = settings.get("startup") or {}
    if isinstance(startup, dict):
        for key in ("disable_patterns", "keep_patterns"):
            if key in startup:
                problems += _pattern_problems(
                    startup[key], f"settings.startup.{key}")
        disable = [p for p in startup.get("disable_patterns") or []
                   if isinstance(p, str)]
        keep = [p for p in startup.get("keep_patterns") or []
                if isinstance(p, str)]
        overlap = sorted(
            {p for p in disable
             if p.casefold() in {k.casefold() for k in keep}})
        if overlap:
            problems.append(
                "patterns in both startup disable and keep lists "
                f"(keep wins, so disable is dead config): {overlap}")
        for pat in disable:
            if _protected_disable(pat):
                problems.append(
                    f"settings.startup.disable_patterns: {pat!r} "
                    "could match a protected entry (Defender / "
                    "firewall / Windows Update). A profile can "
                    "never disable those -- remove it.")
    organiser = settings.get("organiser") or {}
    if isinstance(organiser, dict):
        targets = organiser.get("targets")
        if targets is not None:
            if not isinstance(targets, list) or not targets or \
                    any(t not in ORGANISER_TARGETS for t in targets):
                problems.append(
                    "settings.organiser.targets must be a "
                    "non-empty list drawn from "
                    f"{list(ORGANISER_TARGETS)} (folder paths do "
                    "not belong in a portable profile)")
            elif len(set(targets)) != len(targets):
                problems.append("settings.organiser.targets has "
                                "duplicates")
        if "layout" in organiser and \
                organiser["layout"] != ORGANISER_LAYOUT:
            problems.append(
                "settings.organiser.layout must be "
                f"\"{ORGANISER_LAYOUT}\" (the only layout the "
                "organiser applies), got "
                f"{organiser['layout']!r}")
        for key in ("skip_shortcuts", "skip_system_files"):
            if key in organiser and organiser[key] is not True:
                problems.append(
                    f"settings.organiser.{key} must be true: a "
                    "profile cannot weaken the organiser's "
                    "shortcut/system-file protection")
        categories = organiser.get("categories")
        if categories is not None:
            if not isinstance(categories, dict) or not categories:
                problems.append("settings.organiser.categories "
                                "must be a non-empty object of "
                                "category -> [.extensions]")
            elif len(categories) > 20:
                problems.append("settings.organiser.categories "
                                "has more than 20 categories")
            else:
                seen_ext: dict[str, str] = {}
                seen_cat: dict[str, str] = {}
                for cat, exts in categories.items():
                    if not _CATEGORY_RE.match(str(cat)) or \
                            str(cat) != str(cat).strip():
                        problems.append(
                            f"organiser category {cat!r} must be "
                            "a plain folder name (letters, "
                            "spaces, hyphens; no paths)")
                        continue
                    folded = str(cat).casefold()
                    if folded in _RESERVED_CATEGORIES:
                        problems.append(
                            f"organiser category {cat!r} is a "
                            "reserved Windows name (or the "
                            "'Other' fallback) and cannot be a "
                            "folder")
                        continue
                    if folded in seen_cat:
                        problems.append(
                            f"organiser categories "
                            f"{seen_cat[folded]!r} and {cat!r} "
                            "collide on Windows (same name, "
                            "different case)")
                        continue
                    seen_cat[folded] = str(cat)
                    if not isinstance(exts, list) or not exts \
                            or len(exts) > 40:
                        problems.append(
                            f"organiser category '{cat}' must "
                            "list 1-40 extensions")
                        continue
                    for ext in exts:
                        if not isinstance(ext, str) or \
                                not _EXTENSION_RE.match(ext):
                            problems.append(
                                f"organiser category '{cat}': "
                                f"{ext!r} is not an extension "
                                "like \".pdf\"")
                        elif ext in seen_ext:
                            problems.append(
                                f"extension {ext} is in both "
                                f"'{seen_ext[ext]}' and '{cat}' "
                                "-- one home per extension")
                        else:
                            seen_ext[ext] = cat
    prefs = settings.get("preferences") or {}
    if isinstance(prefs, dict):
        if "memory_alert_app_mb" in prefs:
            v = prefs["memory_alert_app_mb"]
            if not _is_num(v) or not 100 <= v <= 64000:
                problems.append(
                    "settings.preferences.memory_alert_app_mb "
                    "must be a number in 100..64000")
        if "boot_target_sec" in prefs:
            v = prefs["boot_target_sec"]
            if not _is_num(v) or not 10 <= v <= 600:
                problems.append(
                    "settings.preferences.boot_target_sec must "
                    "be a number in 10..600")
        for key in ("network_probes_enabled", "bufferbloat_test",
                    "dns_benchmark"):
            if key in prefs and not _is_bool(prefs[key]):
                problems.append(f"settings.preferences.{key} "
                                "must be true or false")
        if "create_restore_point" in prefs and \
                prefs["create_restore_point"] is not True:
            problems.append(
                "settings.preferences.create_restore_point must "
                "be true: a profile cannot remove the "
                "restore-point safety net")

    apps = profile.get("apps")
    if apps is not None:
        if not isinstance(apps, dict):
            problems.append("apps must be an object with "
                            "winget_ids")
        else:
            for key in sorted(set(apps) - _APPS_KEYS):
                problems.append(f"unknown key 'apps.{key}' "
                                "(known: winget_ids)")
            ids = apps.get("winget_ids")
            if ids is not None:
                if not isinstance(ids, list) or len(ids) > 200:
                    problems.append("apps.winget_ids must be a "
                                    "list of at most 200 winget IDs")
                else:
                    for app in ids:
                        if not _is_strict_winget_id(app):
                            problems.append(
                                f"apps.winget_ids: {app!r} is not "
                                "a winget ID (expected "
                                "Publisher.Package, e.g. 'Git.Git')")
                    folded_ids = [a.casefold() for a in ids
                                  if isinstance(a, str)]
                    dupes = sorted({a for a in ids
                                    if isinstance(a, str) and
                                    folded_ids.count(
                                        a.casefold()) > 1})
                    if dupes:
                        problems.append(f"apps.winget_ids has "
                                        f"duplicates: {dupes}")
                if ids:
                    warnings.append(APPS_NOT_UNDOABLE)

    # Secrets / personal data must never ride along, however the
    # file was hand-edited. Scan keys and string values.
    def scan(obj, path=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if _SECRET_KEY_RE.search(str(k)):
                    problems.append(
                        f"{path}{k}: secrets and Wi-Fi names/"
                        "passwords do not belong in a profile")
                scan(v, path + str(k) + ".")
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                scan(v, f"{path}[{i}].")
        elif isinstance(obj, str):
            if _SECRET_VALUE_RE.search(obj):
                problems.append(
                    f"{path.rstrip('.')}: contains a secret "
                    "value -- secrets do not belong in a profile")
            elif _PATH_RE.search(obj) or _SID_RE.search(obj):
                problems.append(
                    f"{path.rstrip('.')}: contains a file path "
                    "or account identifier -- profiles carry "
                    "settings only, no paths or usernames")
            elif _EMAIL_RE.search(obj):
                problems.append(
                    f"{path.rstrip('.')}: contains an email "
                    "address -- remove personal details")
    scan(profile)

    has_settings = any(isinstance(v, dict) and v
                       for v in settings.values())
    has_apps = bool(isinstance(apps, dict)
                    and apps.get("winget_ids"))
    if not has_settings and not has_apps:
        problems.append(
            "profile is empty: no settings and no apps. Export "
            "again after running the WinTune audit, or add a "
            "setting -- importing nothing would change nothing")
    return {"valid": not problems, "problems": problems,
            "warnings": warnings}


def parse_profile_text(text: str) -> dict:
    """Parse + validate profile JSON text. Raises ProfileError.

    Accepts the legacy config format by converting it (the
    returned profile carries a ``_legacy_converted`` note only in
    the warnings channel of :func:`load_profile_text`).
    """
    profile, _warnings = load_profile_text(text)
    return profile


def load_profile_text(text: str) -> tuple[dict, list[str]]:
    if not isinstance(text, str) or not text.strip():
        raise ProfileError("That file is empty. Choose the "
                           "wintune.json profile you exported.")
    if len(text.encode("utf-8")) > MAX_PROFILE_BYTES:
        raise ProfileError(
            "That file is too large to be a WinTune profile "
            f"(limit {MAX_PROFILE_BYTES // 1024} KB). Nothing "
            "was changed.")
    def _no_dupes(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ProfileError(
                    f"That profile has the key {key!r} twice. "
                    "Duplicate keys are refused -- remove one "
                    "and preview again. Nothing was changed.")
            obj[key] = value
        return obj

    try:
        data = json.loads(text.lstrip("\ufeff"),
                          object_pairs_hook=_no_dupes)
    except ProfileError:
        raise
    except json.JSONDecodeError as exc:
        raise ProfileError(
            f"That file is not valid JSON ({exc}). Choose the "
            "wintune.json profile you exported; nothing was "
            "changed.") from exc
    if isinstance(data, dict) and data.get("kind") != KIND and \
            set(data) <= _LEGACY_KEYS and data:
        profile = convert_legacy_config(data)
        check = validate_profile(profile)
        if not check["valid"]:
            raise ProfileError(
                "That legacy wintune.json config could not be "
                "converted:\n- " + "\n- ".join(check["problems"]))
        return profile, (["This is a legacy wintune.json config, "
                          "converted to a profile for preview. "
                          "Export from the dashboard to get the "
                          "new format."] + check["warnings"])
    check = validate_profile(data)
    if not check["valid"]:
        raise ProfileError(
            "WinTune will not import that profile:\n- "
            + "\n- ".join(check["problems"])
            + "\nNothing was changed.")
    return data, check["warnings"]


def convert_legacy_config(cfg: dict) -> dict:
    """Old config sections -> profile settings (allowlisted only)."""
    cfg = cfg or {}
    settings: dict = {}
    power = cfg.get("power") or {}
    if isinstance(power, dict) and power:
        out = {}
        if power.get("plan") in POWER_PLANS:
            out["plan"] = power["plan"]
        if _is_bool(power.get("fastStartup")):
            out["fast_startup"] = power["fastStartup"]
        if out:
            settings["power"] = out
    gaming = cfg.get("gaming") or {}
    if isinstance(gaming, dict) and gaming:
        out = {}
        if _is_bool(gaming.get("gameMode")):
            out["game_mode"] = gaming["gameMode"]
        if _is_bool(gaming.get("disableGameBarCapture")):
            out["disable_game_bar_capture"] = \
                gaming["disableGameBarCapture"]
        if out:
            settings["gaming"] = out
    startup = cfg.get("startup") or {}
    if isinstance(startup, dict) and startup:
        out = {}
        if isinstance(startup.get("disable"), list):
            out["disable_patterns"] = list(startup["disable"])
        if isinstance(startup.get("keep"), list):
            out["keep_patterns"] = list(startup["keep"])
        if out:
            settings["startup"] = out
    prefs = {}
    memory = cfg.get("memory") or {}
    if isinstance(memory, dict) and _is_num(memory.get("alertAppMB")):
        prefs["memory_alert_app_mb"] = memory["alertAppMB"]
    boot = cfg.get("boot") or {}
    if isinstance(boot, dict) and _is_num(boot.get("targetSec")):
        prefs["boot_target_sec"] = boot["targetSec"]
    network = cfg.get("network") or {}
    if isinstance(network, dict):
        if _is_bool(network.get("enabled")):
            prefs["network_probes_enabled"] = network["enabled"]
        if _is_bool(network.get("bufferbloatTest")):
            prefs["bufferbloat_test"] = network["bufferbloatTest"]
        if _is_bool(network.get("dnsBenchmark")):
            prefs["dns_benchmark"] = network["dnsBenchmark"]
    safety = cfg.get("safety") or {}
    if isinstance(safety, dict) and \
            safety.get("createRestorePoint") is True:
        prefs["create_restore_point"] = True
    if prefs:
        settings["preferences"] = prefs
    profile = _profile_shell("Imported legacy config", settings)
    apps = (cfg.get("apps") or {}).get("install") \
        if isinstance(cfg.get("apps"), dict) else None
    if isinstance(apps, list) and apps:
        ids = sorted({a for a in apps
                      if _is_strict_winget_id(a)})
        if ids:
            profile["apps"] = {"winget_ids": ids}
    return profile


def _profile_shell(name: str, settings: dict) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "name": name,
        "exported_by": f"WinTune {__version__}",
        "exported_at": date.today().isoformat(),
        "notes": NOT_A_CLONE,
        "settings": settings,
    }


def default_organiser() -> dict:
    return {
        "targets": list(ORGANISER_TARGETS),
        "layout": ORGANISER_LAYOUT,
        "categories": {cat: sorted(exts) for cat, exts
                       in DOCUMENT_CATEGORIES.items()},
        "skip_shortcuts": True,
        "skip_system_files": True,
    }


# ------------------------------------------------------------------
# current state (export source + import diff baseline)
# ------------------------------------------------------------------

def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _merge_settings(base: dict, overlay) -> dict:
    if not isinstance(overlay, dict):
        return base
    for section, values in overlay.items():
        if section in _SETTINGS_KEYS and isinstance(values, dict):
            base.setdefault(section, {}).update(
                copy.deepcopy(values))
    return base


def parse_powercfg_active(text: str) -> str | None:
    """Active scheme GUID -> plan name (locale-tolerant)."""
    match = re.search(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", text or "")
    if not match:
        return None
    guid = match.group(0).lower()
    for name, known in POWER_PLAN_GUIDS.items():
        if guid == known:
            return name
    return None


def parse_winget_list(text: str) -> list[str]:
    """Winget IDs from ``winget list`` table output.

    Locale-safe in the same spirit as the app-updates parser: an
    ID is a token shaped like Publisher.Package. Runtime/redist
    packages are dropped -- they reinstall themselves as
    dependencies and would bloat a profile.
    """
    ids = []
    for line in (text or "").splitlines():
        for token in line.split():
            token = token.strip(",;")
            # Version tokens like "1.0" are ID-shaped; a real
            # winget ID has letters on both sides of the dot.
            if not _is_strict_winget_id(token):
                continue
            low = token.lower()
            if any(part in low for part in
                   ("vclibs", "ui.xaml", "windowsappruntime",
                    "dotnet", "vcredist")):
                break  # runtime row: no other token is its ID
            if token not in ids:
                ids.append(token)
            break
    return sorted(ids)


def collect_winget_ids(runner=subprocess.run, which=shutil.which,
                       timeout: int = 120) -> tuple[list[str], str | None]:
    winget = which("winget") or which("winget.exe")
    if not winget:
        return [], ("winget was not found, so no app list was "
                    "exported. The settings part is unaffected.")
    try:
        proc = runner([winget, "list", "--accept-source-agreements"],
                      capture_output=True, text=True,
                      stdin=subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return [], ("winget did not answer, so no app list was "
                    "exported. The settings part is unaffected.")
    ids = parse_winget_list((proc.stdout or "") + "\n"
                            + (proc.stderr or ""))
    if not ids:
        return [], ("winget listed no recognisable app IDs, so "
                    "no app list was exported.")
    return ids, None


def collect_current_state(work_dir, *, include_apps: bool = False,
                          runner=subprocess.run,
                          which=shutil.which) -> dict:
    """This PC's current settings, from local WinTune state only.

    Sources, weakest first: organiser defaults, legacy config,
    applied preferences, then the last audit's
    *verified* values (network/boot JSON) and the live power
    plan. Missing sources degrade to warnings, never guesses.
    Returns {settings, apps, warnings, sources}.
    """
    work = Path(work_dir)
    settings: dict = {"organiser": default_organiser()}
    apps: list[str] = []
    warnings: list[str] = []
    sources: list[str] = ["organiser defaults"]

    for candidate in (work / "wintune.json",
                      work / "config" / "wintune.json"):
        data = _read_json(candidate)
        if not isinstance(data, dict):
            continue
        if data.get("kind") == KIND:
            # A profile file is desired state, not verified
            # current state: never let the file being imported
            # (often sitting in this folder as wintune.json)
            # contaminate the diff or resurrect stale settings
            # into a fresh export.
            continue
        if set(data) <= _LEGACY_KEYS and data:
            converted = convert_legacy_config(data)
            _merge_settings(settings, converted["settings"])
            ids = (converted.get("apps") or {}).get("winget_ids")
            if isinstance(ids, list):
                apps = list(ids)
            sources.append("wintune.json config preferences")
        break

    prefs = _read_json(work / PREFERENCES_REL)
    if isinstance(prefs, dict):
        overlay = prefs.get("settings")
        _merge_settings(settings,
                        overlay if isinstance(overlay, dict)
                        else prefs)
        sources.append("applied profile preferences")

    audit = _read_json(work / "data" / "network-audit.json")
    if isinstance(audit, dict):
        net = {}
        dns = audit.get("dns")
        servers = dns.get("servers") if isinstance(dns, dict) \
            else []
        if not isinstance(servers, list):
            servers = []
        servers = [str(s) for s in servers
                   if isinstance(s, str) and s.strip()]
        if servers:
            net["dns_servers"] = servers
        if audit.get("network_profile") in ("Private", "Public"):
            net["network_profile"] = audit["network_profile"]
        nic = audit.get("nic")
        allow = nic.get("allow_turn_off") \
            if isinstance(nic, dict) else None
        if _is_bool(allow):
            net["nic_allow_turn_off"] = allow
        if net:
            _merge_settings(settings, {"network": net})
        if _is_bool(audit.get("game_mode")):
            _merge_settings(settings, {"gaming": {
                "game_mode": audit["game_mode"]}})
        sources.append("last network audit (verified values)")
    else:
        warnings.append(
            "No network audit found yet, so DNS / network "
            "profile / adapter settings may be missing from the "
            "export. Run the WinTune audit first for verified "
            "values.")

    boot = _read_json(work / "data" / "boot-audit.json")
    if isinstance(boot, dict):
        if _is_bool(boot.get("fast_startup")):
            _merge_settings(settings, {"power": {
                "fast_startup": boot["fast_startup"]}})
        disabled = []
        entries = boot.get("startup_entries")
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            if entry.get("enabled") is False and \
                    entry.get("verdict") == "disable-candidate":
                name = str(entry.get("name") or "").strip()
                # Names only: a name that looks like a path is
                # dropped here and again at export redaction.
                if name and not _PATTERN_BAD_RE.search(name):
                    disabled.append(name)
        if disabled:
            startup = settings.setdefault("startup", {})
            existing = startup.get("disable_patterns")
            merged = sorted(set(
                existing if isinstance(existing, list)
                else []) | set(disabled))
            startup["disable_patterns"] = merged
            sources.append("startup entries you already disabled")
        sources.append("last boot audit")

    powercfg = which("powercfg") or which("powercfg.exe")
    if powercfg:
        try:
            proc = runner([powercfg, "/getactivescheme"],
                          capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=30)
            plan = parse_powercfg_active(
                (proc.stdout or "") + (proc.stderr or ""))
            if plan:
                _merge_settings(settings, {"power": {"plan": plan}})
                sources.append("live power plan (powercfg)")
        except (OSError, subprocess.TimeoutExpired):
            pass

    if include_apps and not apps:
        ids, warning = collect_winget_ids(runner=runner, which=which)
        apps = ids
        if warning:
            warnings.append(warning)
        elif ids:
            sources.append("winget app list (opted in)")
    return {"settings": settings, "apps": apps,
            "warnings": warnings, "sources": sources}


def merge_live_state(current: dict, live: dict | None) -> dict:
    """Overlay live-verified state (bridge PowerShell) on files."""
    if not isinstance(live, dict):
        return current
    settings = copy.deepcopy(current.get("settings") or {})
    if not isinstance(settings, dict):
        settings = {}
    _merge_settings(settings, live.get("settings"))
    out = dict(current)
    out["settings"] = settings
    disabled = live.get("disabled_startup_names")
    if not isinstance(disabled, list):
        disabled = []
    names = [str(n).strip() for n in disabled
             if isinstance(n, str) and n.strip()
             and not _PATTERN_BAD_RE.search(n)]
    if names:
        startup = settings.setdefault("startup", {})
        existing = startup.get("disable_patterns")
        startup["disable_patterns"] = sorted(set(
            existing if isinstance(existing, list) else [])
            | set(names))
    if isinstance(live.get("sources"), list):
        out["sources"] = list(current.get("sources") or []) + \
            [str(s) for s in live["sources"]]
    return out


# ------------------------------------------------------------------
# export
# ------------------------------------------------------------------

def build_profile(current: dict, *, include_apps: bool = False,
                  include_private_dns: bool = False,
                  name: str = "My WinTune setup") -> dict:
    """Current state -> redacted profile + export report.

    Redaction by construction: only allowlisted fields are
    copied; private/router DNS is dropped unless opted in;
    startup patterns are names only and protected patterns are
    dropped; no SSID, gateway, interface name, username, path
    or computer name can appear because none is ever read.
    """
    settings_in = copy.deepcopy(
        (current or {}).get("settings") or {})
    if not isinstance(settings_in, dict):
        settings_in = {}
    included: list[str] = []
    omitted: list[str] = list((current or {}).get("warnings") or [])
    settings: dict = {}

    net_in = settings_in.get("network")
    net_in = net_in if isinstance(net_in, dict) else {}
    net: dict = {}
    servers = net_in.get("dns_servers")
    if isinstance(servers, list) and servers:
        kept, dropped = [], []
        for server in servers:
            try:
                ip = ipaddress.ip_address(str(server))
            except ValueError:
                dropped.append(str(server))
                continue
            if ip.is_private or ip.is_link_local or \
                    ip.is_loopback or ip.is_reserved:
                (kept if include_private_dns else dropped) \
                    .append(str(server))
            else:
                kept.append(str(server))
        if kept:
            net["dns_servers"] = kept
            included.append(f"DNS servers ({', '.join(kept)})")
        if dropped:
            omitted.append(
                "Private/router DNS "
                f"({', '.join(dropped)}) was left out: it "
                "belongs to this network, not to you, and would "
                "leak a local address. Tick 'include private "
                "DNS' only for a deliberate Pi-hole-style setup.")
    elif servers == "automatic":
        omitted.append("DNS is automatic (from the router), so "
                       "no DNS choice was exported.")
    if net_in.get("network_profile") in ("Private", "Public"):
        net["network_profile"] = net_in["network_profile"]
        included.append(
            f"Network profile ({net['network_profile']})")
    if _is_bool(net_in.get("nic_allow_turn_off")):
        net["nic_allow_turn_off"] = net_in["nic_allow_turn_off"]
        included.append("Adapter power saving ("
                        + ("allowed" if net["nic_allow_turn_off"]
                           else "off") + ")")
    if net:
        settings["network"] = net

    for section, labels in (
            ("power", {"plan": "Power plan",
                       "fast_startup": "Fast Startup"}),
            ("gaming", {"game_mode": "Game Mode",
                        "disable_game_bar_capture":
                        "Game Bar capture"})):
        values = settings_in.get(section)
        values = values if isinstance(values, dict) else {}
        out = {k: values[k] for k in labels if k in values}
        if section == "power" and "plan" in out and \
                out["plan"] not in POWER_PLANS:
            del out["plan"]
        if out:
            settings[section] = out
            included += [labels[k] for k in out]

    startup_in = settings_in.get("startup")
    startup_in = startup_in if isinstance(startup_in, dict) else {}
    startup: dict = {}
    for key, label in (("disable_patterns", "Startup apps to "
                        "keep off"), ("keep_patterns",
                                      "Startup apps to keep")):
        patterns = []
        for pat in startup_in.get(key) or []:
            pat = str(pat).strip()
            if not pat or _PATTERN_BAD_RE.search(pat) \
                    or len(pat) > 80:
                if pat:
                    omitted.append(
                        f"Startup pattern {pat!r} was left out "
                        "(paths do not belong in a profile).")
                continue
            if key == "disable_patterns" and \
                    _protected_disable(pat):
                omitted.append(
                    f"Startup pattern {pat!r} was left out: "
                    "protected entries are never disabled.")
                continue
            if pat not in patterns:
                patterns.append(pat)
        if patterns:
            startup[key] = sorted(patterns)
            included.append(f"{label} ({len(patterns)} pattern(s))")
    overlap = set(startup.get("disable_patterns") or []) & \
        set(startup.get("keep_patterns") or [])
    if overlap:
        startup["disable_patterns"] = [
            p for p in startup["disable_patterns"]
            if p not in overlap]
        omitted.append("Startup patterns in both lists were "
                       "kept in 'keep' only (keep wins).")
    if startup:
        settings["startup"] = startup

    organiser = settings_in.get("organiser")
    organiser = organiser if isinstance(organiser, dict) \
        else default_organiser()
    settings["organiser"] = {
        "targets": [t for t in organiser.get("targets") or []
                    if t in ORGANISER_TARGETS]
                   or list(ORGANISER_TARGETS),
        "layout": ORGANISER_LAYOUT,
        "categories": {
            str(cat): sorted({str(e).lower() for e in exts
                              if _EXTENSION_RE.match(str(e).lower())})
            for cat, exts in
            (organiser.get("categories")
             if isinstance(organiser.get("categories"), dict)
             else {}).items()
            if _CATEGORY_RE.match(str(cat))
            and isinstance(exts, (list, tuple, set))},
        "skip_shortcuts": True,
        "skip_system_files": True,
    }
    settings["organiser"]["categories"] = {
        cat: exts for cat, exts
        in settings["organiser"]["categories"].items() if exts}
    if not settings["organiser"]["categories"]:
        settings["organiser"] = default_organiser()
    included.append("Organiser folder rules")

    prefs_in = settings_in.get("preferences")
    prefs_in = prefs_in if isinstance(prefs_in, dict) else {}
    prefs = {k: prefs_in[k] for k in _SECTION_KEYS["preferences"]
             if k in prefs_in}
    if prefs.get("create_restore_point") is not True:
        prefs.pop("create_restore_point", None)
    if prefs:
        settings["preferences"] = prefs
        included.append("WinTune thresholds/preferences")

    clean_name = re.sub(r"[\x00-\x1f\"<>|]", "", str(name or "")) \
        .strip()[:80] or "My WinTune setup"
    profile = _profile_shell(clean_name, settings)
    apps = [a for a in (current or {}).get("apps") or []
            if _is_strict_winget_id(a)]
    if include_apps and apps:
        profile["apps"] = {"winget_ids": sorted(set(apps))}
        included.append(f"App list ({len(set(apps))} winget IDs, "
                        "optional section)")
    elif include_apps:
        omitted.append("App list was requested but no winget "
                       "IDs were found, so no apps section was "
                       "exported.")
    else:
        omitted.append("App list not included (opt-in only: it "
                       "reveals what you run).")
    check = validate_profile(profile)
    if not check["valid"]:
        raise ProfileError(
            "Export would produce an invalid profile:\n- "
            + "\n- ".join(check["problems"]))
    return {"profile": profile, "included": included,
            "omitted": omitted, "warnings": check["warnings"],
            "sources": list((current or {}).get("sources") or []),
            "message": ("Profile ready. It carries settings "
                        "only -- no files, passwords, Wi-Fi "
                        "names, usernames or paths. " + NOT_A_CLONE)}


def profile_to_text(profile: dict) -> str:
    return json.dumps(profile, indent=2, ensure_ascii=False) + "\n"


def example_profile() -> dict:
    """The documented example (docs/declarative-profile.md)."""
    current = {"settings": {
        "network": {"dns_servers": ["1.1.1.1", "9.9.9.9"],
                    "network_profile": "Private",
                    "nic_allow_turn_off": False},
        "power": {"plan": "balanced", "fast_startup": False},
        "gaming": {"game_mode": True,
                   "disable_game_bar_capture": True},
        "startup": {"disable_patterns": ["*GameLauncher*"],
                    "keep_patterns": ["SecurityHealth*", "OneDrive"]},
        "organiser": default_organiser(),
        "preferences": {"memory_alert_app_mb": 2500,
                        "boot_target_sec": 60,
                        "create_restore_point": True},
    }, "apps": ["Git.Git", "Microsoft.VisualStudioCode"]}
    return build_profile(current, include_apps=True,
                         name="Example WinTune setup")["profile"]


# ------------------------------------------------------------------
# import plan
# ------------------------------------------------------------------

_ITEM_META = [
    # id, section, key(s), title, group, needs_admin, kind
    ("startup.patterns", "startup", None,
     "Startup preferences (apps to keep off / keep)",
     "preferences", False, "preference"),
    ("organiser.rules", "organiser", None,
     "Organiser folder rules", "preferences", False, "preference"),
    ("preferences.thresholds", "preferences", None,
     "WinTune thresholds & probe preferences",
     "preferences", False, "preference"),
    ("gaming.game_mode", "gaming", "game_mode",
     "Game Mode", "system", False, "system"),
    ("gaming.disable_game_bar_capture", "gaming",
     "disable_game_bar_capture", "Game Bar capture",
     "system", False, "system"),
    ("power.plan", "power", "plan", "Power plan",
     "system", False, "system"),
    ("apps.winget_ids", "apps", "winget_ids",
     "Install apps (winget, optional)", "apps", False, "apps"),
    ("network.dns_servers", "network", "dns_servers",
     "DNS servers", "admin", True, "system"),
    ("network.network_profile", "network", "network_profile",
     "Network profile", "admin", True, "system"),
    ("power.fast_startup", "power", "fast_startup",
     "Fast Startup", "admin", True, "system"),
    ("network.nic_allow_turn_off", "network", "nic_allow_turn_off",
     "Adapter power saving", "admin", True, "system"),
]
GROUP_LABELS = {
    "admin": "Needs administrator permission",
    "system": "No administrator permission needed",
    "preferences": "WinTune preferences (saved on this PC)",
    "apps": "Apps (optional, not undoable)",
}
SYSTEM_ITEM_IDS = tuple(i for i, *_rest, kind in
                        [(m[0], m[6]) for m in _ITEM_META]
                        if kind == "system")


def _fmt(value) -> str:
    if value is None:
        return "not measured yet"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) or "(none)"
    if isinstance(value, dict):
        if "disable_patterns" in value or "keep_patterns" in value:
            return ("keep off: "
                    + _fmt(value.get("disable_patterns"))
                    + "; keep: " + _fmt(value.get("keep_patterns")))
        if "categories" in value:
            return (f"{len(value.get('categories') or {})} "
                    "categories into "
                    + ", ".join(value.get("targets") or []))
        return "; ".join(f"{k}={_fmt(v)}"
                         for k, v in sorted(value.items()))
    return str(value)


def _equal(item_id: str, before, after) -> bool:
    if before is None:
        return False
    if item_id == "network.dns_servers" and \
            isinstance(before, list) and isinstance(after, list):
        # Order is priority: reordered DNS is a real change.
        return [str(s).strip().lower() for s in before] == \
            [str(s).strip().lower() for s in after]
    if item_id == "apps.winget_ids":
        return set(after or []) <= set(before or [])
    return before == after


def plan_import(profile: dict, current: dict) -> dict:
    """Preview diff: profile vs this PC. Changes nothing."""
    check = validate_profile(profile)
    if not check["valid"]:
        return {"valid": False, "problems": check["problems"],
                "warnings": check["warnings"], "items": [],
                "groups": [], "message": "Profile refused: "
                + "; ".join(check["problems"])}
    settings = profile.get("settings") or {}
    current_settings = (current or {}).get("settings") or {}
    if not isinstance(current_settings, dict):
        current_settings = {}
    items = []
    for item_id, section, key, title, group, admin, kind in _ITEM_META:
        if kind == "apps":
            after = (profile.get("apps") or {}).get("winget_ids")
            if not after:
                continue
            before = list((current or {}).get("apps") or [])
            missing = [a for a in after if a not in before]
            detail = (f"{len(missing)} of {len(after)} app(s) "
                      "not present yet: "
                      + (", ".join(missing) if missing
                         else "none -- all already installed")
                      + ". " + APPS_NOT_UNDOABLE)
            status = "already" if not missing and before else "change"
            items.append({
                "id": item_id, "title": title, "group": group,
                "group_label": GROUP_LABELS[group],
                "needs_admin": False, "kind": kind,
                "before": before, "after": list(after),
                "before_text": _fmt(before) if before
                else "not checked",
                "after_text": _fmt(after), "detail": detail,
                "status": status, "undoable": False,
                "default_selected": False,
                "warning": APPS_NOT_UNDOABLE})
            continue
        section_values = settings.get(section)
        if not isinstance(section_values, dict) or not section_values:
            continue
        if key is None:
            after = copy.deepcopy(section_values)
            before = copy.deepcopy(
                current_settings.get(section))
            if section == "preferences" and before:
                before = {k: before[k] for k in after
                          if k in before} or None
        else:
            if key not in section_values:
                continue
            after = copy.deepcopy(section_values[key])
            current_section = current_settings.get(section)
            before = copy.deepcopy(
                current_section.get(key)
                if isinstance(current_section, dict) else None)
        status = ("already" if _equal(item_id, before, after)
                  else "unknown" if before is None else "change")
        warning = None
        default = status != "already"
        if item_id == "network.network_profile" \
                and after == "Private":
            warning = ("Private is for a trusted home network "
                       "only -- keep Public on café/airport/"
                       "hotel Wi-Fi. Left unticked on purpose.")
            default = False
        if item_id == "network.nic_allow_turn_off" \
                and after is False:
            warning = ("Wi-Fi may briefly disconnect/reconnect "
                       "as the adapter resets.")
        if item_id == "power.fast_startup":
            warning = ("Fast Startup trades a quicker start for "
                       "a less clean shutdown; changing it "
                       "takes effect at next shutdown.")
        if kind == "preference":
            detail = ("Saved as WinTune preferences on this PC "
                      "(backups/profile/applied-preferences.json) "
                      "for the startup/organiser/threshold "
                      "checks to use. It does not by itself "
                      "disable apps or move files.")
        else:
            detail = f"{_fmt(before)} -> {_fmt(after)}"
        items.append({
            "id": item_id, "title": title, "group": group,
            "group_label": GROUP_LABELS[group],
            "needs_admin": admin, "kind": kind,
            "before": before, "after": after,
            "before_text": _fmt(before), "after_text": _fmt(after),
            "detail": detail, "status": status,
            "undoable": True, "default_selected": default,
            "warning": warning})
    groups = []
    for group in ("preferences", "system", "apps", "admin"):
        members = [i for i in items if i["group"] == group]
        if members:
            groups.append({
                "group": group, "label": GROUP_LABELS[group],
                "needs_admin": group == "admin",
                "item_ids": [i["id"] for i in members],
                "changes": sum(1 for i in members
                               if i["status"] != "already")})
    changes = [i for i in items if i["status"] != "already"]
    return {
        "valid": True, "problems": [], "warnings": check["warnings"],
        "profile_name": profile.get("name"),
        "items": items, "groups": groups,
        "change_count": len(changes),
        "already_count": len(items) - len(changes),
        "requires_admin": any(i["needs_admin"] for i in changes),
        "has_apps": any(i["kind"] == "apps" for i in changes),
        "message": (
            "Preview only -- nothing has changed. "
            + (f"{len(changes)} item(s) would change, "
               f"{len(items) - len(changes)} already match. "
               "Tick what you want, then Apply. A journal is "
               "written first and Undo restores settings and "
               "preferences." if changes else
               "This PC already matches the profile. "
               "Nothing to apply."))
    }


# ------------------------------------------------------------------
# apply / undo (journal-first, partial failure calm)
# ------------------------------------------------------------------

def _journal_path(work: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder = work / JOURNAL_DIR_REL
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"profile-{stamp}.json"
    n = 1
    while path.exists():
        n += 1
        path = folder / f"profile-{stamp}-{n}.json"
    return path


def _save_journal(path: Path, journal: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(journal, indent=2) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def install_apps(ids, *, runner=subprocess.run,
                 which=shutil.which, timeout: int = 1800) -> list[dict]:
    """Per-app winget install, exact IDs, never silent/--all."""
    winget = which("winget") or which("winget.exe")
    results = []
    for app in ids:
        if not winget:
            results.append({
                "id": app, "ok": False, "status": "winget-missing",
                "message": f"{app} was not installed: winget "
                           "was not found on this PC. Install "
                           "\"App Installer\" from the Microsoft "
                           "Store, then preview again."})
            continue
        argv = [winget, "install", "--id", app, "--exact",
                "--accept-source-agreements",
                "--accept-package-agreements"]
        try:
            proc = runner(argv, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=timeout)
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            code = proc.returncode
        except subprocess.TimeoutExpired:
            results.append({
                "id": app, "ok": False, "status": "timeout",
                "message": f"{app} took too long and WinTune "
                           "stopped waiting. Check whether its "
                           "installer is still open."})
            continue
        except OSError as exc:
            results.append({
                "id": app, "ok": False, "status": "failed",
                "message": f"{app} could not be started "
                           f"({exc}). Nothing was installed "
                           "for this app."})
            continue
        low = out.lower()
        if code == 0:
            results.append({"id": app, "ok": True,
                            "status": "installed",
                            "message": f"{app} installed."})
        elif any(h in low for h in ("already installed",
                                    "no available upgrade",
                                    "no applicable upgrade")):
            results.append({"id": app, "ok": True,
                            "status": "already-present",
                            "message": f"{app} was already "
                                       "installed; nothing "
                                       "needed changing."})
        elif any(h in low for h in ("cancelled", "canceled",
                                    "1223")):
            results.append({"id": app, "ok": False,
                            "status": "cancelled",
                            "message": f"{app} was not installed: "
                                       "the Windows permission "
                                       "prompt was declined. "
                                       "That is fine -- install "
                                       "it later if you want it."})
        elif any(h in low for h in ("administrator", "elevation",
                                    "access is denied",
                                    "0x80070005")):
            results.append({"id": app, "ok": False,
                            "status": "needs-admin",
                            "requires_admin": True,
                            "message": f"{app} needs administrator "
                                       "permission to install. "
                                       "Reopen WinTune with "
                                       "permission, then preview "
                                       "again."})
        else:
            results.append({"id": app, "ok": False,
                            "status": "failed",
                            "message": f"{app} did not install. "
                                       "Try its winget command "
                                       "in a terminal to see "
                                       "winget's own wording: "
                                       f"winget install --id {app} "
                                       "--exact"})
    return results


def apply_import(profile: dict, current: dict, selected_ids,
                 work_dir, *, system_executor=None,
                 app_installer=None,
                 acknowledge_apps: bool = False) -> dict:
    """Apply ticked plan items, journal-first.

    ``system_executor(item)`` performs one system item and
    returns {ok, message, journal_path?}; ``app_installer(ids)``
    returns per-app results. Both injectable for tests. A
    failure in one item never rolls back the others silently:
    landed items stay landed and undoable, failed items say
    why -- that is the calm partial-failure contract.
    """
    plan = plan_import(profile, current)
    if not plan["valid"]:
        raise ProfileError(plan["message"])
    selected = list(dict.fromkeys(selected_ids or []))
    by_id = {i["id"]: i for i in plan["items"]}
    unknown = [s for s in selected if s not in by_id]
    if unknown:
        raise ProfileError(
            f"Unknown profile item(s): {', '.join(unknown)}. "
            "Preview again -- nothing was changed.")
    chosen = [by_id[s] for s in selected
              if by_id[s]["status"] != "already"]
    if not chosen:
        return {"ok": True, "results": [], "journal_path": None,
                "message": "Nothing to apply: the ticked items "
                           "already match this PC. Nothing was "
                           "changed."}
    if any(i["kind"] == "apps" for i in chosen) \
            and not acknowledge_apps:
        raise ProfileError(
            APPS_NOT_UNDOABLE + " Tick the acknowledgement, "
            "then apply again. Nothing was changed.")
    work = Path(work_dir)
    prefs_path = work / PREFERENCES_REL
    prefs_before = _read_json(prefs_path)
    if prefs_path.exists() and not isinstance(prefs_before, dict):
        # Corrupt preferences must not be silently overwritten
        # (undo would then delete the file and lose them).
        raise ProfileError(
            "Your saved WinTune preferences file is unreadable "
            f"({prefs_path}). Nothing was changed -- fix or "
            "rename that file, then preview again.")
    journal_path = _journal_path(work)
    journal = {
        "schema_version": SCHEMA_VERSION, "kind": "profile-import",
        "profile_name": profile.get("name"),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "applying",
        "preferences_before": prefs_before,
        "entries": [{
            "id": i["id"], "title": i["title"], "kind": i["kind"],
            "group": i["group"], "before": i["before"],
            "after": i["after"], "status": "planned",
            "undoable": i["undoable"], "message": None,
            "system_journal_path": None,
        } for i in chosen],
    }
    # Journal FIRST, before any mutation.
    _save_journal(journal_path, journal)

    results = []
    prefs_dirty = False
    prefs_now = copy.deepcopy(prefs_before) \
        if isinstance(prefs_before, dict) else {"settings": {}}
    prefs_now.setdefault("settings", {})
    for item, entry in zip(chosen, journal["entries"]):
        result = {"id": item["id"], "title": item["title"],
                  "kind": item["kind"], "group": item["group"],
                  "undoable": item["undoable"]}
        try:
            if item["kind"] == "preference":
                section = item["id"].split(".")[0]
                if section == "preferences":
                    merged = dict(prefs_now["settings"]
                                  .get("preferences") or {})
                    merged.update(item["after"])
                    prefs_now["settings"]["preferences"] = merged
                else:
                    prefs_now["settings"][section] = \
                        copy.deepcopy(item["after"])
                prefs_dirty = True
                result.update(ok=True, status="applied",
                              message=f"{item['title']} saved "
                                      "as WinTune preferences.")
            elif item["kind"] == "apps":
                installer = app_installer or (
                    lambda ids: install_apps(ids))
                missing = [a for a in item["after"]
                           if a not in (item["before"] or [])]
                app_results = installer(missing)
                if not isinstance(app_results, list):
                    app_results = []
                app_results = [r if isinstance(r, dict) else
                               {"ok": False, "status": "failed"}
                               for r in app_results]
                result["app_results"] = app_results
                done = [r for r in app_results if r.get("ok")]
                # Fewer results than apps requested is a failure,
                # not a success: unreported apps did not install.
                complete = len(app_results) >= len(missing) and \
                    len(done) == len(missing)
                result.update(
                    ok=complete,
                    status="applied" if complete else "partial",
                    requires_admin=any(
                        r.get("requires_admin")
                        for r in app_results),
                    message=f"Apps: {len(done)} of "
                            f"{len(missing)} installed or "
                            "already present. " + APPS_NOT_UNDOABLE)
            else:
                if system_executor is None:
                    raise RuntimeError(
                        "system settings need the Windows "
                        "bridge/PowerShell layer, which is not "
                        "available in this session")
                out = system_executor(item) or {}
                result.update(
                    ok=bool(out.get("ok", True)),
                    status="applied" if out.get("ok", True)
                    else "failed",
                    message=out.get("message") or
                    f"{item['title']} applied.",
                    details=out.get("details"),
                    requires_admin=bool(out.get("requires_admin")),
                    system_journal_path=out.get("journal_path"))
        except Exception as exc:  # calm partial failure
            result.update(
                ok=False, status="failed",
                message=f"{item['title']} was not applied: {exc} "
                        "The other ticked items were not "
                        "affected, and anything that landed is "
                        "in the journal with Undo.")
        entry["status"] = result["status"]
        entry["message"] = result["message"]
        entry["system_journal_path"] = \
            result.get("system_journal_path")
        if result.get("app_results"):
            entry["app_results"] = result["app_results"]
        results.append(result)
        if prefs_dirty:
            prefs_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = prefs_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(prefs_now, indent=2) + "\n",
                           encoding="utf-8")
            tmp.replace(prefs_path)
            prefs_dirty = False
        _save_journal(journal_path, journal)
    done = [r for r in results if r["ok"]]
    journal["status"] = ("applied" if len(done) == len(results)
                         else "partial")
    journal["finished_at"] = datetime.now(timezone.utc).isoformat()
    _save_journal(journal_path, journal)
    lines = [f"Profile import: {len(done)} of {len(results)} "
             "item(s) done."]
    lines += [f"Done: {r['title']}." for r in done]
    lines += [f"Not done: {r['title']} -- {r['message']}"
              for r in results if not r["ok"]]
    if any(r["kind"] == "apps" for r in results):
        lines.append(APPS_NOT_UNDOABLE)
    lines.append("Undo restores the settings and preferences "
                 "from the journal written before applying.")
    return {"ok": len(done) == len(results), "results": results,
            "journal_path": str(journal_path),
            "undo_kind": "profile",
            "requires_admin": any(r.get("requires_admin")
                                  for r in results),
            "summary_lines": lines, "message": " ".join(lines)}


def undo_import(journal_path, work_dir, *,
                system_undo=None) -> dict:
    """Undo a profile import from its journal, reverse order."""
    work = Path(work_dir)
    path = Path(journal_path)
    # Only journals under this WinTune folder's backups/profile.
    try:
        resolved = path.resolve()
        allowed = (work / JOURNAL_DIR_REL).resolve()
        if allowed not in resolved.parents:
            raise ProfileError(
                "That journal is outside this WinTune folder's "
                "backups/profile -- nothing was changed.")
    except ProfileError:
        raise
    except OSError as exc:
        raise ProfileError(f"Journal could not be read: {exc}")
    journal = _read_json(path)
    if not isinstance(journal, dict) or \
            journal.get("kind") != "profile-import":
        raise ProfileError(
            "That is not a WinTune profile journal -- nothing "
            "was changed.")
    if journal.get("status") == "undone":
        return {"ok": True, "results": [],
                "message": "That profile import was already "
                           "undone. Nothing was changed."}
    if not isinstance(journal.get("entries"), list):
        raise ProfileError(
            "That profile journal is damaged (no entries) -- "
            "nothing was changed.")
    results = []
    prefs_restored = False
    for entry in reversed(journal["entries"]):
        if not isinstance(entry, dict) or \
                entry.get("status") not in ("applied", "partial"):
            continue
        result = {"id": entry["id"], "title": entry["title"],
                  "kind": entry["kind"]}
        if entry["kind"] == "apps":
            result.update(
                ok=False, status="not-undoable",
                message="Apps installed by winget are not "
                        "uninstalled by Undo. Remove any you do "
                        "not want in Windows Settings > Apps.")
        elif entry["kind"] == "preference":
            if not prefs_restored:
                prefs_path = work / PREFERENCES_REL
                before = journal.get("preferences_before")
                if before is None:
                    try:
                        prefs_path.unlink()
                    except OSError:
                        pass
                else:
                    prefs_path.parent.mkdir(parents=True,
                                            exist_ok=True)
                    tmp = prefs_path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(before, indent=2)
                                   + "\n", encoding="utf-8")
                    tmp.replace(prefs_path)
                prefs_restored = True
            result.update(ok=True, status="undone",
                          message=f"{entry['title']} restored "
                                  "to the previous preferences.")
        else:
            try:
                if system_undo is None:
                    raise RuntimeError(
                        "system settings need the Windows "
                        "bridge/PowerShell layer, which is not "
                        "available in this session")
                out = system_undo(entry) or {}
                result.update(
                    ok=bool(out.get("ok", True)),
                    status="undone" if out.get("ok", True)
                    else "failed",
                    message=out.get("message") or
                    f"{entry['title']} restored.",
                    requires_admin=bool(out.get("requires_admin")))
            except Exception as exc:
                result.update(
                    ok=False, status="failed",
                    message=f"{entry['title']} was not undone: "
                            f"{exc} The journal is kept, so you "
                            "can retry Undo.")
        results.append(result)
        if result["ok"]:
            entry["status"] = "undone"
    journal["status"] = ("undone" if all(r["ok"] for r in results)
                         else "partial-undo")
    _save_journal(path, journal)
    done = [r for r in results if r["ok"]]
    lines = [f"Profile undo: {len(done)} of {len(results)} "
             "item(s) undone."]
    lines += [r["message"] for r in results if not r["ok"]]
    return {"ok": all(r["ok"] for r in results),
            "results": results,
            "journal_path": str(path),
            "requires_admin": any(r.get("requires_admin")
                                  for r in results),
            "summary_lines": lines, "message": " ".join(lines)}


def format_plan(plan: dict) -> str:
    lines = [plan.get("message") or ""]
    for group in plan.get("groups") or []:
        lines.append(f"\n{group['label']}:")
        for item in plan["items"]:
            if item["group"] != group["group"]:
                continue
            mark = {"already": "=", "change": "~",
                    "unknown": "?"}[item["status"]]
            lines.append(f"  {mark} [{item['id']}] {item['title']}: "
                         f"{item['before_text']} -> "
                         f"{item['after_text']}"
                         + (" (already matches)"
                            if item["status"] == "already" else "")
                         + ("" if item["default_selected"]
                            or item["status"] == "already"
                            else " (unticked by default)"))
            if item.get("warning"):
                lines.append(f"      {item['warning']}")
    for warning in plan.get("warnings") or []:
        lines.append(f"Warning: {warning}")
    return "\n".join(lines)
