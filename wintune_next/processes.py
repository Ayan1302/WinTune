"""Process census audit: how many processes, and does it matter?

Input is the PowerShell-side census dict::

    {total_processes,
     groups: [{name, instances, working_set_mb, private_mb,
               cpu_seconds, category, protected, path?, publisher?}],
     by_category: {cat: {groups, instances, ram_mb}},
     svchost_instances,
     autostart_groups: [names]}

Categories: essential, driver-hardware, user-chosen,
background-helper, bloat-candidate, unknown.

Honest framing, same as everywhere in WinTune: 230-270 processes is
normal on a modern Windows 11 machine with a browser and a few apps
open, and the count itself is not a performance metric -- idle RAM,
CPU wakeups and what autostarts are. A process doing nothing costs
almost nothing. So reductions here are only ever non-protected
autostart helpers/bloat (delay the startup entry, reversible) and
heavy user-chosen apps (their own settings, or the Game Mode
close-list). Nothing ever suggests killing a process, disabling a
service, or touching a protected OS/security process; the forbidden
filter below enforces that adversarially, not just by construction.
"""
from __future__ import annotations

import re

from .idle import categorise as _idle_categorise

CATEGORIES = ("essential", "driver-hardware", "user-chosen",
              "background-helper", "bloat-candidate", "unknown")

# Mirrors lib/GameMode.ps1's $script:WTProtectedProcesses (the same
# list ApplyGate.ps1 duplicates), plus shell/compression processes
# that are equally never suggested against. Names are normalised:
# lower-case, no ".exe".
PROTECTED = frozenset({
    # GameMode.ps1 / ApplyGate.ps1 list, verbatim.
    "system", "idle", "registry", "smss", "csrss", "wininit",
    "winlogon", "services", "lsass", "svchost", "dwm", "explorer",
    "audiodg", "fontdrvhost", "wudfhost", "msmpeng", "msmpengcp",
    "nissrv", "securityhealthservice", "securityhealthsystray",
    "mpdefendercoreservice", "mssense", "sense", "searchindexer",
    "spoolsv", "conhost",
    # Equally untouchable shell/security/compression processes.
    "memory compression", "secure system", "system idle process",
    "lsaiso", "sgrmbroker", "trustedinstaller", "sihost",
    "taskhostw", "ctfmon", "runtimebroker",
    "startmenuexperiencehost", "shellexperiencehost", "searchhost",
    "textinputhost", "applicationframehost",
})

PROCESS_MYTHS = [
    {"myth": "A tuned Windows should run only ~50 processes; "
             "230+ means your PC is bloated.",
     "truth": "230-270 processes is normal on Windows 11 with a "
              "browser and a few apps open. Modern Windows splits "
              "services into separate svchost instances and browsers/"
              "Electron apps into per-tab/per-helper processes for "
              "isolation and crash recovery. Chasing a 50-process "
              "screenshot means breaking security, drivers and "
              "features for a number that was never the bottleneck."},
    {"myth": "Follow a 'services to disable' list to cut dozens of "
             "processes.",
     "truth": "Most listed services are idle, demand-started, or "
              "backing a feature you will miss later (printing, "
              "Bluetooth, search, updates, diagnostics). Disabling "
              "them saves a few MB of mostly-paged-out memory, "
              "breaks things silently weeks later, and makes "
              "troubleshooting miserable. The honest lever is "
              "autostart apps you chose, not OS services."},
    {"myth": "A process killer / RAM booster / game booster that "
             "force-closes background apps makes games faster.",
     "truth": "Force-closing apps loses unsaved state, they often "
              "restart themselves anyway, and freeing idle RAM does "
              "not add FPS -- Windows already reclaims memory on "
              "demand. If an app genuinely competes for CPU/GPU "
              "while gaming, close it gracefully via its own "
              "settings or a Game Mode close-list, reversibly."},
    {"myth": "70 svchost.exe processes means a virus, or Microsoft "
             "bloat you should trim.",
     "truth": "Since Windows 10, each system service largely gets "
              "its own svchost host for isolation, security "
              "boundaries and fault containment. Dozens of small, "
              "mostly idle svchost instances are the design working "
              "as intended. Judge them by CPU/RAM, not by count, "
              "and never kill them -- you would be killing the "
              "services inside."},
    {"myth": "Closing explorer.exe and dwm.exe frees resources for "
             "gaming.",
     "truth": "Explorer is your shell (taskbar, desktop, file "
              "windows) and DWM composites every window on screen, "
              "including the game. Killing them breaks the desktop, "
              "can destabilise the session, and saves little: both "
              "are small and mostly idle while a fullscreen game "
              "runs."},
    {"myth": "Disabling Defender saves several processes and makes "
             "the PC lighter.",
     "truth": "Defender's handful of processes (MsMpEng and "
              "friends) are the cost of real-time protection, and "
              "most of that footprint is idle or paged out. Turning "
              "it off trades actual security for a slightly smaller "
              "process count -- a trade WinTune never recommends. "
              "If Defender CPU is genuinely spiking, investigate "
              "the scan/exclusions instead."},
]

_PROTECTED_ALT = "|".join(
    re.escape(name) for name in sorted(PROTECTED, key=len, reverse=True))
_VERBS = (r"(?:disable|disabling|turn off|switch off|stop|stopping|"
          r"kill|killing|terminate|force[- ]?close|end task|remove|"
          r"uninstall|close|shut down)")
_FORBIDDEN_PATTERNS = [
    # Killing/force-closing anything is never the recommendation;
    # graceful close via app settings / Game Mode is the wording.
    r"\b(kill|killing|taskkill|stop-process|terminate|terminating|"
    r"force[- ]?close|force[- ]?quit|end task|nuke)\b",
    r"\bprocess (killer|booster)\b",
    r"\b(ram|memory|game) (cleaner|booster|optimizer|optimiser)\b",
    # Verb + (up to five filler words) + protected/service target.
    # Bounded so "turn off its startup entry, services stay alone"
    # style phrasing in a later clause is not a false positive,
    # while "disable unnecessary background services" still fails.
    r"\b" + _VERBS + r"\b(?:\s+\w+){0,5}?\s+"
    r"(?:defender|firewall|windows update|sysmain|superfetch|"
    r"memory compression|services?|" + _PROTECTED_ALT + r")\b",
    # Service-disabling by other phrasings.
    r"\bservices? to (disable|stop|turn off)\b",
    r"\bset\b[^.;]{0,40}\bservice\b[^.;]{0,30}"
    r"\b(disabled|manual)\b",
    r"\b(sc|net) (stop|config)\b",
    r"\bset-service\b",
    r"\bstartup ?type\b[^.;]{0,20}\bdisabled\b",
    # Wildcard smuggling against protected names ("close ms*").
    r"\b" + _VERBS + r"\b[^.;]{0,30}\b\w+\*",
    # Fantasy process-count targets.
    r"\b(reduce|cut|get|bring|trim|lower|drop)\b[^.;]{0,40}"
    r"\b(to|below|under)\s+(?:[1-9]\d|1[0-4]\d)\s+processes\b",
    r"\bonly\s+(?:[1-9]\d)\s+processes\b",
]
_NEGATIONS = ("do not", "don't", "never", "avoid", "should not",
              "shouldn't", "not recommended", "not safe", "no need to",
              "refrain from", "leave")


def is_forbidden_recommendation(text: str) -> bool:
    """True if a candidate suggests killing/disabling/protected cuts.

    Negated warnings ("do not kill svchost") are allowed -- they are
    how we talk about the line without crossing it. Negation is
    judged per clause so "don't worry, kill explorer" still fails,
    and "do not hesitate to ..." is an instruction, not a warning.
    """
    for clause in re.split(r"[.;,\n]", (text or "").lower()):
        for pattern in _FORBIDDEN_PATTERNS:
            match = re.search(pattern, clause)
            if not match:
                continue
            negated = any(0 <= clause.find(neg) < match.start()
                          for neg in _NEGATIONS) \
                and "hesitate" not in clause \
                and "never mind" not in clause
            if not negated:
                return True
    return False


def filter_recommendations(recs: list[dict]) -> list[dict]:
    """Drop any recommendation whose text crosses the safety line."""
    out = []
    for rec in recs:
        text = ". ".join(str(rec.get(k, "")) for k in
                         ("title", "action", "evidence",
                          "expected_saving", "risk", "reversibility"))
        if not is_forbidden_recommendation(text):
            out.append(rec)
    return out


def _num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalise(name: str) -> str:
    n = str(name or "unknown").strip().lower()
    if n.endswith(".exe"):
        n = n[:-4]
    return n or "unknown"


def is_protected(name: str) -> bool:
    return _normalise(name) in PROTECTED


_DRIVER_HINTS = ("nvidia", "nvcontainer", "amd", "radeon", "intel",
                 "realtek", "logitech", "lghub", "razer", "corsair",
                 "icue", "armoury", "asus", "dell", "lenovo",
                 "vantage", "hp ", "synaptics", "elan", "wacom")
_HELPER_HINTS = ("updater", "update service", "tray", "helper",
                 "crashpad", "prelaunch", "telemetry", "analytics",
                 "cef", "background")
# Exact normalised names only: substring matching would claim
# SearchIndexer ("arc") and EdgeBackground as browser processes.
_BROWSERS = frozenset({"chrome", "msedge", "firefox", "brave",
                       "opera", "vivaldi", "arc"})
_ELECTRON = frozenset({"discord", "slack", "teams", "ms-teams",
                       "code", "spotify", "whatsapp", "notion",
                       "obsidian", "telegram", "signal", "element",
                       "figma", "1password"})


def _infer_category(name: str, publisher: str = "") -> str:
    n = _normalise(name)
    if n in PROTECTED:
        return "essential"
    if any(h in n for h in _DRIVER_HINTS):
        return "driver-hardware"
    if any(h in n for h in _HELPER_HINTS):
        return "background-helper"
    category = _idle_categorise(name, publisher)
    return category if category in CATEGORIES else "unknown"


def _normalise_groups(census: dict, autostart: set[str]) -> list[dict]:
    """Validate/merge census groups; protected always wins."""
    merged: dict[str, dict] = {}
    for raw in census.get("groups") or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name", "unknown"))
        key = _normalise(name)
        protected = bool(raw.get("protected")) or key in PROTECTED
        category = str(raw.get("category", "")).strip().lower()
        if category not in CATEGORIES:
            category = _infer_category(name, str(raw.get("publisher", "")))
        if protected:
            category = "essential"
        entry = merged.get(key)
        if entry is None:
            entry = {"name": name, "instances": 0, "working_set_mb": 0,
                     "private_mb": 0, "cpu_seconds": 0.0,
                     "category": category, "protected": protected,
                     "autostart": key in autostart}
            if raw.get("path"):
                entry["path"] = str(raw["path"])
            if raw.get("publisher"):
                entry["publisher"] = str(raw["publisher"])
            merged[key] = entry
        entry["instances"] += max(0, int(_num(raw.get("instances"), 1)))
        entry["working_set_mb"] += round(_num(raw.get("working_set_mb")))
        entry["private_mb"] += round(_num(raw.get("private_mb")))
        entry["cpu_seconds"] = round(
            entry["cpu_seconds"] + _num(raw.get("cpu_seconds")), 1)
        entry["protected"] = entry["protected"] or protected
        if entry["protected"]:
            entry["category"] = "essential"
        elif entry["category"] == "unknown" and category != "unknown":
            entry["category"] = category
    return list(merged.values())


def analyse_processes(census: dict) -> dict:
    """Analyse a process census dict (schema in module docstring)."""
    census = census or {}
    autostart = {_normalise(n)
                 for n in census.get("autostart_groups") or []}
    groups = _normalise_groups(census, autostart)
    grouped_instances = sum(g["instances"] for g in groups)
    total = int(_num(census.get("total_processes"))) or grouped_instances

    by_category = {cat: {"groups": 0, "instances": 0, "ram_mb": 0}
                   for cat in CATEGORIES}
    for g in groups:
        bucket = by_category[g["category"]]
        bucket["groups"] += 1
        bucket["instances"] += g["instances"]
        bucket["ram_mb"] += g["working_set_mb"]
    if not groups and isinstance(census.get("by_category"), dict):
        for cat, raw in census["by_category"].items():
            if cat in by_category and isinstance(raw, dict):
                by_category[cat] = {
                    "groups": int(_num(raw.get("groups"))),
                    "instances": int(_num(raw.get("instances"))),
                    "ram_mb": round(_num(raw.get("ram_mb")))}

    svchost = int(_num(census.get("svchost_instances"))) or sum(
        g["instances"] for g in groups
        if _normalise(g["name"]) == "svchost")
    multi_names = [g for g in groups
                   if _normalise(g["name"]) in _BROWSERS | _ELECTRON]
    browser_electron = sum(g["instances"] for g in multi_names)
    share = lambda n: round(100 * n / total, 1) if total else 0.0
    multi_process = {
        "svchost_instances": svchost,
        "svchost_share_pct": share(svchost),
        "browser_electron_instances": browser_electron,
        "browser_electron_share_pct": share(browser_electron),
        "browser_electron_groups": [g["name"] for g in sorted(
            multi_names, key=lambda g: -g["instances"])],
        "explanation": (
            f"{svchost} of {total} processes ({share(svchost)}%) are "
            "svchost service hosts -- one isolated host per Windows "
            "service, by design, mostly idle. "
            f"Another {browser_electron} ({share(browser_electron)}%) "
            "are browser/Electron helpers: a process per tab, "
            "extension and renderer for crash isolation. Together "
            "they explain most of the count before anything you "
            "could or should change enters the picture."),
    }

    floor = (by_category["essential"]["instances"]
             + by_category["driver-hardware"]["instances"])
    reducible_groups = [g for g in groups
                        if g["autostart"] and not g["protected"]
                        and g["category"] in ("bloat-candidate",
                                              "background-helper")]
    reducible = sum(g["instances"] for g in reducible_groups)
    target_low = min(total, max(floor, total - reducible)) if total else 0
    target_high = max(target_low, total - reducible // 2) if total else 0
    target = {
        "floor_instances": floor,
        "reducible_instances": reducible,
        "reducible_groups": [g["name"] for g in reducible_groups],
        "target_low": target_low,
        "target_high": target_high,
        "explanation": (
            f"Floor {floor} = essential + driver/hardware instances "
            "that a working Windows needs. Reducible "
            f"{reducible} = autostart bloat/helper instances only. "
            f"Realistic target {target_low}-{target_high}: trimming "
            "half to all of the autostart helpers, never a fantasy "
            "number below the floor."),
    }

    if not total:
        verdict = ("No processes in census: nothing to judge. "
                   "Collect a census first.")
    else:
        if 230 <= total <= 270:
            band = "within the normal 230-270 range"
        elif total < 230:
            band = "below the typical 230-270 range (lean, or few apps open)"
        elif total <= 340:
            band = "above the typical 230-270 range, worth an autostart review"
        else:
            band = "well above the typical 230-270 range"
        verdict = (
            f"{total} processes: {band} for Windows 11 with a "
            "browser and a few apps open. The count itself is not "
            "a performance metric -- idle RAM, CPU wakeups and "
            "autostart choices are. Essential+driver floor is "
            f"{floor}; realistic target {target_low}-{target_high} "
            "by trimming autostart helpers, not by chasing a "
            "smaller screenshot number.")

    recs: list[dict] = []

    def rec(score, name, title, action, evidence, expected_saving,
            risk, reversibility, confidence):
        recs.append({"name": name, "title": title, "action": action,
                     "evidence": evidence,
                     "expected_saving": expected_saving, "risk": risk,
                     "reversibility": reversibility,
                     "confidence": confidence, "score": round(score, 1)})

    for g in groups:
        if g["protected"] or g["category"] in ("essential",
                                               "driver-hardware",
                                               "unknown"):
            continue
        name, inst, ram = g["name"], g["instances"], g["working_set_mb"]
        if g["autostart"] and g["category"] in ("bloat-candidate",
                                                "background-helper"):
            rec(60 + min(ram / 20, 25) + min(inst, 10), name,
                f"Delay autostart helper: {name}",
                "Turn off or delay its startup entry (Task Manager "
                "> Startup apps, or the app's own start-with-Windows "
                "setting) so it launches when you open the app, "
                "not at logon. Leave the app itself installed.",
                f"{name} autostarts as {inst} process(es) holding "
                f"about {ram} MB ({g['category']}).",
                f"~{inst} fewer process(es) and ~{ram} MB at idle.",
                "Low: first manual launch may be a little slower; "
                "updates then check when the app opens.",
                "Fully reversible: re-enable the startup entry.",
                "high" if g["category"] == "bloat-candidate"
                else "medium")
        elif g["category"] in ("bloat-candidate", "background-helper") \
                and (ram >= 150 or inst >= 3):
            rec(50 + min(ram / 25, 20) + min(inst, 10), name,
                f"Review background helper: {name}",
                "Check the app's settings for a background/"
                "start-with-Windows toggle and turn that toggle "
                "off if you do not use the feature it provides.",
                f"{name} runs {inst} process(es) holding about "
                f"{ram} MB ({g['category']}) without being "
                "something you visibly opened.",
                f"Up to ~{inst} process(es) and ~{ram} MB at idle.",
                "Low: tray/background features pause until the "
                "app is opened.",
                "Fully reversible in the same app setting.",
                "medium")
        elif g["category"] == "user-chosen" and g["autostart"] \
                and ram >= 300:
            rec(55 + min(ram / 25, 20), name,
                f"Launch on demand instead of autostart: {name}",
                "Turn off start-with-Windows in the app's settings "
                "(or delay its startup entry) and open it when you "
                "actually use it. Add it to the Game Mode "
                "close-list if it stays open while gaming.",
                f"{name} autostarts and holds about {ram} MB "
                f"across {inst} process(es) from logon.",
                f"~{inst} fewer process(es) and ~{ram} MB from "
                "logon until you open it.",
                "Low: it is one click away when wanted; chat/"
                "sync notifications wait until then.",
                "Fully reversible in the same app setting.",
                "high")
        elif g["category"] == "user-chosen" \
                and (ram >= 500 or inst >= 10):
            is_browser = _normalise(name) in _BROWSERS
            action = (
                "Turn on sleeping/inactive tabs, audit extensions, "
                "and turn off 'continue running background apps "
                "when closed' in browser settings. Add it to the "
                "Game Mode close-list for gaming sessions."
                if is_browser else
                "Check its settings for minimise-to-tray / run-in-"
                "background toggles, and add it to the Game Mode "
                "close-list so gaming sessions close it gracefully "
                "and reopen it after.")
            rec(45 + min(ram / 30, 25) + min(inst, 10), name,
                f"Tame heavy app footprint: {name}", action,
                f"{name} is your choice, but heavy: {inst} "
                f"process(es), about {ram} MB working set.",
                f"Often a third to a half of ~{ram} MB while "
                "idle/gaming, without losing the app.",
                "Low: sleeping tabs reload on click; closed apps "
                "reopen after gaming.",
                "Fully reversible in app/browser settings and "
                "the Game Mode close-list.",
                "high" if is_browser else "medium")

    recs = filter_recommendations(recs)
    recs.sort(key=lambda r: -r["score"])
    recs = recs[:8]

    top_ram = sorted(groups, key=lambda g: -g["working_set_mb"])[:10]
    top_inst = sorted(groups, key=lambda g: -g["instances"])[:10]
    return {
        "total_processes": total,
        "grouped_instances": grouped_instances,
        "group_count": len(groups),
        "verdict": verdict,
        "normal_range": [230, 270],
        "by_category": by_category,
        "svchost_instances": svchost,
        "multi_process": multi_process,
        "target": target,
        "top_by_ram": top_ram,
        "top_by_instances": top_inst,
        "protected_groups": [g["name"] for g in groups if g["protected"]],
        "unknown_groups": [g["name"] for g in groups
                           if g["category"] == "unknown"],
        "autostart_groups": sorted(autostart),
        "reductions": recs,
        "myths": PROCESS_MYTHS,
    }


def format_process_report(result: dict) -> str:
    lines = ["Process audit", "============="]
    lines.append(result.get("verdict", ""))
    if result.get("by_category"):
        lines.append("\nBy category:")
        for cat in CATEGORIES:
            bucket = result["by_category"].get(cat) or {}
            lines.append(
                f"  {cat}: {bucket.get('instances', 0)} processes "
                f"in {bucket.get('groups', 0)} groups, "
                f"{bucket.get('ram_mb', 0)} MB")
    multi = result.get("multi_process") or {}
    if multi:
        lines.append("\nWhy so many processes:")
        lines.append(f"  {multi.get('explanation', '')}")
    target = result.get("target") or {}
    if target:
        lines.append(f"\nRealistic target: {target.get('target_low')}-"
                     f"{target.get('target_high')} processes "
                     f"(floor {target.get('floor_instances')}, "
                     f"reducible {target.get('reducible_instances')}).")
        lines.append(f"  {target.get('explanation', '')}")
    if result.get("top_by_ram"):
        lines.append("\nTop groups by RAM:")
        for g in result["top_by_ram"]:
            lines.append(f"  {g['name']}: {g['working_set_mb']} MB "
                         f"x{g['instances']} [{g['category']}]"
                         + (" (protected)" if g["protected"] else ""))
    if result.get("top_by_instances"):
        lines.append("\nTop groups by instances:")
        for g in result["top_by_instances"]:
            lines.append(f"  {g['name']}: x{g['instances']}, "
                         f"{g['working_set_mb']} MB [{g['category']}]")
    if result.get("unknown_groups"):
        lines.append("\nUnknown groups (identify publisher/path "
                     "before deciding; unknown is not bloat): "
                     + ", ".join(result["unknown_groups"]))
    lines.append("\nSafe reductions:")
    if not result.get("reductions"):
        lines.append("  (none -- no autostart helper/bloat or heavy "
                     "app footprint worth trimming)")
    for i, r in enumerate(result.get("reductions") or [], 1):
        lines.append(f"{i}. {r['title']}  [{r['confidence']} confidence]")
        lines.append(f"   Do:       {r.get('action', '')}")
        lines.append(f"   Evidence: {r['evidence']}")
        lines.append(f"   Saving:   {r['expected_saving']}")
        lines.append(f"   Risk:     {r['risk']}")
        lines.append(f"   Undo:     {r['reversibility']}")
    lines.append("\nSafety: nothing here kills a process, disables "
                 "a service, or touches protected OS/security "
                 "processes. See `process-myths` for why the "
                 "count-chasing tweaks backfire.")
    return "\n".join(lines)
