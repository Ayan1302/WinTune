"""Find undo journals so nobody hunts for a path (v1.26.0).

Read-only discovery over ``backups/*/*.json``. Python never undoes
anything itself: it returns a plan (kind + journal path + friendly
name) and the PowerShell entry point dispatches each item to the
existing, verified ``Undo-WT*`` function for that kind. Unknown
kinds and already-undone / never-landed journals are listed as
skipped with a reason -- never guessed at.

Safety: only journals directly under ``backups/<kind>/`` inside the
WinTune folder are considered; symlinks/junctions escaping that
tree are refused. ``--all`` order is newest first (reverse of how
fixes were applied), which is the only safe unwind order.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

# kind (backups subfolder) -> (PowerShell undo function, plain name)
UNDO_KINDS = {
    "network": ("Undo-WTNetworkApply", "Network fix (DNS / profile / adapter)"),
    "storage": ("Undo-WTStoragePlan", "Organise / quarantine files"),
    "duplicates": ("Undo-WTStoragePlan", "Quarantine duplicate copies"),
    "relocate": ("Undo-WTFolderMove", "Relocate a heavy folder"),
    "merge": ("Undo-WTMergeFolders", "Merge folders"),
    "photos": ("Undo-WTPhotoOrganise", "Organise photos by date taken"),
    "processes": ("Undo-WTProcessReduction", "Startup / process trim"),
    "journal": ("Undo-WTJournal", "Settings fix"),
    "declarative": ("Undo-WTDeclarativeApply", "Profile settings fix"),
}
# Bookkeeping folders that are not undo journals.
SKIP_FOLDERS = frozenset({"history", "measure", "support", "drift",
                          "quarantine"})
# Statuses that mean there is nothing (left) to undo.
DONE_STATUSES = frozenset({"undone", "rolled-back", "planned"})
# Statuses that need a human look before any bulk undo touches them.
RISKY_STATUSES = frozenset({"applying", "undoing", "undo-failed"})


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def discover_journals(work_dir: Path | str) -> dict:
    """All journals, newest first, split undoable vs skipped."""
    work = Path(work_dir)
    backups = work / "backups"
    undoable, skipped = [], []
    if not backups.is_dir():
        return {"undoable": [], "skipped": []}
    backups_resolved = backups.resolve()
    for journal in sorted(backups.glob("*/*.json")):
        kind = journal.parent.name
        if kind in SKIP_FOLDERS:
            continue
        try:
            resolved = journal.resolve()
            mtime = journal.stat().st_mtime
        except OSError:
            continue
        # Refuse anything resolving outside backups/ (junctions).
        if backups_resolved not in resolved.parents:
            skipped.append({"kind": kind, "journal": journal.name,
                            "reason": "points outside the WinTune "
                                      "backups folder -- refused"})
            continue
        data = _read(journal)
        status = str(data.get("status") or "").lower()
        stamp = datetime.fromtimestamp(mtime).astimezone() \
            .isoformat(timespec="seconds")
        if kind not in UNDO_KINDS:
            skipped.append({"kind": kind, "journal": journal.name,
                            "reason": "unknown fix type -- WinTune "
                                      "will not guess an undo"})
            continue
        if status in DONE_STATUSES:
            skipped.append({"kind": kind, "journal": journal.name,
                            "reason": f"already {status}"})
            continue
        fn, plain = UNDO_KINDS[kind]
        undoable.append({
            "kind": kind, "plain_name": plain,
            "undo_function": fn,
            "journal_path": str(journal),
            "journal_name": journal.name,
            "status": status or "applied",
            "modified": stamp,
            "needs_care": status in RISKY_STATUSES,
        })
    undoable.sort(key=lambda j: j["modified"], reverse=True)
    return {"undoable": undoable, "skipped": skipped}


def undo_plan(work_dir: Path | str, mode: str = "last") -> dict:
    """mode: last | all | list. Plan only -- executes nothing."""
    if mode not in ("last", "all", "list"):
        raise ValueError(f"unknown undo mode {mode!r}")
    found = discover_journals(work_dir)
    items = found["undoable"][:1] if mode == "last" \
        else found["undoable"]
    return {"mode": mode, "items": items,
            "skipped": found["skipped"],
            "total_undoable": len(found["undoable"])}


def format_plan(plan: dict) -> str:
    if not plan["items"]:
        lines = ["Nothing to undo: no applied WinTune fix with a "
                 "journal was found. Nothing was changed."]
    else:
        lines = [f"Undo plan ({plan['mode']}) -- newest first:"]
        for i, item in enumerate(plan["items"], 1):
            care = ("  [careful: this fix was interrupted -- "
                    "undo will verify before/after]"
                    if item["needs_care"] else "")
            lines.append(
                f"  {i}. {item['plain_name']} "
                f"({item['modified']}, {item['journal_name']}){care}")
        lines.append(
            "Preview only. Add --apply (and type UNDO when asked) "
            "to actually put things back; each undo is verified.")
    for skip in plan["skipped"]:
        lines.append(f"  skipped {skip['kind']}/{skip['journal']}: "
                     f"{skip['reason']}")
    return "\n".join(lines)
