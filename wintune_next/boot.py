"""Boot + startup analysis: measure, classify, recommend honestly.

The audit JSON comes from lib/Boot.ps1 (Get-WTBootAudit). This module
is the read-only analytics mirror: it re-classifies every startup
entry with the shared categoriser, ranks recommendations by likely
logon impact, and refuses -- in code, not just in prose -- to ever
recommend against protected, essential, driver/hardware or
caution-listed entries (security, driver helpers, sync clients).

Honesty rules baked in:
- Startup "impact" is an estimate. RAM cost while running is real;
  seconds saved at logon are not directly measurable per app, so we
  rank by category + resident RAM and say so.
- Disabling autostart for a launcher/chat/music app loses nothing:
  it launches when you click it. That is the whole pitch.
- Fast Startup is a trade-off, not a tweak: it makes shutdown a
  partial hibernation (faster cold boot, but dual-boot filesystem
  risks, some updates/drivers expect a real shutdown, and "restart"
  is unaffected). We report its state; we do not flip it.
"""
from __future__ import annotations

from .categories import categorise, is_protected, normalise_name

BOOT_MYTHS = [
    {"myth": "A registry cleaner will speed up my boot.",
     "truth": "Boot time is dominated by firmware, driver init and "
              "logon apps doing real work (disk + CPU). Registry "
              "size is not on the critical path; cleaners remove "
              "entries Windows was not reading anyway, and the "
              "aggressive ones break file associations and COM "
              "registrations. Measured culprits (Diagnostics-"
              "Performance events) beat folklore every time."},
    {"myth": "Disable all Windows services for a faster boot.",
     "truth": "Most services start on demand or in parallel after "
              "logon and cost nothing measurable at boot. Disabling "
              "them breaks updates, search, printing, audio and "
              "security in ways that surface weeks later. WinTune "
              "never disables services -- there is no code path "
              "for it, and a static test keeps it that way."},
    {"myth": "A 'boot booster' / startup optimiser app helps.",
     "truth": "Anything resident at logon to 'optimise' logon is "
              "itself logon cost. The real fix is fewer/heavier "
              "apps autostarting, which Task Manager already shows "
              "and WinTune journals reversibly."},
    {"myth": "Turn Fast Startup off (or on) for a faster PC.",
     "truth": "Fast Startup hibernates the kernel session at "
              "shutdown so the next cold boot is quicker. Trade-"
              "offs: dual-boot systems can see filesystem "
              "inconsistency, some driver/update flows want a real "
              "shutdown, and Restart always does a full boot "
              "regardless. It is a preference with caveats, not a "
              "performance tweak -- WinTune reports it, never "
              "flips it."},
    {"myth": "msconfig 'number of processors / max memory' speeds boot.",
     "truth": "Those msconfig boot options are debugging limits "
              "(cap CPUs/RAM for testing), not unlocks. Windows "
              "already uses all cores and memory by default; "
              "ticking the boxes can only restrict it."},
    {"myth": "Every startup app adds its full load time to boot.",
     "truth": "Logon apps launch in parallel and mostly after the "
              "desktop is usable; the pain is contention (disk, "
              "CPU, network checks) in the first minute, not a "
              "serial sum. Removing heavy launchers helps that "
              "first minute; it will not halve a healthy NVMe "
              "boot, and anyone promising that is selling "
              "something."},
]

# Launchers / chat / music / clip tools: autostart is pure
# convenience, disabling loses nothing but a click.
DISABLE_CANDIDATES = frozenset({
    "steam", "discord", "spotify", "riotclient", "riot client",
    "medal", "wallpaperengine", "wallpaper engine", "epicgameslauncher",
    "battle.net", "origin", "eadesktop", "gog galaxy", "ubisoftconnect",
    "slack", "telegram", "whatsapp", "zoom", "skype",
})

# Caution: recommend-only, never auto-planned. Sync clients (files
# silently stop syncing), vendor control panels tied to hardware
# features, password managers, VPNs, backup agents.
CAUTION_HINTS = (
    "onedrive", "dropbox", "googledrive", "google drive", "icloud",
    "lenovovantage", "vantage", "armoury", "dragon center",
    "1password", "bitwarden", "lastpass", "keepass",
    "nordvpn", "expressvpn", "protonvpn", "wireguard", "tailscale",
    "backblaze", "acronis", "idrive",
)

DELAY_HINTS = ("updater", "update", "tray", "helper", "prelaunch",
               "crashpad", "cef", "background", "webview")


def classify_startup(entry: dict) -> dict:
    """Classify one startup entry. Returns the entry enriched with
    category, verdict and reasoning. Verdicts: protected (never),
    caution (recommend-only), disable-candidate, delay-candidate,
    leave (essential/driver), investigate (unknown)."""
    name = str(entry.get("name") or entry.get("Name") or "")
    command = str(entry.get("command") or entry.get("Command") or "")
    publisher = str(entry.get("publisher") or "")
    path = str(entry.get("path") or "")
    target = normalise_name(
        str(entry.get("target") or name))
    category = categorise(
        target, publisher=publisher,
        supplied=str(entry.get("category") or ""))
    haystack = f"{name} {target} {command}".lower()

    if is_protected(target) or is_protected(name):
        verdict, why = "protected", (
            "security/OS component -- never recommended against")
    elif any(h in haystack for h in CAUTION_HINTS):
        verdict, why = "caution", (
            "sync/hardware-feature/security-adjacent: disabling has "
            "side effects (files stop syncing, features vanish). "
            "Your call, never auto-planned")
    elif category in ("essential", "driver-hardware"):
        verdict, why = "leave", (
            f"{category}: runs the OS/hardware, not logon clutter")
    elif target in DISABLE_CANDIDATES or name.lower() in DISABLE_CANDIDATES:
        verdict, why = "disable-candidate", (
            "launcher/chat/music/clip app: autostart is convenience "
            "only, launching manually loses nothing")
    elif category == "bloat-candidate":
        verdict, why = "disable-candidate", (
            "prelauncher/optimizer/telemetry shape: earns nothing "
            "resident from logon")
    elif category == "background-helper" or any(
            h in target for h in DELAY_HINTS):
        verdict, why = "delay-candidate", (
            "updater/helper: occasionally useful, no need to fight "
            "for disk in the first minute after logon")
    elif category == "user-chosen":
        verdict, why = "disable-candidate", (
            "app you installed: autostart only if you actually "
            "open it every session")
    else:
        verdict, why = "investigate", (
            "unknown publisher/purpose: identify before deciding; "
            "unknown is not a synonym for bloat")

    return {**entry, "name": name, "target": target,
            "category": category, "verdict": verdict, "why": why,
            "enabled": entry.get("enabled", entry.get("Enabled", True)),
            "ram_mb": float(entry.get("ram_mb") or 0),
            "running": bool(entry.get("running"))}


def analyse_boot(audit: dict) -> dict:
    """Analyse a Get-WTBootAudit JSON object."""
    entries = [classify_startup(e)
               for e in audit.get("startup_entries", [])]
    enabled = [e for e in entries if e["enabled"]]
    boots = audit.get("boot_history") or []
    durations = [float(b["boot_time_ms"]) / 1000.0 for b in boots
                 if b.get("boot_time_ms")]
    recommendations = []
    for e in enabled:
        if e["verdict"] not in ("disable-candidate",
                                "delay-candidate"):
            continue
        action = ("disable-autostart"
                  if e["verdict"] == "disable-candidate"
                  else "delay-autostart")
        ram = (f", {e['ram_mb']:.0f} MB resident now"
               if e["running"] and e["ram_mb"] else
               ", not currently running")
        recommendations.append({
            "action": action, "target": e["name"],
            "evidence": f"{e['why']}{ram}. Impact is an estimate: "
                        "logon contention, not a serial sum.",
            "ram_mb": e["ram_mb"], "risk": "low",
            "reversibility": "journal undo restores the exact "
                             "Run value / re-enable in Task "
                             "Manager > Startup apps",
        })
    recommendations.sort(key=lambda r: -r["ram_mb"])
    return {
        "last_boot": audit.get("last_boot"),
        "uptime_hours": audit.get("uptime_hours"),
        "fast_startup": audit.get("fast_startup"),
        "boot_history_count": len(boots),
        "boot_seconds_median": (sorted(durations)[len(durations) // 2]
                                if durations else None),
        "boot_seconds_latest": durations[0] if durations else None,
        "degradation_culprits": audit.get("degradation_culprits", []),
        "event_log_note": audit.get("event_log_note"),
        "startup_entries": entries,
        "enabled_count": len(enabled),
        "recommendations": recommendations,
        "protected_or_caution": [e["name"] for e in enabled
                                 if e["verdict"] in
                                 ("protected", "caution", "leave")],
    }


def format_boot_report(result: dict) -> str:
    lines = ["Boot + startup audit", "=" * 22]
    if result.get("last_boot"):
        lines.append(f"Last boot: {result['last_boot']} "
                     f"(uptime {result.get('uptime_hours')} h)")
    if result.get("boot_seconds_latest") is not None:
        lines.append(
            f"Boot duration (Diagnostics-Performance): latest "
            f"{result['boot_seconds_latest']:.1f}s, median "
            f"{result['boot_seconds_median']:.1f}s over "
            f"{result['boot_history_count']} recorded boot(s)")
    elif result.get("event_log_note"):
        lines.append(f"Boot history: {result['event_log_note']}")
    fs = result.get("fast_startup")
    if fs is not None:
        state = "on" if fs else "off"
        lines.append(f"Fast Startup: {state} (reported, not "
                     "flipped -- see myths for the trade-offs)")
    for c in result.get("degradation_culprits", [])[:5]:
        lines.append(f"  degradation culprit: {c.get('name')} "
                     f"+{float(c.get('degradation_ms') or 0)/1000:.1f}s")
    lines.append(f"\nStartup entries: {result['enabled_count']} enabled")
    for e in result["startup_entries"]:
        mark = "on " if e["enabled"] else "off"
        ram = (f" {e['ram_mb']:.0f} MB" if e["running"]
               and e["ram_mb"] else "")
        lines.append(f"  [{mark}] {e['name']} "
                     f"({e['category']}/{e['verdict']}){ram} -- {e['why']}")
    if result["recommendations"]:
        lines.append("\nRecommendations (ranked, estimate-based):")
        for r in result["recommendations"]:
            lines.append(f"  - {r['action']}: {r['target']} -- "
                         f"{r['evidence']}")
    else:
        lines.append("\nNo autostart changes recommended.")
    if result["protected_or_caution"]:
        lines.append("Left alone on purpose: "
                     + ", ".join(result["protected_or_caution"]))
    return "\n".join(lines)
