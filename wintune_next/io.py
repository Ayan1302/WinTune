"""Read WinTune's existing data files (boots.csv / memory.csv) as-is.

Deliberately tolerant: WinTune writes CSV with Export-Csv, and a shareable
analytics layer must survive hand-edited rows, missing columns and the
occasional truncated final line instead of crashing the whole report.
Bad rows are skipped and counted, never silently swallowed.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path


def read_boots(path: str | Path) -> tuple[list[dict], int]:
    """Return (boots sorted by time, skipped_row_count)."""
    boots: list[dict] = []
    skipped = 0
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            try:
                boot = {
                    "Time": (row.get("Time") or "").strip(),
                    "TotalSec": float(row["TotalSec"]),
                    "MainPathSec": float(row.get("MainPathSec") or 0),
                    "PostBootSec": float(row.get("PostBootSec") or 0),
                    "Culprits": row.get("Culprits") or "",
                    "Flag": row.get("Flag") or "",
                }
            except (KeyError, TypeError, ValueError):
                skipped += 1
                continue
            if boot["TotalSec"] <= 0:  # corrupt / placeholder row
                skipped += 1
                continue
            boots.append(boot)
    boots.sort(key=lambda b: b["Time"])
    return boots, skipped


def read_memory(path: str | Path) -> tuple[list[dict], int]:
    """Return (samples sorted by time, skipped_row_count)."""
    rows: list[dict] = []
    skipped = 0
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            try:
                rows.append({
                    "Time": (row.get("Time") or "").strip(),
                    "App": (row.get("App") or "").strip(),
                    "RamMB": float(row["RamMB"]),
                    "PrivateMB": float(row.get("PrivateMB") or 0),
                })
            except (KeyError, TypeError, ValueError):
                skipped += 1
    rows = [r for r in rows if r["App"]]
    rows.sort(key=lambda r: r["Time"])
    return rows, skipped


def read_json(path: str | Path):
    with open(path, encoding="utf-8-sig") as fh:
        return json.load(fh)
