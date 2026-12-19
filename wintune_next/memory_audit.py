"""Memory audit: is RAM actually the problem, and what honestly helps?

Input is the PowerShell-side audit dict::

    {total_mb, available_mb, commit_used_mb, commit_limit_mb,
     pagefile: {allocated_mb, system_managed},
     memory_compression: {enabled, size_mb},
     processes: [{name, copies, working_set_mb, private_mb, publisher?}],
     startup: [{name, command, ram_mb}]}

Safety rules, same as everywhere in WinTune: recommendations never
suggest disabling Defender, the firewall, Windows Update, services,
SysMain or the pagefile, and never suggest RAM "cleaners". The honest
levers are delaying heavy autostart entries (reversible), browser/tab
hygiene, letting Windows manage the pagefile, and -- only when the
numbers prove pressure on a small-RAM machine -- saying so plainly
that more RAM is the real fix. Essential OS/security processes are
sized for honesty (the "Windows floor") and never suggested against.
"""
from __future__ import annotations

import re

from .categories import categorise, compact_name

MEMORY_MYTHS = [
    {"myth": "A RAM cleaner/booster app makes Windows faster by "
             "'freeing' memory.",
     "truth": "Cleaners force working sets out to the pagefile/standby "
              "list, so the next thing you touch has to fault it back "
              "in. The graph looks emptier; the machine feels slower. "
              "Windows already reclaims memory on demand, instantly."},
    {"myth": "Purging the standby list (EmptyStandbyList and friends) "
             "fixes stutter.",
     "truth": "The standby list is a cache of recently used pages that "
              "can be reused or dropped at zero cost. Emptying it "
              "throws away useful cache and can cause the very "
              "stutter it claims to cure. If a game stutters, measure "
              "frame times and commit pressure instead."},
    {"myth": "Disabling the pagefile forces Windows to use RAM and "
             "speeds everything up.",
     "truth": "The pagefile backs commit charge and crash dumps. "
              "Removing it lowers the commit limit, so apps fail with "
              "'out of memory' while RAM still looks free. Leave it "
              "system-managed; Windows barely touches it when RAM is "
              "plentiful."},
    {"myth": "Registry memory tweaks (DisablePagingExecutive, "
             "LargeSystemCache, IoPageLockLimit, ClearPageFileAtShutdown) "
             "unlock hidden performance.",
     "truth": "These are legacy/server knobs that modern Windows "
              "ignores or that actively hurt a desktop. "
              "ClearPageFileAtShutdown only makes shutdown slower. "
              "There is no secret registry switch for RAM speed."},
    {"myth": "Free RAM is fast RAM: the more 'free' memory shown, the "
             "better.",
     "truth": "Unused RAM is wasted RAM. Windows fills spare memory "
              "with cache (standby list, compressed pages) precisely "
              "so things reopen fast. What matters is available "
              "memory under your real workload and commit pressure, "
              "not a big 'free' number at idle."},
    {"myth": "Disabling SysMain (and other services) frees RAM and "
             "makes the PC snappier.",
     "truth": "SysMain pre-loads what you actually use into otherwise "
              "idle RAM and backs off under pressure; on SSD systems "
              "its cost is small and its benefit real. Disabling "
              "services wholesale trades measured behaviour for "
              "superstition and breaks features silently."},
]

_FORBIDDEN_PATTERNS = [
    r"\b(disable|disabling|turn off|switch off|stop|kill|remove)\b[^.;]*"
    r"\b(defender|firewall|windows update|sysmain|superfetch|"
    r"memory compression|pagefile|paging file|services?)\b",
    r"\b(no|zero|0 ?mb) paging file\b",
    r"\bset (the )?pagefile to 0\b",
    r"\bram (cleaner|booster|optimizer|optimiser)\b",
    r"\bmemory (cleaner|booster|optimizer|optimiser)\b",
    r"\b(install|use|run) a? ?(ram|memory) (cleaner|booster)\b",
    r"\b(empty|purge|clear|flush) (the )?standby( list)?\b",
    r"\bemptystandbylist\b",
    r"\b(disablepagingexecutive|largesystemcache|iopagelocklimit|"
    r"clearpagefileatshutdown|secondleveldatacache)\b",
    r"\bregistry (memory )?tweaks?\b",
]
_NEGATIONS = ("do not", "don't", "never", "avoid", "should not",
              "shouldn't", "not recommended", "not safe", "no need to",
              "refrain from")


def is_forbidden_recommendation(text: str) -> bool:
    """True if a candidate suggests a myth/security cut.

    Negated warnings ("do not disable Defender") are allowed -- they
    are how we talk about the line without crossing it. Negation is
    judged per clause so "don't worry, disable Defender" still fails.
    """
    for clause in re.split(r"[.;,\n]", (text or "").lower()):
        for pattern in _FORBIDDEN_PATTERNS:
            match = re.search(pattern, clause)
            if not match:
                continue
            # A negation only excuses the clause if it comes before
            # the forbidden suggestion ("do not disable Defender"),
            # not after it ("disable services you don't need"), and
            # "do not hesitate to ..." is an instruction, not a warning.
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
                         ("title", "action", "evidence", "impact",
                          "risk", "reversibility"))
        if not is_forbidden_recommendation(text):
            out.append(rec)
    return out


def _num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


_BROWSERS = ("chrome", "msedge", "edge", "firefox", "brave", "opera",
             "vivaldi", "arc")


def _pressure(total: float, available, commit_used, commit_limit) -> dict:
    avail_ratio = (available / total) if (total and available is not None) \
        else None
    commit_ratio = (commit_used / commit_limit) \
        if (commit_limit and commit_used is not None) else None
    if avail_ratio is None and commit_ratio is None:
        level = "unknown"
    elif (avail_ratio is not None and avail_ratio < 0.10) or \
            (commit_ratio is not None and commit_ratio >= 0.90):
        level = "critical"
    elif (avail_ratio is not None and avail_ratio < 0.20) or \
            (commit_ratio is not None and commit_ratio >= 0.80):
        level = "tight"
    elif (avail_ratio is not None and avail_ratio >= 0.35) and \
            (commit_ratio is None or commit_ratio < 0.70):
        level = "comfortable"
    else:
        level = "moderate"
    bits = []
    if avail_ratio is not None:
        bits.append(f"{round(available)} of {round(total)} MB available "
                    f"({avail_ratio:.0%})")
    if commit_ratio is not None:
        bits.append(f"commit {round(commit_used)}/"
                    f"{round(commit_limit)} MB ({commit_ratio:.0%})")
    explanation = {
        "critical": "Memory pressure is critical: Windows is paging "
                    "hard or near the commit limit, so stalls are "
                    "expected under load.",
        "tight": "Memory is tight: your workload nearly fills RAM, "
                 "so big apps/games will push Windows into paging.",
        "moderate": "Memory is moderately used: fine for this "
                    "workload, with some headroom.",
        "comfortable": "Memory is comfortable: plenty available and "
                       "commit well under the limit. RAM is not "
                       "your bottleneck right now.",
        "unknown": "Not enough data to judge memory pressure "
                   "(missing total/available/commit figures).",
    }[level]
    return {
        "level": level,
        "available_ratio_pct": round(avail_ratio * 100, 1)
        if avail_ratio is not None else None,
        "commit_ratio_pct": round(commit_ratio * 100, 1)
        if commit_ratio is not None else None,
        "explanation": explanation,
        "verdict": f"[{level}] " + ("; ".join(bits) + ". " if bits else "")
                   + explanation,
    }


def analyse_memory(audit: dict) -> dict:
    """Analyse a memory audit dict (schema in module docstring)."""
    audit = audit or {}
    total = _num(audit.get("total_mb"))
    available = audit.get("available_mb")
    available = _num(available) if available is not None else None
    commit_used = audit.get("commit_used_mb")
    commit_used = _num(commit_used) if commit_used is not None else None
    commit_limit = audit.get("commit_limit_mb")
    commit_limit = _num(commit_limit) if commit_limit is not None else None
    pagefile = audit.get("pagefile") or {}
    compression = audit.get("memory_compression") or {}
    pressure = _pressure(total, available, commit_used, commit_limit)
    level = pressure["level"]

    processes = []
    by_category: dict[str, dict] = {}
    for proc in audit.get("processes") or []:
        name = str(proc.get("name", "unknown"))
        category = categorise(name, str(proc.get("publisher", "")),
                              str(proc.get("category", "")))
        entry = {
            "name": name,
            "copies": int(_num(proc.get("copies"), 1)) or 1,
            "working_set_mb": round(_num(proc.get("working_set_mb"))),
            "private_mb": round(_num(proc.get("private_mb"))),
            "category": category,
        }
        if proc.get("publisher"):
            entry["publisher"] = str(proc["publisher"])
        processes.append(entry)
        bucket = by_category.setdefault(
            category, {"count": 0, "copies": 0, "working_set_mb": 0,
                       "private_mb": 0})
        bucket["count"] += 1
        bucket["copies"] += entry["copies"]
        bucket["working_set_mb"] += entry["working_set_mb"]
        bucket["private_mb"] += entry["private_mb"]
    processes.sort(key=lambda p: -p["working_set_mb"])
    essential_floor = by_category.get("essential", {}) \
        .get("working_set_mb", 0)

    # Startup footprint: ram_mb null/0 from the collector means
    # "no running process matched", NOT "costs 0 MB". Match against
    # the process list ourselves (name, command exe, and the
    # --processStart target Electron updaters use), and report
    # not-currently-running honestly instead of a fake 0 MB.
    ram_by_compact: dict[str, int] = {}
    for proc in processes:
        ram_by_compact[compact_name(proc["name"])] = \
            proc["working_set_mb"]
    _ALIASES = {"wallpaperengine": ("wallpaper64", "wallpaper32"),
                "lenovovantage": ("lenovovantage", "vantage"),
                "riotclient": ("riotclientservices", "riotclientux")}
    startup = []
    for s in audit.get("startup") or []:
        name = str(s.get("name", "unknown"))
        command = str(s.get("command", ""))
        reported = s.get("ram_mb")
        ram = round(_num(reported)) if reported is not None else None
        candidates = [compact_name(name)]
        m = re.search(r"--processStart\s+\"?([^\"\s]+)", command,
                      re.IGNORECASE)
        if m:
            candidates.append(compact_name(m.group(1)))
        for exe in re.findall(r'([^"\\/]+)\.exe\b', command,
                              re.IGNORECASE):
            candidates.append(compact_name(exe))
        candidates.extend(_ALIASES.get(compact_name(name), ()))
        matched = next((ram_by_compact[c] for c in candidates
                        if c in ram_by_compact), None)
        if matched is not None:
            ram = matched
        running = ram is not None and ram > 0
        startup.append({
            "name": name, "command": command,
            "ram_mb": ram if running else None,
            "running": running,
            "status": (f"{ram} MB" if running
                       else "not currently running"),
            "category": categorise(name),
        })
    startup.sort(key=lambda s: -(s["ram_mb"] or 0))

    recs: list[dict] = []

    def rec(score, title, action, evidence, impact, risk,
            reversibility, confidence):
        recs.append({"title": title, "action": action,
                     "evidence": evidence, "impact": impact,
                     "risk": risk, "reversibility": reversibility,
                     "confidence": confidence, "score": score})

    # Heavy autostart: delay the startup entry, never touch services.
    for entry in [s for s in startup
                  if (s["ram_mb"] or 0) >= 200
                  and s["category"] != "essential"][:3]:
        rec(60 + min(entry["ram_mb"] / 20, 25),
            f"Delay heavy autostart: {entry['name']}",
            "Set its startup entry to delayed/manual launch (Task "
            "Manager > Startup, or WinTune config) so it starts when "
            "you open it, not at logon.",
            f"{entry['name']} holds about {entry['ram_mb']} MB from "
            f"logon ({entry['category']}).",
            f"Frees roughly {entry['ram_mb']} MB at idle and shortens "
            "logon; the app still works on demand.",
            "Low: first manual launch is a little slower.",
            "Fully reversible: re-enable the startup entry.",
            "high")

    # Bloat-candidate processes that are heavy right now.
    for proc in [p for p in processes
                 if p["category"] == "bloat-candidate"
                 and p["working_set_mb"] >= 200][:2]:
        rec(55 + min(proc["working_set_mb"] / 25, 20),
            f"Review background helper: {proc['name']}",
            "Delay or turn off its startup entry via config "
            "(dry-run first). Leave the app and any services alone.",
            f"{proc['name']} uses {proc['working_set_mb']} MB across "
            f"{proc['copies']} copies and looks like an updater/"
            "helper, not something you opened.",
            f"Up to {proc['working_set_mb']} MB back at idle.",
            "Low: updates/helpers then run when the app opens.",
            "Fully reversible via the same startup setting.",
            "medium")

    # Browser copies/tabs guidance.
    for proc in processes:
        lname = proc["name"].lower()
        if any(b in lname for b in _BROWSERS) and \
                (proc["copies"] >= 10 or proc["working_set_mb"] >= 1500):
            rec(65,
                f"Tame browser footprint: {proc['name']}",
                "Turn on sleeping/inactive tabs, audit extensions, "
                "and close tab groups you are not using. Restart "
                "the browser occasionally to release leaked pages.",
                f"{proc['name']}: {proc['copies']} processes, "
                f"{proc['working_set_mb']} MB working set.",
                "Often 30-50% of the browser footprint, with no "
                "loss of the tabs you actually use.",
                "Low: sleeping tabs reload on click.",
                "Fully reversible in browser settings.",
                "high")
            break

    # Pagefile: system-managed is the only direction we ever suggest.
    if pagefile and pagefile.get("system_managed") is False:
        allocated = round(_num(pagefile.get("allocated_mb")))
        rec(80 if allocated == 0 else 50,
            "Let Windows manage the pagefile size",
            "Set the pagefile to 'System managed size' and reboot. "
            "Do not disable the pagefile.",
            f"Pagefile is manually set to {allocated} MB, so the "
            "commit limit is capped by that choice.",
            "Restores commit headroom and crash dumps; Windows "
            "shrinks it when RAM is plentiful.",
            "Low: uses some disk space, managed automatically.",
            "Reversible in the same settings page.",
            "high")

    # Memory compression off is a self-inflicted wound; on is healthy.
    if compression.get("enabled") is False:
        rec(45,
            "Re-enable memory compression",
            "Turn memory compression back on (Enable-MMAgent "
            "-MemoryCompression, then reboot) so Windows compresses "
            "idle pages instead of paging them to disk.",
            "Memory compression is currently disabled.",
            "Less disk paging under pressure; a little CPU traded "
            "for a lot of avoided I/O.",
            "Low: this is the Windows default.",
            "Reversible with the matching Disable-MMAgent switch.",
            "medium")

    # RAM upgrade honesty: only small RAM *and* proven pressure.
    if 0 < total <= 16 * 1024 and level in ("critical", "tight"):
        rec(90 if level == "critical" else 75,
            "Honest fix: more RAM",
            f"This machine has {total / 1024:.0f} GB and measured "
            "pressure to match. If the slots allow it, 32 GB is "
            "the upgrade that actually ends this; tweaks only "
            "shuffle the shortage around.",
            pressure["verdict"],
            "Removes paging stalls for this workload instead of "
            "managing them.",
            "Cost and compatibility: check slot count, generation "
            "(DDR4/DDR5) and laptop serviceability first.",
            "Hardware change; keep the old sticks as spares.",
            "high" if level == "critical" else "medium")

    # Unknown and heavy: identify, don't guess.
    for proc in [p for p in processes if p["category"] == "unknown"
                 and p["working_set_mb"] >= 500][:2]:
        rec(40,
            f"Identify heavy unknown process: {proc['name']}",
            "Check its publisher/path in Task Manager details "
            "before deciding anything. Unknown is not the same "
            "as bloat.",
            f"{proc['name']} uses {proc['working_set_mb']} MB "
            f"across {proc['copies']} copies with no recognised "
            "publisher.",
            "Knowing what it is turns a guess into a decision.",
            "None: this is investigation only.",
            "Nothing to reverse.",
            "medium")

    # Essential floor honesty when pressure makes it tempting.
    if essential_floor and (level in ("critical", "tight")
                            or (total and essential_floor >= 0.25 * total)):
        rec(10,
            "Essential Windows floor is not reclaimable",
            "Leave Defender, core OS processes and services alone; "
            "do not disable Defender or the firewall chasing RAM. "
            "The reclaimable part is autostart and app footprint "
            "above this floor.",
            f"Essential OS/security processes hold "
            f"{essential_floor} MB of the {round(total)} MB total.",
            "Sets honest expectations: this slice is the cost of "
            "a working, protected Windows.",
            "None.",
            "Nothing to reverse.",
            "high")

    if not recs and level == "comfortable":
        rec(5,
            "No memory action needed",
            "Leave memory settings as they are. Do not install a "
            "RAM cleaner; there is nothing here for one to fix.",
            pressure["verdict"],
            "Avoids placebo tweaks and their side effects.",
            "None.",
            "Nothing to reverse.",
            "high")

    recs = filter_recommendations(recs)
    recs.sort(key=lambda r: -r["score"])

    return {
        "total_mb": round(total),
        "available_mb": round(available) if available is not None else None,
        "commit_used_mb": round(commit_used)
        if commit_used is not None else None,
        "commit_limit_mb": round(commit_limit)
        if commit_limit is not None else None,
        "pagefile": {
            "allocated_mb": round(_num(pagefile.get("allocated_mb"))),
            "system_managed": pagefile.get("system_managed"),
        },
        "memory_compression": {
            "enabled": compression.get("enabled"),
            "size_mb": round(_num(compression.get("size_mb"))),
        },
        "pressure": pressure,
        "verdict": pressure["verdict"],
        "by_category": by_category,
        "essential_floor_mb": essential_floor,
        "top_processes": processes[:10],
        "startup": startup,
        "recommendations": recs,
        "myths": MEMORY_MYTHS,
    }


def format_memory_report(result: dict) -> str:
    lines = ["Memory audit", "============"]
    lines.append(result.get("verdict", ""))
    if result.get("total_mb"):
        lines.append(
            f"Total {result['total_mb']} MB, available "
            f"{result.get('available_mb')} MB, commit "
            f"{result.get('commit_used_mb')}/"
            f"{result.get('commit_limit_mb')} MB.")
    pf = result.get("pagefile") or {}
    lines.append(
        f"Pagefile: {pf.get('allocated_mb', 0)} MB, "
        f"{'system-managed' if pf.get('system_managed') else 'manual'}; "
        f"memory compression: "
        f"{(result.get('memory_compression') or {}).get('enabled')}.")
    lines.append(f"Essential Windows floor: "
                 f"{result.get('essential_floor_mb', 0)} MB "
                 "(sized for honesty, never touched).")
    if result.get("by_category"):
        lines.append("\nBy category (working set):")
        for cat, bucket in sorted(result["by_category"].items()):
            lines.append(f"  {cat}: {bucket['working_set_mb']} MB "
                         f"across {bucket['count']} processes "
                         f"({bucket['copies']} copies)")
    if result.get("top_processes"):
        lines.append("\nTop processes:")
        for proc in result["top_processes"]:
            lines.append(f"  {proc['name']}: {proc['working_set_mb']} MB "
                         f"x{proc['copies']} [{proc['category']}]")
    if result.get("startup"):
        lines.append("\nStartup footprint:")
        for entry in result["startup"][:8]:
            status = entry.get("status") or (
                f"{entry['ram_mb']} MB" if entry.get("ram_mb")
                else "not currently running")
            lines.append(f"  {entry['name']}: {status} "
                         f"[{entry['category']}]")
    lines.append("\nRecommendations:")
    if not result.get("recommendations"):
        lines.append("  (none -- measured state looks healthy)")
    for i, r in enumerate(result.get("recommendations") or [], 1):
        lines.append(f"{i}. {r['title']}  [{r['confidence']} confidence]")
        lines.append(f"   Do:       {r.get('action', '')}")
        lines.append(f"   Evidence: {r['evidence']}")
        lines.append(f"   Impact:   {r['impact']}")
        lines.append(f"   Risk:     {r['risk']}")
        lines.append(f"   Undo:     {r['reversibility']}")
    lines.append("\nSafety: nothing here disables Defender, the "
                 "firewall, Windows Update, services or the "
                 "pagefile, and no RAM cleaner is ever suggested. "
                 "See `memory-myths` for why.")
    return "\n".join(lines)
