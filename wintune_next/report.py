"""Unified health report: one verdict over every measurement WinTune has.

Boot analytics, memory trends, network probes, idle footprint, budgets
(SLOs) and declarative drift each answer a narrow question well. This
module joins them into a single structure with a verdict first -- what
is wrong, how bad, what to do next -- then the evidence per section,
then what was *not* measured. That last part matters: a section with no
data says "no data", it never silently reads as "healthy".

Outputs are local files only:

* ``health-report.json`` -- structured, schema-versioned, redacted by
  default (usernames, paths, machine names, SSIDs, endpoint addresses
  scrubbed) so it is safe to share for debugging;
* a self-contained HTML dashboard (inline CSS/SVG, no external assets,
  light/dark via ``prefers-color-scheme``) rendering the same verdict.

Read-only by design: building a report changes nothing on the system.
Recommendations are advice with evidence and confidence; applying stays
the journal-first ``apply -DryRun`` -> ``apply`` -> ``undo`` flow, and
the safety filters of the underlying engines (never Defender / firewall
/ Windows Update / services, never placebo tweaks) are inherited, not
re-implemented.
"""
from __future__ import annotations

import fnmatch
import html
import json
import re
import tempfile
from datetime import datetime
from pathlib import Path

from . import __version__
from .budgets import budget_report
from .declarative import drift as _declarative_drift
from .idle import audit_idle
from .memory import analyse_memory
from .network import analyse_network
from .recommend import recommend
from .redact import redact_obj
from .stats import summarise_boots

SCHEMA_VERSION = 2
SEVERITIES = ("critical", "high", "medium", "low")

# ---------------------------------------------------------------------------
# Redaction (stronger than redact.py: a shareable report must not leak
# *any* filesystem path, not only user-profile paths)
# ---------------------------------------------------------------------------

_WIN_PATH = re.compile(r"(?i)\b[a-z]:\\[^\s\"']*")
_UNIX_PATH = re.compile(r"(?<![\w.])/(?:home|Users|root|tmp|var|etc)/[^\s\"']*")
_PRIVATE_IP = re.compile(
    r"\b(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|"
    r"172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)\b")
_SENSITIVE_KEYS = ("ssid", "username", "user_name", "computer", "hostname",
                   "machine_name", "mac_address", "serial", "gateway")


def _scrub(obj, key: str = ""):
    if isinstance(obj, dict):
        # Sensitive-key scrubbing applies to scalar values only: a key
        # like "gateway" can also name a whole endpoint-stats dict,
        # which is measurement data, not an identifier.
        return {k: ("<redacted>" if not isinstance(v, (dict, list))
                    and any(s in k.lower() for s in _SENSITIVE_KEYS)
                    else _scrub(v, k))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub(v, key) for v in obj]
    if isinstance(obj, str):
        out = _WIN_PATH.sub("<path>", obj)
        out = _UNIX_PATH.sub("<path>", out)
        out = _PRIVATE_IP.sub("<private-ip>", out)
        # Config endpoints are "name=address": keep the name (it is the
        # label the user chose), drop the address (it identifies them).
        if key == "endpoints" and "=" in out:
            out = out.split("=", 1)[0] + "=<address>"
        return out
    return obj


def redact_report(report: dict, usernames=None, computer_names=None) -> dict:
    """Deep-redact a report for sharing. Numbers and verdicts survive."""
    return _scrub(redact_obj(report, usernames, computer_names))


# ---------------------------------------------------------------------------
# Drift summary with severity levels
# ---------------------------------------------------------------------------

_HIGH_DRIFT = ("startup", "dns", "profile", "security", "defender",
               "firewall", "update", "keep")
_MEDIUM_DRIFT = ("power", "gaming", "network", "memory", "boot")


def drift_severity(path: str, kind: str) -> str:
    """critical = protected/safety, high = security-relevant posture,
    medium = performance posture, low = everything else / missing keys."""
    p = path.lower()
    if kind == "refused-protected":
        return "critical"
    if any(k in p for k in _HIGH_DRIFT):
        return "high"
    if kind == "create":
        return "low"
    if any(k in p for k in _MEDIUM_DRIFT):
        return "medium"
    return "low"


def drift_summary(desired: dict | None, current: dict | None) -> dict:
    """Severity-ranked drift of actual state from desired state.

    Wraps the declarative engine: managed keys only, protected paths
    refused (and surfaced as critical -- someone/something *tried* to
    express disabling a protection, which is worth a human look even
    though the engine refused it).
    """
    if not desired:
        return {"status": "no-data", "converged": None, "drift_count": 0,
                "by_severity": {s: 0 for s in SEVERITIES}, "items": [],
                "refused_protected": [],
                "verdict": "No desired state supplied -- drift not "
                           "measured. Declare desired state in "
                           "wintune.json / a bundle to enable this."}
    base = _declarative_drift(desired, current or {})
    items = []
    for item in base["items"]:
        items.append({**item,
                      "severity": drift_severity(item["path"],
                                                 item["kind"])})
    for path in base["refused_protected"]:
        items.append({"path": path, "kind": "refused-protected",
                      "desired": None, "actual": None,
                      "severity": "critical",
                      "note": "Desired state tried to touch a protected "
                              "path; the engine refused it. Review how "
                              "it got there."})
    order = {s: i for i, s in enumerate(SEVERITIES)}
    items.sort(key=lambda i: (order[i["severity"]], i["path"]))
    by_severity = {s: sum(1 for i in items if i["severity"] == s)
                   for s in SEVERITIES}
    drifted = [i for i in items if i["kind"] != "refused-protected"]
    if not items:
        verdict = "Converged: actual state matches desired state."
    elif by_severity["critical"]:
        verdict = (f"{by_severity['critical']} protected-path attempt(s) "
                   f"refused; {len(drifted)} managed key(s) drifted.")
    else:
        worst = next(s for s in SEVERITIES if by_severity[s])
        verdict = (f"{len(drifted)} managed key(s) drifted from desired "
                   f"state (worst severity: {worst}). Plan before "
                   f"applying; drift after Windows Update is expected "
                   f"churn, new autostarts are not.")
    return {"status": "measured", "converged": base["converged"]
            and not base["refused_protected"],
            "drift_count": len(drifted), "by_severity": by_severity,
            "items": items,
            "refused_protected": base["refused_protected"],
            "verdict": verdict}


def _startup_drift(config: dict, startup: list[dict]) -> dict | None:
    """Drift derivable without a state snapshot: config vs startup list.

    Entries the config says to disable but are enabled (and keep-list
    entries that are disabled) are real drift a user can act on today.
    """
    disable = (config.get("startup") or {}).get("disable") or []
    keep = (config.get("startup") or {}).get("keep") or []
    if not startup or not (disable or keep):
        return None
    items = []
    for entry in startup:
        name = str(entry.get("Name", ""))
        command = str(entry.get("Command", ""))
        enabled = bool(entry.get("Enabled"))
        def matches(patterns):
            return any(fnmatch.fnmatch(name.lower(), p.lower())
                       or fnmatch.fnmatch(command.lower(), p.lower())
                       for p in patterns)
        if enabled and matches(disable) and not matches(keep):
            items.append({"path": f"startup.{name}", "kind": "update",
                          "desired": "disabled", "actual": "enabled",
                          "severity": "high",
                          "note": "Config lists this for disabling but "
                                  "it is enabled (new install or "
                                  "re-enabled by an updater?)."})
        elif not enabled and matches(keep):
            items.append({"path": f"startup.{name}", "kind": "update",
                          "desired": "enabled (keep-list)",
                          "actual": "disabled", "severity": "high",
                          "note": "Keep-list entry is disabled; keep "
                                  "always wins in WinTune, so something "
                                  "else turned it off."})
    by_severity = {s: sum(1 for i in items if i["severity"] == s)
                   for s in SEVERITIES}
    return {"status": "measured", "converged": not items,
            "drift_count": len(items), "by_severity": by_severity,
            "items": items, "refused_protected": [],
            "source": "config startup lists vs startup entries",
            "verdict": ("Startup state matches config keep/disable "
                        "lists." if not items else
                        f"{len(items)} startup entr"
                        f"{'y' if len(items) == 1 else 'ies'} drifted "
                        f"from config keep/disable lists.")}


# ---------------------------------------------------------------------------
# Budget series derivation (only from data actually supplied)
# ---------------------------------------------------------------------------

def _derive_budget_series(boots, startup, network_analysis) -> dict:
    series: dict[str, list[dict]] = {}
    if boots:
        series["boot_sec"] = [{"time": b.get("Time"),
                               "value": float(b["TotalSec"])}
                              for b in boots]
        totals = [float(b["TotalSec"]) for b in boots]
        series["boot_median_sec"] = [{"value": t} for t in totals]
    if startup:
        series["startup_enabled"] = [{
            "value": sum(1 for e in startup if e.get("Enabled"))}]
    if network_analysis:
        endpoints = network_analysis.get("endpoints") or {}
        game = next((v for k, v in sorted(endpoints.items())
                     if k != "gateway" and v["idle"]["samples"] >= 10),
                    None)
        if game:
            idle = game["idle"]
            if idle["median_ms"] is not None:
                series["game_median_ms"] = [{"value": idle["median_ms"]}]
            if idle["jitter_ms"] is not None:
                series["game_jitter_ms"] = [{"value": idle["jitter_ms"]}]
            series["game_loss_pct"] = [{"value": idle["loss_pct"]}]
        worst = (network_analysis.get("bufferbloat") or {}).get("worst")
        if worst:
            series["bufferbloat_delta_p95_ms"] = [
                {"value": worst["delta_p95_ms"]}]
    return series


# ---------------------------------------------------------------------------
# The unified report
# ---------------------------------------------------------------------------

def build_health_report(*, boots=None, memory_rows=None, startup=None,
                        config=None, network_samples=None, audit=None,
                        background=None, idle_processes=None,
                        budget_series=None, desired=None, current=None,
                        generated: str | None = None, source: str = "data",
                        redact: bool = True, usernames=None,
                        computer_names=None) -> dict:
    """Combine every measurement into one verdict-first report dict.

    All inputs optional; missing inputs become explicit ``no-data``
    sections. Redacted by default -- pass ``redact=False`` only for a
    report that stays on the machine.
    """
    boots = boots or []
    memory_rows = memory_rows or []
    startup = startup or []
    config = config or {}
    network_samples = network_samples or []

    boot_summary = summarise_boots(boots)
    trends = analyse_memory(memory_rows)
    leaking = [t for t in trends
               if t["verdict"].startswith("growing")]
    network = (analyse_network(network_samples, audit, background)
               if network_samples else None)
    if network is not None:
        # Keep only non-identifying audit facts (band/signal/MTU);
        # SSID, gateway and DNS server addresses never enter a report
        # that is redacted-by-default and meant to be shareable.
        raw_audit = network.get("audit") or {}
        wifi = raw_audit.get("wifi") or {}
        network = {**network, "audit": {
            "wifi_band": wifi.get("band"),
            "wifi_signal_dbm": wifi.get("signal_dbm"),
            "mtu": raw_audit.get("mtu"),
            "network_profile": raw_audit.get("network_profile"),
        }}
    idle = audit_idle(idle_processes) if idle_processes else None
    budgets = budget_report(
        budget_series if budget_series is not None
        else _derive_budget_series(boots, startup, network))
    drift = (drift_summary(desired, current) if desired
             else _startup_drift(config, startup)
             or drift_summary(None, None))

    recs = [{"title": r.title, "action": r.action,
             "evidence": r.evidence, "confidence": r.confidence,
             "risk": r.risk, "category": "boot/memory"}
            for r in recommend(boot_summary, trends, startup, config)]
    if network:
        recs += [{"title": r["title"], "action": r["action"],
                  "evidence": r["evidence"],
                  "confidence": r["confidence"], "risk": r["risk"],
                  "category": "network"}
                 for r in network["recommendations"]]

    # -- verdict first: issues ranked by severity, then next actions ----
    issues: list[dict] = []
    def issue(severity, area, text):
        issues.append({"severity": severity, "area": area, "text": text})

    if drift["by_severity"]["critical"]:
        issue("critical", "drift",
              f"{drift['by_severity']['critical']} protected-path "
              f"attempt(s) in desired state were refused.")
    if drift["by_severity"]["high"]:
        issue("high", "drift",
              f"{drift['by_severity']['high']} high-severity drift "
              f"item(s): " + ", ".join(
                  i["path"] for i in drift["items"]
                  if i["severity"] == "high")[:160])
    for metric in budgets["breaches"]:
        b = next(x for x in budgets["budgets"] if x["metric"] == metric)
        issue("high" if metric in ("bufferbloat_delta_p95_ms",
                                   "game_loss_pct") else "medium",
              "budgets", b["verdict"])
    cp = boot_summary.get("change_point")
    if cp and cp["shift_sec"] > 0:
        issue("high", "boot", cp["verdict"])
    for trend in leaking:
        issue("medium", "memory",
              f"{trend['app']} growing {trend['slope_mb_per_day']:+.0f} "
              f"MB/day (recent median {trend['recent_median_mb']} MB) "
              f"-- possible leak.")
    worst_bloat = (network or {}).get("bufferbloat", {}).get("worst")
    if worst_bloat and worst_bloat["grade"] in ("D", "F") and \
            "bufferbloat_delta_p95_ms" not in budgets["breaches"]:
        issue("high", "network",
              f"Bufferbloat grade {worst_bloat['grade']} "
              f"(+{worst_bloat['delta_p95_ms']} ms p95 under load).")
    if idle and idle["actionable_bloat_mb"] >= 300:
        issue("medium", "idle",
              f"{idle['actionable_bloat_mb']} MB of idle RAM is "
              f"bloat-candidate (reversible via startup config).")

    order = {s: i for i, s in enumerate(SEVERITIES)}
    issues.sort(key=lambda i: order[i["severity"]])
    measured = bool(boots or memory_rows or network_samples
                    or idle_processes or budget_series)
    if not measured:
        status = "no-data"
        headline = ("No measurements supplied yet. Measure first: boot "
                    "history, memory samples, network probes -- then "
                    "this report can judge.")
    elif any(i["severity"] == "critical" for i in issues):
        status = "critical"
        headline = issues[0]["text"]
    elif issues:
        status = "attention"
        headline = issues[0]["text"]
    else:
        status = "healthy"
        headline = ("Measured state is within budgets and matches "
                    "desired state. Nothing to fix; keep measuring.")

    sections = {
        "boot": "measured" if boots else "no-data",
        "memory": "measured" if memory_rows else "no-data",
        "network": "measured" if network_samples else "no-data",
        "idle": "measured" if idle_processes else "no-data",
        "budgets": "measured" if budgets["measured"] else "no-data",
        "drift": drift["status"],
    }
    report = {
        "schema_version": SCHEMA_VERSION,
        "kind": "wintune-health-report",
        "tool_version": __version__,
        "generated": generated or datetime.now().isoformat(
            timespec="seconds"),
        "source": source,
        "redacted": bool(redact),
        "verdict": {
            "status": status,
            "headline": headline,
            "issues": issues,
            "issue_counts": {s: sum(1 for i in issues
                                    if i["severity"] == s)
                             for s in SEVERITIES},
            "next_actions": [r["action"] for r in recs[:3]],
            "budgets_score": budgets["score"],
        },
        # Flagged boots only: the full per-boot verdict list belongs in
        # the raw analysis, not a shareable summary report.
        "boot": {**{k: v for k, v in boot_summary.items()
                    if k != "verdicts"},
                 "flagged_boots": [v for v in boot_summary["verdicts"]
                                   if v["label"] in ("slow",
                                                     "regression")],
                 "totals_sec": [round(float(b["TotalSec"]), 1)
                                for b in boots][-60:]},
        "memory": {"trends": trends, "leaking": [t["app"]
                                                 for t in leaking]},
        "startup": {
            "entries": [{"name": e.get("Name"),
                         "enabled": bool(e.get("Enabled")),
                         "source": e.get("Source")} for e in startup],
            "enabled_count": sum(1 for e in startup if e.get("Enabled")),
            # Commands/paths are never copied into the report: names
            # and sources carry the diagnostic value without the leak.
        },
        "network": network or {"status": "no-data",
                               "verdict": "No network probes supplied."},
        "idle": idle or {"status": "no-data",
                         "verdict": "No idle process snapshot supplied."},
        "budgets": budgets,
        "drift": drift,
        "recommendations": recs[:10],
        "data_quality": {
            "sections": sections,
            "counts": {"boots": len(boots),
                       "memory_samples": len(memory_rows),
                       "startup_entries": len(startup),
                       "network_samples": len(network_samples),
                       "idle_processes": len(idle_processes or [])},
            "caveats": [
                "Culprit seconds overlap (parallel work): they rank "
                "culprits, they are not promised savings.",
                "ICMP probes proxy UDP game traffic; comparisons are "
                "trustworthy, absolute values approximate.",
                "A no-data section means not measured, never healthy.",
                "Recommendations are advice only; nothing was applied.",
            ],
        },
    }
    if redact:
        report = redact_report(report, usernames, computer_names)
        report["redacted"] = True
    return report


# ---------------------------------------------------------------------------
# Data-dir loading + synthetic demo
# ---------------------------------------------------------------------------

def load_data_dir(data_dir: str | Path) -> dict:
    """Discover WinTune data files in a directory (or its sample-data/).

    Recognised: boots.csv, memory.csv, startup.json, wintune.json /
    config.json, network-probes.csv, network-audit.json,
    network-background.json, idle-processes.json / processes.json,
    desired.json + current.json, budget-series.json. Missing files are
    simply absent inputs -- the report marks those sections no-data.
    """
    from .io import read_boots, read_json, read_memory
    from .network import read_probes

    root = Path(data_dir)
    if not root.is_dir():
        raise FileNotFoundError(
            f"data dir {str(root)!r} does not exist or is not a "
            f"directory (expected boots.csv / memory.csv / "
            f"network-probes.csv etc., or use --demo)")
    search = [root, root / "sample-data", root / "data"]

    def find(*names):
        for folder in search:
            for name in names:
                candidate = folder / name
                if candidate.is_file():
                    return candidate
        return None

    kwargs: dict = {"source": f"data-dir:{root.name}"}
    if (p := find("boots.csv")):
        kwargs["boots"], _ = read_boots(p)
    if (p := find("memory.csv")):
        kwargs["memory_rows"], _ = read_memory(p)
    if (p := find("startup.json")):
        kwargs["startup"] = read_json(p)
    if (p := find("wintune.json", "config.json")):
        kwargs["config"] = read_json(p)
    if (p := find("network-probes.csv", "probes.csv")):
        kwargs["network_samples"], _ = read_probes(p)
    if (p := find("network-audit.json", "audit.json")):
        kwargs["audit"] = read_json(p)
    if (p := find("network-background.json", "background.json")):
        kwargs["background"] = read_json(p)
    if (p := find("idle-processes.json", "processes.json", "idle.json")):
        kwargs["idle_processes"] = read_json(p)
    if (p := find("desired.json")):
        kwargs["desired"] = read_json(p)
    if (p := find("current.json")):
        kwargs["current"] = read_json(p)
    if (p := find("budget-series.json", "budgets.json")):
        kwargs["budget_series"] = read_json(p)
    return kwargs


def demo_health_report(generated: str | None = None) -> dict:
    """Full report from the planted synthetic story (all sections live).

    Boot regression + memory leak (sample.py), evening bufferbloat
    (network demo), budgets/idle/drift (vision demo synthetics) -- so
    the demo dashboard shows every section with something true to find.
    """
    from .io import read_boots, read_json, read_memory
    from .network import generate_network_demo, read_probes
    from .sample import generate
    from .vision_demo import (synthetic_budget_series,
                              synthetic_idle_processes, synthetic_state)

    with tempfile.TemporaryDirectory() as tmp:
        paths = generate(Path(tmp) / "sample-data")
        boots, _ = read_boots(paths["boots"])
        memory, _ = read_memory(paths["memory"])
        startup = read_json(paths["startup"])
        config = read_json(paths["config"])
        net = generate_network_demo(Path(tmp) / "network")
        samples, _ = read_probes(net["probes"])
        audit = read_json(net["audit"])
        background = read_json(net["background"])
    desired, current = synthetic_state()
    return build_health_report(
        boots=boots, memory_rows=memory, startup=startup, config=config,
        network_samples=samples, audit=audit, background=background,
        idle_processes=synthetic_idle_processes(),
        budget_series=synthetic_budget_series(),
        desired=desired, current=current,
        generated=generated, source="synthetic-demo", redact=True)


# ---------------------------------------------------------------------------
# HTML dashboard (self-contained: inline CSS/SVG, zero external assets)
# ---------------------------------------------------------------------------

_CSS = """
:root{--bg:#f6f7f9;--panel:#fff;--line:#dde2ea;--text:#161a20;--muted:#5d6878;
--ok:#1d9e6c;--warn:#b8860b;--bad:#d64545;--accent:#3b7bff;--band:#3b7bff22}
@media(prefers-color-scheme:dark){:root{--bg:#0f1216;--panel:#171b21;
--line:#262c35;--text:#e6e9ee;--muted:#8a94a3;--band:#4c8dff2a}}
*{box-sizing:border-box}body{margin:0;font:14px/1.55 "Segoe UI",system-ui,sans-serif;
background:var(--bg);color:var(--text)}
header,main{padding:20px clamp(16px,4vw,36px)}main{padding-top:0;display:grid;
gap:16px;grid-template-columns:repeat(auto-fit,minmax(min(430px,100%),1fr))}
h1{margin:0;font-size:22px}h2{font-size:13px;margin:0 0 12px;color:var(--muted);
text-transform:uppercase;letter-spacing:.8px}
section{background:var(--panel);border:1px solid var(--line);border-radius:10px;
padding:18px 20px}.wide{grid-column:1/-1}.muted{color:var(--muted)}
.verdict{font-size:17px;font-weight:600;margin:10px 0 4px}
.pill{font-size:11px;font-weight:700;padding:1px 8px;border-radius:10px;
border:1px solid var(--line);white-space:nowrap}
.critical,.high{color:var(--bad)}.medium{color:var(--warn)}
.low,.healthy{color:var(--ok)}
.kpis{display:flex;gap:28px;flex-wrap:wrap}.kpi b{display:block;font-size:25px}
.kpi span{color:var(--muted);font-size:12px}
table{width:100%;border-collapse:collapse}td,th{padding:6px 8px;
border-top:1px solid var(--line);text-align:left;vertical-align:top}
.num{text-align:right;font-variant-numeric:tabular-nums}
svg{width:100%;height:auto}.bar{fill:var(--accent)}.band{fill:var(--band)}
.axis{fill:var(--muted);font-size:11px}
.rec{border-top:1px solid var(--line);padding:10px 0}.rec:first-of-type{border-top:0}
ul{margin:6px 0;padding-left:20px}
@media print{body{background:#fff}section{break-inside:avoid}}
"""


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def _boot_svg(report: dict) -> str:
    totals = report["boot"].get("totals_sec") or []
    if len(totals) < 2:
        return '<p class="muted">No boot history measured.</p>'
    w, h, left, bottom, top = 920, 220, 40, 190, 14
    ymax = max(totals) * 1.15
    bw = max(3.0, (w - left - 12) / len(totals))
    scale = (bottom - top) / ymax
    med = report["boot"].get("median_sec")
    parts = [f'<svg viewBox="0 0 {w} {h}" role="img" '
             f'aria-label="Boot time, last {len(totals)} boots">']
    if med:
        y = bottom - med * scale
        parts.append(f'<rect x="{left}" y="{y - 8:.0f}" '
                     f'width="{w - left - 12}" height="16" class="band"/>'
                     f'<text x="{w - 10}" y="{y - 12:.0f}" class="axis" '
                     f'text-anchor="end">median {med:g}s</text>')
    for i, total in enumerate(totals):
        x = left + i * bw + 1
        parts.append(f'<rect x="{x:.0f}" y="{bottom - total * scale:.0f}" '
                     f'width="{max(2, bw - 2):.0f}" '
                     f'height="{total * scale:.0f}" class="bar">'
                     f'<title>{total:g}s</title></rect>')
    parts.append(f'<text x="4" y="{bottom:.0f}" class="axis">0s</text>'
                 f'<text x="4" y="{top + 8}" class="axis">'
                 f'{ymax / 1.15:.0f}s</text></svg>')
    return "".join(parts)


def render_health_dashboard(report: dict) -> str:
    """Verdict-first HTML for a health report. No external assets."""
    v = report["verdict"]
    boot = report["boot"]
    budgets = report["budgets"]
    drift = report["drift"]
    network = report["network"]
    idle = report["idle"]

    issues = "".join(
        f'<li><span class="pill {_esc(i["severity"])}">'
        f'{_esc(i["severity"])}</span> <b>{_esc(i["area"])}</b> '
        f'{_esc(i["text"])}</li>' for i in v["issues"]) \
        or "<li>No issues in the measured sections.</li>"
    actions = "".join(f"<li>{_esc(a)}</li>" for a in v["next_actions"]) \
        or "<li>Keep measuring; re-check after the next change.</li>"

    worst = (network.get("bufferbloat") or {}).get("worst") \
        if isinstance(network, dict) else None
    kpis = [
        (f"{boot['recent_median_sec']}s"
         if boot.get("recent_median_sec") is not None else "n/a",
         "median, last 5 boots"),
        (budgets["score"].split(" budgets")[0], "budgets within SLO"),
        (f"grade {worst['grade']}" if worst else "n/a", "bufferbloat"),
        (str(drift["drift_count"]), "drifted keys"),
        (f"{idle['total_idle_ram_mb']} MB"
         if idle.get("total_idle_ram_mb") is not None else "n/a",
         "idle RAM footprint"),
    ]
    kpi_html = "".join(
        f'<div class="kpi"><b>{_esc(val)}</b><span>{_esc(label)}</span></div>'
        for val, label in kpis)

    budget_rows = "".join(
        f'<tr><td>{_esc(b["label"])}</td>'
        f'<td><span class="pill '
        f'{"high" if b["status"] == "breach" else "low"}">'
        f'{_esc(b["status"])}</span></td>'
        f'<td class="muted">{_esc(b["verdict"])}</td></tr>'
        for b in budgets["budgets"] if b["status"] != "no-data") \
        or '<tr><td class="muted">No budgets measured yet.</td></tr>'

    drift_rows = "".join(
        f'<tr><td>{_esc(i["path"])}</td>'
        f'<td><span class="pill {_esc(i["severity"])}">'
        f'{_esc(i["severity"])}</span></td>'
        f'<td class="muted">{_esc(i["actual"])} -&gt; '
        f'{_esc(i["desired"])}</td></tr>'
        for i in drift["items"][:15]) \
        or f'<tr><td class="muted">{_esc(drift["verdict"])}</td></tr>'

    mem_rows = "".join(
        f'<tr><td>{_esc(t["app"])}</td>'
        f'<td class="num">{t["recent_median_mb"]} MB</td>'
        f'<td class="num">{t["slope_mb_per_day"]:+.0f} MB/day</td>'
        f'<td class="muted">{_esc(t["verdict"])}</td></tr>'
        for t in report["memory"]["trends"] if t["app"] != "_InUse") \
        or '<tr><td class="muted">No memory samples measured.</td></tr>'

    net_rows = ""
    if isinstance(network, dict) and network.get("endpoints"):
        for name, data in sorted(network["endpoints"].items()):
            a = data["idle"] if data["idle"]["samples"] else data["all"]
            net_rows += (
                f'<tr><td>{_esc(name)}</td>'
                f'<td class="num">{_esc(a["median_ms"])} ms</td>'
                f'<td class="num">{_esc(a["p95_ms"])} ms</td>'
                f'<td class="num">{_esc(a["jitter_ms"])} ms</td>'
                f'<td class="num">{_esc(a["loss_pct"])}%</td>'
                f'<td>{_esc(a["grade"])}</td></tr>')
    net_rows = net_rows or ('<tr><td class="muted">No network probes '
                            'measured.</td></tr>')

    idle_rows = "".join(
        f'<tr><td>{_esc(f["name"])}</td><td>{_esc(f["category"])}</td>'
        f'<td class="num">{f["ram_mb"]:.0f} MB</td>'
        f'<td class="muted">{_esc(f["suggestion"])}</td></tr>'
        for f in (idle.get("findings") or [])[:10]) \
        or f'<tr><td class="muted">{_esc(idle.get("verdict", ""))}</td></tr>'

    rec_html = "".join(
        f'<div class="rec"><b>{_esc(r["title"])}</b> '
        f'<span class="pill">{_esc(r["category"])} / '
        f'{_esc(r["confidence"])} confidence</span>'
        f'<div>{_esc(r["action"])}</div>'
        f'<div class="muted">Evidence: {_esc(r["evidence"])}</div></div>'
        for r in report["recommendations"]) \
        or '<p class="muted">Nothing to suggest from the measured data.</p>'

    sections_line = ", ".join(
        f"{name}: {state}" for name, state
        in report["data_quality"]["sections"].items())
    caveats = "".join(f"<li>{_esc(c)}</li>"
                      for c in report["data_quality"]["caveats"])

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WinTune health report</title><style>{_CSS}</style></head><body>
<header><h1>WinTune health report</h1>
<div class="muted">Generated {_esc(report["generated"])} &middot;
source {_esc(report["source"])} &middot; WinTune Next
{_esc(report["tool_version"])} &middot; offline file, redacted,
nothing applied</div>
<p class="verdict"><span class="pill {_esc(v["status"])}">
{_esc(v["status"])}</span> {_esc(v["headline"])}</p>
<div class="kpis">{kpi_html}</div></header>
<main>
<section><h2>Issues, worst first</h2><ul>{issues}</ul>
<h2>Next actions</h2><ul>{actions}</ul></section>
<section><h2>Performance budgets</h2>
<table>{budget_rows}</table></section>
<section class="wide"><h2>Boot time</h2>{_boot_svg(report)}
<p class="muted">{_esc((boot.get("change_point") or {}).get("verdict")
or "No boot regime shift detected.")}</p></section>
<section><h2>Network (idle)</h2>
<p>{_esc(network.get("verdict", ""))}</p>
<table><tr><th>Endpoint</th><th class="num">Median</th>
<th class="num">p95</th><th class="num">Jitter</th>
<th class="num">Loss</th><th>Grade</th></tr>{net_rows}</table></section>
<section><h2>Drift from desired state</h2>
<p>{_esc(drift["verdict"])}</p>
<table>{drift_rows}</table></section>
<section><h2>Memory by app (trend, not snapshot)</h2>
<table>{mem_rows}</table></section>
<section><h2>Idle footprint</h2>
<p>{_esc(idle.get("verdict", ""))}</p>
<table>{idle_rows}</table></section>
<section class="wide"><h2>Recommendations (advice only, dry-run first)</h2>
{rec_html}</section>
<section class="wide"><h2>Data quality</h2>
<p class="muted">{_esc(sections_line)}</p><ul>{caveats}</ul></section>
</main></body></html>
"""


def write_health_report(report: dict, out_dir: str | Path,
                        dashboard_name: str = "dashboard.html"
                        ) -> dict[str, Path]:
    """Write health-report.json + the HTML dashboard into ``out_dir``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "health-report.json"
    html_path = out / dashboard_name
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    html_path.write_text(render_health_dashboard(report),
                         encoding="utf-8")
    return {"json": json_path, "html": html_path}
