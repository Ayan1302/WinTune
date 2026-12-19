"""Folder relocation plan validation (mirror of lib/Relocate.ps1).

Pure string/logic work: given a proposed source folder and
destination parent (plus existence facts gathered by the caller),
decide whether the relocation is safe to offer. The PowerShell
module does the actual journal-first move on Windows; this mirror
exists so the rules are unit-tested cross-platform and reviewable
from a JSON plan before anything moves.

Rules, same as PowerShell: no drive roots, no system/app/game
folders on either side, destination must not exist, no moving a
folder into itself or its own subtree, cross-drive refused unless
explicitly allowed (it copies every byte; same-drive is an instant
metadata move), shortcut path must be free when leaving one.
"""
from __future__ import annotations

import re

_SYSTEM_OR_APP = {
    "$recycle.bin", "system volume information", "recovery",
    "steamlibrary", "steam", "epic games", "epicgames",
    "program files", "program files (x86)", "windowsapps",
    "xboxgames", "gog games", "gog galaxy", "origin games",
    "ea games", "riot games", "battle.net", "ubisoft",
    "ubisoft game launcher", "rockstar games", "organised",
    "organized", ".git", "node_modules", "windows", "programdata",
    "users", "perflogs", "msocache", "found.000",
}


def _normal(path: str) -> str:
    normal = (path or "").strip().replace("/", "\\")
    normal = re.sub(r"\\{2,}", r"\\", normal)
    if len(normal) > 3:
        normal = normal.rstrip("\\")
    return normal


def _segments(path: str) -> list[str]:
    return [s for s in _normal(path).split("\\")
            if s and not re.match(r"^[A-Za-z]:$", s)]


def drive_letter(path: str) -> str | None:
    match = re.match(r"^([A-Za-z]):\\", _normal(path))
    if match:
        return match.group(1).upper()
    match = re.match(r"^([A-Za-z]):$", _normal(path))
    return match.group(1).upper() if match else None


def same_drive(path_a: str, path_b: str) -> bool:
    a, b = drive_letter(path_a), drive_letter(path_b)
    return bool(a and b and a == b)


def _under(path: str, root: str) -> bool:
    return _normal(path).lower().startswith(_normal(root).lower() + "\\")


def _managed(path: str) -> bool:
    segments = _segments(path)
    # Standard profile shape <drive>:\Users\<name>\... is not managed.
    if len(segments) >= 3 and segments[0].lower() == "users":
        segments = segments[2:]
    return any(s.lower() in _SYSTEM_OR_APP for s in segments)


def validate_relocation(source: str, destination_parent: str, *,
                        source_exists: bool = True,
                        destination_exists: bool = False,
                        allow_cross_drive: bool = False,
                        leave_shortcut: bool = False,
                        shortcut_exists: bool = False) -> dict:
    """Validate a proposed whole-folder relocation. Moves nothing."""
    refusals: list[str] = []
    warnings: list[str] = []
    src = _normal(source)
    parent = _normal(destination_parent)
    segments = _segments(src)
    leaf = segments[-1] if segments else ""
    if not leaf:
        refusals.append(
            f"Source '{source}' is a drive root or empty -- refusing "
            "to relocate a whole drive.")
    destination = f"{parent}\\{leaf}" if leaf else parent
    shortcut_path = None
    if leaf:
        src_parent = src[: len(src) - len(leaf)].rstrip("\\")
        shortcut_path = f"{src_parent}\\{leaf}.lnk"
    if not source_exists:
        refusals.append(
            f"Source folder does not exist (or is not a folder): {src}")
    if destination_exists:
        refusals.append(
            f"Destination already exists: {destination} -- refusing "
            "to merge or overwrite.")
    if destination.lower() == src.lower():
        refusals.append("Destination is the source itself.")
    if _under(parent, src):
        refusals.append(
            "Destination parent is INSIDE the source folder -- a "
            "folder cannot move into itself.")
    if _under(src, destination):
        refusals.append("Source is inside the destination -- nested move.")
    if leaf and _managed(src):
        refusals.append(
            f"Source is (or is inside) a system/app/game folder: {src}")
    if _managed(parent):
        refusals.append(
            "Destination parent is (or is inside) a system/app/game "
            f"folder: {parent}")
    is_same_drive = same_drive(src, parent)
    if not is_same_drive:
        if allow_cross_drive:
            warnings.append(
                "CROSS-DRIVE move: every byte will be copied, then "
                "the original removed by Windows. Needs free space "
                "on the destination drive; interruptions leave "
                "partial copies (journalled, never auto-deleted).")
        else:
            refusals.append(
                "Cross-drive relocation refused by default: it is a "
                "real copy of every byte, not an instant same-drive "
                "move. Allow it explicitly only if intended.")
    if leave_shortcut and shortcut_exists:
        refusals.append(
            f"Shortcut path already exists: {shortcut_path} -- "
            "refusing to overwrite it.")
    warnings.append(
        "Open files inside the folder will make Windows refuse the "
        "move; close apps using it first.")
    warnings.append(
        "Absolute-path references (e.g. After Effects footage) may "
        "need relinking in the app after the move.")
    return {
        "ok": not refusals,
        "source": src,
        "destination_parent": parent,
        "destination": destination,
        "shortcut_path": shortcut_path,
        "same_drive": is_same_drive,
        "refusals": refusals,
        "warnings": warnings,
    }


def format_relocate_report(plan: dict) -> str:
    lines = [
        "Folder relocation plan (DRY-RUN -- nothing moved)",
        f"  {plan['source']} -> {plan['destination']}",
        "  " + ("same drive: instant metadata move"
                if plan["same_drive"] else
                "CROSS-DRIVE: every byte copied"),
    ]
    if plan.get("shortcut_path"):
        lines.append(f"  shortcut: {plan['shortcut_path']}")
    for refusal in plan["refusals"]:
        lines.append(f"  REFUSED: {refusal}")
    for warning in plan["warnings"]:
        lines.append(f"  note: {warning}")
    lines.append("  verdict: " + ("safe to apply after review"
                                  if plan["ok"] else "do not apply"))
    return "\n".join(lines)
