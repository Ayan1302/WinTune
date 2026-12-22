"""Duplicate finder analysis: keep one, quarantine the rest.

Input is the PowerShell-side scan dict from ``Get-WTDuplicateScan``::

    {roots: [...], min_size_mb: 1,
     scanned_files: N, scanned_mb: X,
     groups: [{hash, size_mb, size_bytes,
               files: [{path, size_mb, last_write_time, age_days}]}],
     skipped: [{path, reason}], errors: [{path, error}]}

Duplicates are only ever *verified* duplicates: same size AND same
SHA256 (the PowerShell side hashes same-size candidates only, with a
sample hash first for large files). Same name or same size alone is
never enough -- "(1)" copies are a hint, not proof.

Safety: nothing is deleted, ever. Extra copies are planned into a
dated quarantine folder through the journal-first storage-plan
machinery (move + verified undo). Permanent deletion stays a
separate, manual decision after living without the quarantined
copies. App/game/system folders are refused, and files under the
size floor (default 1 MB) are skipped: reclaiming kilobytes is not
worth touching thousands of small files.
"""
from __future__ import annotations

import math
import re
from datetime import date
from pathlib import Path, PureWindowsPath

from .relocate import has_protected_segment
from .storage import _existing_destinations, is_system_path

DUPLICATE_MYTHS = [
    {"myth": "A duplicate-finder app should auto-delete the copies "
             "it finds to free space instantly.",
     "truth": "Identical hashes can still be intentional: backups, "
              "project copies, app data, a photo kept in two albums. "
              "Deleting on sight turns a tidy disk into missing files "
              "no undo. Review keep-one candidates, quarantine extras "
              "with a journal, and delete later only when nothing "
              "missed them."},
    {"myth": "Files with the same name and size are duplicates.",
     "truth": "Name and size are a hint, not proof: two exports can "
              "share both and differ inside. Only a content hash "
              "(SHA256 here) verifies a duplicate. Anything less "
              "risks quarantining the only copy of a different file."},
    {"myth": "Duplicate system/app files are safe to remove because "
             "another copy exists elsewhere.",
     "truth": "Apps and games expect their files at exact paths; a "
              "hash-identical copy in another folder does not replace "
              "the one the app loads. WinTune refuses app/game/system "
              "folders outright, however many copies exist."},
]

# Folder names whose contents are never duplicate-planned. 'organised'
# is deliberately NOT here: the organised tree is the primary scan
# target. It stays blocked for the drive organiser (which would
# re-organise its own output), and Invoke-WTStoragePlan needs the
# explicit -AllowOrganisedSources switch to move files out of it.
_MANAGED_SEGMENTS = {
    "$recycle.bin", "system volume information", "recovery",
    "steamlibrary", "steam", "epic games", "epicgames",
    "program files", "program files (x86)", "windowsapps",
    "xboxgames", "gog games", "gog galaxy", "origin games",
    "ea games", "riot games", "battle.net", "ubisoft",
    "ubisoft game launcher", "rockstar games", ".git",
    "node_modules", "windows", "programdata", "perflogs",
    "msocache", "found.000", "appdata", "application data",
    "local settings", "system32", "syswow64", "winsxs",
    "steamapps", "config.msi", "$winreagent",
    "documents and settings", "all users", "default user",
}

_COPY_SUFFIX = re.compile(
    r"( \(\d+\)| - copy( \(\d+\))?| copy( \(\d+\))?)$", re.IGNORECASE)


def _num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def is_managed_path(path: str) -> bool:
    """True inside app/game/system folders (never duplicate-planned).

    The standard profile container (<drive>:\\Users\\<name>\\...) is
    not managed; a bare <drive>:\\Users\\<file> is.
    """
    if is_system_path(path):
        return True
    parts = [p.lower() for p in PureWindowsPath(str(path or "")).parts]
    # Drop drive anchor, then the profile container + account name.
    segments = [p for p in parts if p and not p.endswith(":\\")
                and p != "\\"]
    if has_protected_segment(segments[:-1]):
        return True
    if len(segments) >= 3 and segments[0] == "users":
        segments = segments[2:]
    elif segments and segments[0] == "users":
        return True
    return any(seg in _MANAGED_SEGMENTS for seg in segments[:-1])


def copy_suffix_rank(path: str) -> int:
    """1 for 'name (1).ext' / 'name - Copy.ext' style copies, else 0."""
    stem = PureWindowsPath(str(path or "")).stem
    return 1 if _COPY_SUFFIX.search(stem) else 0


def _keep_key(file: dict) -> tuple:
    path = str(file.get("path", ""))
    # Oldest first: larger age_days wins; fall back to earlier
    # last_write_time string (ISO sorts lexicographically).
    age = file.get("age_days")
    age_key = -_num(age) if age is not None else 0.0
    written = str(file.get("last_write_time") or "9999")
    return (copy_suffix_rank(path), len(path), age_key, written,
            path.lower())


def choose_keep(files: list[dict]) -> tuple[dict, str]:
    """Pick the copy to keep, with human-readable reasoning.

    Preference order: no "(1)"/"- Copy" suffix, then shortest path,
    then oldest file. The reasoning names the deciding factor so a
    human reviewing the plan can disagree before anything moves.
    """
    ranked = sorted(files, key=_keep_key)
    keep = ranked[0]
    reasons = []
    if copy_suffix_rank(str(keep.get("path", ""))) == 0 and any(
            copy_suffix_rank(str(f.get("path", ""))) for f in ranked[1:]):
        reasons.append("no '(1)'/'- Copy' suffix")
    if len(ranked) > 1 and len(str(keep.get("path", ""))) < \
            len(str(ranked[1].get("path", ""))):
        reasons.append("shortest path")
    if not reasons:
        reasons.append("oldest copy")
    return keep, "kept: " + ", ".join(reasons)


def group_duplicate_files(files: list[dict],
                          min_size_mb: float = 1.0) -> dict:
    """Group hashed file records into verified duplicate groups.

    Records need path + hash + size_mb (or size_bytes). Files under
    the size floor, without a hash, or inside managed folders are
    skipped with a reason -- never silently dropped.
    """
    buckets: dict[tuple, list[dict]] = {}
    skipped = []
    records = []
    for f in files or []:
        if not isinstance(f, dict):
            continue
        path = str(f.get("path", ""))
        if not path:
            continue
        raw_bytes = f.get("size_bytes")
        raw_mb = f.get("size_mb")
        size_bytes = _num(raw_bytes, float("nan")) \
            if raw_bytes is not None else None
        size_mb = _num(raw_mb, float("nan")) \
            if raw_mb is not None else (
                size_bytes / (1024 * 1024)
                if size_bytes is not None else float("nan"))
        if size_bytes is None and math.isfinite(size_mb):
            size_bytes = round(size_mb * 1024 * 1024)
        # Size must be a real, positive, self-consistent number:
        # NaN/inf/bool/negative or size_mb disagreeing with
        # size_bytes means the scan record cannot be trusted to
        # prove a duplicate.
        if isinstance(raw_bytes, bool) or isinstance(raw_mb, bool) \
                or not math.isfinite(size_mb) or size_mb <= 0 \
                or size_bytes is None \
                or not math.isfinite(size_bytes) or size_bytes <= 0 \
                or abs(size_mb * 1024 * 1024 - size_bytes) > \
                max(1024 * 1024, size_bytes * 0.02):
            skipped.append({"path": path,
                            "reason": "inconsistent or invalid "
                                      "size; unverified, not "
                                      "planned"})
            continue
        records.append((f, path, size_mb, int(size_bytes)))
    # Same hash must mean same size everywhere; a hash reported
    # at two sizes is a corrupt scan, so none of it is planned.
    hash_sizes: dict[str, set[int]] = {}
    for f, path, size_mb, size_bytes in records:
        digest = str(f.get("hash") or "").strip().lower()
        if re.fullmatch(r"[0-9a-f]{64}", digest):
            hash_sizes.setdefault(digest, set()).add(size_bytes)
    bad_hashes = {h for h, sizes in hash_sizes.items()
                  if len(sizes) > 1}
    for f, path, size_mb, size_bytes in records:
        if size_mb < min_size_mb:
            skipped.append({"path": path,
                            "reason": f"under {min_size_mb} MB floor"})
            continue
        if is_managed_path(path):
            skipped.append({"path": path,
                            "reason": "inside app/game/system folder; "
                                      "refused"})
            continue
        digest = str(f.get("hash") or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            skipped.append({"path": path,
                            "reason": "hash is not a SHA256 "
                                      "(64 hex chars); "
                                      "unverified, not planned"})
            continue
        if digest in bad_hashes:
            skipped.append({"path": path,
                            "reason": "same hash reported at "
                                      "different sizes; scan "
                                      "inconsistent, not planned"})
            continue
        size_key = size_bytes
        buckets.setdefault((size_key, digest), []).append(
            {**f, "size_mb": round(size_mb, 2)})
    groups = []
    for (size_bytes, digest), members in buckets.items():
        # Same path listed twice (overlapping roots) is one file.
        seen, unique = set(), []
        for m in members:
            key = str(m["path"]).lower()
            if key not in seen:
                seen.add(key)
                unique.append(m)
        if len(unique) < 2:
            continue
        groups.append({
            "hash": digest,
            "size_bytes": size_bytes,
            "size_mb": round(size_bytes / (1024 * 1024), 2),
            "files": unique,
        })
    groups.sort(key=lambda g: -g["size_mb"] * (len(g["files"]) - 1))
    return {"groups": groups, "skipped": skipped}


def _scan_groups(scan: dict) -> tuple[list[dict], list[dict]]:
    """Normalise a scan dict into verified groups + skipped list."""
    scan = scan or {}
    min_size = _num(scan.get("min_size_mb"), 1.0)
    if scan.get("groups"):
        files = []
        for group in scan["groups"]:
            for f in group.get("files") or []:
                files.append({
                    **f,
                    "hash": f.get("hash") or group.get("hash"),
                    "size_mb": f.get("size_mb", group.get("size_mb")),
                    "size_bytes": f.get("size_bytes",
                                        group.get("size_bytes")),
                })
        result = group_duplicate_files(files, min_size_mb=min_size)
        return result["groups"], list(scan.get("skipped") or []) \
            + result["skipped"]
    result = group_duplicate_files(scan.get("files") or [],
                                   min_size_mb=min_size)
    return result["groups"], list(scan.get("skipped") or []) \
        + result["skipped"]


def analyse_duplicates(scan: dict) -> dict:
    """Summarise a duplicate scan: groups, keep-one, reclaimable."""
    scan = scan or {}
    groups, skipped = _scan_groups(scan)
    analysed = []
    reclaimable_mb = 0.0
    extra_copies = 0
    for group in groups:
        keep, reason = choose_keep(group["files"])
        extras = [f for f in group["files"]
                  if str(f["path"]).lower()
                  != str(keep["path"]).lower()]
        reclaim = round(group["size_mb"] * len(extras), 2)
        reclaimable_mb += reclaim
        extra_copies += len(extras)
        analysed.append({
            "hash": group["hash"],
            "size_mb": group["size_mb"],
            "copies": len(group["files"]),
            "keep": keep["path"],
            "keep_reason": reason,
            "extras": [f["path"] for f in extras],
            "reclaimable_mb": reclaim,
        })
    analysed.sort(key=lambda g: -g["reclaimable_mb"])
    return {
        "roots": scan.get("roots") or [],
        "min_size_mb": _num(scan.get("min_size_mb"), 1.0),
        "scanned_files": int(_num(scan.get("scanned_files"))),
        "scanned_mb": round(_num(scan.get("scanned_mb")), 1),
        "groups": analysed,
        "group_count": len(analysed),
        "extra_copies": extra_copies,
        "reclaimable_mb": round(reclaimable_mb, 2),
        "reclaimable_gb": round(reclaimable_mb / 1024, 2),
        "skipped": skipped,
        "errors": scan.get("errors") or [],
        "privacy_note": "Scan and plan contain file names and "
                        "paths. Review before sharing.",
        "safety": "Nothing is deleted. Extra copies are quarantined "
                  "(moved with a journal, undoable) only after plan "
                  "review; permanent deletion is a separate manual "
                  "step.",
    }


def _join(root: str, *parts: str) -> str:
    out = str(root).rstrip("\\/")
    for part in parts:
        out += "\\" + str(part).strip("\\/")
    return out


def duplicates_plan(scan: dict,
                    quarantine_root: str | None = None,
                    today: date | None = None) -> dict:
    """Quarantine moves for extra copies (plan only, moves nothing).

    Each move matches the Invoke-WTStoragePlan entry shape
    (action/from/to/size_mb/reason) so the journal-first apply and
    verified undo machinery is reused unchanged.
    """
    scan = scan or {}
    today = today or date.today()
    root = quarantine_root or scan.get("quarantine_root")
    analysis = analyse_duplicates(scan)
    moves = []
    # Seed with files already in quarantine (listed by the scan)
    # so a plan never aims at an existing file; absolute
    # destinations are also checked on disk below.
    used = _existing_destinations(scan)
    skipped = list(analysis["skipped"])
    for group in analysis["groups"]:
        for extra in group["extras"]:
            name = PureWindowsPath(extra).name
            parent = PureWindowsPath(extra).parent.name or "root"
            # Default quarantine sits on the SAME drive as the
            # duplicate: instant move, space reclaimable there.
            drive = extra[:2] if len(extra) > 1 and extra[1] == ":" \
                else ""
            root_for_file = root or f"{drive}\\WinTune-Quarantine"
            dest = _join(root_for_file, today.isoformat(), parent,
                         name)

            def _taken(candidate):
                if candidate.lower() in used:
                    return True
                try:
                    path = Path(candidate)
                    return path.is_absolute() and \
                        (path.exists() or path.is_symlink())
                except OSError:
                    return True

            if _taken(dest):
                stem = PureWindowsPath(dest).stem
                suffix = PureWindowsPath(dest).suffix
                dest_parent = str(PureWindowsPath(dest).parent)
                dest = None
                for i in range(1, 10000):
                    candidate = _join(dest_parent,
                                      f"{stem}-{i}{suffix}")
                    if not _taken(candidate):
                        dest = candidate
                        break
                if dest is None:
                    # Exhaustion must fail safe: skip this copy
                    # rather than plan onto an existing file.
                    skipped.append({
                        "path": extra,
                        "reason": "no free quarantine name; "
                                  "skipped rather than "
                                  "overwrite"})
                    continue
            used.add(dest.lower())
            moves.append({
                "action": "quarantine",
                "from": extra,
                "to": dest,
                "size_mb": group["size_mb"],
                "hash": group["hash"],
                "keep_path": group["keep"],
                "reason": "verified duplicate (same size + SHA256) "
                          f"of kept copy; {group['keep_reason']}; "
                          "quarantine is a move, restorable via undo",
            })
    return {
        "plan": moves,
        "count": len(moves),
        "reclaimable_mb": analysis["reclaimable_mb"],
        "reclaimable_gb": analysis["reclaimable_gb"],
        "quarantine_root": root or "<drive>:\\WinTune-Quarantine "
                                   "(same drive as each duplicate)",
        "groups": analysis["groups"],
        "skipped": skipped,
    }


def format_duplicates_report(analysis: dict,
                             plan: dict | None = None) -> str:
    lines = [
        "Duplicate finder (dry-run -- nothing moved or deleted)",
        f"Roots: {', '.join(analysis.get('roots') or []) or '(scan)'}",
        f"Scanned: {analysis.get('scanned_files')} files "
        f"({analysis.get('scanned_mb')} MB), "
        f"floor {analysis.get('min_size_mb')} MB",
        f"Verified duplicate groups: {analysis.get('group_count')} "
        f"({analysis.get('extra_copies')} extra copies)",
        f"Reclaimable by quarantine: "
        f"{analysis.get('reclaimable_gb')} GB "
        f"({analysis.get('reclaimable_mb')} MB)",
        "",
    ]
    for group in analysis.get("groups") or []:
        lines.append(
            f"{group['size_mb']} MB x{group['copies']} "
            f"(reclaim {group['reclaimable_mb']} MB)")
        lines.append(f"  KEEP       {group['keep']} "
                     f"[{group['keep_reason']}]")
        for extra in group["extras"]:
            lines.append(f"  QUARANTINE {extra}")
    if plan is not None:
        lines += ["", f"Plan: {plan.get('count')} quarantine move(s) "
                      f"into {plan.get('quarantine_root')}"]
        for move in plan.get("plan") or []:
            lines.append(f"  {move['from']} -> {move['to']} "
                         f"({move.get('size_mb')} MB)")
    skipped = analysis.get("skipped") or []
    if skipped:
        lines += ["", f"Skipped: {len(skipped)} file(s)"]
        for skip in skipped[:20]:
            lines.append(f"  skipped {skip.get('path')}: "
                         f"{skip.get('reason')}")
    errors = analysis.get("errors") or []
    if errors:
        lines += ["", f"Unreadable/locked: {len(errors)} file(s) "
                      "(skipped, not planned)"]
        for err in errors[:20]:
            lines.append(f"  error {err.get('path')}: "
                         f"{err.get('error')}")
    lines += ["", str(analysis.get("safety", "")),
              str(analysis.get("privacy_note", ""))]
    return "\n".join(lines)
