"""Network / internet analytics for gaming (CS2, Valorant).

Same philosophy as the rest of WinTune Next: measure -> decide -> apply
with undo -> watch drift. This module only measures and recommends; it
never changes a setting, and its recommendation engine is hard-filtered
against the placebo "latency fix" genre (see MYTHS and
``is_forbidden_recommendation``).

What actually decides how CS2 / Valorant feel, in order:

1. **Jitter and loss**, not headline ping. Valorant runs 128-tick servers
   (a tick every ~7.8 ms) and CS2 uses subtick input on 64-tick servers;
   both interpolate/extrapolate around your packets. A rock-steady 45 ms
   plays better than 25 ms that spikes to 120 ms twice a minute.
2. **Latency under load (bufferbloat).** Game traffic is tiny
   (~0.1-0.5 Mbps). It only suffers when something else fills the pipe
   and your packets queue behind bulk uploads/downloads in an oversized
   router/ISP buffer. That queueing delay -- not bandwidth -- is the
   classic "ping fine in speed test, rubber-banding in match" cause.
3. **The local link.** Wi-Fi retransmissions and power-save wakeups add
   jitter no registry tweak can remove. Ethernet (or clean 5/6 GHz Wi-Fi
   close to the AP) removes a whole class of spikes.
4. **Routing to the actual game server.** Bengaluru -> Mumbai is
   physically ~15-25 ms; Bengaluru -> Singapore ~45-65 ms. No tweak beats
   geography; server choice and ISP peering do matter.
5. Everything else (DNS, MTU, Nagle, "TCP optimizers") is noise for
   in-game ping. DNS affects how fast names resolve (menus, logins,
   server browsers), not the UDP game flow once connected.

Data model: a *probe sample* is a dict
``{time, endpoint, rtt_ms (None = lost), load, medium}`` where ``load``
is idle|down|up|both|unknown. ``lib/Network.ps1`` produces these as CSV;
this module also parses raw ``ping``/``tracert`` text so logs people
already have are usable.
"""
from __future__ import annotations

import csv
import json
import math
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median, pstdev

from .stats import find_change_point, mad

# --------------------------------------------------------------------------
# Endpoints. Well-known anycast resolvers are safe, stable probe targets.
# Game servers are deliberately NOT hardcoded: Riot/Valve rotate addresses,
# CS2 uses Steam Datagram Relay, and an IP copied from a forum is stale
# the week after. The game entries below are disabled templates -- fill in
# the address you actually play on (see NETWORK.md: in-game net graph /
# console `status` / Resource Monitor while in a match), then enable.
# --------------------------------------------------------------------------

DEFAULT_ENDPOINTS: list[dict] = [
    {"name": "gateway", "host": "", "kind": "local",
     "note": "Filled in by Network.ps1 from your default gateway. Loss or "
             "jitter here = local link problem (Wi-Fi/cable/router), "
             "before the ISP is even involved."},
    {"name": "cloudflare-dns", "host": "1.1.1.1", "kind": "anycast",
     "note": "Cloudflare anycast resolver. Stable internet-path probe; "
             "not a game server, so treat it as a routing baseline."},
    {"name": "google-dns", "host": "8.8.8.8", "kind": "anycast",
     "note": "Google anycast resolver. Second baseline; if Cloudflare "
             "and Google disagree, routing/peering differs per network."},
    {"name": "quad9-dns", "host": "9.9.9.9", "kind": "anycast",
     "note": "Quad9 anycast resolver (malware-filtering DNS)."},
    {"name": "valorant-mumbai", "host": "", "kind": "game", "enabled": False,
     "note": "CONFIGURE: the Mumbai server address from Valorant's net "
             "graph / Resource Monitor while in a match. Bengaluru->"
             "Mumbai should be roughly 15-30 ms on a healthy route."},
    {"name": "valorant-singapore", "host": "", "kind": "game", "enabled": False,
     "note": "CONFIGURE as above. Bengaluru->Singapore is roughly "
             "45-65 ms; if Mumbai queues are fine, Mumbai should win."},
    {"name": "cs2-mumbai", "host": "", "kind": "game", "enabled": False,
     "note": "CONFIGURE: CS2 `status` in console shows the server/relay "
             "address. CS2 traffic goes via Steam Datagram Relay, so "
             "this measures your path to Valve's relay, which is the "
             "path that matters."},
    {"name": "cs2-singapore", "host": "", "kind": "game", "enabled": False,
     "note": "CONFIGURE as above; compare against Mumbai before blaming "
             "your connection for a Singapore match."},
]

# --------------------------------------------------------------------------
# Myths: the placebo genre, debunked. The recommender is filtered against
# ever suggesting these; NETWORK.md expands on each.
# --------------------------------------------------------------------------

MYTHS: list[dict] = [
    {"claim": "Disable Nagle's algorithm (TcpAckFrequency / TCPNoDelay "
              "registry edits) to cut game ping",
     "verdict": "placebo for CS2/Valorant",
     "why": "Nagle coalesces small TCP segments. CS2 and Valorant game "
            "traffic is UDP, which Nagle never touches. The registry "
            "values also only affect specific TCP connections, and "
            "modern Windows/games already set TCP_NODELAY where it "
            "matters. Any 'improvement' people report is noise or a "
            "reboot clearing something else.",
     "instead": "Measure jitter/loss to the game endpoint; fix the "
                "local link and bufferbloat, which are real."},
    {"claim": "NetworkThrottlingIndex / SystemResponsiveness registry "
              "tweaks unlock hidden bandwidth",
     "verdict": "placebo, and can hurt",
     "why": "NetworkThrottlingIndex throttles non-media *background* "
            "traffic under specific multimedia conditions; it does not "
            "cap your game's UDP flow, and setting it to 0xffffffff "
            "removes a protection that keeps background transfers from "
            "starving foreground work. SystemResponsiveness similarly "
            "governs CPU reservation for background tasks, not ping.",
     "instead": "If background traffic hurts matches, limit/pause that "
                "traffic or use SQM on the router -- measured, targeted."},
    {"claim": "Switching DNS (e.g. to 1.1.1.1) lowers in-game ping",
     "verdict": "false for gameplay; DNS speed is real but separate",
     "why": "DNS resolves names to addresses before you connect. Once "
            "in a match, packets go to an IP; no DNS lookup is in the "
            "loop. A faster resolver makes logins, menus, server "
            "browsers and web pages feel snappier, and a bad ISP "
            "resolver can cause timeouts -- worth fixing for that, "
            "honestly labelled.",
     "instead": "Benchmark resolvers (Network.ps1 does), pick on "
                "resolution latency + filtering/privacy, A/B it, and "
                "expect zero change to match ping."},
    {"claim": "'TCP optimizer' / latency-fix tools and driver updaters",
     "verdict": "snake oil; some are malware-adjacent",
     "why": "They bundle the registry placebos above, disable services "
            "WinTune deliberately leaves alone, and report success "
            "with a single before/after ping -- a measurement designed "
            "to flatter. Nothing they do survives an A/B test with "
            "enough samples (see the experiment framework).",
     "instead": "Use the A/B verdict function here; demand a median "
                "shift outside the noise band before believing anyone."},
    {"claim": "Tweaking MTU (1492/1472/...) reduces ping",
     "verdict": "placebo unless you have actual fragmentation/blackhole",
     "why": "Game packets are small; MTU only matters if packets "
            "fragment or PMTUD blackholes stall connections (a real "
            "but rare PPPoE/VPN failure). Random MTU values do not "
            "make small UDP packets arrive sooner.",
     "instead": "Leave MTU on auto/1500 (or your PPPoE value). Only "
                "investigate if large transfers stall while small "
                "ones work -- then measure, don't guess."},
    {"claim": "Port forwarding / open NAT lowers ping; CGNAT ruins gaming",
     "verdict": "mostly irrelevant for CS2/Valorant",
     "why": "Both games use outbound client-server UDP (CS2 via Steam "
            "Datagram Relay); you don't host, so inbound port "
            "forwarding changes nothing about latency. CGNAT can "
            "affect peer-to-peer voice/lobbies in some other games "
            "and hosting, but not your ping to Mumbai.",
     "instead": "Check you can connect and voice works; spend effort "
                "on jitter/bufferbloat. Ask ISP for public IP only if "
                "a specific P2P feature is broken."},
    {"claim": "A 'gaming VPN' always lowers ping",
     "verdict": "sometimes, usually not; measure",
     "why": "A VPN adds a hop and encapsulation. It only wins when "
            "your ISP's route to the game server is genuinely bad "
            "(e.g. Bengaluru traffic tromboning via Delhi/Europe) and "
            "the VPN's route is better. Marketing screenshots compare "
            "against the worst route at the worst hour.",
     "instead": "Traceroute first. If routing is sane, skip it. If "
                "not, A/B test with interleaved blocks at match hours "
                "before paying for anything."},
    {"claim": "Disable IPv6 / firewall / Defender for lower ping",
     "verdict": "no, and it weakens security",
     "why": "None of these sit in the per-packet path in a way that "
            "adds measurable latency on a modern CPU; games happily "
            "use IPv4 regardless. Disabling the firewall/Defender "
            "trades real protection for imaginary milliseconds -- "
            "exactly the line WinTune refuses to cross.",
     "instead": "If IPv6 is *broken* (timeouts, no route), fix or "
                "report it as a fault. Keep protections on."},
    {"claim": "More bandwidth (a faster plan) = lower ping",
     "verdict": "only via bufferbloat headroom",
     "why": "A match needs well under 1 Mbps. Ping is propagation + "
            "queueing + processing. A faster plan helps only insofar "
            "as your household saturates the pipe less often; SQM "
            "fixes the queueing directly at any speed.",
     "instead": "Measure latency under load. If bufferbloat is the "
                "problem, CAKE/fq_codel beats a plan upgrade."},
    {"claim": "QoS/DSCP tags set on the PC prioritise game packets",
     "verdict": "usually stripped at the router/ISP",
     "why": "DSCP markings from a home PC are typically ignored or "
            "remarked by consumer routers and ISPs. Prioritisation "
            "only works where the queue is: your router's uplink "
            "(SQM) or the ISP.",
     "instead": "Put SQM on the router; optionally prioritise the "
                "gaming PC there, where it can actually take effect."},
    {"claim": "Pinging 8.8.8.8 tells you your game ping",
     "verdict": "a baseline, not the answer",
     "why": "Anycast resolvers may terminate in a different city "
            "than the game server, over different peering. 12 ms to "
            "Google and 70 ms to a Singapore match can both be true.",
     "instead": "Probe the actual game endpoint (configurable above) "
                "plus gateway + anycast, so you can localise *where* "
                "delay appears."},
]

_FORBIDDEN_PATTERNS = [
    r"tcpackfrequency", r"tcpnodelay", r"nagle", r"networkthrottlingindex",
    r"systemresponsiveness", r"tcp optimizer", r"latency fix tool",
    r"disable (the )?(firewall|defender|windows defender)",
    r"turn off (the )?(firewall|defender|windows defender)",
    r"disable ipv6", r"set (the )?mtu to \d+",
]


def is_forbidden_recommendation(text: str) -> bool:
    """True if a candidate recommendation suggests a placebo/security cut.

    Negated warnings ("do not disable Defender") are allowed -- they are
    how we talk about the line without crossing it.
    """
    t = (text or "").lower()
    if "do not" in t or "never" in t or "don't" in t:
        # Strip negated clauses before matching imperatives.
        t = re.sub(r"(do not|never|don't)[^.]*", "", t)
    return any(re.search(p, t) for p in _FORBIDDEN_PATTERNS)


# --------------------------------------------------------------------------
# Parsing: ping / traceroute text, probe CSV/JSON
# --------------------------------------------------------------------------

_PING_TIME_RE = re.compile(r"time[=<]\s*([\d.]+)\s*ms", re.IGNORECASE)
_PING_TIMEOUT_RE = re.compile(
    r"(request timed out|destination .*unreachable|general failure|"
    r"no answer yet|100% packet loss)", re.IGNORECASE)


def parse_ping_text(text: str, endpoint: str = "unknown") -> list[dict]:
    """Parse Windows `ping` or Linux `ping` output into probe samples.

    Only reply/timeout lines become samples; summary lines are ignored
    (they would double-count). ``time<1ms`` is recorded as 0.5 ms.
    """
    samples: list[dict] = []
    for line in (text or "").splitlines():
        low = line.lower()
        if "statistics" in low or "packets:" in low or "round trip" in low:
            continue
        m = _PING_TIME_RE.search(line)
        if m and ("reply from" in low or "bytes from" in low or "icmp_seq" in low):
            value = float(m.group(1))
            if "time<" in low.replace(" ", ""):
                value = min(value, 0.5)
            samples.append({"time": None, "endpoint": endpoint,
                            "rtt_ms": value, "load": "unknown",
                            "medium": "unknown"})
        elif _PING_TIMEOUT_RE.search(line) and "statistics" not in low:
            # Linux summary "100% packet loss" has no per-packet lines;
            # counting it once is still better than pretending success.
            samples.append({"time": None, "endpoint": endpoint,
                            "rtt_ms": None, "load": "unknown",
                            "medium": "unknown"})
    return samples


_TRACE_HOP_RE = re.compile(
    r"^\s*(\d+)\s+(.*)$")
_TRACE_TIME_RE = re.compile(r"<?\s*([\d.]+)\s*ms")
_TRACE_IP_RE = re.compile(r"\(?(\d{1,3}(?:\.\d{1,3}){3})\)?")


def parse_traceroute_text(text: str) -> list[dict]:
    """Parse Windows `tracert` or Linux `traceroute` output.

    Returns [{hop, host, ip, times_ms, timeout}]. A hop that times out
    usually means ICMP rate-limiting/filtering at that router, NOT that
    game traffic dies there -- later hops answering proves forwarding
    works. The recommender and docs say this explicitly because
    misreading traceroutes causes most ISP-escalation noise.
    """
    hops: list[dict] = []
    for line in (text or "").splitlines():
        m = _TRACE_HOP_RE.match(line)
        if not m:
            continue
        rest = m.group(2)
        if "tracing route" in rest.lower() or "over a maximum" in rest.lower():
            continue
        times = [float(t) for t in _TRACE_TIME_RE.findall(rest)]
        ip_m = _TRACE_IP_RE.search(rest)
        host = None
        # Hostname is the last token(s) after the timings on both OSes.
        tail = _TRACE_TIME_RE.sub("", rest).replace("*", " ").strip()
        tail = re.sub(r"\s+", " ", tail).strip(" ()")
        if tail:
            host = tail
        hops.append({
            "hop": int(m.group(1)),
            "host": host,
            "ip": ip_m.group(1) if ip_m else None,
            "times_ms": times,
            "timeout": not times,
        })
    return hops


def read_probes(path: str | Path) -> tuple[list[dict], int]:
    """Read probe samples from CSV, JSON list, or JSON-lines.

    CSV columns (Network.ps1 export): Time,Endpoint,RttMs,Load,Medium
    with empty RttMs = lost packet. Returns (samples, skipped_rows).
    """
    p = Path(path)
    text = p.read_text(encoding="utf-8-sig")
    samples: list[dict] = []
    skipped = 0
    if p.suffix.lower() == ".json":
        rows = json.loads(text)
        if isinstance(rows, dict):
            rows = rows.get("samples") or rows.get("probes") or []
    elif p.suffix.lower() in (".jsonl", ".ndjson"):
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        rows = list(csv.DictReader(text.splitlines()))
    for row in rows:
        if not isinstance(row, dict):
            skipped += 1
            continue
        get = lambda *names: next((row[n] for n in names if n in row), None)
        raw_rtt = get("rtt_ms", "RttMs", "rtt", "RTT")
        try:
            rtt = None if raw_rtt in (None, "", "timeout", "lost") \
                else float(raw_rtt)
        except (TypeError, ValueError):
            skipped += 1
            continue
        samples.append({
            "time": get("time", "Time", "timestamp"),
            "endpoint": str(get("endpoint", "Endpoint") or "unknown"),
            "rtt_ms": rtt,
            "load": str(get("load", "Load") or "unknown").lower(),
            "medium": str(get("medium", "Medium") or "unknown").lower(),
        })
    return samples, skipped


# --------------------------------------------------------------------------
# Statistics: latency, jitter, loss, bufferbloat, degradation
# --------------------------------------------------------------------------

def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank-ish percentile with linear interpolation."""
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    rank = (pct / 100) * (len(s) - 1)
    lo, hi = math.floor(rank), math.ceil(rank)
    if lo == hi:
        return s[int(rank)]
    return s[lo] + (s[hi] - s[lo]) * (rank - lo)


def jitter_ms(rtts_in_order: list[float]) -> float | None:
    """Mean absolute successive difference (the jitter you feel).

    Order matters: this is packet-to-packet variation, which is what
    interpolation has to hide. MAD is reported separately as spread.
    """
    if len(rtts_in_order) < 2:
        return None
    diffs = [abs(b - a) for a, b in zip(rtts_in_order, rtts_in_order[1:])]
    return sum(diffs) / len(diffs)


def grade_gaming(median_ms: float | None, p95_ms: float | None,
                 jitter: float | None, loss_pct: float) -> str:
    """A-F grade for FPS play. Jitter/loss dominate; median is context.

    Thresholds are deliberately strict: at 128 tick, sustained jitter
    above ~8-10 ms or loss above ~0.5% is visible as peeker's-advantage
    weirdness and hit-reg complaints even at low median ping.
    """
    if median_ms is None:
        return "F"
    score = 0  # penalty points
    if median_ms > 80: score += 3
    elif median_ms > 55: score += 2
    elif median_ms > 35: score += 1
    if p95_ms is not None:
        spread = p95_ms - median_ms
        if spread > 60: score += 3
        elif spread > 30: score += 2
        elif spread > 15: score += 1
    if jitter is not None:
        if jitter > 20: score += 3
        elif jitter > 10: score += 2
        elif jitter > 5: score += 1
    if loss_pct > 2: score += 3
    elif loss_pct > 0.5: score += 2
    elif loss_pct > 0.1: score += 1
    return "ABCDEF"[min(score, 5)] if score else "A"


def summarise_samples(samples: list[dict]) -> dict:
    """Latency/jitter/loss summary for one endpoint+load slice."""
    rtts = [s["rtt_ms"] for s in samples if s.get("rtt_ms") is not None]
    n = len(samples)
    lost = n - len(rtts)
    loss_pct = round(100 * lost / n, 2) if n else 0.0
    med = median(rtts) if rtts else None
    p95 = percentile(rtts, 95)
    jit = jitter_ms(rtts)
    spikes = sum(1 for r in rtts if med is not None and r > med + 30)
    return {
        "samples": n,
        "lost": lost,
        "loss_pct": loss_pct,
        "median_ms": round(med, 1) if med is not None else None,
        "mean_ms": round(sum(rtts) / len(rtts), 1) if rtts else None,
        "p95_ms": round(p95, 1) if p95 is not None else None,
        "p99_ms": round(percentile(rtts, 99), 1) if rtts else None,
        "min_ms": round(min(rtts), 1) if rtts else None,
        "max_ms": round(max(rtts), 1) if rtts else None,
        "jitter_ms": round(jit, 1) if jit is not None else None,
        "mad_ms": round(mad(rtts), 1) if len(rtts) > 1 else None,
        "spike_rate_pct": round(100 * spikes / len(rtts), 1) if rtts else 0.0,
        "grade": grade_gaming(med, p95, jit, loss_pct),
    }


def bufferbloat_grade(delta_p95_ms: float | None) -> str:
    """Waveform-style bufferbloat grade from loaded-vs-idle p95 delta."""
    if delta_p95_ms is None:
        return "unknown"
    if delta_p95_ms < 5: return "A"
    if delta_p95_ms < 15: return "B"
    if delta_p95_ms < 30: return "C"
    if delta_p95_ms < 60: return "D"
    return "F"


def analyse_bufferbloat(samples: list[dict]) -> dict:
    """Latency under load vs idle, per endpoint and overall.

    The honest test: probe while the link is saturated (upload is the
    usual gaming killer -- cloud backup, stream, game update) and
    compare p95 against idle. Median alone hides queueing; p95 is where
    matches are lost.
    """
    by_endpoint: dict[str, dict] = {}
    endpoints = sorted({s["endpoint"] for s in samples})
    for ep in endpoints:
        idle = [s for s in samples if s["endpoint"] == ep and s["load"] == "idle"]
        loaded = [s for s in samples if s["endpoint"] == ep
                  and s["load"] in ("down", "up", "both")]
        if len(idle) < 10 or len(loaded) < 10:
            continue
        i, l = summarise_samples(idle), summarise_samples(loaded)
        if i["p95_ms"] is None or l["p95_ms"] is None:
            continue
        delta_p95 = round(l["p95_ms"] - i["p95_ms"], 1)
        by_endpoint[ep] = {
            "idle": i, "loaded": l,
            "delta_median_ms": round((l["median_ms"] or 0) - (i["median_ms"] or 0), 1),
            "delta_p95_ms": delta_p95,
            "grade": bufferbloat_grade(delta_p95),
        }
    worst = None
    if by_endpoint:
        worst_ep = max(by_endpoint, key=lambda e: by_endpoint[e]["delta_p95_ms"])
        worst = {"endpoint": worst_ep, **by_endpoint[worst_ep]}
    return {"by_endpoint": by_endpoint, "worst": worst}


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def analyse_degradation(samples: list[dict]) -> dict:
    """Evening-vs-rest and regime-shift detection over probe history.

    Evening (19:00-23:59 IST-ish local time as logged) is when Indian
    residential links congest and households stream -- exactly match
    hours. A change-point scan over per-session medians catches "it got
    worse from this date" (ISP routing change, new neighbour on the
    channel, plan/line fault) using the same robust machinery as boots.
    """
    timed = [(t, s) for s in samples
             if (t := _parse_time(s.get("time"))) is not None
             and s.get("rtt_ms") is not None]
    result: dict = {"evening": None, "change_point": None}
    if len(timed) < 40:
        return result
    evening = [s for t, s in timed if 19 <= t.hour <= 23]
    rest = [s for t, s in timed if not (19 <= t.hour <= 23)]
    if len(evening) >= 20 and len(rest) >= 20:
        e, r = summarise_samples(evening), summarise_samples(rest)
        result["evening"] = {
            "evening": e, "rest_of_day": r,
            "median_delta_ms": round((e["median_ms"] or 0) - (r["median_ms"] or 0), 1),
            "p95_delta_ms": round((e["p95_ms"] or 0) - (r["p95_ms"] or 0), 1),
        }
    # Session medians: bucket by calendar day + evening flag, chronological.
    buckets: dict[tuple, list[float]] = {}
    for t, s in sorted(timed, key=lambda x: x[0]):
        key = (t.date().isoformat(), 19 <= t.hour <= 23)
        buckets.setdefault(key, []).append(s["rtt_ms"])
    session_medians = [median(v) for v in buckets.values() if len(v) >= 5]
    cp = find_change_point(session_medians, min_segment=4)
    if cp is not None and abs(cp.shift_sec) >= 8:
        keys = [k for k, v in buckets.items() if len(v) >= 5]
        result["change_point"] = {
            "from_date": keys[cp.index][0] if cp.index < len(keys) else None,
            "before_median_ms": round(cp.before_median, 1),
            "after_median_ms": round(cp.after_median, 1),
            "shift_ms": round(cp.shift_sec, 1),
            "verdict": (f"Session median latency shifted "
                        f"{cp.shift_sec:+.0f} ms from "
                        f"{keys[cp.index][0] if cp.index < len(keys) else 'mid-history'} "
                        f"({cp.before_median:.0f} -> {cp.after_median:.0f} ms)."),
        }
    return result


# --------------------------------------------------------------------------
# Recommendations
# --------------------------------------------------------------------------

@dataclass
class NetRecommendation:
    title: str
    action: str
    evidence: str
    expected_impact: str   # specifically for CS2/Valorant
    confidence: str        # high | medium | low
    score: float
    risk: str = "low - reversible, nothing weakened"
    reversibility: str = "fully reversible"
    category: str = "network"


def _rec(**kw) -> NetRecommendation:
    return NetRecommendation(**kw)


def recommend_network(analysis: dict, audit: dict | None = None,
                      background: list[dict] | None = None) -> list[NetRecommendation]:
    """Ranked, evidence-based network fixes. Advice only; changes nothing.

    audit: dict from lib/Network.ps1 Export-WTNetworkAudit (adapters,
    wifi, dns, mtu, profile, nic power/advanced settings, delivery
    optimisation, game mode/HAGS). background: [{process, upload_mbps,
    download_mbps, when}] bandwidth hogs observed during probes.
    """
    audit = audit or {}
    background = background or []
    recs: list[NetRecommendation] = []
    endpoints = analysis.get("endpoints", {})
    bloat = (analysis.get("bufferbloat") or {}).get("worst")
    degradation = analysis.get("degradation") or {}
    wifi = audit.get("wifi") or {}
    adapters = audit.get("adapters") or []
    active = next((a for a in adapters if a.get("status") == "Up"), None)
    on_wifi = bool(wifi.get("connected")) or (
        active and "wi-fi" in str(active.get("media_type", "")).lower()
        or active and "802.11" in str(active.get("media_type", "")))

    gateway = endpoints.get("gateway", {}).get("all") or {}
    game_eps = {k: v for k, v in endpoints.items()
                if any(g in k for g in ("valorant", "cs2"))}
    worst_game = None
    if game_eps:
        worst_game = max(game_eps.items(),
                         key=lambda kv: (kv[1].get("all") or {}).get("p95_ms") or 0)

    # 1) Bufferbloat: the highest-impact gaming fix there is.
    if bloat and bloat["grade"] in ("C", "D", "F"):
        recs.append(_rec(
            title="Fix bufferbloat with SQM (CAKE/fq_codel) on the router",
            action=("Enable SQM/QoS on the router (CAKE if available, "
                    "else fq_codel), set shaping to ~90% of measured "
                    "down/up throughput, then re-run the loaded probe "
                    "and A/B the verdict. If the ISP router has no SQM, "
                    "put your own router behind it (bridge/DMZ) or use "
                    "per-device upload limits as a stopgap."),
            evidence=(f"Loaded p95 is {bloat['loaded']['p95_ms']} ms vs "
                      f"{bloat['idle']['p95_ms']} ms idle on "
                      f"{bloat['endpoint']} (+{bloat['delta_p95_ms']} ms, "
                      f"grade {bloat['grade']}). Game packets are queueing "
                      f"behind bulk traffic."),
            expected_impact=("Largest single win available: removes "
                             "load-induced spikes in CS2/Valorant even "
                             "while others stream/upload. Median ping "
                             "barely moves; p95/jitter collapse."),
            confidence="high" if bloat["grade"] in ("D", "F") else "medium",
            score=90 + min(bloat["delta_p95_ms"] / 5, 20),
            risk="low - router setting, remove shaping to revert; "
                 "costs ~10% peak throughput by design",
            category="bufferbloat"))

    # 2) Background hog saturating upload during matches.
    hogs = [b for b in background
            if (b.get("upload_mbps") or 0) >= 5
            and "defender" not in str(b.get("process", "")).lower()]
    for hog in sorted(hogs, key=lambda b: -(b.get("upload_mbps") or 0))[:2]:
        recs.append(_rec(
            title=f"Cap or schedule {hog['process']} during matches",
            action=("Pause it before ranked, cap its upload in its own "
                    "settings, or schedule it outside match hours. Do "
                    "not disable Windows Update/Defender for this -- "
                    "use their bandwidth/schedule settings if the hog "
                    "is Delivery Optimisation."),
            evidence=(f"{hog['process']} was uploading "
                      f"~{hog['upload_mbps']} Mbps"
                      + (f" ({hog['when']})" if hog.get("when") else "")
                      + ", which on a typical Indian home uplink is "
                        "enough to fill the queue and spike game ping."),
            expected_impact=("Directly removes self-inflicted jitter/"
                             "loss spikes mid-match; often the whole "
                             "'random lag at 9pm' story."),
            confidence="high", score=85,
            category="background-traffic"))

    # 3) Wi-Fi jitter -> wire, or fix the Wi-Fi properly.
    gw_jitter = gateway.get("jitter_ms") or 0
    gw_p95 = gateway.get("p95_ms") or 0
    if on_wifi and (gw_jitter > 5 or gw_p95 > 25 or (gateway.get("loss_pct") or 0) > 0.5):
        band = str(wifi.get("band") or "")
        extra = ""
        if band.startswith("2.4"):
            extra = (" You are on 2.4 GHz, which in a Bengaluru apartment "
                     "block is a microwave-and-neighbours war zone; "
                     "5/6 GHz alone may fix most of it.")
        recs.append(_rec(
            title="Get off Wi-Fi for ranked (Ethernet), or fix Wi-Fi band/placement",
            action=("First choice: Ethernet cable to the router (Cat5e+; "
                    "a flat cable under a door is fine). If impossible: "
                    "5 GHz (or 6 GHz if router+adapter support it), AP "
                    "in line-of-sight, pick the least-congested channel "
                    "from a scan, and A/B evening probes before/after."
                    + extra),
            evidence=(f"Gateway probe over Wi-Fi: median "
                      f"{gateway.get('median_ms')} ms, p95 {gw_p95} ms, "
                      f"jitter {gw_jitter} ms, loss "
                      f"{gateway.get('loss_pct')}%. Delay appears before "
                      f"traffic even leaves the house, so the ISP and "
                      f"game server are not the (only) problem."),
            expected_impact=("Removes retransmission jitter spikes -- "
                             "the 'teleporting peek' feeling -- in both "
                             "games. Median may drop only a few ms; "
                             "consistency is the win."),
            confidence="high", score=88, category="local-link"))
    elif on_wifi:
        recs.append(_rec(
            title="Wi-Fi looks clean; still A/B one wired evening",
            action=("Borrow a cable for one evening of probes/matches "
                    "and run the A/B verdict. If it's within noise, "
                    "your Wi-Fi is genuinely fine and you can stop "
                    "worrying about it."),
            evidence=(f"Gateway jitter {gw_jitter} ms, p95 {gw_p95} ms "
                      f"over Wi-Fi -- no local-link smoking gun."),
            expected_impact="Certainty either way; possibly small "
                            "jitter reduction in Valorant/CS2.",
            confidence="low", score=25, category="local-link"))

    # 4) Loss localised: gateway vs beyond.
    if (gateway.get("loss_pct") or 0) > 0.5 and not on_wifi:
        recs.append(_rec(
            title="Packet loss to your own gateway on Ethernet: check cable/port/router",
            action=("Swap cable, try another router LAN port, check "
                    "negotiated speed/duplex, reboot router, re-probe. "
                    "Loss this close to home is physical or router CPU, "
                    "not the ISP."),
            evidence=f"Gateway loss {gateway['loss_pct']}% over "
                     f"{gateway.get('samples')} probes.",
            expected_impact="Loss causes the worst hit-reg feel; "
                            "fixing local loss is high-impact.",
            confidence="high", score=86, category="local-link"))
    elif worst_game and (worst_game[1].get("idle") or {}).get("loss_pct", 0) > 0.5 \
            and (gateway.get("loss_pct") or 0) <= 0.5:
        # Idle loss only: loss under load is bufferbloat/self-inflicted
        # until proven otherwise, and blaming the ISP for it would be
        # exactly the misdiagnosis this module exists to prevent.
        recs.append(_rec(
            title="Loss appears beyond your gateway: build an ISP evidence pack",
            action=("Log timestamped probes (gateway clean, game "
                    "endpoint losing packets), traceroutes at match "
                    "hours, and router line stats for a week; send the "
                    "ISP the pack (see NETWORK.md). Ask specifically "
                    "about routing/peering to Mumbai and line errors."),
            evidence=(f"{worst_game[0]} idle loss "
                      f"{worst_game[1]['idle']['loss_pct']}% while gateway "
                      f"loss is {gateway.get('loss_pct')}%."),
            expected_impact="Only path to fixing ISP-side loss; "
                            "evidence beats 'ping is high' complaints.",
            confidence="medium", score=70, category="isp"))

    # 5) Server/route choice.
    mumbai = [v["all"]["median_ms"] for k, v in game_eps.items()
              if "mumbai" in k and v.get("all", {}).get("median_ms")]
    singapore = [v["all"]["median_ms"] for k, v in game_eps.items()
                 if "singapore" in k and v.get("all", {}).get("median_ms")]
    if mumbai and singapore and min(singapore) < min(mumbai):
        recs.append(_rec(
            title="Singapore routes better than Mumbai from your line -- verify, then choose deliberately",
            action=("Re-probe both at match hours for a few evenings. "
                    "If Singapore really is lower, your ISP's Mumbai "
                    "peering is poor: play Singapore, and/or raise "
                    "routing with the ISP using traceroutes. A VPN is "
                    "only worth A/B testing if traceroute shows a "
                    "trombone route."),
            evidence=(f"Mumbai median {min(mumbai)} ms vs Singapore "
                      f"{min(singapore)} ms, against geography "
                      f"(Bengaluru is much closer to Mumbai)."),
            expected_impact="Server choice is free ping: potentially "
                            "10-30 ms median in both games.",
            confidence="medium", score=65, category="routing"))

    # 6) Evening degradation.
    evening = degradation.get("evening")
    if evening and evening["p95_delta_ms"] >= 25:
        recs.append(_rec(
            title="Evening congestion pattern: SQM + evidence, not plan upgrade first",
            action=("Compare loaded vs idle evening probes to split "
                    "household load (SQM fixes it) from ISP congestion "
                    "(evidence pack + escalation). Test one late-night "
                    "session: if 1am is clean and 9pm is not, it's "
                    "congestion somewhere -- find which side of the "
                    "gateway via gateway probes."),
            evidence=(f"Evening p95 is +{evening['p95_delta_ms']} ms vs "
                      f"rest of day (median "
                      f"{evening['median_delta_ms']:+} ms)."),
            expected_impact="Targets the exact hours you play; "
                            "prevents paying for bandwidth that "
                            "doesn't fix queueing/congestion.",
            confidence="medium", score=60, category="congestion"))

    # 7) DNS: honest, small, labelled.
    dns = audit.get("dns") or {}
    dns_ms = dns.get("median_resolution_ms")
    if dns_ms is not None and dns_ms > 60:
        recs.append(_rec(
            title="Slow DNS resolution: benchmark and switch resolver (menus, not match ping)",
            action=("A/B your ISP resolver against Cloudflare 1.1.1.1 "
                    "and Quad9 9.9.9.9 with Network.ps1's benchmark; "
                    "pick on resolution time + filtering/privacy. "
                    "Expect faster logins/menus/browsing and exactly "
                    "zero change to in-game ping -- anyone promising "
                    "otherwise is selling something."),
            evidence=f"Median DNS resolution {dns_ms} ms via "
                     f"{dns.get('servers') or 'current resolver'}.",
            expected_impact="No CS2/Valorant match impact; snappier "
                            "everything around the match.",
            confidence="medium", score=30, category="dns"))

    # 8) NIC power management / EEE: report-and-A/B, never blind.
    nic = audit.get("nic") or {}
    if nic.get("allow_turn_off") and (gw_jitter > 3 or (gateway.get("loss_pct") or 0) > 0):
        recs.append(_rec(
            title="A/B test NIC power saving ('allow computer to turn off this device')",
            action=("Note the current setting (journal it), untick it "
                    "in Device Manager, probe two evenings, run the "
                    "A/B verdict, keep only if it beats noise. Undo "
                    "is re-ticking the box."),
            evidence=("NIC power saving is on and gateway jitter/loss "
                      "is non-trivial; wake-up delays are a plausible "
                      "(not proven) contributor."),
            expected_impact="Possibly removes occasional spike/dropout "
                            "in matches; honestly uncertain until A/B'd.",
            confidence="low", score=35, category="nic"))
    advanced = audit.get("advanced") or {}
    eee = str(advanced.get("energy_efficient_ethernet") or "").lower()
    if eee in ("on", "enabled", "true") and not on_wifi and gw_jitter > 3:
        recs.append(_rec(
            title="A/B test Energy Efficient Ethernet (EEE) off",
            action=("Record current value, disable EEE in adapter "
                    "advanced settings, A/B evening probes, revert if "
                    "within noise. Report-only until measured -- EEE "
                    "is fine on most links."),
            evidence="EEE is enabled and gateway jitter is elevated.",
            expected_impact="Small chance of removing link wake-up "
                            "jitter on Ethernet; zero if not the cause.",
            confidence="low", score=28, category="nic"))

    # 9) Link speed / MTU / profile / IPv6 sanity (report-first).
    if active and not on_wifi:
        speed = active.get("link_speed_mbps")
        if speed and speed <= 100:
            recs.append(_rec(
                title="Ethernet negotiated at 100 Mbps: check cable and ports",
                action=("Try a known Cat5e/Cat6 cable and another router "
                        "port; check both ends aren't forced to "
                        "100/full or half duplex. Gigabit negotiation "
                        "also removes a class of duplex-mismatch loss."),
                evidence=f"Active adapter link speed {speed} Mbps.",
                expected_impact="Mostly downloads/updates; gaming only "
                                "if duplex mismatch is causing loss.",
                confidence="medium", score=40, category="local-link"))
    mtu = audit.get("mtu")
    if mtu and (mtu < 1280 or mtu > 1500):
        recs.append(_rec(
            title="Unusual MTU: return to auto/default and measure",
            action=("Record current MTU, set interface MTU back to "
                    "default (1500, or PPPoE 1492 if your ISP "
                    "requires it), re-probe. Do not chase 'optimal "
                    "MTU' folklore values."),
            evidence=f"Reported MTU {mtu}.",
            expected_impact="Avoids fragmentation/blackhole stalls; "
                            "no direct ping change expected.",
            confidence="medium", score=32, category="sanity"))
    if str(audit.get("network_profile") or "").lower() == "public":
        recs.append(_rec(
            title="Home network profile is Public: set to Private at home",
            action=("Settings > Network > your connection > Private, "
                    "on your own home network only. Reversible in "
                    "seconds; keep Public on café/airport Wi-Fi."),
            evidence="Audit reports network profile 'Public'.",
            expected_impact="No ping change; restores discovery/"
                            "sharing you probably expect at home, "
                            "without weakening firewall rules.",
            confidence="high", score=20, category="sanity"))
    ipv6 = audit.get("ipv6") or {}
    if ipv6.get("enabled") and ipv6.get("has_global_address") is False:
        recs.append(_rec(
            title="IPv6 enabled but no global address: treat as a fault, not a tweak",
            action=("Check router/ISP IPv6 provisioning; if apps stall "
                    "on IPv6 timeouts, that's a configuration fault "
                    "to fix or escalate. Do not disable IPv6 as a "
                    "'latency tweak' -- games use IPv4 either way."),
            evidence="IPv6 on, no global address reported.",
            expected_impact="Removes possible connection stalls "
                            "outside matches; no match-ping change.",
            confidence="low", score=18, category="sanity"))

    # 10) Delivery Optimisation upload (limit, never disable Update).
    do = audit.get("delivery_optimisation") or {}
    if do.get("peer_sharing") and bloat and bloat["grade"] in ("C", "D", "F"):
        recs.append(_rec(
            title="Limit Delivery Optimisation bandwidth (don't disable updates)",
            action=("Settings > Windows Update > Advanced > Delivery "
                    "Optimisation: set download/upload bandwidth "
                    "limits, or turn off peer sharing if you don't "
                    "want your uplink serving updates. Updates still "
                    "arrive; they just stop eating match evenings."),
            evidence=("Delivery Optimisation peer sharing is on while "
                      "bufferbloat grade is " + bloat["grade"] + "."),
            expected_impact="Removes a background upload source that "
                            "spikes Valorant/CS2 ping.",
            confidence="medium", score=55, category="background-traffic"))

    # Myth filter: belt and braces. Nothing above should trip it; if a
    # future rule does, it gets dropped rather than shipped.
    recs = [r for r in recs
            if not is_forbidden_recommendation(r.title + ". " + r.action)]
    return sorted(recs, key=lambda r: r.score, reverse=True)


def analyse_network(samples: list[dict], audit: dict | None = None,
                    background: list[dict] | None = None) -> dict:
    """Full network analysis as a JSON-serialisable dict."""
    endpoints: dict[str, dict] = {}
    for ep in sorted({s["endpoint"] for s in samples}):
        mine = [s for s in samples if s["endpoint"] == ep]
        endpoints[ep] = {
            "all": summarise_samples(mine),
            "idle": summarise_samples([s for s in mine if s["load"] == "idle"]),
            "loaded": summarise_samples(
                [s for s in mine if s["load"] in ("down", "up", "both")]),
        }
    analysis = {
        "sample_count": len(samples),
        "endpoints": endpoints,
        "bufferbloat": analyse_bufferbloat(samples),
        "degradation": analyse_degradation(samples),
        "audit": audit or {},
        "background": background or [],
    }
    analysis["recommendations"] = [
        vars(r) for r in recommend_network(analysis, audit, background)]
    # Headline verdict, in plain language.
    bloat = analysis["bufferbloat"]["worst"]
    if bloat and bloat["grade"] in ("D", "F"):
        verdict = (f"Bufferbloat is the story: +{bloat['delta_p95_ms']} ms "
                   f"p95 under load (grade {bloat['grade']}). Idle ping "
                   f"is not your problem; queueing is.")
    elif analysis["recommendations"]:
        verdict = analysis["recommendations"][0]["title"] + "."
    else:
        verdict = "No network problem detected in these probes."
    analysis["verdict"] = verdict
    return analysis


# --------------------------------------------------------------------------
# A/B experiment framework: did the change actually help?
# --------------------------------------------------------------------------

def required_samples(sd_ms: float, delta_ms: float,
                     power: float = 0.8) -> int:
    """Samples per group to detect a median/mean shift of delta_ms.

    Normal approximation, two-sided alpha=0.05. Ping samples within a
    session are autocorrelated, so treat this as a floor and prefer
    interleaved ABAB blocks across evenings over one giant run.
    """
    if sd_ms <= 0 or delta_ms <= 0:
        return 0
    z_alpha, z_power = 1.96, 0.84 if power == 0.8 else 1.28
    n = 2 * (z_alpha + z_power) ** 2 * sd_ms ** 2 / delta_ms ** 2
    return max(20, math.ceil(n))


def sample_size_guidance(sd_ms: float) -> list[dict]:
    """How many probes per side to prove common effect sizes."""
    return [{"delta_ms": d, "samples_per_side": required_samples(sd_ms, d)}
            for d in (2, 3, 5, 10, 20)]


def compare_ab(before: list[float], after: list[float],
               practical_ms: float = 3.0, seed: int = 42,
               min_samples: int = 20) -> dict:
    """Verdict on an A/B change from RTT samples (lower is better).

    Bootstrap CI on the median difference (deterministic seed), plus a
    practical-significance floor: a statistically real 0.4 ms 'win' is
    still not worth a registry edit. Verdicts: helped / hurt /
    within-noise / insufficient-data.
    """
    before = [b for b in before if b is not None]
    after = [a for a in after if a is not None]
    if len(before) < min_samples or len(after) < min_samples:
        return {"verdict": "insufficient-data",
                "reason": (f"need >={min_samples} samples per side (have "
                           f"{len(before)}/{len(after)}); ping noise "
                           f"swallows small effects"),
                "before_n": len(before), "after_n": len(after)}
    med_b, med_a = median(before), median(after)
    diff = med_a - med_b  # negative = improvement
    rng = random.Random(seed)
    diffs = []
    for _ in range(2000):
        rb = [before[rng.randrange(len(before))] for _ in before]
        ra = [after[rng.randrange(len(after))] for _ in after]
        diffs.append(median(ra) - median(rb))
    ci_lo, ci_hi = percentile(diffs, 2.5), percentile(diffs, 97.5)
    sd = pstdev(before + after) if len(before) + len(after) > 1 else 0
    if ci_hi < 0 and diff <= -practical_ms:
        verdict = "helped"
    elif ci_lo > 0 and diff >= practical_ms:
        verdict = "hurt"
    else:
        verdict = "within-noise"
    return {
        "verdict": verdict,
        "before_n": len(before), "after_n": len(after),
        "before_median_ms": round(med_b, 1),
        "after_median_ms": round(med_a, 1),
        "median_diff_ms": round(diff, 1),
        "ci95_ms": [round(ci_lo, 1), round(ci_hi, 1)],
        "practical_threshold_ms": practical_ms,
        "samples_needed_for_3ms": required_samples(sd, 3),
        "reason": {
            "helped": "Median improved beyond both the noise band and "
                      "the practical threshold. Keep the change.",
            "hurt": "Median got worse beyond noise. Revert it.",
            "within-noise": "Difference is inside the noise band (or "
                            "too small to matter). Do not keep a tweak "
                            "on this evidence; collect interleaved "
                            "ABAB blocks at match hours if you care.",
        }[verdict],
    }


EXPERIMENT_PROTOCOL = """\
A/B protocol that beats ping noise:
1. One change at a time. Same endpoint, same server region, same hours
   (match hours -- 9pm behaviour is the thing you care about).
2. Interleave ABAB blocks (e.g. 4 evenings alternating, or 15-minute
   blocks for cable-vs-Wi-Fi) instead of one before-week and one
   after-week; congestion varies by day and will happily fake a result.
3. >=100 probes per side for a 3-5 ms claim; >=300 for 2 ms. A single
   `ping -n 4` proves nothing except that the host answered.
4. Judge median + p95 + jitter + loss together. A change that lowers
   median 2 ms but doubles jitter made Valorant worse.
5. Keep the change only if compare_ab says 'helped'. 'Within noise'
   means revert -- unproven tweaks accumulate into superstition.
6. Journal the before-state (setting, value, date) so undo is exact.
"""


# --------------------------------------------------------------------------
# Synthetic demo data with a planted story
# --------------------------------------------------------------------------

def generate_network_demo(out_dir: str | Path, seed: int = 7) -> dict[str, Path]:
    """Synthetic probes + audit + background hogs. Invented numbers.

    Planted story (Bengaluru, Wi-Fi, evening matches):
    * Daytime idle is fine: Mumbai game proxy ~19 ms, gateway ~4 ms.
    * Evenings 19:00-23:00: Wi-Fi jitter spikes to the gateway, and a
      background game updater saturates the 20 Mbps uplink, so loaded
      latency to the game endpoint balloons (bufferbloat grade F).
    * Singapore is honestly ~52 ms -- geography, not a fault.
    * DNS resolution via ISP resolver is slow (~85 ms).
    The analytics should rank SQM / cap the updater / Ethernet top,
    and must not suggest any placebo.
    """
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    probes_path = out / "network-probes.csv"
    rows: list[dict] = []
    start = datetime(2026, 12, 5)
    for day in range(14):
        date = start + timedelta(days=day)
        # Two sessions/day: afternoon idle, evening idle+loaded.
        sessions = [(15, "idle", False), (21, "idle", True),
                    (21, "up", True)]
        for hour, load, evening in sessions:
            for i in range(40):
                t = date.replace(hour=hour, minute=0) + timedelta(seconds=i * 20)
                for endpoint, base in (("gateway", 4), ("cloudflare-dns", 14),
                                       ("valorant-mumbai", 19),
                                       ("cs2-mumbai", 21),
                                       ("valorant-singapore", 52)):
                    rtt = rng.gauss(base, base * 0.08 + 0.6)
                    lost = False
                    if evening and endpoint == "gateway":
                        # Wi-Fi retransmission spikes.
                        if rng.random() < 0.12:
                            rtt += rng.gauss(45, 18)
                        lost = rng.random() < 0.008
                    if evening and load == "up" and endpoint != "gateway":
                        # Uplink saturated by updater: queueing delay.
                        rtt += rng.gauss(75, 28)
                        if rng.random() < 0.15:
                            rtt += rng.gauss(90, 35)
                        lost = rng.random() < 0.018
                    rows.append({
                        "Time": t.isoformat(), "Endpoint": endpoint,
                        "RttMs": "" if lost else f"{max(1.0, rtt):.1f}",
                        "Load": load, "Medium": "wifi",
                    })
    with open(probes_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["Time", "Endpoint", "RttMs",
                                           "Load", "Medium"])
        w.writeheader()
        w.writerows(rows)

    audit = {
        "adapters": [{"name": "Wi-Fi", "media_type": "802.11ax",
                      "status": "Up", "link_speed_mbps": 433,
                      "duplex": "Full"}],
        "wifi": {"connected": True, "band": "5 GHz", "channel": 36,
                 "signal_pct": 62, "signal_dbm": -68, "radio": "802.11ax",
                 "ssid": "<redacted-demo>"},
        "dns": {"servers": ["192.168.1.1"], "median_resolution_ms": 85},
        "mtu": 1500,
        "ipv6": {"enabled": True, "has_global_address": True},
        "network_profile": "Private",
        "nic": {"allow_turn_off": True},
        "advanced": {"interrupt_moderation": "Enabled",
                     "energy_efficient_ethernet": "n/a (Wi-Fi)",
                     "flow_control": "Rx & Tx Enabled"},
        "delivery_optimisation": {"peer_sharing": True,
                                  "upload_limit_mbps": None},
        "game_mode": True, "hags": True,
        "gateway": "192.168.1.1",
    }
    audit_path = out / "network-audit.json"
    audit_path.write_text(json.dumps(audit, indent=2), encoding="utf-8")

    background = [
        {"process": "GameUpdater", "upload_mbps": 17.5,
         "download_mbps": 2.0, "when": "evenings 19:00-23:00"},
        {"process": "CloudBackup", "upload_mbps": 3.0,
         "download_mbps": 0.2, "when": "evenings"},
        {"process": "Browser", "upload_mbps": 0.4,
         "download_mbps": 6.0, "when": "evenings"},
    ]
    bg_path = out / "network-background.json"
    bg_path.write_text(json.dumps(background, indent=2), encoding="utf-8")
    return {"probes": probes_path, "audit": audit_path, "background": bg_path}
