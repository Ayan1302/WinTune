"""Wi-Fi placement walk-around (v1.20.0): live signal, best spot.

The honest physics first: router placement and band choice beat every
software tweak for Wi-Fi jitter (see network.py). This module gives
that advice a measuring instrument -- sample the live connection
(signal %, band, channel, negotiated link rate) while you walk around
with the laptop, mark spots, and compare them with the noise limits
stated plainly:

* Signal % is Windows' own scale, not a lab dBm reading, and it
  wobbles several points standing still. Differences under about
  5 points between spots are noise, not a winner -- the comparison
  says so instead of crowning a fake champion.
* Link rate (Mbps) is the negotiated ceiling for the radio link, not
  your internet speed and not your ping. A higher rate at a similar
  signal is a good sign; it never outranks a much stronger signal.
* Band trade-off is real both ways: 5/6 GHz is far less crowded but
  fades faster through walls; 2.4 GHz reaches further into a
  neighbour-and-microwave war zone. A 5 GHz spot within ~10 points
  of a 2.4 GHz spot will usually game better, and the guidance
  says that instead of pretending signal % is the whole story.

Privacy: the SSID (your network name) is shown locally in the
dashboard so you know which network you are measuring, and nowhere
else. It is stripped from every export/summary/history path in this
module (``redact_sample`` / ``summary_line``), the BSSID (router MAC
address) is never collected at all, and spot labels you type stay in
the page -- summaries carry numbers only.

Collection is one fixed read-only command --
``netsh wlan show interfaces`` -- with no user input in the argv,
ever. The bridge allowlists exactly that sample action; there is no
"connect to network", no profile editing, nothing that changes the
connection. netsh labels are localised by Windows; parsing targets
the English labels (same approach as lib/Network.ps1) and degrades
calmly when they are not recognised.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from datetime import datetime, timezone

SCHEMA = 1
KIND = "wifi-sample"

# --- honesty copy (single source; dashboard mirrors it, tests pin it)
PRIVACY_NOTE = (
    "Your network name (SSID) is shown only on this page, on this "
    "PC, so you know what you are measuring. It is never put in the "
    "copied summary, the history, or any export -- those carry "
    "signal numbers only. WinTune never records your router's "
    "hardware address (BSSID).")
NOISE_NOTE = (
    "Signal wobbles a few points even standing still. Differences "
    "under about 5 points between spots are noise, not a winner -- "
    "mark each spot for a few seconds and compare the averages.")
LINK_RATE_NOTE = (
    "Link rate is the negotiated ceiling between your laptop and "
    "the router, not your internet speed and not your ping. It is a "
    "supporting clue; signal strength and band matter more.")
NO_WIFI_MESSAGE = (
    "No Wi-Fi adapter was found on this PC, so there is no signal "
    "to measure. That is normal for a wired desktop -- Ethernet is "
    "the best connection anyway. Nothing was changed.")
DISCONNECTED_MESSAGE = (
    "Wi-Fi is not connected right now, so there is no signal to "
    "measure. Connect to your home network, then start the "
    "walk-around again. Nothing was changed.")
UNAVAILABLE_MESSAGE = (
    "WinTune could not ask Windows about Wi-Fi on this PC (netsh "
    "was not available or did not answer). Nothing was changed. "
    "Advanced: run 'netsh wlan show interfaces' in a terminal to "
    "see the raw reading yourself.")
COPY_COMMAND = "netsh wlan show interfaces"

# The one and only argv this module ever runs (plus the resolved
# netsh path). Tests pin it: no user input can reach the command.
NETSH_ARGS = ("wlan", "show", "interfaces")

_NO_INTERFACE_HINTS = (
    "no wireless interface", "no interface", "not running",
    "wireless autoconfig service", "wlansvc",
)


def _num(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def signal_quality(signal_pct: float | None) -> str:
    """Plain label for Windows' signal scale."""
    if signal_pct is None:
        return "unknown"
    if signal_pct >= 80:
        return "excellent"
    if signal_pct >= 65:
        return "good"
    if signal_pct >= 50:
        return "fair"
    if signal_pct >= 35:
        return "weak"
    return "poor"


def _band_words(band: str | None, channel: int | None) -> list[str]:
    notes = []
    b = str(band or "")
    if b.startswith("2.4"):
        notes.append(
            "2.4 GHz reaches further through walls but is crowded "
            "by neighbours, microwaves and Bluetooth -- the classic "
            "cause of ping spikes. If your router offers 5 GHz, "
            "compare a spot on that band too.")
        if channel is not None and channel not in (1, 6, 11):
            notes.append(
                f"Channel {channel} overlaps its neighbours on "
                f"2.4 GHz; channels 1, 6 and 11 are the "
                f"non-overlapping choices (a router setting, "
                f"changed by you, measured by WinTune).")
    elif b.startswith(("5", "6")):
        notes.append(
            f"{b} is far less crowded than 2.4 GHz but fades "
            f"faster through walls -- line-of-sight to the router "
            f"is worth real signal points here.")
    return notes


def guidance_for(sample: dict) -> list[str]:
    """Plain guidance lines for one sample (no SSID, ever)."""
    if not sample.get("connected"):
        return []
    notes = _band_words(sample.get("band"), sample.get("channel"))
    signal = sample.get("signal_pct")
    if signal is not None and signal < 50:
        notes.append(
            "Signal under 50% means retransmissions: random lag "
            "spikes even when average ping looks fine. Closer to "
            "the router, fewer walls, or an Ethernet cable are the "
            "real fixes.")
    elif signal is not None and signal >= 80:
        notes.append(
            "Signal this strong is not your bottleneck. If games "
            "still spike, look at bufferbloat / evening congestion "
            "in the Network tab instead of moving furniture.")
    return notes


def _parse_interface_block(lines: list[str]) -> dict:
    fields: dict[str, str] = {}
    for line in lines:
        m = re.match(r"^\s*([^:]{1,40}?)\s*:\s*(.*)$", line)
        if not m:
            continue
        key = m.group(1).strip().lower()
        # BSSID (router MAC) is deliberately never stored.
        if key == "bssid":
            continue
        fields[key] = m.group(2).strip()
    return fields


def parse_netsh_interfaces(text: str) -> dict:
    """Parse ``netsh wlan show interfaces`` into a sample dict.

    Pure function: fixtures in tests. Multiple adapters: the first
    connected one wins; if none is connected, the first adapter's
    disconnected state is reported. SSID is kept for local display
    only -- see redact_sample for every shareable path.
    """
    text = (text or "").lstrip("\ufeff")
    low = text.lower()
    # Split into per-interface blocks on "Name :" lines.
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if re.match(r"^\s*Name\s*:", line) and current:
            blocks.append(current)
            current = [line]
        elif line.strip() or current:
            current.append(line)
    if current:
        blocks.append(current)
    interfaces = [_parse_interface_block(b) for b in blocks]
    interfaces = [f for f in interfaces if f.get("name") or f.get("state")]
    if not interfaces:
        if any(h in low for h in _NO_INTERFACE_HINTS):
            return _sample(status="no-wifi", message=NO_WIFI_MESSAGE)
        return _sample(status="unavailable",
                       message=UNAVAILABLE_MESSAGE)
    chosen = next(
        (f for f in interfaces
         if f.get("state", "").lower() == "connected"),
        interfaces[0])
    if chosen.get("state", "").lower() != "connected":
        return _sample(status="disconnected",
                       message=DISCONNECTED_MESSAGE,
                       adapter=chosen.get("name"))
    signal = _num(chosen.get("signal"))
    channel = _num(chosen.get("channel"))
    sample = _sample(
        status="connected",
        connected=True,
        adapter=chosen.get("name"),
        ssid=chosen.get("ssid") or None,
        band=chosen.get("band") or None,
        channel=int(channel) if channel is not None else None,
        radio=chosen.get("radio type") or None,
        signal_pct=int(signal) if signal is not None else None,
        receive_mbps=_num(chosen.get("receive rate (mbps)")),
        transmit_mbps=_num(chosen.get("transmit rate (mbps)")),
    )
    sample["quality"] = signal_quality(sample["signal_pct"])
    sample["guidance"] = guidance_for(sample)
    if sample["signal_pct"] is not None:
        sample["message"] = (
            f"Wi-Fi signal {sample['signal_pct']}% "
            f"({sample['quality']})"
            + (f" on {sample['band']}" if sample["band"] else "")
            + (f", channel {sample['channel']}"
               if sample["channel"] is not None else "")
            + ".")
    else:
        sample["message"] = (
            "Connected, but Windows did not report a signal "
            "percentage for this adapter.")
    return sample


def _sample(status: str, message: str = "", connected: bool = False,
            adapter=None, ssid=None, band=None, channel=None,
            radio=None, signal_pct=None, receive_mbps=None,
            transmit_mbps=None) -> dict:
    return {
        "schema": SCHEMA, "kind": KIND, "status": status,
        "connected": connected, "message": message,
        "adapter": adapter, "ssid": ssid, "band": band,
        "channel": channel, "radio": radio,
        "signal_pct": signal_pct,
        "quality": signal_quality(signal_pct),
        "receive_mbps": receive_mbps,
        "transmit_mbps": transmit_mbps,
        "guidance": [], "privacy_note": PRIVACY_NOTE,
        "noise_note": NOISE_NOTE, "link_rate_note": LINK_RATE_NOTE,
        "sampled_at": datetime.now(timezone.utc).isoformat(
            timespec="seconds"),
    }


def unavailable_sample() -> dict:
    return _sample(status="unavailable", message=UNAVAILABLE_MESSAGE)


def demo_sample(signal_pct: int = 72) -> dict:
    """Labelled synthetic sample (dashboard demo / CLI --demo)."""
    sample = _sample(
        status="connected", connected=True,
        adapter="Example Wi-Fi adapter", ssid="ExampleHomeWiFi",
        band="5 GHz", channel=44, radio="802.11ax",
        signal_pct=signal_pct, receive_mbps=866.0,
        transmit_mbps=866.0)
    sample["demo"] = True
    sample["guidance"] = guidance_for(sample)
    sample["message"] = (
        "Demo data -- a synthetic example, not your machine. "
        f"Wi-Fi signal {signal_pct}% ({sample['quality']}) on 5 GHz, "
        "channel 44.")
    return sample


def redact_sample(sample: dict) -> dict:
    """Shareable copy: SSID/adapter removed, numbers kept."""
    out = dict(sample or {})
    out["ssid"] = None
    out["adapter"] = None
    out["ssid_redacted"] = True
    return out


def summary_line(sample: dict | None = None,
                 spots: list[dict] | None = None) -> str | None:
    """Shareable one-liner. Never contains SSID or spot labels."""
    if spots:
        ranked = compare_spots(spots)["ranked"]
        if ranked:
            best = ranked[0]
            line = (f"Wi-Fi walk-around: best spot measured "
                    f"{best['signal_pct']:.0f}% signal"
                    + (f" on {best['band']}" if best.get("band")
                       else "")
                    + f" across {len(ranked)} marked spot(s) "
                      f"(network name and spot names hidden).")
            return line
    if not sample or sample.get("demo"):
        return None
    if sample.get("status") == "no-wifi":
        return "Wi-Fi: no adapter found (wired is best anyway)."
    if sample.get("status") == "disconnected":
        return "Wi-Fi: not connected during the check."
    if sample.get("connected") and sample.get("signal_pct") is not None:
        return (f"Wi-Fi signal {sample['signal_pct']}% "
                f"({sample['quality']})"
                + (f" on {sample['band']}" if sample.get("band")
                   else "")
                + " (network name hidden).")
    return None


def compare_spots(spots: list[dict]) -> dict:
    """Rank marked walk-around spots, honestly about noise.

    Each spot: {label, signal_pct (average), band, channel,
    receive_mbps, readings}. Labels are local-only display text and
    never leave through summary_line.
    """
    usable = []
    for spot in spots or []:
        if not isinstance(spot, dict):
            continue
        signal = _num(spot.get("signal_pct"))
        if signal is None:
            continue
        usable.append({
            "label": str(spot.get("label") or "Spot")[:60],
            "signal_pct": round(signal, 1),
            "band": spot.get("band"),
            "channel": spot.get("channel"),
            "receive_mbps": _num(spot.get("receive_mbps")),
            "transmit_mbps": _num(spot.get("transmit_mbps")),
            "readings": spot.get("readings") or 1,
            "quality": signal_quality(signal),
        })
    ranked = sorted(usable, key=lambda s: -s["signal_pct"])
    guidance: list[str] = []
    if not ranked:
        return {"ranked": [], "best": None, "guidance": [
            "No spots marked yet. Walk to a spot, let the reading "
            "settle for a few seconds, then mark it."]}
    best = ranked[0]
    for spot in ranked:
        spot["delta_vs_best"] = round(
            spot["signal_pct"] - best["signal_pct"], 1)
    if len(ranked) == 1:
        guidance.append(
            f"One spot marked ({best['label']}, "
            f"{best['signal_pct']:.0f}%). Mark at least one more "
            f"place -- nearer the router, or where you actually "
            f"game -- to compare.")
    else:
        runner = ranked[1]
        gap = best["signal_pct"] - runner["signal_pct"]
        if gap < 5:
            guidance.append(
                f"{best['label']} ({best['signal_pct']:.0f}%) and "
                f"{runner['label']} ({runner['signal_pct']:.0f}%) "
                f"are within noise of each other (under 5 points). "
                f"Pick by comfort, or re-mark both after a minute "
                f"to see if the gap is real.")
        else:
            guidance.append(
                f"Best so far: {best['label']} at "
                f"{best['signal_pct']:.0f}% -- {gap:.0f} points "
                f"ahead of {runner['label']}. That gap is bigger "
                f"than the usual wobble, so it is probably real.")
        # Band nuance: a slightly weaker 5/6 GHz spot often games
        # better than a stronger crowded 2.4 GHz spot.
        if str(best.get("band") or "").startswith("2.4"):
            five = next((s for s in ranked[1:]
                         if str(s.get("band") or "").startswith(
                             ("5", "6"))), None)
            if five and best["signal_pct"] - five["signal_pct"] <= 10:
                guidance.append(
                    f"Honest nuance: {five['label']} is on "
                    f"{five['band']} at {five['signal_pct']:.0f}%. "
                    f"Within about 10 points, the less crowded "
                    f"band usually games better than the stronger "
                    f"2.4 GHz spot -- try a match from each.")
    if best["signal_pct"] < 50:
        guidance.append(
            "Even the best spot is under 50%. Placement alone may "
            "not save this: router nearer the gaming spot, a mesh "
            "node/access point, or an Ethernet cable are the real "
            "fixes, in that order of effort.")
    guidance.append(NOISE_NOTE)
    return {"ranked": ranked, "best": best, "guidance": guidance}


def collect_wifi_sample(runner=subprocess.run, which=shutil.which,
                        timeout: int = 15) -> dict:
    """One live sample via the fixed netsh argv. Read-only."""
    netsh = which("netsh") or which("netsh.exe")
    if not netsh:
        return unavailable_sample()
    try:
        proc = runner([netsh, *NETSH_ARGS], capture_output=True,
                      text=True, stdin=subprocess.DEVNULL,
                      timeout=timeout)
    except Exception:
        return unavailable_sample()
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if not text.strip():
        return unavailable_sample()
    return parse_netsh_interfaces(text)


def format_sample(sample: dict, redact: bool = False) -> str:
    shown = redact_sample(sample) if redact else sample
    lines = ["WinTune Wi-Fi check (read-only)", shown.get("message", "")]
    if shown.get("connected"):
        if shown.get("ssid"):
            lines.append(f"  Network: {shown['ssid']} "
                         f"(shown locally only)")
        elif redact:
            lines.append("  Network: [hidden -- redacted output]")
        if shown.get("signal_pct") is not None:
            lines.append(f"  Signal: {shown['signal_pct']}% "
                         f"({shown['quality']})")
        if shown.get("band"):
            lines.append(f"  Band: {shown['band']}"
                         + (f", channel {shown['channel']}"
                            if shown.get("channel") is not None
                            else ""))
        if shown.get("receive_mbps") or shown.get("transmit_mbps"):
            lines.append(
                f"  Link rate: {shown.get('receive_mbps')} Mbps "
                f"receive / {shown.get('transmit_mbps')} Mbps "
                f"transmit (negotiated ceiling, not internet speed)")
        lines.extend(f"  {note}" for note in shown.get("guidance") or [])
        lines.append(PRIVACY_NOTE)
        lines.append(NOISE_NOTE)
    lines.append("Nothing was changed by this check.")
    return "\n".join(lines)
