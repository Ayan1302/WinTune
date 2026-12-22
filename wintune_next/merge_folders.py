"""Merge several folders into one destination, safely (v1.23.0).

The use case: ``Photos 2`` ... ``Photos 13`` should become one
``Photos`` folder. The rules mirror the PowerShell surface in
``lib/MergeFolders.ps1`` (the Windows apply/undo path) so the plan
is unit-tested cross-platform and previewable from the CLI before
anything moves:

* Preview first, always. This module only *plans*; applying is the
  journal-first PowerShell flow (dashboard buttons or commands).
* Relative paths are preserved: ``Photos 3\\2024\\img.jpg`` lands at
  ``Photos\\2024\\img.jpg``.
* Same relative path, different content: keep both. The incoming
  file is renamed ``name (2).ext``, ``name (3).ext`` ... Nothing is
  ever overwritten.
* Exact duplicates (same size AND same SHA256 -- name alone is
  never proof) are not merged twice. The extra copy is planned
  into a WinTune-Quarantine folder on its own drive: a move, never
  a delete, fully undoable from the journal. Space is reclaimed
  only when the user later deletes the quarantine folder.
* Shortcuts, system files (desktop.ini / Thumbs.db), reparse
  points and hardening skips (locked / OneDrive placeholder /
  very long path) stay exactly where they are and are reported.
* Overlapping sources, a destination inside a source (or a source
  inside the destination), drive roots and system/app/game
  folders are refused with calm copy.
* Cross-drive merges copy every byte: they need the explicit
  acknowledgement (dashboard checkbox / ``-AllowCrossDrive``) and
  enough free space on the destination drive.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from .relocate import _managed, _normal, _segments, _under, drive_letter

MAX_SOURCES = 50
_SKIP_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}
_SKIP_SUFFIXES = {".lnk", ".url"}

CALM_REFUSALS = {
    "no_sources": (
        "Choose at least one folder to merge from.",
        "Add the folders (for example Photos 2, Photos 3) one per "
        "line, then preview again."),
    "too_many_sources": (
        "That is more folders than one merge handles.",
        f"Merge at most {MAX_SOURCES} folders at a time."),
    "duplicate_source": (
        "The same folder is listed twice.",
        "Remove the repeated line, then preview again."),
    "overlapping_sources": (
        "One of those folders is inside another, so merging both "
        "would move the same files twice.",
        "Keep only the outer folder, then preview again."),
    "drive_root": (
        "That is a whole drive, and WinTune never merges a whole "
        "drive.",
        "Pick specific personal folders inside it instead."),
    "source_missing": (
        "WinTune could not find one of those folders.",
        "Check the path for typos, or pick the folder again. "
        "Nothing was moved."),
    "destination_is_source": (
        "The destination is also one of the folders being merged.",
        "Choose a separate destination folder (it may already "
        "exist), then preview again."),
    "destination_inside_source": (
        "That destination is inside a folder being merged -- a "
        "folder cannot merge into itself.",
        "Choose a destination outside the source folders."),
    "source_inside_destination": (
        "One source folder is already inside the destination, so "
        "merging would nest it inside itself.",
        "Choose a destination outside the source folders."),
    "source_protected": (
        "That is a game, app or Windows system folder. Merging it "
        "by hand can break the game or app.",
        "Pick personal folders instead, like photo or document "
        "folders."),
    "destination_protected": (
        "That destination is inside a game, app or Windows system "
        "folder, so WinTune will not put files there.",
        "Choose a personal destination instead."),
    "cross_drive": (
        "Some folders are on a different drive than the "
        "destination, so this copies every byte and can take a "
        "long time.",
        "Preview the plan and tick the understanding box before "
        "Apply unlocks (advanced: -AllowCrossDrive)."),
    "insufficient_space": (
        "There is not enough free space on the destination drive, "
        "so WinTune will not start a copy it cannot finish.",
        "Free up space there yourself, or choose another drive, "
        "then preview again."),
}


def calm_refusal(code: str, raw: str) -> dict:
    calm, suggestion = CALM_REFUSALS.get(
        code, ("WinTune will not merge these folders.",
               "Pick personal folders and a destination outside "
               "them, then preview again."))
    return {"code": code, "message": raw, "calm": calm,
            "suggestion": suggestion}


def validate_merge(sources, destination, *,
                   source_exists=None,
                   allow_cross_drive: bool = False,
                   move_bytes: int | None = None,
                   destination_free_bytes: int | None = None) -> dict:
    """Validate sources/destination shape. Moves nothing."""
    refusals: list[str] = []
    details: list[dict] = []

    def refuse(code, raw):
        refusals.append(raw)
        details.append(calm_refusal(code, raw))

    srcs = [_normal(s) for s in (sources or []) if str(s).strip()]
    dest = _normal(destination or "")
    if not srcs:
        refuse("no_sources", "No source folders were given.")
    if len(srcs) > MAX_SOURCES:
        refuse("too_many_sources",
               f"{len(srcs)} source folders given; the limit is "
               f"{MAX_SOURCES} per merge.")
    seen: dict[str, str] = {}
    for src in srcs:
        key = src.lower()
        if key in seen:
            refuse("duplicate_source",
                   f"Source listed twice: {src}")
        seen[key] = src
        leaf = _segments(src)[-1] if _segments(src) else ""
        if not leaf:
            refuse("drive_root",
                   f"Source '{src}' is a drive root or empty.")
        elif _managed(src):
            refuse("source_protected",
                   f"Source is (or is inside) a system/app/game "
                   f"folder: {src}")
    for i, a in enumerate(srcs):
        for b in srcs[i + 1:]:
            if _under(a, b) or _under(b, a):
                refuse("overlapping_sources",
                       f"Source folders overlap: {a} and {b}.")
    if not _segments(dest):
        refuse("drive_root",
               f"Destination '{destination}' is a drive root or "
               "empty.")
    elif _managed(dest):
        refuse("destination_protected",
               "Destination is (or is inside) a system/app/game "
               f"folder: {dest}")
    for src in srcs:
        if dest.lower() == src.lower():
            refuse("destination_is_source",
                   f"Destination is also a source: {dest}")
        elif _under(dest, src):
            refuse("destination_inside_source",
                   f"Destination {dest} is inside source {src}.")
        elif _under(src, dest):
            refuse("source_inside_destination",
                   f"Source {src} is inside destination {dest}.")
    if source_exists is not None:
        for src, exists in zip(srcs, source_exists):
            if not exists:
                refuse("source_missing",
                       f"Source folder does not exist (or is not "
                       f"a folder): {src}")
    dest_drive = drive_letter(dest)
    # Cross-drive only when drive letters prove it (or a UNC/relative
    # source meets a drive destination). Two POSIX paths in tests /
    # the analytics core are one filesystem, not a copy-every-byte
    # Windows cross-drive move.
    cross = [s for s in srcs
             if dest_drive and drive_letter(s) != dest_drive]
    cross_drive = bool(cross)
    warnings: list[str] = []
    if cross_drive:
        if allow_cross_drive:
            warnings.append(
                "CROSS-DRIVE merge: files from another drive are "
                "copied byte for byte, then the originals removed "
                "by Windows. Needs free space on the destination "
                "drive; interruptions leave partial copies "
                "(journalled, never auto-deleted).")
            if (move_bytes is not None
                    and destination_free_bytes is not None
                    and destination_free_bytes < move_bytes):
                refuse("insufficient_space",
                       "Not enough free space on the destination "
                       f"drive: {move_bytes} bytes to copy, "
                       f"{destination_free_bytes} bytes free.")
        else:
            refuse("cross_drive",
                   "Cross-drive merge refused by default: "
                   + ", ".join(cross)
                   + f" -> {dest} copies every byte. Allow it "
                   "explicitly only if intended.")
    warnings.append(
        "Open files will be skipped and reported; close apps "
        "using these folders first for a clean merge.")
    warnings.append(
        "Exact duplicates are kept aside in WinTune-Quarantine "
        "(a move, never a delete); same-name different files are "
        "kept both, renamed 'name (2)'.")
    return {
        "ok": not refusals,
        "sources": srcs,
        "destination": dest,
        "cross_drive": cross_drive,
        "requires_acknowledgement": cross_drive,
        "refusals": refusals,
        "refusal_details": details,
        "warnings": warnings,
    }


def _sha256(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _skip_reason(path: Path, rel: str) -> str | None:
    name = path.name.lower()
    if name in _SKIP_NAMES:
        return "system file -- left where it is"
    if path.suffix.lower() in _SKIP_SUFFIXES:
        return "shortcut -- left where it is (moving it can break " \
               "what it points to)"
    if len(str(path)) > 260:
        return "very long path -- skipped; shorten a folder name " \
               "above it"
    if path.is_symlink():
        return "link/junction -- left where it is"
    return None


def _walk(root: Path):
    """(dirs, files) relative posix paths under root, sorted.

    Symlinked dirs are not descended into (they could loop or
    escape the folder the user picked)."""
    dirs: list[str] = []
    files: list[str] = []
    if not root.is_dir():
        return dirs, files
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort(key=str.lower)
        keep = []
        for name in dirnames:
            full = Path(dirpath) / name
            rel = full.relative_to(root).as_posix()
            if full.is_symlink():
                files.append(rel)  # reported as skipped link
                continue
            dirs.append(rel)
            keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames, key=str.lower):
            files.append((Path(dirpath) / name)
                         .relative_to(root).as_posix())
    return dirs, files


def _renamed(rel: str, taken: set[str]) -> str:
    """First free 'name (n).ext' variant of rel (case-insensitive)."""
    parent, _, name = rel.rpartition("/")
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    else:
        ext = "." + ext
    for n in range(2, 10000):
        candidate = f"{stem} ({n}){ext}"
        rel_candidate = f"{parent}/{candidate}" if parent \
            else candidate
        if rel_candidate.lower() not in taken:
            return rel_candidate
    raise ValueError(f"No free renamed variant for {rel}")


def build_merge_plan(sources, destination, *,
                     allow_cross_drive: bool = False,
                     quarantine_root=None) -> dict:
    """Scan sources + destination and build the merge plan.

    Read-only: hashes same-size candidates to prove duplicates,
    moves nothing. ``quarantine_root`` is where exact-duplicate
    extra copies would be kept aside (default: a
    ``WinTune-Quarantine`` folder next to the destination; the
    PowerShell apply uses the source drive so duplicates never
    need a cross-drive copy).
    """
    src_paths = [Path(s) for s in (sources or [])]
    dest_path = Path(destination or "")
    check = validate_merge(
        [str(s) for s in src_paths], str(dest_path),
        source_exists=[s.is_dir() for s in src_paths],
        allow_cross_drive=allow_cross_drive)
    plan = {
        "ok": check["ok"],
        "sources": [str(s) for s in src_paths],
        "destination": str(dest_path),
        "destination_exists": dest_path.is_dir(),
        "cross_drive": check["cross_drive"],
        "requires_acknowledgement":
            check["requires_acknowledgement"],
        "refusals": check["refusals"],
        "refusal_details": check["refusal_details"],
        "warnings": check["warnings"],
        "entries": [],
        "directories": [],
        "summary": {},
    }
    if not check["ok"]:
        plan["summary"] = _summary(plan)
        return plan

    quarantine = Path(quarantine_root) if quarantine_root else \
        dest_path.parent / "WinTune-Quarantine"

    # Destination index: rel-lower -> {path, size, hash|None}
    dest_dirs, dest_files = _walk(dest_path)
    dest_index: dict[str, dict] = {}
    size_groups: dict[int, list[dict]] = {}
    for rel in dest_files:
        full = dest_path / rel
        try:
            size = full.stat().st_size
        except OSError:
            continue
        entry = {"rel": rel, "path": str(full), "size": size,
                 "hash": None, "origin": "destination"}
        dest_index[rel.lower()] = entry
        size_groups.setdefault(size, []).append(entry)

    incoming: list[dict] = []
    directories: list[dict] = []
    for src in src_paths:
        dirs, files = _walk(src)
        for rel in dirs:
            directories.append({"source": str(src), "rel": rel})
        for rel in files:
            full = src / rel
            skip = _skip_reason(full, rel)
            try:
                size = full.stat().st_size if not skip else 0
            except OSError:
                skip = skip or "could not be read -- skipped"
                size = 0
            item = {"source": str(src), "from": str(full),
                    "rel": rel, "size": size, "hash": None,
                    "skip": skip, "origin": "source"}
            incoming.append(item)
            if not skip:
                size_groups.setdefault(size, []).append(item)

    # Hash only same-size candidates: unique sizes cannot be
    # exact duplicates, so big unique files are never read.
    for size, group in size_groups.items():
        if len(group) < 2:
            continue
        for item in group:
            item["hash"] = _sha256(Path(item["path"]
                                         if item["origin"]
                                         == "destination"
                                         else item["from"]))

    taken = set(dest_index)  # rel-lower already in destination
    aside_taken: set[str] = set()
    canonical: dict[str, dict] = {}  # hash -> kept entry
    for entry in dest_index.values():
        if entry["hash"]:
            canonical.setdefault(entry["hash"], entry)

    entries: list[dict] = []
    for item in incoming:
        base = {"from": item["from"], "source": item["source"],
                "rel": item["rel"], "size": item["size"],
                "sha256": item["hash"]}
        if item["skip"]:
            entries.append({**base, "action": "skip",
                            "to": None, "reason": item["skip"]})
            continue
        if item["hash"] and item["hash"] in canonical:
            kept = canonical[item["hash"]]
            # Keep aside under quarantine, grouped by source
            # folder name + relative path; never overwrite there.
            aside_rel = f"{Path(item['source']).name}/{item['rel']}"
            if aside_rel.lower() in aside_taken or \
                    (quarantine / aside_rel).exists():
                aside_rel = _renamed(aside_rel, aside_taken)
            aside_taken.add(aside_rel.lower())
            aside = quarantine / aside_rel
            entries.append({
                **base, "action": "duplicate", "to": str(aside),
                "kept": kept.get("path") or kept.get("to"),
                "reason": "exact duplicate (same size + SHA256) "
                          "of a file already kept; this copy is "
                          "kept aside in quarantine, never "
                          "deleted"})
            continue
        rel = item["rel"]
        renamed = False
        if rel.lower() in taken:
            rel = _renamed(rel, taken)
            renamed = True
        taken.add(rel.lower())
        to = str(dest_path / rel)
        entry = {**base, "action": "move", "to": to,
                 "to_rel": rel, "renamed": renamed,
                 "reason": ("same name, different file -- kept "
                            "both, renamed" if renamed else None)}
        entries.append(entry)
        if item["hash"]:
            canonical.setdefault(item["hash"],
                                 {"path": to, "to": to})

    plan["entries"] = entries
    plan["directories"] = directories
    plan["destination_directories"] = dest_dirs
    plan["quarantine_root"] = str(quarantine)
    plan["summary"] = _summary(plan)
    return plan


def _summary(plan: dict) -> dict:
    entries = plan.get("entries") or []
    moves = [e for e in entries if e["action"] == "move"]
    dups = [e for e in entries if e["action"] == "duplicate"]
    skips = [e for e in entries if e["action"] == "skip"]
    move_bytes = sum(e["size"] for e in moves)
    return {
        "count": len(moves),
        "move_count": len(moves),
        "move_bytes": move_bytes,
        "total_bytes": move_bytes,
        "total_mb": round(move_bytes / (1024 * 1024), 1),
        "renamed_count": sum(1 for e in moves if e.get("renamed")),
        "duplicate_count": len(dups),
        "duplicate_bytes": sum(e["size"] for e in dups),
        "skipped_count": len(skips),
        "source_count": len(plan.get("sources") or []),
        "destination": plan.get("destination"),
        "cross_drive": plan.get("cross_drive", False),
        "requires_acknowledgement":
            plan.get("requires_acknowledgement", False),
        "preview": [{"from": e["from"], "to": e["to"]}
                    for e in moves[:10]],
        "more": max(0, len(moves) - 10),
    }


def format_merge_report(plan: dict) -> str:
    s = plan.get("summary") or _summary(plan)
    lines = [
        "Merge folders plan (DRY-RUN -- nothing moved)",
        f"  {s.get('source_count', 0)} folder(s) -> "
        f"{plan.get('destination')}",
        f"  move: {s.get('move_count', 0)} file(s), "
        f"{s.get('total_mb', 0)} MB"
        + (f"; {s['renamed_count']} renamed 'name (2)' to keep "
           "both" if s.get("renamed_count") else ""),
        f"  exact duplicates kept aside in quarantine: "
        f"{s.get('duplicate_count', 0)} "
        f"({s.get('duplicate_bytes', 0)} bytes; never deleted)",
        f"  skipped (stay where they are): "
        f"{s.get('skipped_count', 0)}",
    ]
    if plan.get("cross_drive"):
        lines.append("  CROSS-DRIVE: every byte copied; explicit "
                     "acknowledgement required before apply.")
    for entry in (plan.get("entries") or [])[:20]:
        if entry["action"] == "skip":
            lines.append(f"  skip: {entry['from']} "
                         f"({entry.get('reason')})")
        else:
            lines.append(f"  {entry['action']}: {entry['from']} "
                         f"-> {entry['to']}")
    if len(plan.get("entries") or []) > 20:
        lines.append(f"  ... and "
                     f"{len(plan['entries']) - 20} more")
    for refusal in plan.get("refusals") or []:
        lines.append(f"  REFUSED: {refusal}")
    for warning in plan.get("warnings") or []:
        lines.append(f"  note: {warning}")
    lines.append("  verdict: " + ("safe to apply after review "
                                  "(dashboard buttons or "
                                  "Merge-WTFolders -Apply)"
                                  if plan.get("ok")
                                  else "do not apply"))
    return "\n".join(lines)
