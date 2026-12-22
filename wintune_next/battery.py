"""Battery health audit (v1.20.0): read-only wear, cycles, charge.

What Windows actually knows, and what WinTune does with it:

* **Design capacity vs full-charge capacity** (mWh) is the honest wear
  measure: a battery that was designed to hold 50 Wh and now holds
  42 Wh at "100%" has about 84% health / 16% wear. Sources, in order:
  CIM ``root\\wmi`` classes (``BatteryStaticData`` +
  ``BatteryFullChargedCapacity``), then ``powercfg /batteryreport
  /xml`` as a fallback when CIM does not expose capacities.
* **Cycle count** (``BatteryCycleCount`` / battery report) when the
  firmware reports it. Many laptops report 0 or nothing -- that is
  shown as "not reported", never invented. Context, honestly: most
  laptop batteries are rated for roughly 300-1,000 full cycles before
  dropping to about 80% health, and the maker decides the threshold,
  not WinTune.
* **Current charge + status** (``Win32_Battery`` + ``BatteryStatus``):
  percent, charging / discharging / plugged in / full.
* **Drain estimate, with its limits stated.** Instantaneous discharge
  rate divided into remaining capacity gives a rough "hours at the
  current drain" -- but drain swings wildly with screen brightness,
  a game starting, or Windows Update waking up. It is labelled a
  rough, right-now estimate everywhere it appears, and WinTune never
  turns it into a "your battery lasts X hours" promise.

Desktop / no battery is a calm first-class state, not an error: many
PCs have no battery to check. Missing fields degrade the same way --
whatever Windows did report is shown, whatever it did not is named.

Privacy: serial numbers and battery IDs are never collected (the
powercfg XML contains them; the parser drops them unread). The local
audit may carry the generic device/manufacturer name Windows reports;
the shareable summary line carries numbers only.

This module changes nothing: no power-plan edits, no charge-limit
tweaks, no "battery calibration" rituals. It measures and explains.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

SCHEMA = 1
KIND = "battery"

# --- honesty copy (single source; dashboard mirrors it, tests pin it)
NO_BATTERY_MESSAGE = (
    "No battery found on this PC -- that is normal for a desktop, "
    "and there is nothing to fix. If this is a laptop, Windows is "
    "not reporting its battery; check that the battery is seated "
    "and that no battery driver is disabled, then run WinTune again.")
UNAVAILABLE_MESSAGE = (
    "WinTune could not ask Windows about the battery on this PC "
    "(the Windows battery tools were not available). Nothing was "
    "changed. Advanced: run 'powercfg /batteryreport' in a terminal "
    "to see Windows' own battery report.")
DRAIN_LIMITS = (
    "Drain estimates are rough and right-now only: they divide the "
    "charge left by the drain measured at this instant. Brightness, "
    "a game, or a background update can halve or double the real "
    "time. Treat the number as a weather report, not a promise.")
HEALTH_CAVEAT = (
    "Health is an estimate from the battery's own fuel gauge, not a "
    "lab measurement. It can wobble a few points between checks, "
    "read above 100% on a new battery, and improve on paper after a "
    "full charge cycle recalibrates the gauge. Judge the trend over "
    "weeks, not one reading.")
CYCLE_NOTE = (
    "Cycle count is only shown when the battery firmware reports "
    "it -- many laptops report nothing, and that is not a fault. "
    "Most laptop batteries are rated for roughly 300-1,000 full "
    "cycles before reaching about 80% health; your maker's rating "
    "is the one that counts.")

# Win32_Battery.BatteryStatus codes -> plain words.
_WIN32_STATUS = {
    1: "discharging", 2: "plugged in", 3: "fully charged",
    4: "low", 5: "critical", 6: "charging",
    7: "charging (high)", 8: "charging (low)",
    9: "charging (critical)", 10: "unknown", 11: "partially charged",
}
# Win32_Battery.EstimatedRunTime uses this sentinel for "unknown"
# (0xFFFFFFFF minutes); anything absurd is treated the same way.
_RUNTIME_SENTINEL = 71582788


def _num(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def _as_list(value) -> list[dict]:
    """Normalise PowerShell JSON: dict | list | null -> list of dicts.

    ConvertTo-Json in Windows PowerShell 5.1 emits a bare object for a
    single item and sometimes null for an empty array, so every CIM
    result set goes through here.
    """
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, dict)]
    return []


def _clean_name(value) -> str | None:
    text = str(value or "").strip()
    # Firmware placeholders that carry no information.
    if not text or text.lower() in ("unknown", "to be filled by o.e.m.",
                                    "default string", "none"):
        return None
    return text[:80]


# ----------------------------------------------------------------------
# Parsers (pure; fixtures in tests, no Windows needed)
# ----------------------------------------------------------------------

def parse_battery_cim(text: str) -> list[dict]:
    """Parse the collector's CIM JSON into raw battery dicts.

    Expected shape (see CIM_COMMAND): {win32, static, full, cycle,
    status}, each a list (or bare object / null). Batteries are
    matched across classes by position -- Windows returns them in a
    consistent order, and there is no stable join key exposed by all
    five classes. A single-battery laptop (the overwhelmingly common
    case) is exact either way.
    """
    try:
        data = json.loads((text or "").lstrip("\ufeff"))
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    win32 = _as_list(data.get("win32"))
    static = _as_list(data.get("static"))
    full = _as_list(data.get("full"))
    cycle = _as_list(data.get("cycle"))
    status = _as_list(data.get("status"))
    count = max(len(win32), len(static), len(full), len(status))
    batteries = []
    for i in range(count):
        w = win32[i] if i < len(win32) else {}
        s = static[i] if i < len(static) else {}
        f = full[i] if i < len(full) else {}
        c = cycle[i] if i < len(cycle) else {}
        t = status[i] if i < len(status) else {}
        batteries.append({
            "name": _clean_name(s.get("DeviceName") or w.get("Name")),
            "manufacturer": _clean_name(s.get("ManufactureName")),
            "design_mwh": _num(s.get("DesignedCapacity")),
            "full_charge_mwh": _num(f.get("FullChargedCapacity")),
            "cycle_count": _num(c.get("CycleCount")),
            "charge_pct": _num(w.get("EstimatedChargeRemaining")),
            "win32_status": _num(w.get("BatteryStatus")),
            "estimated_runtime_min": _num(w.get("EstimatedRunTime")),
            "remaining_mwh": _num(t.get("RemainingCapacity")),
            "charge_rate_mw": _num(t.get("ChargeRate")),
            "discharge_rate_mw": _num(t.get("DischargeRate")),
            "voltage_mv": _num(t.get("Voltage") or w.get("DesignVoltage")),
            "power_online": t.get("PowerOnline")
                if isinstance(t.get("PowerOnline"), bool) else None,
            "charging": t.get("Charging")
                if isinstance(t.get("Charging"), bool) else None,
            "discharging": t.get("Discharging")
                if isinstance(t.get("Discharging"), bool) else None,
        })
    return batteries


def parse_battery_report_xml(text: str) -> list[dict]:
    """Parse ``powercfg /batteryreport /xml`` output.

    Only capacities + cycle count + generic names are read. The XML
    also contains the battery serial number and ID -- those elements
    are deliberately never touched, so they cannot leak into the
    audit, history or any summary.
    """
    try:
        root = ET.fromstring((text or "").lstrip("\ufeff"))
    except ET.ParseError:
        return []
    batteries = []
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] != "Battery":
            continue
        fields = {}
        for child in elem:
            fields[child.tag.rsplit("}", 1)[-1]] = (child.text or "").strip()
        batteries.append({
            # Chemistry (e.g. "Li-ion") is not a device name; the
            # report's Id/SerialNumber are never read at all.
            "name": None,
            "manufacturer": _clean_name(fields.get("Manufacturer")),
            "design_mwh": _num(fields.get("DesignCapacity")),
            "full_charge_mwh": _num(fields.get("FullChargeCapacity")),
            "cycle_count": _num(fields.get("CycleCount")),
            "charge_pct": None, "win32_status": None,
            "estimated_runtime_min": None, "remaining_mwh": None,
            "charge_rate_mw": None, "discharge_rate_mw": None,
            "voltage_mv": None, "power_online": None,
            "charging": None, "discharging": None,
        })
    return batteries


# ----------------------------------------------------------------------
# Verdicts
# ----------------------------------------------------------------------

def health_verdict(health_pct: float | None) -> tuple[str, str]:
    """(level, plain verdict) for a health percentage.

    Thresholds are guidance, not a maker's warranty line -- the copy
    says so. 80% is the industry-common "worn" marker (Apple and most
    laptop makers use it for service recommendations).
    """
    if health_pct is None:
        return ("unknown",
                "Windows did not report this battery's design and "
                "full-charge capacities, so WinTune cannot estimate "
                "wear. Charge and status below are still real; for "
                "capacities, Windows' own report is "
                "'powercfg /batteryreport' in a terminal.")
    if health_pct >= 90:
        return ("good",
                f"Battery health looks good: it still holds about "
                f"{health_pct:.0f}% of the charge it was designed "
                f"for. Nothing to do -- this is normal, healthy wear.")
    if health_pct >= 80:
        return ("normal-wear",
                f"Normal wear: the battery holds about "
                f"{health_pct:.0f}% of its design capacity. You will "
                f"notice somewhat shorter unplugged time than when "
                f"new, but this is expected ageing, not a fault.")
    if health_pct >= 70:
        return ("worn",
                f"Noticeably worn: about {health_pct:.0f}% of design "
                f"capacity remains. Unplugged time will feel much "
                f"shorter than new. No setting restores lost "
                f"capacity; plan around it (charger nearby) and "
                f"consider a replacement battery if the laptop is "
                f"otherwise worth keeping.")
    return ("replace",
            f"Heavily worn: only about {health_pct:.0f}% of design "
            f"capacity remains. Expect short unplugged time and "
            f"possible sudden shutdowns near empty. If the laptop "
            f"matters, a replacement battery is the real fix -- no "
            f"tweak brings capacity back. (Swollen battery? Stop "
            f"using it and get it serviced; that is a safety issue, "
            f"not a settings issue.)")


def _status_words(raw: dict) -> str:
    if raw.get("charging"):
        return "charging"
    if raw.get("discharging"):
        return "discharging"
    code = raw.get("win32_status")
    if code is not None and int(code) in _WIN32_STATUS:
        return _WIN32_STATUS[int(code)]
    if raw.get("power_online"):
        return "plugged in"
    if raw.get("power_online") is False:
        return "on battery"
    return "unknown"


def _drain_estimate(raw: dict, status: str) -> dict | None:
    """Rough hours-at-current-drain (or to full), or None.

    Only when actually discharging/charging with a sane rate. The
    limits copy travels with the number so no surface can show the
    estimate without its honesty label.
    """
    remaining = raw.get("remaining_mwh")
    if status.startswith("discharging") or status in ("low", "critical"):
        rate = raw.get("discharge_rate_mw")
        if remaining and rate and rate > 0:
            hours = remaining / rate
            if 0.05 <= hours <= 48:
                return {"kind": "time-left", "hours": round(hours, 1),
                        "rate_w": round(rate / 1000, 1),
                        "limits": DRAIN_LIMITS}
        runtime = raw.get("estimated_runtime_min")
        if runtime and 0 < runtime < _RUNTIME_SENTINEL \
                and runtime <= 48 * 60:
            return {"kind": "time-left",
                    "hours": round(runtime / 60, 1),
                    "rate_w": None, "limits": DRAIN_LIMITS,
                    "source": "windows-estimate"}
    if status.startswith("charging"):
        rate = raw.get("charge_rate_mw")
        full = raw.get("full_charge_mwh")
        if remaining is not None and full and rate and rate > 0 \
                and full > remaining:
            hours = (full - remaining) / rate
            if 0.05 <= hours <= 48:
                return {"kind": "time-to-full",
                        "hours": round(hours, 1),
                        "rate_w": round(rate / 1000, 1),
                        "limits": DRAIN_LIMITS}
    return None


def build_battery_audit(raw_batteries: list[dict],
                        source: str = "cim") -> dict:
    """Turn raw battery dicts into the dashboard/CLI audit dict."""
    batteries = []
    for raw in raw_batteries or []:
        design = raw.get("design_mwh")
        full = raw.get("full_charge_mwh")
        # Firmware sometimes reports 0 for "unknown"; that is missing
        # data, not a dead battery.
        if design is not None and design <= 0:
            design = None
        if full is not None and full <= 0:
            full = None
        health = None
        if design and full:
            health = round(full / design * 100, 1)
        wear = (round(max(0.0, 100 - health), 1)
                if health is not None else None)
        cycles = raw.get("cycle_count")
        # 0 cycles on a used battery means "firmware does not
        # report it" far more often than a factory-fresh pack.
        cycles = int(cycles) if cycles and cycles > 0 else None
        charge = raw.get("charge_pct")
        charge = (round(min(100.0, max(0.0, charge)), 0)
                  if charge is not None else None)
        status = _status_words(raw)
        level, verdict = health_verdict(health)
        batteries.append({
            "name": raw.get("name"),
            "manufacturer": raw.get("manufacturer"),
            "design_mwh": int(design) if design else None,
            "full_charge_mwh": int(full) if full else None,
            "design_wh": round(design / 1000, 1) if design else None,
            "full_charge_wh": round(full / 1000, 1) if full else None,
            "health_pct": health,
            "wear_pct": wear,
            "cycle_count": cycles,
            "charge_pct": int(charge) if charge is not None else None,
            "status": status,
            "power_online": raw.get("power_online"),
            "drain_estimate": _drain_estimate(raw, status),
            "level": level,
            "verdict": verdict,
        })
    if not batteries:
        return {
            "schema": SCHEMA, "kind": KIND, "status": "no-battery",
            "message": NO_BATTERY_MESSAGE, "batteries": [],
            "source": source, "drain_limits": DRAIN_LIMITS,
            "health_caveat": HEALTH_CAVEAT, "cycle_note": CYCLE_NOTE,
        }
    worst = min(batteries,
                key=lambda b: (b["health_pct"] is None,
                               b["health_pct"] or 0))
    if worst["health_pct"] is not None:
        message = worst["verdict"]
    else:
        message = ("Battery found, but Windows did not report its "
                   "capacities, so wear cannot be estimated. " +
                   worst["verdict"])
    return {
        "schema": SCHEMA, "kind": KIND, "status": "ok",
        "message": message, "batteries": batteries,
        "source": source, "drain_limits": DRAIN_LIMITS,
        "health_caveat": HEALTH_CAVEAT, "cycle_note": CYCLE_NOTE,
    }


def unavailable_audit() -> dict:
    return {
        "schema": SCHEMA, "kind": KIND, "status": "unavailable",
        "message": UNAVAILABLE_MESSAGE, "batteries": [],
        "source": None, "drain_limits": DRAIN_LIMITS,
        "health_caveat": HEALTH_CAVEAT, "cycle_note": CYCLE_NOTE,
    }


def demo_audit() -> dict:
    """Labelled synthetic example for the dashboard demo."""
    audit = build_battery_audit([{
        "name": "Example battery", "manufacturer": "Example",
        "design_mwh": 56000, "full_charge_mwh": 48720,
        "cycle_count": 412, "charge_pct": 76,
        "win32_status": 1, "estimated_runtime_min": 285,
        "remaining_mwh": 37027, "charge_rate_mw": None,
        "discharge_rate_mw": 8200, "voltage_mv": 11400,
        "power_online": False, "charging": False,
        "discharging": True,
    }], source="demo")
    audit["demo"] = True
    audit["message"] = ("Demo data -- a synthetic example, not your "
                        "machine. " + audit["message"])
    return audit


def summary_line(audit: dict) -> str | None:
    """Shareable one-liner: numbers only, no names/serials."""
    if not audit or audit.get("demo"):
        return None
    if audit.get("status") == "no-battery":
        return "Battery: none found (normal for a desktop)."
    bats = audit.get("batteries") or []
    if not bats:
        return None
    parts = []
    for b in bats:
        if b.get("health_pct") is not None:
            part = (f"Battery health about {b['health_pct']:.0f}% "
                    f"({b['wear_pct']:.0f}% wear")
            if b.get("cycle_count"):
                part += f", {b['cycle_count']} cycles"
            part += ")"
        else:
            part = "Battery present; Windows did not report wear"
        if b.get("charge_pct") is not None:
            part += f", currently {b['charge_pct']}% ({b['status']})"
        parts.append(part + ".")
    return " ".join(parts)


# ----------------------------------------------------------------------
# Collection (Windows; injected runner/which for tests)
# ----------------------------------------------------------------------

# One read-only CIM query set. Select-Object keeps the payload small
# and guarantees serial numbers are never even requested.
CIM_COMMAND = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$b=@(Get-CimInstance Win32_Battery | Select-Object Name,"
    "EstimatedChargeRemaining,BatteryStatus,EstimatedRunTime,"
    "DesignVoltage);"
    "$s=@(Get-CimInstance -Namespace root\\wmi -ClassName "
    "BatteryStaticData | Select-Object DesignedCapacity,"
    "ManufactureName,DeviceName);"
    "$f=@(Get-CimInstance -Namespace root\\wmi -ClassName "
    "BatteryFullChargedCapacity | Select-Object FullChargedCapacity);"
    "$c=@(Get-CimInstance -Namespace root\\wmi -ClassName "
    "BatteryCycleCount | Select-Object CycleCount);"
    "$t=@(Get-CimInstance -Namespace root\\wmi -ClassName BatteryStatus "
    "| Select-Object PowerOnline,Charging,Discharging,"
    "RemainingCapacity,ChargeRate,DischargeRate,Voltage);"
    "[ordered]@{win32=$b;static=$s;full=$f;cycle=$c;status=$t} "
    "| ConvertTo-Json -Depth 4"
)


def _run(runner, argv, timeout):
    return runner(argv, capture_output=True, text=True,
                  stdin=subprocess.DEVNULL, timeout=timeout)


def _collect_powercfg(runner, which, timeout) -> list[dict]:
    """Fallback: powercfg battery report XML via a temp file.

    The report file is deleted immediately after parsing; only the
    capacity numbers survive (see parse_battery_report_xml).
    """
    powercfg = which("powercfg") or which("powercfg.exe")
    if not powercfg:
        return []
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
                suffix=".xml", delete=False) as fh:
            tmp = Path(fh.name)
        proc = _run(runner, [powercfg, "/batteryreport", "/xml",
                             "/output", str(tmp)], timeout)
        if proc.returncode != 0 or not tmp.is_file():
            return []
        return parse_battery_report_xml(
            tmp.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception:
        return []
    finally:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass


def collect_battery(runner=subprocess.run, which=shutil.which,
                    timeout: int = 60) -> dict:
    """Read-only battery audit. Changes nothing, needs no admin."""
    powershell = (which("powershell") or which("powershell.exe")
                  or which("pwsh") or which("pwsh.exe"))
    raw: list[dict] = []
    cim_answered = False
    if powershell:
        try:
            proc = _run(runner, [powershell, "-NoProfile",
                                 "-NonInteractive", "-Command",
                                 CIM_COMMAND], timeout)
            if proc.returncode == 0 and (proc.stdout or "").strip():
                cim_answered = True
                raw = parse_battery_cim(proc.stdout)
        except Exception:
            cim_answered = False
    if cim_answered and not raw:
        # Windows answered and there is no battery: calm desktop
        # state. (powercfg would only say the same, slower.)
        return build_battery_audit([], source="cim")
    needs_capacities = raw and any(
        not b.get("design_mwh") or not b.get("full_charge_mwh")
        for b in raw)
    if needs_capacities or not raw:
        report = _collect_powercfg(runner, which, timeout)
        if report and raw:
            # Enrich CIM rows with report capacities by position.
            for i, row in enumerate(raw):
                if i < len(report):
                    for key in ("design_mwh", "full_charge_mwh",
                                "cycle_count", "manufacturer"):
                        if not row.get(key) and report[i].get(key):
                            row[key] = report[i][key]
            return build_battery_audit(raw, source="cim+powercfg")
        if report:
            return build_battery_audit(report, source="powercfg")
    if raw:
        return build_battery_audit(raw, source="cim")
    if cim_answered:
        return build_battery_audit([], source="cim")
    return unavailable_audit()


def format_audit(audit: dict) -> str:
    lines = ["WinTune battery check (read-only)", audit.get("message", "")]
    for b in audit.get("batteries") or []:
        label = b.get("name") or "Battery"
        lines.append(f"  {label}:")
        if b.get("health_pct") is not None:
            lines.append(
                f"    Health about {b['health_pct']:.0f}% "
                f"({b['wear_pct']:.0f}% wear) -- holds "
                f"{b['full_charge_wh']} Wh of its "
                f"{b['design_wh']} Wh design capacity.")
        else:
            lines.append("    Wear: Windows did not report "
                         "capacities, so it cannot be estimated.")
        if b.get("cycle_count"):
            lines.append(f"    Cycle count: {b['cycle_count']}")
        else:
            lines.append("    Cycle count: not reported by this "
                         "battery's firmware.")
        if b.get("charge_pct") is not None:
            lines.append(f"    Charge now: {b['charge_pct']}% "
                         f"({b['status']})")
        est = b.get("drain_estimate")
        if est:
            what = ("left at the current drain"
                    if est["kind"] == "time-left" else "to full")
            lines.append(f"    Roughly {est['hours']} h {what} "
                         f"(rough, right-now estimate).")
    if audit.get("batteries"):
        lines.append(HEALTH_CAVEAT)
        lines.append(CYCLE_NOTE)
        lines.append(DRAIN_LIMITS)
    lines.append("Nothing was changed by this check.")
    return "\n".join(lines)
