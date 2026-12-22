"""Local history + drift watch (v1.17.0).

Every one-click audit (WinTune.exe / WinTune.bat) appends one small
entry to ``backups/history/history.json`` inside the WinTune folder --
the same machine-local ``backups/`` tree that already holds the undo
journals, so it is git-ignored, survives ``git pull`` / ZIP updates
that keep the folder, and is trivially deletable by the user. Nothing
is uploaded, ever: there is no telemetry code path in this module.

What an entry holds (allowlist only -- see ``build_entry``):

* timestamp + WinTune version,
* overall + per-module scores/grades (same scoring as dashboard.html),
* a handful of key metrics: DNS timing + *kind*, Wi-Fi signal/band
  (never the SSID), network profile, NIC power-saving flag,
  bufferbloat grade, memory commit %, drive free space (letter +
  GB), process total, boot median, enabled-startup count, battery
  health/wear % + cycle count (v1.20.0; never serials or names),
* fixes applied since the previous check (friendly names only, read
  from journal *metadata* -- never file paths).

Privacy by construction: no file paths, usernames, computer names,
SSIDs, app/startup names or IP addresses are stored. DNS servers and
startup names are reduced to a one-way fingerprint + a plain kind /
count, purely so drift ("DNS changed back", "startup creep") can be
detected without keeping the identifying values. Even those
fingerprints are stripped from exports and from the copy embedded in
WinTune-Results.html. Demo data is never recorded: ``record_audit``
refuses demo-flagged input, and the dashboard's demo history is a
separate labelled synthetic series that is never written anywhere.

Safety: recording is read-only measurement bookkeeping (it reads the
audit JSON the collectors already wrote). The only deletion this
module can perform is ``delete_history`` removing exactly
``backups/history/history.json`` -- the bridge gates it behind the
session token + explicit confirmation, and the CLI behind ``--confirm``.
A corrupt history file is reported and left untouched, never guessed
at or silently overwritten.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import statistics
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__
from .redact import redact_obj

SCHEMA_VERSION = 1
HISTORY_REL = Path("backups") / "history" / "history.json"
MAX_ENTRIES = 500          # ~10 years of weekly checks
MAX_FIX_EVENTS = 500
MODULES = ("network", "memory", "storage", "processes", "boot")

# Well-known public resolvers WinTune itself recommends. Only used to
# classify DNS as "public-fast" vs "other" -- addresses are not stored.
PUBLIC_DNS = frozenset({
    "1.1.1.1", "1.0.0.1", "9.9.9.9", "149.112.112.112",
    "8.8.8.8", "8.8.4.4", "94.140.14.14", "94.140.15.15",
})

# Friendly fix names for journal metadata / bridge events. Anything not
# in this map is recorded under a generic label -- raw journal fields
# (which can contain paths) never reach the history file.
FIX_LABELS = {
    "DnsServers": "Faster web-address lookup (DNS)",
    "dns": "Faster web-address lookup (DNS)",
    "NetworkProfilePrivate": "Home network profile: Public to Private",
    "profile": "Home network profile: Public to Private",
    "NicPowerSavingOff": "Stop the network adapter napping",
    "nic": "Stop the network adapter napping",
    "organise": "Organise loose files",
    "organise-downloads": "Organise loose files in Downloads",
    "organise-documents": "Organise loose files in Documents",
    "duplicates": "Quarantine duplicate copies",
    "relocate": "Relocate a heavy folder",
    "storage": "Storage quarantine",
    "network": "Network fix",
    "processes": "Startup / process trim",
    "boot": "Boot & startup trim",
    "app-updates": "App updates (winget, not undoable)",
    "declarative-profile": "Profile import (wintune.json)",
}

_IP_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_GRADE_ORDER = {"A": 4, "B": 3, "C": 2, "D": 1, "F": 0}


class HistoryError(Exception):
    """History refused/corrupt -- calm, user-facing, nothing changed."""


# ----------------------------------------------------------------------
# Small helpers (scoring mirrors dashboard.html exactly)
# ----------------------------------------------------------------------

def _num(value) -> float | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def grade_from_score(score) -> str | None:
    if score is None:
        return None
    return ("A" if score >= 90 else "B" if score >= 75 else
            "C" if score >= 60 else "D" if score >= 45 else "F")


def _fingerprint(values) -> str | None:
    """One-way fingerprint of a value list (DNS servers, startup names).

    Lets drift detection notice a change without storing the values.
    Truncated SHA-256 of the sorted, normalised list.
    """
    items = sorted({str(v).strip().lower() for v in values or []
                    if str(v).strip()})
    if not items:
        return None
    return hashlib.sha256("\n".join(items).encode("utf-8")).hexdigest()[:16]


def _now() -> datetime:
    return datetime.now().astimezone()


def _parse_ts(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def history_path(work_dir: Path | str) -> Path:
    return Path(work_dir) / HISTORY_REL


# ----------------------------------------------------------------------
# Store load / save / delete
# ----------------------------------------------------------------------

def empty_store() -> dict:
    return {"schema": SCHEMA_VERSION, "entries": [], "fix_events": []}


def load_history(work_dir: Path | str) -> dict:
    """Load the store; missing file = empty store.

    Corrupt or wrong-schema files raise HistoryError and are left
    exactly as found -- history must never destroy its own evidence.
    """
    path = history_path(work_dir)
    if not path.is_file():
        return empty_store()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise HistoryError(
            "Your WinTune history file could not be read, so it was "
            "left untouched. It lives at backups\\history\\history.json "
            "in the WinTune folder -- delete that one file yourself if "
            "you want history to start fresh. Nothing else changed."
        ) from exc
    if (not isinstance(data, dict)
            or data.get("schema") != SCHEMA_VERSION
            or not isinstance(data.get("entries"), list)):
        raise HistoryError(
            "Your WinTune history file is not in a format this version "
            "understands, so it was left untouched "
            "(backups\\history\\history.json). Nothing else changed.")
    data.setdefault("fix_events", [])
    if not isinstance(data["fix_events"], list):
        data["fix_events"] = []
    return data


def save_history(work_dir: Path | str, store: dict) -> Path:
    """Atomically write the store (temp file + replace, same folder)."""
    path = history_path(work_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    store = dict(store)
    store["entries"] = list(store.get("entries") or [])[-MAX_ENTRIES:]
    store["fix_events"] = list(store.get("fix_events") or [])[-MAX_FIX_EVENTS:]
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=".history-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(store, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def delete_history(work_dir: Path | str) -> bool:
    """Delete exactly the history file. Returns True if one existed.

    The path is fixed relative to the WinTune folder -- no caller
    input can redirect this at any other file.
    """
    path = history_path(work_dir)
    # Defence in depth: the resolved target must be the history file
    # inside this work dir's backups/history, nothing else.
    expected = (Path(work_dir).resolve() / "backups" / "history"
                / "history.json")
    if path.resolve() != expected and path.exists():
        raise HistoryError(
            "Refused: the history path did not resolve to "
            "backups\\history\\history.json. Nothing was deleted.")
    if not path.is_file():
        return False
    path.unlink()
    return True


# ----------------------------------------------------------------------
# Extracting an entry from audit JSON (allowlist only)
# ----------------------------------------------------------------------

def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig",
                                         errors="replace"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _probe_endpoints(csv_path: Path) -> list[dict]:
    """Per-endpoint idle/loaded medians from network-probes.csv.

    Endpoint *names* are used only to group rows in memory; they are
    never written to history (only gateway numbers + worst score).
    """
    try:
        text = csv_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    buckets: dict[str, dict] = {}
    for row in csv.DictReader(io.StringIO(text)):
        if not row:
            continue
        lower = {str(k).strip().lower(): v for k, v in row.items() if k}
        name = str(lower.get("endpoint") or lower.get("target")
                   or "endpoint").strip().lower()
        load = str(lower.get("load") or "idle").strip().lower()
        bucket = buckets.setdefault(
            name, {"idle": [], "loaded": [], "total": 0, "missed": 0})
        bucket["total"] += 1
        rtt = _num(lower.get("rttms") or lower.get("rtt_ms")
                   or lower.get("ms") or lower.get("latency"))
        if rtt is None:
            bucket["missed"] += 1
        elif load in ("idle", ""):
            bucket["idle"].append(rtt)
        else:
            bucket["loaded"].append(rtt)
    out = []
    for name, b in buckets.items():
        idle = b["idle"] or b["loaded"]
        if not idle:
            continue
        jitter = None
        if len(idle) > 1:
            ordered = sorted(idle)
            p95 = ordered[min(len(ordered) - 1,
                              int(len(ordered) * 0.95))]
            jitter = round(p95 - statistics.median(ordered), 1)
        out.append({
            "name": name,
            "idle": statistics.median(idle),
            "loaded": (statistics.median(b["loaded"])
                       if b["idle"] and b["loaded"] else None),
            "jitter": jitter,
            "loss": (round(b["missed"] / b["total"] * 100, 1)
                     if b["total"] else None),
        })
    return out


def _score_network(audit: dict, endpoints: list[dict]) -> int | None:
    if endpoints:
        worst = None
        for e in endpoints:
            s = 100.0
            if e["idle"] is not None:
                s -= _clamp((e["idle"] - 15) * 0.9, 0, 45)
            if e["jitter"] is not None:
                s -= _clamp((e["jitter"] - 2) * 4, 0, 30)
            if e["loss"] is not None:
                s -= _clamp(e["loss"] * 25, 0, 40)
            if e["loaded"] is not None and e["idle"] is not None:
                s -= _clamp(((e["loaded"] - e["idle"]) - 10) * 0.35, 0, 30)
            worst = s if worst is None else min(worst, s)
        return int(_clamp(round(worst), 0, 100))
    wifi = audit.get("wifi") or {}
    dns = audit.get("dns") or {}
    signal = _num(wifi.get("signal_pct"))
    dns_ms = _num(dns.get("median_resolution_ms"))
    if signal is None and dns_ms is None:
        return None
    s = 88.0
    if signal is not None:
        s -= _clamp((75 - signal) * 0.7, 0, 40)
    if dns_ms is not None:
        s -= _clamp((dns_ms - 25) * 0.35, 0, 30)
    if str(audit.get("network_profile") or "").lower() == "public":
        s -= 8
    return int(_clamp(round(s), 0, 100))


def _score_memory(audit: dict) -> int | None:
    total = _num(audit.get("total_mb"))
    if not total:
        return None
    commit_used = _num(audit.get("commit_used_mb"))
    commit_limit = _num(audit.get("commit_limit_mb"))
    if commit_limit:
        ratio = (commit_used or 0) / commit_limit
    else:
        avail = _num(audit.get("available_mb"))
        used = _num(audit.get("used_mb"))
        if used is None and avail is not None:
            used = total - avail
        ratio = (used or 0) / total
    return int(_clamp(round(100 - _clamp((ratio - 0.45) * 160, 0, 85)),
                      0, 100))


def _score_storage(scan: dict) -> int | None:
    drives = [d for d in scan.get("drives") or [] if isinstance(d, dict)]
    ratios = []
    for d in drives:
        free, total = _num(d.get("free_gb")), _num(d.get("total_gb"))
        if free is not None and total:
            ratios.append(free / total)
    if not ratios:
        return None
    return int(_clamp(round(35 + min(ratios) * 110), 0, 100))


def _score_processes(census: dict) -> int | None:
    by_cat = census.get("by_category")
    if not isinstance(by_cat, dict) or not by_cat:
        return None
    total_ram = 0.0
    junk = 0.0
    for name, bucket in by_cat.items():
        ram = _num((bucket or {}).get("ram_mb")) or 0.0
        total_ram += ram
        if re.search(r"unknown|launcher|chat", str(name), re.I):
            junk += ram
    if not total_ram:
        return None
    return int(_clamp(round(96 - (junk / total_ram) * 90), 0, 100))


def _boot_durations(audit: dict) -> list[float]:
    out = []
    for item in audit.get("boot_history") or []:
        if isinstance(item, (int, float)):
            value = _num(item)
        elif isinstance(item, dict):
            value = None
            for key in ("duration_sec", "total_sec", "boot_time_sec",
                        "seconds", "sec", "duration", "total"):
                value = _num(item.get(key))
                if value is not None:
                    break
            if value is None:
                ms = _num(item.get("duration_ms") or item.get("total_ms"))
                value = ms / 1000 if ms is not None else None
        else:
            value = None
        if value is not None and 0 < value < 3600:
            out.append(value)
    return out


def _score_boot(audit: dict, median_sec: float | None,
                startup_enabled: int | None) -> int | None:
    if median_sec is None:
        return None
    s = 100 - _clamp((median_sec - 35) * 1.1, 0, 70)
    if startup_enabled is not None:
        s -= _clamp((startup_enabled - 8) * 1.5, 0, 18)
    return int(_clamp(round(s), 0, 100))


def build_entry(work_dir: Path | str, *, when: datetime | None = None,
                fixes_applied: list[str] | None = None) -> dict:
    """Build one history entry from the collectors' audit JSON.

    Reads ``data/*.json`` (+ probes CSV) under ``work_dir``. Only the
    allowlisted metrics below are copied out -- everything else in the
    audit files (paths, names, SSIDs, addresses) stays behind.
    """
    work = Path(work_dir)
    data = work / "data"
    net = _read_json(data / "network-audit.json")
    mem = _read_json(data / "memory-audit.json")
    sto = _read_json(data / "storage-scan.json")
    proc = _read_json(data / "process-census.json")
    boot = _read_json(data / "boot-audit.json")
    battery = _read_json(data / "battery.json")
    endpoints = _probe_endpoints(data / "network-probes.csv")

    metrics: dict = {}

    # --- network ---
    dns = net.get("dns") or {}
    servers = [str(s).strip() for s in dns.get("servers") or []
               if str(s).strip()]
    if servers:
        metrics["dns_kind"] = (
            "public-fast" if all(s in PUBLIC_DNS for s in servers)
            else "other")
        metrics["dns_fingerprint"] = _fingerprint(servers)
        metrics["dns_server_count"] = len(servers)
    dns_ms = _num(dns.get("median_resolution_ms"))
    if dns_ms is not None:
        metrics["dns_ms"] = round(dns_ms, 1)
    wifi = net.get("wifi") or {}
    if _num(wifi.get("signal_pct")) is not None:
        metrics["wifi_signal_pct"] = round(_num(wifi["signal_pct"]), 0)
    band = str(wifi.get("band") or "").strip()
    if band in ("2.4 GHz", "5 GHz", "6 GHz"):
        metrics["wifi_band"] = band
    # Channel + link rate are numbers, safe to trend; the SSID in
    # the same audit dict is never copied (privacy by construction).
    channel = _num(wifi.get("channel"))
    if channel is not None and 1 <= channel <= 233:
        metrics["wifi_channel"] = int(channel)
    link = _num(wifi.get("receive_rate_mbps"))
    if link is not None and link > 0:
        metrics["wifi_link_mbps"] = round(link, 0)
    profile = str(net.get("network_profile") or "").strip().title()
    if profile in ("Public", "Private"):
        metrics["network_profile"] = profile
    nic = net.get("nic") or {}
    if isinstance(nic.get("allow_turn_off"), bool):
        metrics["nic_allow_turn_off"] = nic["allow_turn_off"]
    gateway = next((e for e in endpoints if "gateway" in e["name"]), None)
    if gateway:
        metrics["gateway_idle_ms"] = round(gateway["idle"], 1)
        if gateway["jitter"] is not None:
            metrics["gateway_jitter_ms"] = gateway["jitter"]
        if gateway["loss"] is not None:
            metrics["gateway_loss_pct"] = gateway["loss"]
    # Bufferbloat from the network report, when the analysis ran.
    report = _read_json(data / "network-report.json")
    bloat = ((report.get("bufferbloat") or {}).get("worst") or {})
    if str(bloat.get("grade") or "").upper() in _GRADE_ORDER:
        metrics["bufferbloat_grade"] = str(bloat["grade"]).upper()
    if _num(bloat.get("delta_p95_ms")) is not None:
        metrics["bufferbloat_ms"] = round(_num(bloat["delta_p95_ms"]), 1)

    # --- memory ---
    total_mb = _num(mem.get("total_mb"))
    commit_used = _num(mem.get("commit_used_mb"))
    commit_limit = _num(mem.get("commit_limit_mb"))
    if total_mb:
        metrics["ram_total_gb"] = round(total_mb / 1024, 1)
    if commit_limit:
        metrics["commit_pct"] = round((commit_used or 0)
                                      / commit_limit * 100, 1)
    avail = _num(mem.get("available_mb"))
    if total_mb and avail is not None:
        metrics["ram_available_pct"] = round(avail / total_mb * 100, 1)

    # --- storage (drive letter + GB only, never paths) ---
    drives = []
    for d in sto.get("drives") or []:
        if not isinstance(d, dict):
            continue
        name = str(d.get("name") or "").strip().upper()
        free, total = _num(d.get("free_gb")), _num(d.get("total_gb"))
        if re.fullmatch(r"[A-Z]:?", name) and free is not None and total:
            drives.append({"drive": name.rstrip(":") + ":",
                           "free_gb": round(free, 1),
                           "total_gb": round(total, 1)})
    if drives:
        metrics["drives"] = drives

    # --- processes ---
    total_proc = _num(proc.get("total_processes") or proc.get("total"))
    if total_proc is not None:
        metrics["process_total"] = int(total_proc)

    # --- boot + startup (count + fingerprint, never names) ---
    durations = _boot_durations(boot)
    median_sec = (round(statistics.median(durations), 1)
                  if durations else _num(boot.get("median_sec")))
    if median_sec is not None:
        metrics["boot_median_sec"] = round(float(median_sec), 1)
    startup = [e for e in boot.get("startup_entries") or []
               if isinstance(e, dict)]
    startup_enabled = None
    if startup:
        enabled = [e for e in startup if e.get("enabled")]
        startup_enabled = len(enabled)
        metrics["startup_enabled"] = startup_enabled
        metrics["startup_total"] = len(startup)
        metrics["startup_fingerprints"] = sorted(filter(None, (
            _fingerprint([e.get("name") or ""]) for e in enabled)))

    # --- battery (v1.20.0): wear trend, numbers only ---
    # Worst battery wins (multi-battery laptops); charge % is
    # transient and deliberately not trended. No-battery desktops
    # record the calm fact so drift never invents a disappearance.
    if battery.get("kind") == "battery" and not battery.get("demo"):
        if battery.get("status") == "no-battery":
            metrics["battery_present"] = False
        bats = [b for b in battery.get("batteries") or []
                if isinstance(b, dict)]
        if bats:
            metrics["battery_present"] = True
            healths = [_num(b.get("health_pct")) for b in bats]
            healths = [h for h in healths if h is not None]
            if healths:
                metrics["battery_health_pct"] = round(min(healths), 1)
                metrics["battery_wear_pct"] = round(
                    max(0.0, 100 - min(healths)), 1)
            cycles = [_num(b.get("cycle_count")) for b in bats]
            cycles = [c for c in cycles if c]
            if cycles:
                metrics["battery_cycle_count"] = int(max(cycles))

    scores = {
        "network": _score_network(net, endpoints),
        "memory": _score_memory(mem),
        "storage": _score_storage(sto),
        "processes": _score_processes(proc),
        "boot": _score_boot(boot, median_sec, startup_enabled),
    }
    modules = {k: {"score": v, "grade": grade_from_score(v)}
               for k, v in scores.items() if v is not None}
    measured = [v for v in scores.values() if v is not None]
    overall = (int(round(sum(measured) / len(measured)))
               if measured else None)

    stamp = (when or _now())
    return {
        "timestamp": stamp.isoformat(timespec="seconds"),
        "version": __version__,
        "source": "audit",
        "overall": {"score": overall, "grade": grade_from_score(overall)},
        "modules": modules,
        "metrics": metrics,
        "fixes_applied": list(fixes_applied or []),
    }


# ----------------------------------------------------------------------
# Fixes applied (journal metadata + bridge events)
# ----------------------------------------------------------------------

def fix_label(raw: object) -> str:
    """Map a journal/bridge fix id to a friendly name (allowlist)."""
    return FIX_LABELS.get(str(raw or "").strip(),
                          "A WinTune fix (see its undo journal)")


def scan_journal_fixes(work_dir: Path | str,
                       since: datetime | None) -> list[dict]:
    """Fix events from undo-journal metadata newer than ``since``.

    Only the journal's change/action/status fields are read, and only
    to pick a friendly label -- paths inside journals never enter
    history. The history folder itself is excluded.
    """
    backups = Path(work_dir) / "backups"
    if not backups.is_dir():
        return []
    events = []
    journals = sorted(backups.glob("*/*.json"))[:400]
    for journal in journals:
        if journal.parent.name == "history":
            continue
        try:
            mtime = datetime.fromtimestamp(
                journal.stat().st_mtime).astimezone()
        except OSError:
            continue
        if since is not None and mtime <= since:
            continue
        data = _read_json(journal)
        if not data:
            continue
        raw = (data.get("change") or data.get("action")
               or data.get("kind") or journal.parent.name)
        status = str(data.get("status") or "").lower()
        if status in ("planned", "applying", "rolled-back",
                      "undo-failed"):
            continue  # never landed / was rolled back: not a fix
        action = "undone" if status in ("undone", "undoing") else "applied"
        # Journal filenames carry a timestamp, so the name alone is
        # the dedupe key -- matching bridge-recorded events, which
        # only ever see the basename (never a path in history).
        key = hashlib.sha256(journal.name.encode()).hexdigest()[:16]
        events.append({
            "timestamp": mtime.isoformat(timespec="seconds"),
            "fix": fix_label(raw),
            "action": action,
            "dedupe": f"journal:{key}",
        })
    return events


def _merge_fix_events(store: dict, events: list[dict]) -> list[dict]:
    """Append unseen fix events; return the ones actually added."""
    seen = {e.get("dedupe") for e in store.get("fix_events") or []}
    added = []
    for event in events:
        if event.get("dedupe") in seen:
            continue
        seen.add(event.get("dedupe"))
        store.setdefault("fix_events", []).append(event)
        added.append(event)
    return added


def record_fix_event(work_dir: Path | str, fix_id: object,
                     action: str = "applied",
                     journal_name: str | None = None,
                     when: datetime | None = None) -> bool:
    """Record one bridge-applied/undone fix. Never raises into apply.

    Returns True if recorded. History bookkeeping must never break a
    fix the user already confirmed, so callers may ignore failures --
    but they are also swallowed here for the same reason.
    """
    try:
        store = load_history(work_dir)
        stamp = when or _now()
        if journal_name:
            key = hashlib.sha256(
                Path(journal_name).name.encode()).hexdigest()[:16]
            dedupe = f"journal:{key}"
        else:
            dedupe = (f"bridge:{fix_id}:{action}:"
                      f"{stamp.isoformat(timespec='seconds')}")
        added = _merge_fix_events(store, [{
            "timestamp": stamp.isoformat(timespec="seconds"),
            "fix": fix_label(fix_id),
            "action": action if action in ("applied", "undone")
            else "applied",
            "dedupe": dedupe,
        }])
        if added:
            save_history(work_dir, store)
        return bool(added)
    except Exception:
        return False


# ----------------------------------------------------------------------
# Recording an audit
# ----------------------------------------------------------------------

_DERIVED_METRICS = ("dns_changed_since_prev",
                    "startup_new_since_prev")


def _same_measurement(a: dict, b: dict) -> bool:
    def metrics(entry):
        return {k: v for k, v in (entry.get("metrics") or {}).items()
                if k not in _DERIVED_METRICS}
    return (a.get("overall") == b.get("overall")
            and a.get("modules") == b.get("modules")
            and metrics(a) == metrics(b))


def record_audit(work_dir: Path | str, *,
                 when: datetime | None = None,
                 demo: bool = False) -> dict:
    """Append one entry for the audit that just ran in ``work_dir``.

    Returns {"recorded": bool, "entry": ..., "message": ...}.
    Demo data is refused outright -- it must never pollute real
    history. A re-run within 10 minutes measuring identically is a
    no-op (double-click / bridge-only reopen cannot duplicate).
    """
    if demo:
        raise HistoryError(
            "Demo data is never recorded into your real history.")
    work = Path(work_dir)
    store = load_history(work)
    entries = store.setdefault("entries", [])
    previous = entries[-1] if entries else None
    prev_ts = _parse_ts((previous or {}).get("timestamp"))

    # Fixes applied since the last check (first run: last 31 days,
    # so the monthly summary has something honest to show).
    since = prev_ts or ((when or _now()) - timedelta(days=31))
    scanned = scan_journal_fixes(work, since)
    added = _merge_fix_events(store, scanned)
    fixes = [e["fix"] for e in added if e["action"] == "applied"]

    entry = build_entry(work, when=when, fixes_applied=fixes)
    if entry["overall"]["score"] is None and not entry["modules"]:
        # Nothing measured (all collectors failed): do not record an
        # empty grade that would look like a crash in the trend.
        if added:
            save_history(work, store)
        return {"recorded": False, "entry": None,
                "message": "No checks measured, so nothing was added "
                           "to history."}

    # Derived drift helpers that are safe to embed/export (counts and
    # booleans only -- the fingerprints themselves stay local).
    if previous:
        prev_metrics = previous.get("metrics") or {}
        metrics = entry["metrics"]
        if (metrics.get("dns_fingerprint")
                and prev_metrics.get("dns_fingerprint")):
            metrics["dns_changed_since_prev"] = (
                metrics["dns_fingerprint"]
                != prev_metrics["dns_fingerprint"])
        prev_start = set(prev_metrics.get("startup_fingerprints") or [])
        cur_start = set(metrics.get("startup_fingerprints") or [])
        if prev_start or cur_start:
            metrics["startup_new_since_prev"] = len(cur_start - prev_start)

    stamp = _parse_ts(entry["timestamp"])
    if (previous and prev_ts and stamp
            and abs((stamp - prev_ts).total_seconds()) <= 600
            and _same_measurement(previous, entry)):
        if added:
            save_history(work, store)
        return {"recorded": False, "entry": previous,
                "message": "Same measurement as a few minutes ago, so "
                           "history was not duplicated."}

    entries.append(entry)
    save_history(work, store)
    return {"recorded": True, "entry": entry,
            "message": "Saved to your local history "
                       "(backups\\history\\history.json). "
                       "Nothing was uploaded."}


# ----------------------------------------------------------------------
# Export (redacted) + embed copy
# ----------------------------------------------------------------------

# Export allowlists. Export REBUILDS every entry/event from these
# fields with type checks, rather than copying the store and
# deleting known-bad keys: a hand-edited / future / poisoned store
# field (path, username, SSID, fingerprint, arbitrary nested blob)
# cannot ride into a shareable export just because nobody thought
# to blacklist its name.
_EXPORT_FIX_NAMES = frozenset(FIX_LABELS.values()) | {
    "A WinTune fix (see its undo journal)"}
_EXPORT_NUM_METRICS = frozenset({
    "dns_ms", "wifi_signal_pct", "wifi_link_mbps",
    "gateway_idle_ms", "gateway_jitter_ms", "gateway_loss_pct",
    "bufferbloat_ms", "ram_total_gb", "commit_pct",
    "ram_available_pct", "boot_median_sec", "battery_health_pct",
    "battery_wear_pct"})
_EXPORT_INT_METRICS = frozenset({
    "dns_server_count", "wifi_channel", "process_total",
    "startup_enabled", "startup_total", "battery_cycle_count",
    "startup_new_since_prev"})
_EXPORT_BOOL_METRICS = frozenset({
    "nic_allow_turn_off", "battery_present",
    "dns_changed_since_prev"})
_EXPORT_ENUM_METRICS = {
    "dns_kind": frozenset({"public-fast", "other"}),
    "wifi_band": frozenset({"2.4 GHz", "5 GHz", "6 GHz"}),
    "network_profile": frozenset({"Public", "Private"}),
    "bufferbloat_grade": frozenset(_GRADE_ORDER),
}
_VERSION_TEXT_RE = re.compile(r"^\d+(?:\.\d+){0,3}"
                              r"(?:-[0-9A-Za-z.-]+)?$")


def _export_num(value, *, integer: bool = False):
    number = _num(value)
    if number is None or abs(number) > 1e9:
        return None
    if integer:
        return int(number) if float(number).is_integer() \
            and number >= 0 else None
    # Preserve the stored int/float shape for valid values.
    return value if isinstance(value, (int, float)) \
        and not isinstance(value, bool) else number


def _export_score_block(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    score = _export_num(raw.get("score"))
    if score is not None and not 0 <= score <= 100:
        score = None
    grade = raw.get("grade")
    return {"score": score,
            "grade": grade if isinstance(grade, str)
            and grade in _GRADE_ORDER else None}


def _export_metrics(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {}
    for key in sorted(_EXPORT_NUM_METRICS):
        if key in raw:
            value = _export_num(raw[key])
            if value is not None and value >= 0:
                out[key] = value
    for key in sorted(_EXPORT_INT_METRICS):
        if key in raw:
            value = _export_num(raw[key], integer=True)
            if value is not None:
                out[key] = value
    for key in sorted(_EXPORT_BOOL_METRICS):
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    for key, allowed in _EXPORT_ENUM_METRICS.items():
        if isinstance(raw.get(key), str) and raw[key] in allowed:
            out[key] = raw[key]
    drives = []
    for drive in (raw.get("drives") or [])[:26] \
            if isinstance(raw.get("drives"), list) else []:
        if not isinstance(drive, dict):
            continue
        letter = drive.get("drive")
        free = _export_num(drive.get("free_gb"))
        total = _export_num(drive.get("total_gb"))
        if isinstance(letter, str) \
                and re.fullmatch(r"[A-Z]:", letter) \
                and free is not None and free >= 0 \
                and total is not None and total >= 0:
            drives.append({"drive": letter, "free_gb": free,
                           "total_gb": total})
    if drives:
        out["drives"] = drives
    return out


def _export_entry(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    stamp = raw.get("timestamp")
    if not isinstance(stamp, str) or len(stamp) > 64 \
            or _parse_ts(stamp) is None:
        return None
    entry: dict = {"timestamp": stamp}
    version = raw.get("version")
    if isinstance(version, str) \
            and _VERSION_TEXT_RE.fullmatch(version):
        entry["version"] = version
    if raw.get("source") == "audit":
        entry["source"] = "audit"
    entry["overall"] = _export_score_block(raw.get("overall"))
    modules = {}
    raw_modules = raw.get("modules") \
        if isinstance(raw.get("modules"), dict) else {}
    for name in MODULES:
        if isinstance(raw_modules.get(name), dict):
            modules[name] = _export_score_block(raw_modules[name])
    entry["modules"] = modules
    entry["metrics"] = _export_metrics(raw.get("metrics"))
    fixes = []
    for fix in (raw.get("fixes_applied") or [])[:50] \
            if isinstance(raw.get("fixes_applied"), list) else []:
        if isinstance(fix, str) and fix in _EXPORT_FIX_NAMES \
                and fix not in fixes:
            fixes.append(fix)
    entry["fixes_applied"] = fixes
    return entry


def _export_fix_event(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    stamp = raw.get("timestamp")
    if not isinstance(stamp, str) or len(stamp) > 64 \
            or _parse_ts(stamp) is None \
            or not isinstance(raw.get("fix"), str) \
            or raw.get("fix") not in _EXPORT_FIX_NAMES \
            or raw.get("action") not in ("applied", "undone"):
        return None
    return {"timestamp": stamp, "fix": raw["fix"],
            "action": raw["action"]}


def export_history(store: dict) -> dict:
    """Redacted, shareable copy: grades/metrics/fix names only.

    Rebuilt field-by-field from the allowlists above (never a
    copy-minus-blacklist of the store), then redacted / IP-scrubbed
    again as defence in depth. No paths, usernames, IP addresses
    or fingerprints -- safe to post when asking for help, like the
    dashboard's short summary.
    """
    store = store if isinstance(store, dict) else {}
    raw_entries = store.get("entries") \
        if isinstance(store.get("entries"), list) else []
    raw_events = store.get("fix_events") \
        if isinstance(store.get("fix_events"), list) else []
    clean = {
        "schema": SCHEMA_VERSION,
        "exported_by": f"WinTune {__version__}",
        "note": "Local WinTune history export. Grades, key metrics "
                "and fix names only -- no file paths, usernames or "
                "IP addresses. Nothing was uploaded to make this.",
        "entries": [e for e in (_export_entry(r) for r in
                                raw_entries[-MAX_ENTRIES:])
                    if e is not None],
        "fix_events": [e for e in (_export_fix_event(r) for r in
                                   raw_events[-MAX_FIX_EVENTS:])
                       if e is not None],
    }
    clean = redact_obj(clean)

    def scrub_ips(value):
        if isinstance(value, str):
            return _IP_RE.sub("[address removed]", value)
        if isinstance(value, list):
            return [scrub_ips(v) for v in value]
        if isinstance(value, dict):
            return {k: scrub_ips(v) for k, v in value.items()}
        return value

    return scrub_ips(clean)


def embedded_history(work_dir: Path | str) -> dict | None:
    """History copy safe to embed in WinTune-Results.html, or None."""
    try:
        store = load_history(work_dir)
    except HistoryError:
        return None
    if not store.get("entries"):
        return None
    return export_history(store)


# ----------------------------------------------------------------------
# Drift detection (calm, plain language)
# ----------------------------------------------------------------------

def _metric(entry: dict | None, key: str):
    return ((entry or {}).get("metrics") or {}).get(key)


def _drift_between(latest: dict, other: dict, label: str) -> list[dict]:
    """Drift items comparing latest vs one earlier entry."""
    items = []

    def add(kind, severity, title, detail):
        items.append({"kind": kind, "severity": severity,
                      "title": title, "detail": detail,
                      "compared_to": label})

    # Overall grade / score
    new_score = (latest.get("overall") or {}).get("score")
    old_score = (other.get("overall") or {}).get("score")
    new_grade = (latest.get("overall") or {}).get("grade")
    old_grade = (other.get("overall") or {}).get("grade")
    if (new_score is not None and old_score is not None
            and (abs(new_score - old_score) >= 5
                 or new_grade != old_grade)):
        if new_score > old_score:
            add("grade", "good",
                f"Overall grade improved: {old_grade} → {new_grade}",
                f"Score {old_score} → {new_score} since {label}. "
                "Whatever changed, it helped -- no action needed.")
        else:
            add("grade", "watch",
                f"Overall grade slipped: {old_grade} → {new_grade}",
                f"Score {old_score} → {new_score} since {label}. "
                "One check can wobble (Wi-Fi, a busy evening); the "
                "items below say what actually moved.")

    # DNS changed back / changed / improved
    new_kind, old_kind = _metric(latest, "dns_kind"), _metric(other, "dns_kind")
    dns_changed = _metric(latest, "dns_changed_since_prev")
    if old_kind == "public-fast" and new_kind not in (None, "public-fast"):
        add("dns", "watch", "DNS changed back",
            "Your web-address lookup (DNS) was on a fast public "
            "resolver and is not any more -- Windows updates and "
            "router resets do this quietly. Menus/logins may feel "
            "slower; in-game ping is unaffected. The DNS card below "
            "can set it again, with undo.")
    elif new_kind == "public-fast" and old_kind not in (None, "public-fast"):
        add("dns", "good", "DNS is on a fast public resolver now",
            f"That changed since {label} -- browsing and logins "
            "should feel snappier.")
    elif dns_changed and label == "your previous check":
        add("dns", "info", "DNS servers changed",
            "Different DNS servers than your previous check, still "
            "the same kind. Nothing to do unless browsing feels slow.")

    # Network profile / NIC power saving quietly reverting
    if (_metric(other, "network_profile") == "Private"
            and _metric(latest, "network_profile") == "Public"):
        add("profile", "watch", "Home network is Public again",
            "Windows sometimes resets this after updates. On your "
            "own Wi-Fi, Private is the right setting (sharing/"
            "discovery); keep Public on café/airport Wi-Fi.")
    if (_metric(other, "nic_allow_turn_off") is False
            and _metric(latest, "nic_allow_turn_off") is True):
        add("nic", "watch", "Adapter napping is back on",
            "Windows re-enabled network-adapter power saving, which "
            "can add jitter. The fix card below can turn it off "
            "again, with undo.")

    # Startup creep
    new_start = _metric(latest, "startup_enabled")
    old_start = _metric(other, "startup_enabled")
    new_apps = _metric(latest, "startup_new_since_prev")
    if new_start is not None and old_start is not None:
        grew = new_start - old_start
        threshold = 2 if label == "your previous check" else 3
        if grew >= threshold or (label == "your previous check"
                                 and (new_apps or 0) >= 2):
            add("startup", "watch", "Startup creep",
                f"Enabled startup apps went {old_start} → {new_start} "
                f"since {label}. Each one is small; together they "
                "slow boot settling. The Boot section names them -- "
                "delaying updaters/helpers is the calm fix.")

    # Storage filling
    old_drives = {d.get("drive"): d
                  for d in _metric(other, "drives") or []}
    for drive in _metric(latest, "drives") or []:
        old = old_drives.get(drive.get("drive"))
        if not old:
            continue
        dropped = (old.get("free_gb") or 0) - (drive.get("free_gb") or 0)
        total = drive.get("total_gb") or old.get("total_gb") or 0
        free_pct = (drive["free_gb"] / total * 100) if total else None
        if dropped >= 10 or (total and dropped / total * 100 >= 5):
            tight = free_pct is not None and free_pct < 10
            add("storage", "watch" if tight else "info",
                f"Drive {drive['drive']} is filling up",
                f"{drive['free_gb']:.0f} GB free now, "
                f"{dropped:.0f} GB less than {label}"
                + (f" ({free_pct:.0f}% free -- below ~10% Windows "
                   "and the SSD both struggle, so this one is worth "
                   "acting on)." if tight else
                   ". Games and videos are usually the story, not "
                   "junk -- the Storage section shows the big items."))

    # Boot getting slower
    new_boot = _metric(latest, "boot_median_sec")
    old_boot = _metric(other, "boot_median_sec")
    if (new_boot is not None and old_boot
            and new_boot - old_boot >= 10
            and new_boot >= old_boot * 1.2):
        add("boot", "watch", "Boot is getting slower",
            f"Median boot {old_boot:.0f}s → {new_boot:.0f}s since "
            f"{label}. Startup creep (above) is the usual cause; "
            "services are never the answer.")

    # Bufferbloat grade worsened
    new_bb = _metric(latest, "bufferbloat_grade")
    old_bb = _metric(other, "bufferbloat_grade")
    if (new_bb in _GRADE_ORDER and old_bb in _GRADE_ORDER
            and _GRADE_ORDER[new_bb] < _GRADE_ORDER[old_bb]):
        add("bufferbloat", "info",
            f"Bufferbloat grade {old_bb} → {new_bb}",
            "Latency under load got worse -- often a busier evening "
            "or someone uploading. Re-run when the house is quiet "
            "before changing router settings.")

    # Memory pressure creeping
    new_commit = _metric(latest, "commit_pct")
    old_commit = _metric(other, "commit_pct")
    if (new_commit is not None and old_commit is not None
            and new_commit - old_commit >= 10):
        add("memory", "info", "Memory pressure is creeping up",
            f"Commit {old_commit:.0f}% → {new_commit:.0f}% since "
            f"{label}. That is workload, not a leak by default -- "
            "the Memory section names the real consumers.")

    # Battery wear trend (fuel-gauge wobble is a few points, so
    # only a >=5 point health drop is called drift)
    new_health = _metric(latest, "battery_health_pct")
    old_health = _metric(other, "battery_health_pct")
    if (new_health is not None and old_health is not None
            and old_health - new_health >= 5):
        worn = new_health < 80
        add("battery", "watch" if worn else "info",
            f"Battery health {old_health:.0f}% → {new_health:.0f}%",
            f"Full-charge capacity fell since {label}. A few points "
            "of wobble between checks is normal gauge behaviour; a "
            "steady fall is real wear. "
            + ("Below ~80% is the usual 'worn' marker -- shorter "
               "unplugged time is expected, and a replacement "
               "battery is the only capacity fix."
               if worn else
               "Still in the normal-wear range; judge the trend "
               "over weeks, not one reading."))
    new_cycles = _metric(latest, "battery_cycle_count")
    old_cycles = _metric(other, "battery_cycle_count")
    if (new_cycles is not None and old_cycles is not None
            and new_cycles - old_cycles >= 100):
        add("battery", "info",
            f"Battery cycles {old_cycles} → {new_cycles}",
            f"About {new_cycles - old_cycles} full cycles since "
            f"{label}. Most laptop batteries are rated for roughly "
            "300-1,000 cycles before ~80% health.")

    # Wi-Fi signal much weaker than before (placement/band change,
    # new neighbour, router moved) -- signal only, never the SSID.
    new_sig = _metric(latest, "wifi_signal_pct")
    old_sig = _metric(other, "wifi_signal_pct")
    if (new_sig is not None and old_sig is not None
            and old_sig - new_sig >= 20):
        add("wifi", "info",
            f"Wi-Fi signal {old_sig:.0f}% → {new_sig:.0f}%",
            f"Much weaker than {label}. Router moved, band "
            "switched (5 GHz fades faster through walls), or a new "
            "neighbour on your channel. The Wi-Fi tab's walk-around "
            "mode finds the best spot by measurement.")

    # Process count (calm: information, not alarm)
    new_proc = _metric(latest, "process_total")
    old_proc = _metric(other, "process_total")
    if (new_proc is not None and old_proc is not None
            and new_proc - old_proc >= 30):
        add("processes", "info", "More processes than before",
            f"{old_proc} → {new_proc} since {label}. Count alone "
            "is not a problem on Windows 11 -- judge by RAM/CPU in "
            "the Processes section, not the headline number.")
    return items


def drift_report(entries: list[dict]) -> list[dict]:
    """Latest vs previous check, plus latest vs ~30-day baseline."""
    clean = [e for e in entries or [] if isinstance(e, dict)]
    if len(clean) < 2:
        return []
    latest, previous = clean[-1], clean[-2]
    items = _drift_between(latest, previous, "your previous check")
    latest_ts = _parse_ts(latest.get("timestamp"))
    baseline = None
    if latest_ts:
        target = latest_ts - timedelta(days=30)
        candidates = [e for e in clean[:-1]
                      if _parse_ts(e.get("timestamp"))
                      and _parse_ts(e["timestamp"]) <= target]
        if candidates:
            baseline = candidates[-1]
    if baseline is not None and baseline is not previous:
        seen = {i["kind"] for i in items}
        for item in _drift_between(latest, baseline,
                                   "about a month ago"):
            if item["kind"] not in seen:
                items.append(item)
    return items


def monthly_summary(store: dict, *, now: datetime | None = None) -> dict:
    """Last-30-days health summary (dashboard monthly view)."""
    entries = [e for e in store.get("entries") or []
               if isinstance(e, dict)]
    if not entries:
        return {"checks": 0, "lines": [
            "No history yet. Run WinTune and this fills in -- "
            "stored only on this PC."]}
    latest_ts = _parse_ts(entries[-1].get("timestamp")) or now or _now()
    window_start = latest_ts - timedelta(days=30)
    window = [e for e in entries
              if (_parse_ts(e.get("timestamp")) or latest_ts)
              >= window_start] or entries[-1:]
    fixes = [f for f in store.get("fix_events") or []
             if isinstance(f, dict)
             and (_parse_ts(f.get("timestamp")) or latest_ts)
             >= window_start]
    applied = [f for f in fixes if f.get("action") == "applied"]
    first, last = window[0], window[-1]
    lines = []
    lines.append(
        f"{len(window)} check(s) in the last 30 days; latest grade "
        f"{(last.get('overall') or {}).get('grade') or '?'} "
        f"({(last.get('overall') or {}).get('score')}/100).")
    if len(window) > 1:
        lines.append(
            f"Grade a month of checks ago: "
            f"{(first.get('overall') or {}).get('grade') or '?'} → "
            f"{(last.get('overall') or {}).get('grade') or '?'} now.")
    if applied:
        names = []
        for fix in applied:
            if fix.get("fix") not in names:
                names.append(fix.get("fix"))
        lines.append(f"{len(applied)} fix(es) applied: "
                     + "; ".join(names) + ".")
    else:
        lines.append("No fixes applied in the last 30 days -- "
                     "either healthy, or waiting on you. Both fine.")
    drift = drift_report(entries)
    watch = [d for d in drift if d["severity"] == "watch"]
    if watch:
        lines.append("Worth a look: "
                     + "; ".join(d["title"] for d in watch) + ".")
    elif len(entries) > 1:
        lines.append("Nothing drifted in a worrying way since your "
                     "previous check.")
    return {
        "checks": len(window),
        "total_checks": len(entries),
        "latest_grade": (last.get("overall") or {}).get("grade"),
        "latest_score": (last.get("overall") or {}).get("score"),
        "first_grade": (first.get("overall") or {}).get("grade"),
        "fixes_applied": len(applied),
        "drift": drift,
        "lines": lines,
    }
