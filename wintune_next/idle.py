"""Idle footprint audit: what runs when you do nothing, and why.

Linux minimalism translated honestly: categorise every idle process as
essential (OS/security -- never suggested for removal), user-chosen
(apps you installed and presumably want), bloat-candidate (updaters,
tray helpers, prelaunchers that earn nothing at idle), or unknown
(investigate, don't guess). Recommendations respect the same safety
filters as everywhere else: Defender/services/Update are essential,
full stop; bloat advice is "delay/disable startup entry via config,
reversible", never "uninstall it" or "kill the service".
"""
from __future__ import annotations

import fnmatch
from dataclasses import dataclass

ESSENTIAL = [
    "*defender*", "*msmpeng*", "*securityhealth*", "*lsass*", "*csrss*",
    "*winlogon*", "*dwm*", "*explorer*", "*svchost*", "*services*",
    "*searchindexer*", "*trustedinstaller*", "*wuauserv*",
    "*memory compression*", "*system*", "*registry*", "*fontdrvhost*",
    "*sihost*", "*taskhostw*", "*ctfmon*", "*audiodg*",
]
BLOAT_CANDIDATES = [
    "*updater*", "*update service*", "*tray*", "*helper*",
    "*prelaunch*", "*boost*", "*optimizer*", "*cleaner*",
    "*telemetry*", "*analytics*", "*crashpad*", "*cef*",
    "*adobe*genuine*", "*officeclicktorun*", "*edge*background*",
]
# Known user-chosen categories: recognised, respected, only sized.
USER_CHOSEN_HINTS = [
    "*discord*", "*spotify*", "*steam*", "*riot*", "*whatsapp*",
    "*onedrive*", "*code*", "*chrome*", "*firefox*", "*edge*",
    "*wallpaper*", "*lghub*", "*vantage*", "*claude*",
]


def _matches(name: str, patterns: list[str]) -> bool:
    n = name.lower()
    return any(fnmatch.fnmatch(n, p) for p in patterns)


def categorise(name: str, publisher: str = "") -> str:
    if _matches(name, ESSENTIAL):
        return "essential"
    if _matches(name, BLOAT_CANDIDATES):
        return "bloat-candidate"
    if _matches(name, USER_CHOSEN_HINTS):
        return "user-chosen"
    if publisher.lower().startswith("microsoft"):
        return "essential"   # OS component we don't recognise by name
    return "unknown"


@dataclass
class IdleFinding:
    name: str
    category: str
    ram_mb: float
    cpu_pct: float
    suggestion: str


def audit_idle(processes: list[dict]) -> dict:
    """processes: [{name, ram_mb, cpu_pct, publisher?}] at idle.

    Returns category totals (the idle footprint story), ranked findings,
    and safety-filtered suggestions. Essential processes get sized for
    honesty ("Windows floor is X") and never suggested against.
    """
    findings: list[IdleFinding] = []
    totals: dict[str, dict] = {}
    for proc in processes:
        name = str(proc.get("name", "unknown"))
        ram = float(proc.get("ram_mb") or 0)
        cpu = float(proc.get("cpu_pct") or 0)
        category = categorise(name, str(proc.get("publisher", "")))
        bucket = totals.setdefault(category, {"count": 0, "ram_mb": 0.0,
                                              "cpu_pct": 0.0})
        bucket["count"] += 1
        bucket["ram_mb"] += ram
        bucket["cpu_pct"] += cpu
        if category == "essential":
            suggestion = "Essential OS/security. Sized for honesty; never touched."
        elif category == "bloat-candidate" and (ram >= 50 or cpu >= 0.5):
            suggestion = ("Candidate to delay/disable its startup entry via "
                          "config (reversible, dry-run first). Do not "
                          "uninstall or disable services for this.")
        elif category == "user-chosen" and ram >= 500:
            suggestion = ("Your choice, but heavy at idle: consider delayed "
                          "launch or Game Mode close-list.")
        elif category == "unknown" and (ram >= 200 or cpu >= 1):
            suggestion = ("Unknown and non-trivial: identify publisher/path "
                          "before deciding. Unknown != bloat.")
        else:
            suggestion = "No action; footprint is proportionate."
        findings.append(IdleFinding(name, category, ram, cpu, suggestion))
    for bucket in totals.values():
        bucket["ram_mb"] = round(bucket["ram_mb"])
        bucket["cpu_pct"] = round(bucket["cpu_pct"], 2)
    total_ram = sum(f.ram_mb for f in findings)
    actionable = [f for f in findings
                  if f.category == "bloat-candidate"
                  and (f.ram_mb >= 50 or f.cpu_pct >= 0.5)]
    return {
        "process_count": len(findings),
        "total_idle_ram_mb": round(total_ram),
        "by_category": totals,
        "essential_floor_mb": totals.get("essential", {}).get("ram_mb", 0),
        "actionable_bloat_mb": round(sum(f.ram_mb for f in actionable)),
        "findings": [vars(f) for f in sorted(
            findings, key=lambda f: -f.ram_mb)],
        "verdict": (
            f"Idle footprint {round(total_ram)} MB across "
            f"{len(findings)} processes; essential Windows floor "
            f"{totals.get('essential', {}).get('ram_mb', 0)} MB; "
            f"{round(sum(f.ram_mb for f in actionable))} MB is "
            f"bloat-candidate and reversible via startup config."),
    }
