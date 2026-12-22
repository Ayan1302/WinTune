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



# Plain-language refusal copy (v1.12.2): every refusal carries a
# stable code, the raw technical reason, a calm headline a
# non-technical user can act on, and what to do instead. The
# dashboard shows calm+suggestion; raw stays under Advanced.
CALM_REFUSALS = {
    "drive_root": (
        "That is a whole drive, and WinTune never moves a whole drive.",
        "Pick one personal folder inside it instead, like a "
        "Desktop archive folder."),
    "source_missing": (
        "WinTune could not find that folder, so there is nothing "
        "to move.",
        "Check the path for typos, or pick the folder again."),
    "destination_exists": (
        "A folder with that name already exists at the "
        "destination, and WinTune will not merge or overwrite it.",
        "Rename or move the existing folder yourself first, or "
        "choose a different destination."),
    "destination_is_source": (
        "That destination is the folder itself, so it is already "
        "where you asked.",
        "Choose a different destination folder."),
    "destination_inside_source": (
        "That destination is inside the folder being moved -- a "
        "folder cannot move into itself.",
        "Choose a destination outside the folder."),
    "source_inside_destination": (
        "That folder is already inside the destination, so moving "
        "it there would nest it inside itself.",
        "Choose a destination outside the folder."),
    "source_protected": (
        "That is a game, app or Windows system folder. Moving it "
        "by hand can break the game or app, because launchers "
        "remember the old location.",
        "For games, move them inside Steam/Epic library settings "
        "instead. For personal files, pick a folder like a "
        "Desktop archive."),
    "destination_protected": (
        "That destination is inside a game, app or Windows system "
        "folder, so WinTune will not put files there.",
        "Choose a personal destination instead, like an Archive "
        "folder on the same drive."),
    "cross_drive": (
        "Those folders are on different drives, so this would copy "
        "every byte rather than being an instant move. It can take "
        "a long time and needs enough free space on the "
        "destination drive.",
        "In the dashboard, preview the plan and tick \u201cI "
        "understand this copies every byte and can take a long "
        "time\u201d before Apply unlocks. For games managed by "
        "Steam/Epic, their library settings may be safer. "
        "Advanced alternative: the command with -AllowCrossDrive "
        "after previewing."),
    "insufficient_space": (
        "There is not enough free space on the destination drive "
        "for this folder, so WinTune will not start a copy it "
        "cannot finish.",
        "Free up space on that drive yourself, or choose a "
        "destination drive with more room, then preview again."),
    "shortcut_exists": (
        "A shortcut with that name already exists where the folder "
        "is now, and WinTune will not overwrite it.",
        "Rename or remove that shortcut yourself, then preview "
        "again."),
}


def calm_refusal(code: str, raw: str) -> dict:
    calm, suggestion = CALM_REFUSALS.get(
        code, ("WinTune will not move this folder.",
               "Pick a personal folder and a destination outside "
               "game/app/system folders, then preview again."))
    return {"code": code, "message": raw, "calm": calm,
            "suggestion": suggestion}


def looks_like_game_folder(source: str,
                           destination_parent: str = "") -> bool:
    """Game-like (but not protected) location, e.g. C:\\games\\...

    Protected launcher folders (SteamLibrary etc.) are refused
    outright; a plain ``games`` folder may be moved, but the user
    must be warned a launcher may need relinking afterwards.
    """
    segments = [s.lower() for s in
                _segments(source) + _segments(destination_parent)]
    return any(s in ("games", "game") for s in segments)


def validate_relocation(source: str, destination_parent: str, *,
                        source_exists: bool = True,
                        destination_exists: bool = False,
                        allow_cross_drive: bool = False,
                        leave_shortcut: bool = False,
                        shortcut_exists: bool = False,
                        source_bytes: int | None = None,
                        destination_free_bytes: int | None = None) -> dict:
    """Validate a proposed whole-folder relocation. Moves nothing."""
    refusals: list[str] = []
    refusal_details: list[dict] = []

    def refuse(code: str, raw: str) -> None:
        refusals.append(raw)
        refusal_details.append(calm_refusal(code, raw))
    warnings: list[str] = []
    src = _normal(source)
    parent = _normal(destination_parent)
    segments = _segments(src)
    leaf = segments[-1] if segments else ""
    if not leaf:
        refuse("drive_root",
               f"Source '{source}' is a drive root or empty -- "
               "refusing to relocate a whole drive.")
    destination = f"{parent}\\{leaf}" if leaf else parent
    shortcut_path = None
    if leaf:
        src_parent = src[: len(src) - len(leaf)].rstrip("\\")
        shortcut_path = f"{src_parent}\\{leaf}.lnk"
    if not source_exists:
        refuse("source_missing",
               f"Source folder does not exist (or is not a folder): {src}")
    if destination_exists:
        refuse("destination_exists",
               f"Destination already exists: {destination} -- "
               "refusing to merge or overwrite.")
    if destination.lower() == src.lower():
        refuse("destination_is_source",
               "Destination is the source itself.")
    if _under(parent, src):
        refuse("destination_inside_source",
               "Destination parent is INSIDE the source folder -- a "
               "folder cannot move into itself.")
    if _under(src, destination):
        refuse("source_inside_destination",
               "Source is inside the destination -- nested move.")
    if leaf and _managed(src):
        refuse("source_protected",
               f"Source is (or is inside) a system/app/game folder: {src}")
    if _managed(parent):
        refuse("destination_protected",
               "Destination parent is (or is inside) a "
               f"system/app/game folder: {parent}")
    is_same_drive = same_drive(src, parent)
    cross_drive = not is_same_drive
    if cross_drive:
        if allow_cross_drive:
            warnings.append(
                "CROSS-DRIVE move: every byte will be copied, then "
                "the original removed by Windows. Needs free space "
                "on the destination drive; interruptions leave "
                "partial copies (journalled, never auto-deleted).")
            if (source_bytes is not None
                    and destination_free_bytes is not None
                    and destination_free_bytes < source_bytes):
                refuse(
                    "insufficient_space",
                    "Not enough free space on the destination "
                    f"drive: folder is {source_bytes} bytes, "
                    f"destination has {destination_free_bytes} "
                    "bytes free -- refusing to start a copy that "
                    "cannot finish.")
        else:
            refuse("cross_drive",
                   "Cross-drive relocation refused by default: it "
                   "is a real copy of every byte, not an instant "
                   "same-drive move. Allow it explicitly only if "
                   "intended.")
    if looks_like_game_folder(src, parent):
        warnings.append(
            "This looks like a games folder: after the move, the "
            "game launcher may still point at the old location and "
            "need relinking (or its library settings updated). "
            "Close the game and launcher before applying.")
    if leave_shortcut and shortcut_exists:
        refuse("shortcut_exists",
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
        "cross_drive": cross_drive,
        # Dashboard Apply stays locked until the user ticks the
        # acknowledgement; the bridge also requires the flag
        # server-side in the single-use plan flow (v1.15.0).
        "requires_acknowledgement": cross_drive,
        "source_bytes": source_bytes,
        "destination_free_bytes": destination_free_bytes,
        "refusals": refusals,
        "refusal_details": refusal_details,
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
