"""Explainable recommendation engine.

WinTune today has two disconnected halves: measurement (boot/memory/
startup reports) and a hand-written config. Nothing connects "Spotify is
blamed on 8 of your 9 slow boots" to "consider adding *Spotify* to
startup.disable" except the user's own reading. This engine makes that
connection, under hard rules that encode WinTune's philosophy:

* NEVER suggest disabling a service, Defender, Windows Update, or anything
  on the config keep-list. Those are filtered before scoring, not after.
* Every suggestion carries its evidence and a confidence, and is phrased
  as a config change the user can preview with `apply -DryRun` — the
  engine itself changes nothing.
* Suggestions are scored so the top of the list is the highest-value,
  lowest-risk action, and each one says what it would *not* do
  (e.g. "delayed launch still starts it, just after the boot rush").
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass

# Things WinTune must never propose touching, whatever the data says.
PROTECTED = [
    "*defender*", "*msmpeng*", "*securityhealth*", "*windows update*",
    "*wuauserv*", "*trustedinstaller*", "*vss*", "*sysmain*",
    "*searchindexer*", "*lsass*", "*svchost*", "*dwm*", "*explorer*",
    "*memory compression*", "*oneDrive*",
    # Memory.ps1 family names that are OS plumbing, not closable apps:
    "windows services", "desktop (explorer)", "search", "defender",
]
# Culprit names Windows reports that are phases, not apps you can act on.
NON_ACTIONABLE = [
    "*background*", "*optimisation*", "*optimization*", "*group policy*",
    "*user profile*", "*logon*", "*prelaunch*", "*prefetch*",
]


@dataclass
class Recommendation:
    title: str
    action: str            # concrete, reversible step (usually a config edit)
    evidence: str          # measured facts behind it
    confidence: str        # high | medium | low
    score: float
    risk: str = "low - reversible via undo, nothing uninstalled"


def _matches_any(text: str, patterns: list[str]) -> bool:
    t = text.lower()
    return any(fnmatch.fnmatch(t, p.lower()) for p in patterns)


def _pattern_for(name: str) -> str:
    """Turn a culprit display name into a config wildcard pattern."""
    base = re.sub(r"\.(exe|dll)$", "", name.strip(), flags=re.IGNORECASE)
    base = re.sub(r"\s+", "*", base)
    return f"*{base}*"


def recommend(boot_summary: dict, memory_trends: list[dict],
              startup_entries: list[dict], config: dict) -> list[Recommendation]:
    """Build ranked recommendations from measured data + current config.

    startup_entries: [{Name, Command, Enabled, Source}] as WinTune reports.
    config: parsed wintune.json (keep/disable lists are honoured).
    """
    keep = (config.get("startup") or {}).get("keep") or []
    disable = (config.get("startup") or {}).get("disable") or []
    recs: list[Recommendation] = []

    enabled = [e for e in startup_entries if e.get("Enabled")]
    def is_kept(entry: dict) -> bool:
        texts = [entry.get("Name", ""), entry.get("Command", "")]
        return any(_matches_any(t, keep) for t in texts) or \
            any(_matches_any(t, PROTECTED) for t in texts)
    def already_disabled(entry: dict) -> bool:
        texts = [entry.get("Name", ""), entry.get("Command", "")]
        return any(_matches_any(t, disable) for t in texts)

    # 1) Boot culprits that are also enabled startup entries: the strongest
    #    signal WinTune can produce, because two measurements agree.
    for culprit in boot_summary.get("culprits", [])[:6]:
        name = culprit["name"]
        if _matches_any(name, PROTECTED) or _matches_any(name, NON_ACTIONABLE):
            continue
        match = next((e for e in enabled
                      if name.lower() in (e.get("Name", "") + e.get("Command", "")).lower()
                      or e.get("Name", "").lower() in name.lower()), None)
        if match is None or is_kept(match) or already_disabled(match):
            continue
        if culprit["slow_appearances"] == 0 and culprit["median_degraded_sec"] < 8:
            continue
        confidence = "high" if culprit["slow_appearances"] >= 3 else "medium"
        recs.append(Recommendation(
            title=f"Delay or disable {match['Name']} at startup",
            action=(f'Add "{_pattern_for(match["Name"])}" to startup.disable, '
                    f"and optionally add it to delayedLaunch.apps so it still "
                    f"starts, just after the post-boot rush. Preview with "
                    f"apply -DryRun."),
            evidence=(f"{name} {culprit['explanation']}; it is currently an "
                      f"enabled startup entry ({match.get('Source', 'unknown source')})."),
            confidence=confidence,
            score=50 + culprit["score"],
        ))

    # 2) A regime shift with no culprit explanation: say so honestly and
    #    point at drift, rather than inventing a cause.
    cp = boot_summary.get("change_point")
    if cp and cp["shift_sec"] >= 10:
        recs.append(Recommendation(
            title="Investigate the boot-time shift",
            action=("Run .\\wintune.ps1 drift to see what changed around "
                    f"{cp['from_time'][:10]} (new startup entries, services, "
                    "drivers, Windows build)."),
            evidence=cp["verdict"],
            confidence="medium",
            score=40 + cp["strength_sigma"] * 5,
            risk="none - read-only",
        ))

    # 3) Memory: growing apps and heavy-but-closable apps.
    close_apps = [a.lower() for a in
                  (config.get("gameMode") or {}).get("closeApps") or []]
    for trend in memory_trends:
        app = trend["app"]
        if app == "_InUse" or _matches_any(app, PROTECTED):
            continue
        if trend["verdict"].startswith("growing"):
            recs.append(Recommendation(
                title=f"Restart {app} periodically (possible leak)",
                action=(f"{app} is growing ~{trend['slope_mb_per_day']:.0f} MB/day. "
                        "Restart it when it passes ~2 GB, and check for an "
                        "app update; do not disable any service for this."),
                evidence=(f"{trend['samples']} samples over {trend['span_days']} days; "
                          f"recent median {trend['recent_median_mb']} MB, "
                          f"peak {trend['peak_mb']} MB."),
                confidence="medium" if trend["span_days"] >= 2 else "low",
                score=30 + min(trend["slope_mb_per_day"] / 10, 20),
                risk="none - advice only",
            ))
        elif (trend["recent_median_mb"] >= 800
              and app.lower() not in close_apps
              and not _matches_any(app, keep)):
            recs.append(Recommendation(
                title=f"Add {app} to Game Mode's close list",
                action=(f'Add "{app}" to gameMode.closeApps so `game` frees its '
                        f"~{trend['recent_median_mb']} MB before gaming; "
                        "`game -End` reopens it if listed in reopenApps."),
                evidence=(f"{app} sits at a median {trend['recent_median_mb']} MB "
                          f"(peak {trend['peak_mb']} MB) across "
                          f"{trend['samples']} samples."),
                confidence="medium",
                score=20 + trend["recent_median_mb"] / 100,
            ))

    # 4) Enabled startup entries nobody has classified: ask, don't act.
    #    (Excluding ones already covered by a culprit recommendation above.)
    already_suggested = {r.title for r in recs}
    unmanaged = [e for e in enabled if not is_kept(e) and not already_disabled(e)
                 and f"Delay or disable {e['Name']} at startup" not in already_suggested]
    if unmanaged:
        names = ", ".join(e["Name"] for e in unmanaged[:8])
        recs.append(Recommendation(
            title="Classify unmanaged startup entries",
            action=("Decide keep vs disable for each and record it in config, "
                    "so drift detection has an opinion to compare against."),
            evidence=f"{len(unmanaged)} enabled entr(ies) match neither keep nor disable: {names}.",
            confidence="low",
            score=10,
            risk="none - config bookkeeping only",
        ))

    return sorted(recs, key=lambda r: r.score, reverse=True)
