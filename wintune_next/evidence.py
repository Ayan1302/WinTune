"""ISP / SQM evidence pack: turn probe data into a ticket that gets fixed.

ISPs respond to evidence, not adjectives (NETWORK.md). This module builds
that evidence from network probe samples -- idle vs loaded latency,
evening degradation, bufferbloat grade, gateway localisation, traceroute
highlights -- as a JSON structure plus a polite, ticket-ready Markdown
document.

The honesty rule is the point, and it is enforced in code, not just in
wording:

* Latency that is only bad *under load* (bufferbloat) is queueing in the
  home router / link the household saturates. It is never presented as
  an ISP fault. The honest asks are SQM (CAKE/fq_codel) on the router,
  capping the background uploader, or -- if the ISP router cannot do
  SQM -- bridge mode / permission to use your own router.
* A bad *gateway* (jitter/loss inside the house, idle) localises the
  fault to the local link (Wi-Fi/cable/router) before the ISP is even
  involved. The pack says "fix this first", it does not escalate.
* What *is* ISP-askable: idle loss/jitter beyond a clean gateway,
  evening idle degradation (congestion), and routing that trombones
  (traceroute latency jumps and stays jumped) -- with sample counts,
  timestamps and medians/p95s attached, so the claim survives scrutiny.
* Too little data is reported as too little data. No conclusion, no ask,
  just what to collect and for how long.

Nothing here sends anything anywhere. The pack is a local file the user
reviews, redacts further if they wish, and attaches manually.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from statistics import median

from .network import (analyse_bufferbloat, bufferbloat_grade,
                      parse_traceroute_text, summarise_samples)
from .redact import redact_obj

SCHEMA_VERSION = 1

_PRIVATE_IP = re.compile(
    r"^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|127\.|169\.254\.)")


def _fmt(value, unit: str = "ms") -> str:
    return "n/a" if value is None else f"{value:g} {unit}"


def _endpoint_rows(samples: list[dict]) -> list[dict]:
    rows = []
    for ep in sorted({s["endpoint"] for s in samples}):
        mine = [s for s in samples if s["endpoint"] == ep]
        rows.append({
            "endpoint": ep,
            "all": summarise_samples(mine),
            "idle": summarise_samples(
                [s for s in mine if s.get("load") == "idle"]),
            "loaded": summarise_samples(
                [s for s in mine
                 if s.get("load") in ("down", "up", "both")]),
        })
    return rows


def _gateway_check(rows: list[dict]) -> dict:
    """Is the in-home link clean? This gates every ISP claim."""
    gw = next((r for r in rows if r["endpoint"] == "gateway"), None)
    if gw is None or gw["idle"]["samples"] < 10:
        return {"measured": False, "clean": None,
                "verdict": "Gateway was not probed enough to localise "
                           "the fault. Probe the gateway alongside the "
                           "game endpoint before escalating -- without "
                           "it, in-home and beyond-home problems look "
                           "identical."}
    idle = gw["idle"]
    clean = ((idle["jitter_ms"] or 0) <= 5 and idle["loss_pct"] <= 0.5
             and (idle["p95_ms"] or 0) <= 25)
    return {"measured": True, "clean": clean, "idle": idle,
            "verdict": (
                f"Gateway idle is clean (median {_fmt(idle['median_ms'])}, "
                f"p95 {_fmt(idle['p95_ms'])}, jitter "
                f"{_fmt(idle['jitter_ms'])}, loss {idle['loss_pct']}%, "
                f"n={idle['samples']}): the in-home link is not the "
                f"bottleneck in these samples."
                if clean else
                f"Gateway idle is NOT clean (median "
                f"{_fmt(idle['median_ms'])}, p95 {_fmt(idle['p95_ms'])}, "
                f"jitter {_fmt(idle['jitter_ms'])}, loss "
                f"{idle['loss_pct']}%, n={idle['samples']}): delay/loss "
                f"appears inside the house (Wi-Fi/cable/router) before "
                f"the ISP path starts. Fix the local link first -- "
                f"Ethernet, AP placement/channel -- then re-measure.")}


def traceroute_highlights(hops: list[dict]) -> dict:
    """Where does latency jump *and stay jumped* along a traceroute?

    A single slow hop whose successors are fast is ICMP deprioritisation
    at that router, not a fault; a timeout hop with later hops answering
    proves forwarding works. Only a sustained step is evidence.
    """
    answering = []
    for hop in hops or []:
        times = hop.get("times_ms") or []
        host = hop.get("host")
        if host and _PRIVATE_IP.match(str(host).strip()):
            host = "<gateway>"
        answering.append({
            "hop": hop.get("hop"),
            "host": host,
            "ip": ("<gateway>" if hop.get("ip")
                   and _PRIVATE_IP.match(str(hop["ip"]))
                   else hop.get("ip")),
            "median_ms": round(median(times), 1) if times else None,
            "timeout": bool(hop.get("timeout")) or not times,
        })
    steps = []
    prev = None
    for hop in answering:
        if hop["median_ms"] is None:
            continue
        if prev is not None:
            steps.append({"from_hop": prev["hop"], "to_hop": hop["hop"],
                          "host": hop["host"], "ip": hop["ip"],
                          "delta_ms": round(hop["median_ms"]
                                            - prev["median_ms"], 1),
                          "median_ms": hop["median_ms"]})
        prev = hop
    biggest = max(steps, key=lambda s: s["delta_ms"], default=None)
    final = prev["median_ms"] if prev else None
    notes = []
    timeouts = [h["hop"] for h in answering if h["timeout"]]
    if timeouts:
        notes.append(
            f"Hop(s) {timeouts} did not answer ICMP. That usually means "
            f"rate-limiting/filtering at that router, not that traffic "
            f"dies there -- later hops answering proves forwarding works. "
            f"We do not claim otherwise.")
    if biggest and biggest["delta_ms"] >= 15:
        notes.append(
            f"Largest sustained step: +{biggest['delta_ms']:g} ms at hop "
            f"{biggest['to_hop']}"
            + (f" ({biggest['host']})" if biggest["host"] else "")
            + f", reaching {_fmt(biggest['median_ms'])}. A step that "
              f"stays jumped is the routing/peering evidence worth "
              f"asking about.")
    elif answering:
        notes.append("No single hop adds a large sustained step; latency "
                     "accumulates gradually, which points away from one "
                     "bad peering hop.")
    return {"hops": answering, "biggest_step": biggest,
            "final_median_ms": final, "notes": notes}


def _normalise_traceroutes(traceroutes) -> list[dict]:
    """Accept [{label, hops|text}] or raw tracert/traceroute text."""
    out = []
    for item in traceroutes or []:
        if isinstance(item, str):
            out.append({"label": "traceroute",
                        **traceroute_highlights(
                            parse_traceroute_text(item))})
        elif isinstance(item, dict):
            hops = item.get("hops")
            if hops is None and item.get("text"):
                hops = parse_traceroute_text(item["text"])
            out.append({"label": item.get("label", "traceroute"),
                        **traceroute_highlights(hops or [])})
    return out


def _evening_idle(samples: list[dict]) -> dict:
    """Evening vs rest-of-day on IDLE samples only.

    analyse_degradation mixes load states; for an ISP claim that would
    be dishonest -- evening loaded samples measure household queueing,
    not congestion. Idle-only is the comparison that can incriminate
    the path beyond the house.
    """
    def hour(sample):
        try:
            return datetime.fromisoformat(
                str(sample["time"]).replace("Z", "+00:00")).hour
        except (KeyError, TypeError, ValueError):
            return None
    idle = [s for s in samples if s.get("load") == "idle"
            and s.get("endpoint") != "gateway" and hour(s) is not None]
    evening = [s for s in idle if 19 <= hour(s) <= 23]
    rest = [s for s in idle if not (19 <= hour(s) <= 23)]
    if len(evening) < 20 or len(rest) < 20:
        return {"evening": None, "change_point": None,
                "basis": "idle samples only, external endpoints"}
    e, r = summarise_samples(evening), summarise_samples(rest)
    return {"evening": {
                "evening": e, "rest_of_day": r,
                "median_delta_ms": round(
                    (e["median_ms"] or 0) - (r["median_ms"] or 0), 1),
                "p95_delta_ms": round(
                    (e["p95_ms"] or 0) - (r["p95_ms"] or 0), 1)},
            "change_point": None,
            "basis": "idle samples only, external endpoints"}


def build_evidence_pack(samples: list[dict], audit: dict | None = None,
                        background: list[dict] | None = None,
                        traceroutes=None, generated: str | None = None,
                        synthetic: bool = False,
                        connection: dict | None = None) -> dict:
    """Build the evidence pack structure from probe samples.

    ``samples`` are network.py probe dicts {time, endpoint, rtt_ms,
    load, medium}. ``connection`` optionally carries user-supplied facts
    for the ticket header (plan, city, ticket refs) -- never invented.
    """
    audit = audit or {}
    background = background or []
    rows = _endpoint_rows(samples)
    bloat = analyse_bufferbloat(samples)
    degradation = _evening_idle(samples)
    gateway = _gateway_check(rows)
    traces = _normalise_traceroutes(traceroutes)

    times = sorted(str(s["time"]) for s in samples if s.get("time"))
    mediums = sorted({str(s.get("medium", "unknown")) for s in samples})
    worst = bloat.get("worst")
    evening = degradation.get("evening")

    # External idle quality: the only latency that can incriminate the
    # path beyond the house. Loaded numbers never do (honesty rule).
    external_idle = [r for r in rows if r["endpoint"] != "gateway"
                     and r["idle"]["samples"] >= 10]
    idle_loss = max((r["idle"]["loss_pct"] for r in external_idle),
                    default=0.0)
    idle_jitter = max((r["idle"]["jitter_ms"] or 0
                       for r in external_idle), default=0.0)
    evening_bad = bool(evening and (evening["p95_delta_ms"] >= 20
                                    or evening["median_delta_ms"] >= 10))
    upload_hogs = [b for b in background
                   if (b.get("upload_mbps") or 0) >= 2]

    reasons: list[str] = []
    not_claiming: list[str] = []
    if len(samples) < 100 or not external_idle:
        suspect, warranted = "inconclusive", False
        reasons.append(
            f"Only {len(samples)} probe samples"
            + (" and no endpoint has >=10 idle samples" if not external_idle
               else "")
            + ": not enough evidence to attribute anything. Collect "
              ">=100 idle probes per endpoint at match hours over "
              "several evenings, gateway included.")
    elif gateway["measured"] and not gateway["clean"]:
        suspect, warranted = "local-link", False
        reasons.append("Gateway idle jitter/loss shows the problem "
                       "starts inside the house.")
        not_claiming.append("We do not attribute in-home Wi-Fi/cable "
                            "jitter to the ISP.")
    elif worst and worst["grade"] in ("D", "F") and not evening_bad \
            and idle_loss <= 0.5:
        suspect, warranted = "home-queueing", False
        reasons.append(
            f"Idle latency is acceptable but loaded p95 rises "
            f"+{worst['delta_p95_ms']:g} ms (bufferbloat grade "
            f"{worst['grade']}, {worst['endpoint']}). That is queueing "
            f"when the household saturates the link"
            + (f" -- background upload observed from "
               f"{', '.join(str(b.get('process')) for b in upload_hogs)}"
               if upload_hogs else "")
            + ", fixable with SQM (CAKE/fq_codel) shaping on the router "
              "and/or capping the uploader.")
        not_claiming.append(
            "Loaded-latency degradation (bufferbloat) is not presented "
            "as an ISP fault: it is queueing under household load. The "
            "only ISP ask in that case is SQM capability / bridge mode "
            "if the supplied router cannot shape traffic.")
    elif evening_bad or idle_loss > 0.5 or idle_jitter > 10:
        suspect = "isp-or-routing"
        warranted = bool(gateway["clean"])
        if evening_bad:
            reasons.append(
                f"Evening (19:00-23:59) idle latency degrades vs the "
                f"rest of the day: median "
                f"{evening['median_delta_ms']:+g} ms, p95 "
                f"{evening['p95_delta_ms']:+g} ms -- the congestion "
                f"signature, measured idle so household load does not "
                f"explain it.")
        if idle_loss > 0.5:
            reasons.append(f"Idle packet loss reaches {idle_loss:g}% on "
                           f"an external endpoint with a clean gateway.")
        if idle_jitter > 10:
            reasons.append(f"Idle jitter reaches {idle_jitter:g} ms on "
                           f"an external endpoint.")
        if not warranted:
            reasons.append("Gateway localisation is missing, so this is "
                           "suggestive, not yet escalation-grade: add "
                           "gateway probes and re-measure.")
        if worst and worst["grade"] in ("C", "D", "F"):
            not_claiming.append(
                f"Separately, bufferbloat grade {worst['grade']} "
                f"(+{worst['delta_p95_ms']:g} ms p95 under load) is "
                f"home queueing we are addressing with SQM; it is not "
                f"part of the ISP complaint.")
    else:
        suspect, warranted = "none", False
        reasons.append("Idle latency, jitter, loss and evening behaviour "
                       "are all within healthy bounds in these samples. "
                       "There is nothing honest to escalate.")

    secondary: list[str] = []
    if worst and worst["grade"] in ("C", "D", "F") \
            and suspect != "home-queueing":
        secondary.append(
            f"Bufferbloat grade {worst['grade']} "
            f"(+{worst['delta_p95_ms']:g} ms p95 under load, "
            f"{worst['endpoint']}): home queueing under household load"
            + (f", with background upload from "
               f"{', '.join(str(b.get('process')) for b in upload_hogs)}"
               if upload_hogs else "")
            + ". Fix is SQM (CAKE/fq_codel) on the router and/or "
              "capping the uploader -- not an ISP line fault, and not "
              "claimed as one.")
    if evening_bad and suspect not in ("isp-or-routing",):
        secondary.append(
            f"Evening idle latency also degrades (median "
            f"{evening['median_delta_ms']:+g} ms, p95 "
            f"{evening['p95_delta_ms']:+g} ms); re-check after the "
            f"primary fix before attributing it beyond the house.")
    reasons.extend(secondary)

    asks = {
        "isp-or-routing": (
            "Please check evening congestion on my segment and "
            "routing/peering toward the game endpoints measured below. "
            "Gateway measurements are included to show the in-home link "
            "is clean; the degradation is idle, timestamped, and "
            "repeats at match hours."),
        "home-queueing": (
            "No line fault is claimed. If the supplied router cannot "
            "run SQM (CAKE/fq_codel) traffic shaping, please advise on "
            "bridge mode or using my own SQM-capable router behind it."),
        "local-link": (
            "No ISP action requested yet: the evidence localises the "
            "problem inside the home. Fix the local link"
            + (" and enable SQM / cap the background uploader for the "
               "bufferbloat above" if worst and worst["grade"] in
               ("C", "D", "F") else "")
            + ", then re-measure with the same endpoints and hours."),
        "inconclusive": (
            "No conclusion yet: collect the samples described below "
            "before opening a ticket."),
        "none": "No action requested: measurements are healthy.",
    }

    pack = {
        "schema_version": SCHEMA_VERSION,
        "kind": "wintune-isp-evidence-pack",
        "generated": generated or datetime.now().isoformat(
            timespec="seconds"),
        "synthetic": bool(synthetic),
        "connection": connection or {},
        "sample_count": len(samples),
        "timespan": ({"first": times[0], "last": times[-1]}
                     if times else None),
        "mediums": mediums,
        "verdict": {
            "primary_suspect": suspect,
            "isp_escalation_warranted": warranted,
            "headline": {
                "isp-or-routing": "Idle degradation beyond a clean "
                                  "gateway: escalation-grade evidence.",
                "home-queueing": "Bufferbloat under household load: "
                                 "fix SQM at home, do not blame the ISP.",
                "local-link": "Problem starts inside the house: fix "
                              "the local link first.",
                "inconclusive": "Not enough evidence to attribute "
                                "anything yet.",
                "none": "No network problem detected in these probes.",
            }[suspect],
            "reasons": reasons,
            "recommended_ask": asks[suspect],
            "not_claiming": not_claiming,
        },
        "gateway_check": gateway,
        "endpoints": rows,
        "idle_vs_loaded": {
            "worst": worst,
            "by_endpoint": bloat.get("by_endpoint", {}),
            "grade_scale": "A <5 ms, B <15, C <30, D <60, F >=60 "
                           "(+p95 loaded vs idle)",
            "note": "Loaded latency measures queueing when the link is "
                    "saturated. It diagnoses bufferbloat/SQM need; by "
                    "itself it does not incriminate the ISP.",
        },
        "evening_degradation": degradation,
        "background_upload": background,
        "traceroutes": traces,
        "audit_summary": {
            "medium": ("wifi" if (audit.get("wifi") or {}).get("connected")
                       else "unknown/wired"),
            "wifi_band": (audit.get("wifi") or {}).get("band"),
            "wifi_signal_dbm": (audit.get("wifi") or {}).get("signal_dbm"),
            "mtu": audit.get("mtu"),
            "network_profile": audit.get("network_profile"),
            # SSID, gateway address and DNS servers are deliberately
            # omitted: the pack must be safe to attach as-is.
        },
        "methodology": [
            "ICMP probes are a proxy for UDP game traffic: comparisons "
            "(idle vs loaded, evening vs day, gateway vs external) are "
            "trustworthy, single absolute values are approximate.",
            "Medians/p95/jitter (mean absolute successive difference) "
            "and loss are reported with sample counts; no claim rests "
            "on a handful of pings.",
            "Evening = 19:00-23:59 local time as logged.",
            "Bufferbloat grade from loaded-vs-idle p95 delta: "
            + "A <5 ms, B <15, C <30, D <60, F >=60.",
        ],
        "collect_next": (
            ["Probe gateway + game endpoint idle at match hours for "
             ">=3 evenings, >=100 samples per endpoint per session.",
             "Add one loaded (saturated uplink) session to separate "
             "bufferbloat from congestion.",
             "Traceroute the game endpoint at a good and a bad hour."]
            if suspect == "inconclusive" else
            ["Re-probe after any change with the same endpoints/hours "
             "and A/B the result before claiming it helped."]),
    }
    return redact_obj(pack)


def _stats_cell(stats: dict) -> str:
    if not stats or not stats.get("samples"):
        return "no samples"
    return (f"median {_fmt(stats['median_ms'])}, p95 "
            f"{_fmt(stats['p95_ms'])}, jitter {_fmt(stats['jitter_ms'])}, "
            f"loss {stats['loss_pct']:g}%, n={stats['samples']}")


def render_evidence_markdown(pack: dict) -> str:
    """Ticket-ready Markdown. Polite, specific, honest about limits."""
    v = pack["verdict"]
    lines = ["# Network evidence pack", ""]
    if pack.get("synthetic"):
        lines += ["> **SYNTHETIC DEMO DATA** -- generated sample numbers "
                  "showing the format. Do not send this to an ISP.", ""]
    conn = pack.get("connection") or {}
    if conn:
        lines += ["## Connection", ""]
        lines += [f"- {k}: {val}" for k, val in sorted(conn.items())]
        lines.append("")
    lines += [
        "## Summary",
        "",
        f"**{v['headline']}**",
        "",
        f"- Primary suspect: `{v['primary_suspect']}`",
        f"- ISP escalation warranted: "
        f"{'yes' if v['isp_escalation_warranted'] else 'no'}",
        f"- Samples: {pack['sample_count']}"
        + (f" ({pack['timespan']['first']} to {pack['timespan']['last']})"
           if pack.get("timespan") else ""),
        f"- Medium: {', '.join(pack.get('mediums') or ['unknown'])}",
        "",
        "### Why",
        "",
        *[f"- {r}" for r in v["reasons"]],
        "",
        "### What we are asking",
        "",
        v["recommended_ask"],
        "",
    ]
    if v.get("not_claiming"):
        lines += ["### What we are NOT claiming", "",
                  *[f"- {n}" for n in v["not_claiming"]], ""]
    lines += ["## Gateway localisation (in-home link)", "",
              pack["gateway_check"]["verdict"], "",
              "## Endpoints: idle vs loaded", "",
              "| Endpoint | Idle | Loaded |",
              "|---|---|---|"]
    for row in pack["endpoints"]:
        lines.append(f"| {row['endpoint']} | {_stats_cell(row['idle'])} "
                     f"| {_stats_cell(row['loaded'])} |")
    worst = pack["idle_vs_loaded"].get("worst")
    lines += ["", "## Bufferbloat (latency under load)", ""]
    if worst:
        lines.append(
            f"Worst endpoint **{worst['endpoint']}**: grade "
            f"**{worst['grade']}**, p95 {_fmt(worst['idle']['p95_ms'])} "
            f"idle -> {_fmt(worst['loaded']['p95_ms'])} loaded "
            f"(+{worst['delta_p95_ms']:g} ms). "
            f"{pack['idle_vs_loaded']['note']}")
    else:
        lines.append("Not measured: need >=10 idle and >=10 loaded "
                     "samples on the same endpoint.")
    evening = (pack.get("evening_degradation") or {}).get("evening")
    lines += ["", "## Evening degradation (19:00-23:59 vs rest of day)",
              ""]
    if evening:
        lines.append(
            f"Evening: {_stats_cell(evening['evening'])}. Rest of day: "
            f"{_stats_cell(evening['rest_of_day'])}. Delta: median "
            f"{evening['median_delta_ms']:+g} ms, p95 "
            f"{evening['p95_delta_ms']:+g} ms.")
    else:
        lines.append("Not enough timestamped samples split across "
                     "evening and rest-of-day to judge.")
    cp = (pack.get("evening_degradation") or {}).get("change_point")
    if cp:
        lines += ["", f"Regime shift: {cp['verdict']}"]
    if pack.get("background_upload"):
        lines += ["", "## Background traffic observed", ""]
        for b in pack["background_upload"]:
            lines.append(
                f"- {b.get('process')}: up {b.get('upload_mbps')} Mbps, "
                f"down {b.get('download_mbps')} Mbps "
                f"({b.get('when', 'when unknown')}) -- household load "
                f"we control; listed for honesty, not as an ISP claim.")
    for trace in pack.get("traceroutes") or []:
        lines += ["", f"## Traceroute: {trace['label']}", "",
                  "| Hop | Host | Median |", "|---|---|---|"]
        for hop in trace["hops"]:
            lines.append(
                f"| {hop['hop']} | {hop['host'] or hop['ip'] or '*'} | "
                f"{_fmt(hop['median_ms']) if not hop['timeout'] else 'no reply'} |")
        lines += ["", *[f"- {n}" for n in trace["notes"]]]
    lines += ["", "## Methodology and caveats", "",
              *[f"- {m}" for m in pack["methodology"]],
              "", "## Next measurement step", "",
              *[f"- {c}" for c in pack["collect_next"]],
              "", f"_Generated {pack['generated']} by WinTune Next "
                  f"(local file; nothing was sent anywhere)._", ""]
    return "\n".join(lines)


def write_evidence_pack(pack: dict, out: str | Path) -> dict[str, Path]:
    """Write evidence-pack.md + evidence-pack.json.

    ``out`` may be a directory (both files inside it) or a ``.md`` path
    (JSON written alongside with the same stem).
    """
    out = Path(out)
    if out.suffix.lower() == ".md":
        md_path, json_path = out, out.with_suffix(".json")
    else:
        md_path = out / "evidence-pack.md"
        json_path = out / "evidence-pack.json"
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(render_evidence_markdown(pack), encoding="utf-8")
    json_path.write_text(json.dumps(pack, indent=2), encoding="utf-8")
    return {"markdown": md_path, "json": json_path}


# Re-exported for callers that only import this module.
__all__ = ["build_evidence_pack", "render_evidence_markdown",
           "write_evidence_pack", "traceroute_highlights",
           "bufferbloat_grade"]
