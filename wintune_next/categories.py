"""Shared process categorisation for every WinTune analyser.

One source of truth so memory, idle and process-census reports can
never disagree about the same process (v1.1.3: Brave was "unknown"
to the memory audit while the census correctly called it
user-chosen, and got an "identify heavy unknown" recommendation).

Categories: essential (OS/security -- never suggested against),
driver-hardware, user-chosen (apps you installed/opened),
background-helper (updaters/tray/helpers), bloat-candidate
(optimizers/cleaners/telemetry), unknown (investigate, don't guess).
"""
from __future__ import annotations

import fnmatch
import re

CATEGORIES = ("essential", "driver-hardware", "user-chosen",
              "background-helper", "bloat-candidate", "unknown")

# Never suggested against, by exact normalised name. Mirrors the
# PowerShell protected lists (GameMode/ApplyGate) plus shell and
# compression processes that are equally untouchable.
PROTECTED = frozenset({
    "system", "idle", "registry", "smss", "csrss", "wininit",
    "winlogon", "services", "lsass", "svchost", "dwm", "explorer",
    "audiodg", "fontdrvhost", "wudfhost", "msmpeng", "msmpengcp",
    "nissrv", "securityhealthservice", "securityhealthsystray",
    "mpdefendercoreservice", "mssense", "sense", "searchindexer",
    "spoolsv", "conhost", "memory compression", "secure system",
    "system idle process", "lsaiso", "sgrmbroker",
    "trustedinstaller", "sihost", "taskhostw", "ctfmon",
    "runtimebroker", "startmenuexperiencehost",
    "shellexperiencehost", "searchhost", "textinputhost",
    "applicationframehost",
})

ESSENTIAL_PATTERNS = [
    "*defender*", "*msmpeng*", "*securityhealth*", "*lsass*",
    "*csrss*", "*winlogon*", "*dwm*", "*explorer*", "*svchost*",
    "*searchindexer*", "*trustedinstaller*", "*wuauserv*",
    "*memory compression*", "*fontdrvhost*", "*sihost*",
    "*taskhostw*", "*ctfmon*", "*audiodg*", "*runtimebroker*",
]

DRIVER_HINTS = (
    "nvidia", "nvcontainer", "amd", "radeon", "intel", "realtek",
    "logitech", "lghub", "razer", "corsair", "icue", "armoury",
    "asus", "dell", "lenovo", "vantage", "synaptics", "elan",
    "wacom",
)
DRIVER_PUBLISHERS = ("nvidia", "advanced micro devices", "intel",
                     "realtek", "logitech", "razer", "corsair")

# Exact normalised names: substring matching would claim
# SearchIndexer ("arc") and EdgeBackground as browser processes.
BROWSERS = frozenset({"chrome", "msedge", "firefox", "brave",
                      "opera", "vivaldi", "arc"})
ELECTRON_APPS = frozenset({
    "discord", "slack", "teams", "ms-teams", "code", "spotify",
    "whatsapp", "notion", "obsidian", "telegram", "signal",
    "element", "figma", "1password",
})
USER_CHOSEN_HINTS = [
    "*discord*", "*spotify*", "*steam*", "*riot*", "*valorant*",
    "*whatsapp*", "*onedrive*", "*chrome*", "*firefox*", "*brave*",
    "*edge*", "*wallpaper*", "*medal*", "*powershell*", "*pwsh*",
    "*windowsterminal*", "*claude*", "*code*", "*obs64*", "*obs32*",
]
HELPER_HINTS = ("updater", "update service", "tray", "helper",
                "crashpad", "prelaunch", "cef", "background")
BLOAT_PATTERNS = [
    "*optimizer*", "*optimiser*", "*cleaner*", "*boost*",
    "*telemetry*", "*analytics*", "*adobe*genuine*",
    "*officeclicktorun*",
]


def normalise_name(name: str) -> str:
    n = str(name or "unknown").strip().lower()
    if n.endswith(".exe"):
        n = n[:-4]
    return n or "unknown"


def compact_name(name: str) -> str:
    """Name with separators removed, for startup/process matching
    ("Wallpaper Engine" vs "wallpaper64" style variants still need
    aliases, but "Discord.exe" vs "Discord" must always match)."""
    return re.sub(r"[^a-z0-9]+", "", normalise_name(name))


def is_protected(name: str) -> bool:
    return normalise_name(name) in PROTECTED


def _matches(name: str, patterns: list[str]) -> bool:
    n = name.lower()
    return any(fnmatch.fnmatch(n, p) for p in patterns)


def categorise(name: str, publisher: str = "",
               supplied: str = "") -> str:
    """Category for a process name (+ optional publisher / the
    category a collector already assigned). Protected always wins;
    a valid supplied category is honoured when inference would
    otherwise say "unknown", so collectors with path/publisher
    knowledge are not second-guessed into noise."""
    n = normalise_name(name)
    pub = str(publisher or "").strip().lower()
    if n in PROTECTED or _matches(n, ESSENTIAL_PATTERNS):
        return "essential"
    if any(h in n for h in DRIVER_HINTS) or \
            any(pub.startswith(p) for p in DRIVER_PUBLISHERS):
        return "driver-hardware"
    if _matches(n, BLOAT_PATTERNS):
        return "bloat-candidate"
    if any(h in n for h in HELPER_HINTS):
        return "background-helper"
    if n in BROWSERS or n in ELECTRON_APPS or \
            _matches(n, USER_CHOSEN_HINTS):
        return "user-chosen"
    if pub.startswith("microsoft"):
        return "essential"   # OS component we don't recognise by name
    supplied = str(supplied or "").strip().lower()
    if supplied in CATEGORIES and supplied != "unknown":
        return supplied
    return "unknown"
