"""Repeatable before/after proof: ``wintune measure`` (v1.26.0).

Read-only measurement bookkeeping. Each run appends ONE small entry
to ``backups/measure/measure.json``: when, which boot this was, boot
duration (if known), idle/available RAM and process count. Nothing
is changed on the PC, nothing is uploaded, and no paths, usernames,
computer names or app names are stored -- numbers only.

Why medians: one boot proves nothing (Windows Update, a game still
closing, a busy evening). ``compare`` splits entries into before /
after (by label, or by a split timestamp) and compares medians, and
refuses to call a winner until each side has at least 3 boots.
"""
from __future__ import annotations

import json
import os
import statistics
import tempfile
from datetime import datetime
from pathlib import Path

from . import __version__

SCHEMA_VERSION = 1
MEASURE_REL = Path("backups") / "measure" / "measure.json"
MAX_ENTRIES = 1000
MIN_BOOTS_PER_SIDE = 3
LABELS = ("before", "after", "none")
METRICS = ("boot_seconds", "idle_ram_mb", "available_ram_mb",
           "process_count")
# Lower is better for boot/processes; more free RAM is better.
LOWER_BETTER = frozenset({"boot_seconds", "process_count"})


class MeasureError(Exception):
    """Measure store refused/corrupt -- calm, nothing changed."""


def measure_path(work_dir: Path | str) -> Path:
    return Path(work_dir) / MEASURE_REL


def _num(value) -> float | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") and out >= 0 \
        else None


def load_measure(work_dir: Path | str) -> dict:
    path = measure_path(work_dir)
    if not path.is_file():
        return {"schema": SCHEMA_VERSION, "entries": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MeasureError(
            "Your measure log exists but could not be read "
            f"({exc}). It was left untouched at "
            "backups\\measure\\measure.json -- rename it to start "
            "fresh; nothing else changed.") from exc
    if not isinstance(data, dict) \
            or not isinstance(data.get("entries"), list):
        raise MeasureError(
            "Your measure log has an unexpected shape and was left "
            "untouched at backups\\measure\\measure.json.")
    return data


def _save(work_dir: Path | str, store: dict) -> Path:
    path = measure_path(work_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=".measure-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(store, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def build_entry(sample: dict, label: str = "none",
                when: datetime | None = None) -> dict:
    """Allowlist one sample into a stored entry (numbers only)."""
    if label not in LABELS:
        raise MeasureError(
            f"Unknown label {label!r}; use before, after or none.")
    entry = {
        "timestamp": (when or datetime.now().astimezone())
        .isoformat(timespec="seconds"),
        "version": __version__,
        "label": label,
        # Boot identity is a timestamp, not a machine identifier.
        "boot_time": str(sample.get("boot_time") or "")[:40] or None,
    }
    for key in METRICS:
        entry[key] = _num(sample.get(key))
    if all(entry[k] is None for k in METRICS):
        raise MeasureError(
            "Nothing measurable in that sample (need boot seconds, "
            "RAM or process count). Nothing was recorded.")
    return entry


def record_sample(work_dir: Path | str, sample: dict,
                  label: str = "none",
                  when: datetime | None = None) -> dict:
    """Append one boot's numbers. Same boot + same label = update,
    never a duplicate (re-running measure must not fake more boots).
    """
    store = load_measure(work_dir)
    entry = build_entry(sample, label=label, when=when)
    entries = store["entries"]
    if entry["boot_time"]:
        for old in entries:
            if old.get("boot_time") == entry["boot_time"] \
                    and old.get("label") == label:
                old.update(entry)
                _save(work_dir, store)
                return {"entry": entry, "updated": True,
                        "count": len(entries)}
    entries.append(entry)
    del entries[:-MAX_ENTRIES]
    _save(work_dir, store)
    return {"entry": entry, "updated": False, "count": len(entries)}


def _median(entries: list[dict], key: str) -> float | None:
    vals = [e[key] for e in entries if _num(e.get(key)) is not None]
    return round(statistics.median(vals), 2) if vals else None


def compare(entries: list[dict],
            split: str | None = None) -> dict:
    """Median before vs after. Labels win; else split timestamp;
    else first half vs second half is refused (too easy to fool)."""
    before = [e for e in entries if e.get("label") == "before"]
    after = [e for e in entries if e.get("label") == "after"]
    mode = "labels"
    if not before and not after and split:
        before = [e for e in entries
                  if str(e.get("timestamp") or "") < split]
        after = [e for e in entries
                 if str(e.get("timestamp") or "") >= split]
        mode = "split"
    rows = {}
    for key in METRICS:
        b, a = _median(before, key), _median(after, key)
        delta = round(a - b, 2) if b is not None and a is not None \
            else None
        verdict = "not enough data"
        if delta is not None and len(before) >= MIN_BOOTS_PER_SIDE \
                and len(after) >= MIN_BOOTS_PER_SIDE:
            if delta == 0:
                verdict = "no change"
            elif (delta < 0) == (key in LOWER_BETTER):
                verdict = "better"
            else:
                verdict = "worse"
        rows[key] = {"before_median": b, "after_median": a,
                     "delta": delta, "verdict": verdict}
    enough = len(before) >= MIN_BOOTS_PER_SIDE \
        and len(after) >= MIN_BOOTS_PER_SIDE
    return {"mode": mode, "before_boots": len(before),
            "after_boots": len(after), "enough": enough,
            "min_boots_per_side": MIN_BOOTS_PER_SIDE, "metrics": rows}


def format_compare(result: dict) -> str:
    lines = [
        "WinTune measure -- before vs after (medians, not one boot)",
        f"Boots counted: before {result['before_boots']}, "
        f"after {result['after_boots']} "
        f"(need {result['min_boots_per_side']} each to call it).",
    ]
    names = {"boot_seconds": "Boot time (s)",
             "idle_ram_mb": "Idle RAM used (MB)",
             "available_ram_mb": "RAM available (MB)",
             "process_count": "Processes"}
    for key in METRICS:
        r = result["metrics"][key]
        if r["before_median"] is None and r["after_median"] is None:
            continue
        lines.append(
            f"  {names[key]}: {r['before_median']} -> "
            f"{r['after_median']} (change {r['delta']}) "
            f"[{r['verdict']}]")
    if not result["enough"]:
        lines.append(
            "Not enough boots yet -- one fast boot proves nothing. "
            "Run 'wintune measure --label before' after a few "
            "normal boots, apply a fix, then '--label after' after "
            "a few more. Measure changes nothing on your PC.")
    return "\n".join(lines)


def format_entry(entry: dict, count: int, updated: bool) -> str:
    bits = []
    if entry.get("boot_seconds") is not None:
        bits.append(f"boot {entry['boot_seconds']:.0f}s")
    if entry.get("available_ram_mb") is not None:
        bits.append(f"{entry['available_ram_mb']:.0f} MB RAM free")
    if entry.get("idle_ram_mb") is not None:
        bits.append(f"{entry['idle_ram_mb']:.0f} MB RAM used")
    if entry.get("process_count") is not None:
        bits.append(f"{entry['process_count']:.0f} processes")
    verb = "Updated" if updated else "Recorded"
    return (f"{verb} measure ({entry['label']}): "
            + ", ".join(bits)
            + f". {count} boot(s) in the log. Nothing on your PC "
              "was changed; numbers stay in "
              "backups\\measure\\measure.json.")
