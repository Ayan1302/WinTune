"""One redacted file a tester can send (v1.28.0).

``wintune support-bundle`` writes ONE zip containing:
``support.json`` (allowlisted facts) + ``README.txt`` (plain summary
+ exactly what was NOT included). Contents: WinTune version,
Windows version/build if the collector supplied it, hardware basics
(RAM, CPU count, drive free space by letter), recent error lines
from WinTune's own result files, journal counts by kind/status,
measure/history counts. Everything passes through ``redact_obj``
plus username/computer-name scrubbing, error lines are capped and
truncated, and file paths inside journals are never read.

Never included: usernames, computer names, SSIDs, IPs, file lists,
app lists, journal contents, history fingerprints, secrets.
The bundle is written locally only; sending it is the user's call.
"""
from __future__ import annotations

import getpass
import json
import os
import platform
import re
import zipfile
from datetime import datetime
from pathlib import Path

from . import __version__
from .redact import redact_obj, redact_text
from .undo_discovery import discover_journals

MAX_ERROR_LINES = 60
MAX_LINE_CHARS = 300
ERROR_HINTS = ("error", "exception", "failed", "failure", "traceback",
               "commandnotfound", "not recognized", "access is denied")
RESULT_GLOBS = ("results.txt", "memory-storage-results.txt",
                "data/*.txt", "backups/drift/*.txt")
# Hardware keys allowed through from a supplied system-info dict.
HARDWARE_KEYS = ("windows_version", "windows_build", "edition",
                 "ram_total_mb", "cpu_cores", "cpu_name_class",
                 "drives", "powershell_version", "python_version")


def _error_lines(work: Path) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()
    for pattern in RESULT_GLOBS:
        for path in sorted(work.glob(pattern)):
            if not path.is_file() or path.stat().st_size > 2_000_000:
                continue
            try:
                text = path.read_text(encoding="utf-8-sig",
                                      errors="replace")
            except OSError:
                continue
            for raw in text.splitlines():
                low = raw.lower()
                if not any(h in low for h in ERROR_HINTS):
                    continue
                clean = redact_text(raw.strip())[:MAX_LINE_CHARS]
                if clean and clean not in seen:
                    seen.add(clean)
                    lines.append(clean)
                if len(lines) >= MAX_ERROR_LINES:
                    return lines
    return lines


def _counts(work: Path) -> dict:
    found = discover_journals(work)
    by_kind: dict[str, int] = {}
    for item in found["undoable"]:
        by_kind[item["kind"]] = by_kind.get(item["kind"], 0) + 1
    def _entries(rel: str) -> int:
        path = work / rel
        if not path.is_file():
            return 0
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            return len(data.get("entries") or [])
        except (OSError, json.JSONDecodeError, AttributeError):
            return -1  # present but unreadable: itself a clue
    return {"undoable_journals_by_kind": by_kind,
            "skipped_journals": len(found["skipped"]),
            "history_entries": _entries("backups/history/history.json"),
            "measure_entries": _entries("backups/measure/measure.json")}


def build_support_data(work_dir: Path | str,
                       system_info: dict | None = None) -> dict:
    work = Path(work_dir)
    hardware = {k: (system_info or {}).get(k) for k in HARDWARE_KEYS
                if (system_info or {}).get(k) is not None}
    if not hardware:
        hardware = {"platform": platform.system(),
                    "platform_release": platform.release(),
                    "machine": platform.machine(),
                    "python_version": platform.python_version(),
                    "cpu_cores": os.cpu_count()}
    data = {
        "schema": 1,
        "generated": datetime.now().astimezone()
        .isoformat(timespec="seconds"),
        "wintune_version": __version__,
        "hardware": hardware,
        "counts": _counts(work),
        "recent_errors": _error_lines(work),
        "not_included": [
            "usernames, computer names, Wi-Fi names (SSIDs), IPs",
            "file paths or file lists, app lists, journal contents",
            "passwords, tokens or any secret",
        ],
    }
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001 - redaction must not crash
        user = ""
    return redact_obj(data, usernames=[user] if user else None,
                      computer_names=[platform.node()]
                      if platform.node() else None)


def format_summary(data: dict) -> str:
    hw = data.get("hardware") or {}
    lines = [
        "WinTune support bundle (redacted -- safe to send)",
        f"WinTune version: {data.get('wintune_version')}",
        f"Generated: {data.get('generated')}",
        "System: " + ", ".join(f"{k}={v}" for k, v in hw.items()),
        f"Counts: {json.dumps(data.get('counts') or {})}",
        f"Recent error lines: {len(data.get('recent_errors') or [])}",
    ]
    lines += [f"  {e}" for e in (data.get("recent_errors") or [])[:20]]
    lines.append("Not included: " + "; ".join(data["not_included"]))
    lines.append("Nothing was uploaded. Send this file only if "
                 "you want help with a problem.")
    return "\n".join(lines)


def write_support_bundle(work_dir: Path | str,
                         out: Path | str | None = None,
                         system_info: dict | None = None) -> Path:
    work = Path(work_dir)
    data = build_support_data(work, system_info=system_info)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = Path(out) if out else work / f"wintune-support-{stamp}.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Fixed member names, no paths from disk: nothing to leak or
    # zip-slip on the receiving side.
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("support.json",
                    json.dumps(data, indent=2) + "\n")
        zf.writestr("README.txt", format_summary(data) + "\n")
    return dest
