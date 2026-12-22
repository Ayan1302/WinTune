"""Storage analysis: what can honestly be reclaimed, and a reversible
organisation plan for the rest.

Input is the PowerShell-side scan dict::

    {drives: [{name, free_gb, total_gb}],
     folders: [{path, size_gb, files}],
     old_installers: [{path, size_mb, age_days}],
     duplicates: [{hash, size_mb, paths}],
     caches: [{name, path, size_mb}],
     recycle_bin_mb,
     large_files: [{path, size_mb, age_days}],
     apps: [{name, publisher, size_mb, install_date}]}

Safety rules: nothing is ever auto-deleted. Cleanup means quarantine
(move aside with a journal so it can be moved back), caches are
regenerable, the recycle bin is emptied only after human review, and
uninstalls are presented as commands/decisions for a human -- never
run. System paths (Windows, WinSxS, System32, Program Files, ...) are
never planned, moved or suggested for deletion.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path, PureWindowsPath

from .relocate import has_protected_segment

STORAGE_MYTHS = [
    {"myth": "A registry cleaner speeds up Windows and frees space.",
     "truth": "The registry is a database; a few thousand stale keys "
              "cost kilobytes and no measurable time. Cleaners mostly "
              "manufacture scary counts, and a bad 'fix' can break "
              "apps. Windows maintains the registry itself."},
    {"myth": "PC-cleaner / 'optimizer' apps find gigabytes Windows "
             "hides from you.",
     "truth": "They repackage what Storage Sense and Disk Cleanup "
              "already do, then add scareware upsells, background "
              "services and sometimes genuinely harmful 'cleaning'. "
              "Use the built-in tools; they know what is safe."},
    {"myth": "Deleting WinSxS / System32 leftovers reclaims the "
             "space Windows wastes.",
     "truth": "WinSxS is the component store: much of it is hard "
              "links to files elsewhere, so its apparent size lies, "
              "and deleting from it breaks updates and repair. "
              "Use DISM component cleanup / Storage Sense, which "
              "know what is actually superseded."},
    {"myth": "Defragmenting an SSD makes it faster, like it did for "
             "hard drives.",
     "truth": "SSDs have no seek time to save; defrag just burns "
              "write cycles. Windows already runs TRIM/optimise on "
              "the right schedule for SSDs. Leave it alone."},
    {"myth": "A duplicate finder should just auto-delete the copies "
             "it finds.",
     "truth": "Identical hashes can still be intentional (backups, "
              "project copies, app data). Auto-delete turns a tidy "
              "disk into missing files. Review keep-one candidates, "
              "quarantine extras with a journal, delete later only "
              "when nothing missed them."},
]

_FORBIDDEN_PATTERNS = [
    r"\bregistry cleaner\b",
    r"\bpc[- ]?cleaner\b",
    r"\b(install|use|run) a? ?(cleaner|optimizer|optimiser) app\b",
    r"\b(delete|remove|empty|clean out|take ownership of)\b[^.;]*"
    r"\b(winsxs|system32|syswow64|windows folder|program files)\b",
    r"\bdefrag(ment)? (the |your )?ssd\b",
    r"\bauto[- ]?delete\b",
    r"\b(disable|disabling|turn off|switch off|stop|kill)\b[^.;]*"
    r"\b(defender|firewall|windows update|services?)\b",
    r"\bdelete (the )?(pagefile|hiberfil|swapfile)\b",
]
_NEGATIONS = ("do not", "don't", "never", "avoid", "should not",
              "shouldn't", "not recommended", "not safe", "no need to",
              "refrain from")

_SYSTEM_MARKERS = (
    "\\windows\\", "\\winsxs\\", "\\system32\\",
    "\\syswow64\\", "\\program files\\", "\\program files (x86)\\",
    "\\programdata\\", "\\$recycle.bin\\",
    "\\system volume information\\", "\\recovery\\",
)
_SYSTEM_FILES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys",
                 "ntldr", "bootmgr"}


def is_forbidden_recommendation(text: str) -> bool:
    """True if a candidate suggests a myth/destructive cleanup.

    Negated warnings ("never auto-delete duplicates") are allowed;
    negation is judged per clause so it cannot launder a suggestion.
    """
    for clause in re.split(r"[.;,\n]", (text or "").lower()):
        for pattern in _FORBIDDEN_PATTERNS:
            match = re.search(pattern, clause)
            if not match:
                continue
            # A negation only excuses the clause if it comes before
            # the forbidden suggestion ("do not disable Defender"),
            # not after it ("disable services you don't need"), and
            # "do not hesitate to ..." is an instruction, not a warning.
            negated = any(0 <= clause.find(neg) < match.start()
                          for neg in _NEGATIONS) \
                and "hesitate" not in clause \
                and "never mind" not in clause
            if not negated:
                return True
    return False


def filter_recommendations(recs: list[dict]) -> list[dict]:
    out = []
    for rec in recs:
        text = ". ".join(str(rec.get(k, "")) for k in
                         ("title", "action", "evidence", "impact",
                          "risk", "reversibility"))
        if not is_forbidden_recommendation(text):
            out.append(rec)
    return out


def is_system_path(path: str) -> bool:
    """True for paths a plan must never touch.

    Shared protected-segment check with relocate/merge/duplicates:
    AppData, system and app/game folders are refused wherever they
    appear (a personal profile folder itself is not).
    """
    raw = str(path or "")
    p = raw.replace("/", "\\").lower()
    if PureWindowsPath(raw).name.lower() in _SYSTEM_FILES:
        return True
    padded = p if p.startswith("\\") else "\\" + p.split(":", 1)[-1]
    if any(marker in padded + "\\" for marker in _SYSTEM_MARKERS):
        return True
    segments = [s for s in p.split("\\")
                if s and not re.match(r"^[a-z]:$", s)]
    # Parent segments decide for a file; a bare protected folder
    # path (no file leaf) is protected as a whole.
    if has_protected_segment(segments[:-1]):
        return True
    return bool(segments) and "." not in segments[-1] and \
        has_protected_segment(segments)


def _num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _gb(mb: float) -> float:
    return round(mb / 1024, 2)


# "Large old" for reclaim purposes: untouched for ~6 months.
OLD_FILE_DAYS = 180
HUGE_APP_MB = 2048
OLD_APP_DAYS = 730


def _parse_date(value) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt_len in (10,):
        try:
            return date.fromisoformat(text[:fmt_len])
        except ValueError:
            pass
    for sep in ("/", "."):
        parts = text.split(sep)
        if len(parts) == 3:
            try:
                d, m, y = (int(p) for p in parts)
                return date(y, m, d)
            except ValueError:
                return None
    return None


def _normalise_app_name(name: str) -> str:
    n = name.lower()
    n = re.sub(r"\b(x64|x86|64-bit|32-bit|arm64)\b", " ", n)
    n = re.sub(r"\bv?\d+(\.\d+)+\b", " ", n)      # version numbers
    n = re.sub(r"\b20\d\d\b", " ", n)            # year editions
    n = re.sub(r"[^a-z0-9]+", " ", n)
    return " ".join(n.split())


# Runtime/redistributable families: many versions side by side is
# CORRECT (each app binds the version it was built against), they
# are small, and removing them breaks installed apps. Never flag.
_RUNTIME_PATTERNS = [
    r"visual c\+\+.*redistributable", r"vcredist",
    r"\.net (runtime|desktop runtime|framework)",
    r"asp\.net core", r"directx", r"webview2 runtime",
    r"windows sdk", r"universal crt", r"ucrt",
    r"microsoft edge webview2",
]


def is_runtime_app(name: str) -> bool:
    n = str(name or "").lower()
    return any(re.search(pat, n) for pat in _RUNTIME_PATTERNS)


MAX_APP_CANDIDATES = 10
MIN_RECLAIM_MB = 50  # below this a recommendation is noise


def _flag_apps(apps: list[dict], today: date) -> list[dict]:
    """Review candidates only: genuinely old non-runtime apps, or
    duplicate versions of a non-runtime app. Huge-but-current apps
    (games) are NOT candidates -- size alone, with last-used
    unknown, is not evidence of disuse; they are reported under
    largest_apps instead."""
    groups: dict[str, list[dict]] = {}
    for app in apps:
        if is_runtime_app(str(app.get("name", ""))):
            continue
        groups.setdefault(_normalise_app_name(str(app.get("name", ""))),
                          []).append(app)
    flagged = []
    for app in apps:
        name = str(app.get("name", "unknown"))
        if is_runtime_app(name):
            continue
        size = _num(app.get("size_mb"))
        installed = _parse_date(app.get("install_date"))
        reasons = []
        if installed and (today - installed).days > OLD_APP_DAYS:
            reasons.append(f"installed {installed.isoformat()} "
                           f"(>{OLD_APP_DAYS // 365} years ago)")
            if size > HUGE_APP_MB:
                reasons.append(f"and huge ({_gb(size)} GB)")
        siblings = groups.get(_normalise_app_name(name), [])
        if len(siblings) > 1:
            # Only OLDER siblings are candidates: the newest
            # install is presumably the one in use. Unknown dates
            # sort oldest, but one entry is always spared.
            def _sib_key(a):
                d = _parse_date(a.get("install_date"))
                return (d.toordinal() if d else 0,
                        _num(a.get("size_mb")))
            newest = max(siblings, key=_sib_key)
            if app is not newest:
                reasons.append(f"{len(siblings)} entries look like "
                               "versions of the same app")
        if reasons:
            # PowerShell single-quoted literal: '' escapes a quote
            # and nothing inside expands ($(), backticks, ; are
            # inert), unlike a double-quoted name.
            safe_name = name.replace("'", "''")
            flagged.append({
                "name": name,
                "publisher": str(app.get("publisher", "")),
                "size_mb": round(size),
                "install_date": app.get("install_date"),
                "reasons": reasons,
                "note": "Human decision only: last-used date is "
                        "unknown from this scan, so size/age alone "
                        "does not mean unused.",
                "review_command": f"winget list --name '{safe_name}'",
                "uninstall_command_for_review":
                    f"winget uninstall --name '{safe_name}'",
            })
    flagged.sort(key=lambda a: -a["size_mb"])
    return flagged[:MAX_APP_CANDIDATES]


def _largest_apps(apps: list[dict], limit: int = 8) -> list[dict]:
    """Biggest installed apps, for context -- not a removal list."""
    ranked = sorted(
        ({"name": str(a.get("name", "unknown")),
          "publisher": str(a.get("publisher", "")),
          "size_mb": round(_num(a.get("size_mb"))),
          "install_date": a.get("install_date"),
          "runtime": is_runtime_app(str(a.get("name", "")))}
         for a in apps),
        key=lambda a: -a["size_mb"])
    return [a for a in ranked
            if a["size_mb"] > 0 and not a["runtime"]][:limit]


def analyse_storage(scan: dict, today: date | None = None) -> dict:
    """Analyse a storage scan dict (schema in module docstring)."""
    scan = scan or {}
    today = today or date.today()

    installers = scan.get("old_installers") or []
    duplicates = scan.get("duplicates") or []
    caches = scan.get("caches") or []
    large = scan.get("large_files") or []
    large_old = [f for f in large
                 if f.get("age_days") is not None
                 and _num(f.get("age_days")) >= OLD_FILE_DAYS]

    reclaim_mb = {
        "old_installers": sum(_num(i.get("size_mb")) for i in installers),
        # Keep one copy: reclaim is size * (n - 1), never n * size.
        "duplicates_keep_one": sum(
            _num(d.get("size_mb")) * max(len(d.get("paths") or []) - 1, 0)
            for d in duplicates),
        "caches": sum(_num(c.get("size_mb")) for c in caches),
        "recycle_bin": _num(scan.get("recycle_bin_mb")),
        "large_old_files": sum(_num(f.get("size_mb")) for f in large_old),
    }
    total_reclaim_mb = sum(reclaim_mb.values())

    drives = []
    for drive in scan.get("drives") or []:
        free, total = _num(drive.get("free_gb")), _num(drive.get("total_gb"))
        free_pct = round(free / total * 100, 1) if total else None
        if free_pct is None:
            level = "unknown"
        elif free_pct < 5 or free < 10:
            level = "critical"
        elif free_pct < 10 or free < 20:
            level = "tight"
        elif free_pct < 20:
            level = "moderate"
        else:
            level = "comfortable"
        drives.append({"name": str(drive.get("name", "?")),
                       "free_gb": round(free, 1),
                       "total_gb": round(total, 1),
                       "free_pct": free_pct, "pressure": level})
    order = {"critical": 0, "tight": 1, "moderate": 2,
             "comfortable": 3, "unknown": 4}
    worst = min(drives, key=lambda d: order[d["pressure"]]) \
        if drives else None
    drive_level = worst["pressure"] if worst else "unknown"

    folders = sorted(
        ({"path": str(f.get("path", "")),
          "size_gb": round(_num(f.get("size_gb")), 2),
          "files": int(_num(f.get("files")))}
         for f in scan.get("folders") or []),
        key=lambda f: -f["size_gb"])

    app_candidates = _flag_apps(scan.get("apps") or [], today)

    recs: list[dict] = []

    def rec(score, title, action, evidence, impact, risk,
            reversibility, confidence):
        recs.append({"title": title, "action": action,
                     "evidence": evidence, "impact": impact,
                     "risk": risk, "reversibility": reversibility,
                     "confidence": confidence, "score": score})

    def by_size(mb):
        return 50 + min(mb / 1024 * 5, 40)  # bigger reclaim, higher rank

    if reclaim_mb["old_installers"] >= MIN_RECLAIM_MB:
        rec(by_size(reclaim_mb["old_installers"]),
            "Quarantine old installers",
            "Move them to a quarantine folder with a journal "
            "(see storage-plan), keep them a few weeks, then "
            "delete only what nothing missed. Never auto-delete.",
            f"{len(installers)} old installers totalling "
            f"{_gb(reclaim_mb['old_installers'])} GB.",
            f"Up to {_gb(reclaim_mb['old_installers'])} GB back "
            "once quarantine expires.",
            "Low: installers can be re-downloaded; quarantine "
            "covers the 'wait, I needed that' case.",
            "Fully reversible from the quarantine journal.",
            "high")
    if reclaim_mb["duplicates_keep_one"] >= MIN_RECLAIM_MB:
        rec(by_size(reclaim_mb["duplicates_keep_one"]),
            "Review duplicates, keep one copy",
            "For each hash group, keep the copy in the most "
            "sensible location and quarantine the extras with a "
            "journal. Do not auto-delete duplicates.",
            f"{len(duplicates)} duplicate groups; keeping one copy "
            f"of each reclaims "
            f"{_gb(reclaim_mb['duplicates_keep_one'])} GB.",
            f"Up to {_gb(reclaim_mb['duplicates_keep_one'])} GB back.",
            "Medium if rushed: identical files can be intentional "
            "backups, hence quarantine, not deletion.",
            "Fully reversible from the quarantine journal.",
            "medium")
    if reclaim_mb["caches"] >= MIN_RECLAIM_MB:
        ranked_caches = sorted(
            (c for c in caches if _num(c.get("size_mb")) > 0),
            key=lambda c: -_num(c.get("size_mb")))
        names = ", ".join(
            f"{c.get('name', '?')} "
            f"({_gb(_num(c.get('size_mb')))} GB)"
            for c in ranked_caches[:4])
        rec(by_size(reclaim_mb["caches"]) - 5,
            "Clear regenerable caches",
            "Clear them through each app's own settings or "
            "Windows Storage settings, not a cleaner app.",
            f"Caches ({names}) total "
            f"{_gb(reclaim_mb['caches'])} GB.",
            f"Up to {_gb(reclaim_mb['caches'])} GB back; caches "
            "rebuild as needed.",
            "Low: first runs afterwards may be slower while "
            "caches rebuild.",
            "Self-reversing: apps regenerate their caches.",
            "high")
    if reclaim_mb["recycle_bin"] >= MIN_RECLAIM_MB:
        rec(by_size(reclaim_mb["recycle_bin"]) - 10,
            "Review, then empty the recycle bin",
            "Open the recycle bin, eyeball the contents, and "
            "empty it yourself only if nothing there is wanted. "
            "This is a human decision, not an automated step.",
            f"Recycle bin holds {_gb(reclaim_mb['recycle_bin'])} GB.",
            f"{_gb(reclaim_mb['recycle_bin'])} GB back immediately.",
            "Medium: emptying is permanent, hence the review.",
            "Not reversible once emptied -- that is the point of "
            "reviewing first.",
            "high")
    if reclaim_mb["large_old_files"] >= MIN_RECLAIM_MB:
        rec(by_size(reclaim_mb["large_old_files"]) - 5,
            "Archive large old files",
            "Move them per the organisation plan (by category "
            "and year) to another drive or archive, with a "
            "journal. Do not delete on age alone.",
            f"{len(large_old)} files over {OLD_FILE_DAYS} days old "
            f"totalling {_gb(reclaim_mb['large_old_files'])} GB.",
            f"Up to {_gb(reclaim_mb['large_old_files'])} GB off "
            "this drive.",
            "Low with a journal; check nothing references the "
            "old paths.",
            "Fully reversible from the journal.",
            "medium")
    if app_candidates:
        biggest = app_candidates[0]
        rec(45,
            "Review flagged apps (human decision)",
            "Check the flagged apps in Settings > Apps. "
            "Last-used is unknown from this scan, so decide "
            "yourself; uninstall commands are provided for "
            "review only and are never run for you.",
            f"{len(app_candidates)} candidates, largest "
            f"{biggest['name']} at {_gb(biggest['size_mb'])} GB "
            f"({'; '.join(biggest['reasons'])}).",
            "Potentially gigabytes per app you genuinely no "
            "longer use.",
            "Medium: uninstalling the wrong thing costs a "
            "reinstall and possibly settings.",
            "Reinstallable in most cases; settings may not return.",
            "medium")
    if drive_level in ("critical", "tight"):
        rec(85,
            "Drive space pressure needs real headroom",
            "Work the reclaim list above, move user libraries "
            "(videos, downloads, game installs) to another drive, "
            "and enable Windows Storage Sense. Do not delete "
            "WinSxS or System32 contents chasing space.",
            f"Drive {worst['name']}: {worst['free_gb']} GB free "
            f"of {worst['total_gb']} GB ({worst['free_pct']}%).",
            "Restores update headroom and stops Windows "
            "thrashing a nearly-full disk.",
            "Low for moves with a journal; high for manual "
            "system-folder surgery, which is why it is excluded.",
            "Moves are reversible; Storage Sense can be turned off.",
            "high")
    if not recs:
        rec(5,
            "No storage action needed",
            "Leave it alone. Do not install a registry cleaner; "
            "there is nothing here for one to fix.",
            f"Drive pressure is {drive_level} and reclaimable "
            f"space is only {_gb(total_reclaim_mb)} GB.",
            "Avoids placebo cleaning and its risks.",
            "None.",
            "Nothing to reverse.",
            "high")

    recs = filter_recommendations(recs)
    recs.sort(key=lambda r: -r["score"])

    verdict = (
        f"[{drive_level}] "
        + (f"tightest drive {worst['name']} has {worst['free_gb']} GB "
           f"free of {worst['total_gb']} GB ({worst['free_pct']}%). "
           if worst else "No drive data. ")
        + f"Reclaimable (upper bound, categories may overlap): "
          f"{_gb(total_reclaim_mb)} GB.")

    return {
        "drives": drives,
        "drive_pressure": drive_level,
        "verdict": verdict,
        "folders": folders,
        "reclaimable_mb": {k: round(v) for k, v in reclaim_mb.items()},
        "reclaimable_gb": {k: _gb(v) for k, v in reclaim_mb.items()},
        "total_reclaimable_mb": round(total_reclaim_mb),
        "total_reclaimable_gb": _gb(total_reclaim_mb),
        "reclaimable_note": "Upper bound: categories can overlap "
                            "(an old installer may also be a large "
                            "old file), and quarantine comes before "
                            "any deletion.",
        "app_candidates": app_candidates,
        "largest_apps": _largest_apps(scan.get("apps") or []),
        "runtime_apps_kept": sum(
            1 for a in scan.get("apps") or []
            if is_runtime_app(str(a.get("name", "")))),
        "runtime_note": "Visual C++/.NET/DirectX/WebView2 runtimes "
                        "are never flagged: multiple versions side "
                        "by side is correct, and removing them "
                        "breaks installed apps.",
        "recommendations": recs,
        "myths": STORAGE_MYTHS,
    }


_CATEGORIES = {
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv"},
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp",
               ".tiff", ".heic"},
    "Audio": {".mp3", ".flac", ".wav", ".m4a", ".ogg", ".aac"},
    "Archives": {".zip", ".7z", ".rar", ".tar", ".gz", ".iso"},
    "Documents": {".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md",
                  ".csv"},
    "Installers": {".exe", ".msi", ".msix", ".appx"},
}


_SHORTCUT_EXTENSIONS = {".lnk", ".url"}
_SYSTEM_FILE_NAMES = {"desktop.ini", "thumbs.db", ".ds_store",
                      "pagefile.sys", "hiberfil.sys", "swapfile.sys"}


def organiser_skip_reason(name: str) -> str | None:
    """Why a loose file must never be organised, or None.

    Shortcuts (.lnk/.url) are excluded entirely: a folder being
    organised may be the actual Desktop, and moving a shortcut
    breaks the icon it provides. System files such as desktop.ini
    likewise stay exactly where Windows put them.
    """
    lower = str(name or "").lower()
    if PureWindowsPath(lower).suffix in _SHORTCUT_EXTENSIONS:
        return "shortcut -- left in place"
    if lower in _SYSTEM_FILE_NAMES:
        return "system file -- left in place"
    return None


def _skipped_loose_files(loose: list[dict]) -> list[dict]:
    skipped = []
    for f in loose:
        name = str(f.get("name") or
                   PureWindowsPath(str(f.get("path", ""))).name)
        reason = organiser_skip_reason(name)
        if reason:
            skipped.append({"name": name,
                            "path": str(f.get("path", "")),
                            "reason": reason})
    return skipped


def _category(path: str) -> str:
    ext = PureWindowsPath(path).suffix.lower()
    for name, exts in _CATEGORIES.items():
        if ext in exts:
            return name
    return "Other"


def _join(root: str, *parts: str) -> str:
    base = str(root).rstrip("\\/")
    return "\\".join([base, *parts]) if base else "\\".join(parts)


_RESERVED_NAMES = {"con", "prn", "aux", "nul"} | \
    {f"com{i}" for i in range(1, 10)} | \
    {f"lpt{i}" for i in range(1, 10)}


def sanitise_category(category) -> str:
    """A category is one plain folder name, never a path.

    Traversal ('../../x'), separators, drive/UNC shapes, reserved
    device names and trailing dots/spaces all collapse to a safe
    single segment (or 'Other'), so a hand-edited scan/profile can
    never steer a move outside the organised tree.
    """
    name = str(category or "").strip()
    name = re.split(r"[\\/]+", name)[-1]
    name = re.sub(r'[<>:"|?*\x00-\x1f]', " ", name)
    name = " ".join(name.split()).strip(" .")
    if not name or name in (".", "..") or \
            name.lower().split(".")[0] in _RESERVED_NAMES:
        return "Other"
    return name[:60].strip(" .") or "Other"


def _existing_destinations(container) -> set[str]:
    """Seed collision checks with files already at the destination.

    Scans/inventories may list them under any of these keys
    (strings or {path} dicts); without seeding a plan could aim a
    move at a file that already exists there.
    """
    used: set[str] = set()
    if not isinstance(container, dict):
        return used
    for key in ("existing_files", "existing_destinations",
                "destination_files", "organised_files",
                "organized_files", "quarantine_existing_files"):
        for entry in container.get(key) or []:
            path = entry.get("path") if isinstance(entry, dict) \
                else entry
            if path:
                used.add(str(path).replace("/", "\\").lower())
    return used


def _dest_exists(dest: str) -> bool:
    """True if an absolute destination already exists on disk
    (lexists: a dangling symlink still occupies the name)."""
    try:
        return Path(dest).is_absolute() and \
            Path(dest).exists() or \
            (Path(dest).is_absolute() and Path(dest).is_symlink())
    except OSError:
        return True


def _unique_destination(dest: str, used: set[str]) -> str:
    """Suffix ' (2)', ' (3)', ... on collision; never overwrite."""
    if dest.lower() not in used and not _dest_exists(dest):
        used.add(dest.lower())
        return dest
    path = PureWindowsPath(dest)
    stem, suffix = path.stem, path.suffix
    parent = str(path.parent)
    for n in range(2, 10000):
        candidate = f"{parent}\\{stem} ({n}){suffix}" \
            if parent not in ("", ".") else f"{stem} ({n}){suffix}"
        if candidate.lower() not in used and \
                not _dest_exists(candidate):
            used.add(candidate.lower())
            return candidate
    raise ValueError(f"no free destination variant for {dest}")


def _plan_moves(items, make_dest, used=None) -> list[dict]:
    moves, seen_sources = [], set()
    used = set(used or ())
    for item in items:
        source = str(item.get("path", ""))
        if not source or source.lower() in seen_sources:
            continue
        if is_system_path(source):
            continue  # never plan system paths, full stop
        if organiser_skip_reason(PureWindowsPath(source).name):
            continue  # shortcuts/system files stay in place
        seen_sources.add(source.lower())
        dest, action, reason = make_dest(item, source)
        if dest.lower() == source.lower():
            continue
        moves.append({
            "action": action,
            "from": source,
            "to": _unique_destination(dest, used),
            "reason": reason,
            "size_mb": round(_num(item.get("size_mb"))),
            "reversible": True,
            "journal": "Record from/to before moving; undo is "
                       "moving 'to' back to 'from'. Nothing is "
                       "deleted by this plan.",
        })
    return moves


def quarantine_plan(scan: dict) -> list[dict]:
    """Moves for old installers only: quarantine, journal, review."""
    scan = scan or {}
    return _plan_moves(
        scan.get("old_installers") or [],
        used=_existing_destinations(scan), make_dest=
        lambda item, source: (
            _join("Quarantine", "Installers",
                  PureWindowsPath(source).name),
            "quarantine",
            f"Old installer ({round(_num(item.get('age_days')))} "
            "days); quarantine first, delete later only after "
            "review."))


def organisation_plan(scan: dict, root: str = "Organised",
                      today: date | None = None) -> list[dict]:
    """Reversible move plan: installers to quarantine, large files
    by category (and year when age is known). Unique destinations,
    no overwrites, never system paths, nothing deleted."""
    scan = scan or {}
    today = today or date.today()
    existing = _existing_destinations(scan)
    moves = _plan_moves(
        scan.get("old_installers") or [],
        used=existing,
        make_dest=lambda item, source: (
            _join(root, "Quarantine", "Installers",
                  PureWindowsPath(source).name),
            "quarantine",
            f"Old installer ({round(_num(item.get('age_days')))} "
            "days); quarantine first, delete later only after "
            "review."))
    used = existing | {m["to"].lower() for m in moves}
    seen = {m["from"].lower() for m in moves}

    def large_dest(item, source):
        category = _category(source)
        if item.get("age_days") is not None:
            year = (today - timedelta(
                days=int(_num(item.get("age_days"))))).year
            folder = _join(root, category, str(year))
            reason = (f"Large {category.lower()} file, "
                      f"{round(_num(item.get('age_days')))} days "
                      f"old; filed under {category}/{year}.")
        else:
            folder = _join(root, category)
            reason = (f"Large {category.lower()} file, age "
                      f"unknown; filed under {category}.")
        return (_join(folder, PureWindowsPath(source).name),
                "move", reason)

    for move in _plan_moves(scan.get("large_files") or [], large_dest,
                            used=existing):
        if move["from"].lower() in seen:
            continue
        # Re-unique against installer destinations too.
        move["to"] = _unique_destination(move["to"], used)
        seen.add(move["from"].lower())
        moves.append(move)
    return moves


def format_storage_report(result: dict) -> str:
    lines = ["Storage analysis", "================"]
    lines.append(result.get("verdict", ""))
    if result.get("drives"):
        lines.append("\nDrives:")
        for d in result["drives"]:
            lines.append(f"  {d['name']}: {d['free_gb']} GB free of "
                         f"{d['total_gb']} GB ({d['free_pct']}%) "
                         f"[{d['pressure']}]")
    if result.get("folders"):
        lines.append("\nLargest folders:")
        for f in result["folders"][:8]:
            lines.append(f"  {f['path']}: {f['size_gb']} GB "
                         f"({f['files']} files)")
    lines.append("\nReclaimable by category:")
    for name, gb in (result.get("reclaimable_gb") or {}).items():
        lines.append(f"  {name}: {gb} GB")
    lines.append(f"  total (upper bound): "
                 f"{result.get('total_reclaimable_gb', 0)} GB")
    lines.append(f"  {result.get('reclaimable_note', '')}")
    if result.get("largest_apps"):
        lines.append("\nLargest apps (context, not a removal "
                     "list; last-used unknown):")
        for app in result["largest_apps"]:
            lines.append(f"  {app['name']}: "
                         f"{round(app['size_mb'] / 1024, 2)} GB")
    if result.get("runtime_apps_kept"):
        lines.append(f"\n{result['runtime_apps_kept']} runtime/"
                     "redistributable entries kept unflagged: "
                     + result.get("runtime_note", ""))
    if result.get("app_candidates"):
        lines.append("\nApp candidates (human decision; last-used "
                     "unknown):")
        for app in result["app_candidates"]:
            lines.append(f"  {app['name']}: "
                         f"{round(app['size_mb'] / 1024, 2)} GB -- "
                         f"{'; '.join(app['reasons'])}")
            lines.append(f"    review: {app['review_command']}")
    lines.append("\nRecommendations:")
    if not result.get("recommendations"):
        lines.append("  (none -- measured state looks healthy)")
    for i, r in enumerate(result.get("recommendations") or [], 1):
        lines.append(f"{i}. {r['title']}  [{r['confidence']} confidence]")
        lines.append(f"   Do:       {r.get('action', '')}")
        lines.append(f"   Evidence: {r['evidence']}")
        lines.append(f"   Impact:   {r['impact']}")
        lines.append(f"   Risk:     {r['risk']}")
        lines.append(f"   Undo:     {r['reversibility']}")
    lines.append("\nSafety: nothing is auto-deleted. Cleanup is "
                 "quarantine with a journal; uninstalls are "
                 "commands for human review. See `storage-myths` "
                 "for why.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Documents organiser (v1.2.0): loose files in Documents root only.
# App-managed subfolders (game saves, app data) are never touched;
# when unsure, skip and say so. Moves are journalled/undoable via
# Invoke-WTStoragePlan; this Python side is analysis + plan preview.
# ---------------------------------------------------------------------------

DOCUMENT_CATEGORIES = {
    "PDFs": {".pdf"},
    "Documents": {".doc", ".docx", ".txt", ".md", ".rtf", ".odt",
                  ".tex", ".epub"},
    "Spreadsheets": {".xls", ".xlsx", ".csv", ".ods", ".tsv"},
    "Presentations": {".ppt", ".pptx", ".odp", ".key"},
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp",
               ".svg", ".heic", ".tif", ".tiff"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv"},
    "Audio": {".mp3", ".flac", ".wav", ".m4a", ".ogg", ".aac"},
    "Archives": {".zip", ".7z", ".rar", ".tar", ".gz", ".bz2",
                 ".xz", ".iso"},
    "Code": {".py", ".js", ".ts", ".ps1", ".bat", ".cmd", ".sh",
             ".c", ".cpp", ".h", ".java", ".cs", ".go", ".rs",
             ".html", ".css", ".json", ".xml", ".yml", ".yaml",
             ".ipynb", ".sql"},
    "Installers": {".exe", ".msi", ".msix", ".appx"},
}

_APP_MANAGED_NAME_PATTERNS = [
    r"my games", r"saved games", r"\bsaves?\b", r"save ?data",
    r"\bconfig\b", r"appdata", r"\.git$", r"node_modules",
    r"windowspowershell", r"visual studio", r"\badobe\b",
    r"organised$", r"organized$",
]
_SKIP_FILE_NAMES = _SYSTEM_FILE_NAMES


def document_category(path: str,
                      categories: dict | None = None) -> str:
    """Category for a file; ``categories`` (profile organiser
    rules, v1.21.0) replaces the built-in mapping when given."""
    ext = PureWindowsPath(str(path or "")).suffix.lower()
    for name, exts in (categories or DOCUMENT_CATEGORIES).items():
        if ext in exts:
            return sanitise_category(name)
    return "Other"


def app_managed_reason(folder: dict) -> str | None:
    """Why a Documents subfolder must be left alone, or None."""
    name = str(folder.get("name", ""))
    for pattern in _APP_MANAGED_NAME_PATTERNS:
        if re.search(pattern, name, re.IGNORECASE):
            return f"name matches app-managed pattern ({pattern})"
    if folder.get("app_managed"):
        return str(folder.get("skip_reason")
                   or "collector flagged it app-managed")
    contents = [str(c).lower()
                for c in folder.get("sample_contents") or []]
    save_like = [c for c in contents
                 if c.endswith((".sav", ".save", ".dat", ".cfg",
                                ".ini", ".profile"))]
    if save_like:
        return ("contains save/config-like files "
                f"({', '.join(save_like[:3])})")
    sub_names = [str(s).lower()
                 for s in folder.get("subfolder_names") or []]
    if any(s in ("saves", "savegames", "config", "settings",
                 "profiles") for s in sub_names):
        return "contains saves/config/settings subfolder"
    return None


def analyse_documents(inventory: dict) -> dict:
    """Summarise a Documents inventory (from Get-WTDocumentsInventory)."""
    inventory = inventory or {}
    loose = inventory.get("loose_files") or []
    by_category: dict[str, dict] = {}
    for f in loose:
        cat = sanitise_category(f.get("category")) \
            if f.get("category") else document_category(
                str(f.get("path") or f.get("name", "")))
        bucket = by_category.setdefault(
            cat, {"files": 0, "size_mb": 0.0})
        bucket["files"] += 1
        bucket["size_mb"] += _num(f.get("size_mb"))
    for bucket in by_category.values():
        bucket["size_mb"] = round(bucket["size_mb"], 1)
        bucket["size_gb"] = _gb(bucket["size_mb"])
    subfolders = []
    skipped = []
    for folder in inventory.get("subfolders") or []:
        reason = app_managed_reason(folder)
        entry = {"name": str(folder.get("name", "")),
                 "files": int(_num(folder.get("files"))),
                 "size_mb": round(_num(folder.get("size_mb")), 1),
                 "app_managed": bool(reason),
                 "skip_reason": reason}
        subfolders.append(entry)
        if reason:
            skipped.append(entry)
    subfolders.sort(key=lambda s: -s["size_mb"])
    return {
        "root": inventory.get("root"),
        "total_files": int(_num(inventory.get("total_files"))),
        "total_mb": round(_num(inventory.get("total_mb")), 1),
        "total_gb": _gb(_num(inventory.get("total_mb"))),
        "loose_files": len(loose),
        "loose_mb": round(sum(_num(f.get("size_mb")) for f in loose), 1),
        "by_category": dict(sorted(
            by_category.items(), key=lambda kv: -kv[1]["size_mb"])),
        "by_extension": inventory.get("by_extension") or {},
        "age_bands": inventory.get("age_bands") or {},
        "largest_subfolders": subfolders[:10],
        "skipped_folders": skipped,
        "skipped_files": _skipped_loose_files(loose),
        "duplicates": inventory.get("duplicates") or [],
        "privacy_note": "Inventory and plan contain file names "
                        "and paths. Review before sharing.",
    }


def documents_plan(inventory: dict,
                   include_subfolder: str | None = None,
                   today: date | None = None,
                   categories: dict | None = None) -> dict:
    """Preview plan: loose root files -> Organised/<Category>/<Year>/.

    Never overwrites (collisions get -1/-2), never plans system
    paths or app-managed subfolders, nothing is moved by planning.
    """
    inventory = inventory or {}
    today = today or date.today()
    root = str(inventory.get("root") or "Documents").rstrip("\\/")
    organised = _join(root, "Organised")
    files = list(inventory.get("loose_files") or [])
    skipped = []
    if include_subfolder:
        folder = next(
            (f for f in inventory.get("subfolders") or []
             if str(f.get("name", "")).lower()
             == include_subfolder.lower()), None)
        if folder is None:
            skipped.append({"name": include_subfolder,
                            "reason": "subfolder not in inventory"})
        elif app_managed_reason(folder):
            skipped.append({"name": include_subfolder,
                            "reason": app_managed_reason(folder)})
        else:
            files.extend(
                (inventory.get("subfolder_files") or {})
                .get(include_subfolder) or
                (inventory.get("subfolder_files") or {})
                .get(str(folder.get("name"))) or [])
    moves = []
    used = _existing_destinations(inventory)
    for f in files:
        source = str(f.get("path", ""))
        name = PureWindowsPath(source).name if source else \
            str(f.get("name", ""))
        if not source:
            continue
        skip_reason = organiser_skip_reason(name)
        if skip_reason:
            skipped.append({"name": name, "reason": skip_reason})
            continue
        if is_system_path(source):
            skipped.append({"name": name,
                            "reason": "system path, never planned"})
            continue
        if "\\organised\\" in source.lower().replace("/", "\\"):
            continue
        category = sanitise_category(
            document_category(source, categories)
            if categories else
            f.get("category") or document_category(source))
        year = today.year
        if f.get("last_write_time"):
            try:
                year = date.fromisoformat(
                    str(f["last_write_time"])[:10]).year
            except ValueError:
                pass
        elif f.get("age_days") is not None:
            year = (today - timedelta(
                days=int(_num(f.get("age_days"))))).year
        dest = _join(organised, category, str(year), name)
        # Collision (incl. files already there): suffix -1/-2,
        # never overwrite; exhaustion skips rather than collides.
        if dest.lower() in used or _dest_exists(dest):
            stem = PureWindowsPath(dest).stem
            suffix = PureWindowsPath(dest).suffix
            parent = str(PureWindowsPath(dest).parent)
            dest = None
            for n in range(1, 10000):
                candidate = f"{parent}\\{stem}-{n}{suffix}"
                if candidate.lower() not in used and \
                        not _dest_exists(candidate):
                    dest = candidate
                    break
            if dest is None:
                skipped.append({
                    "name": name,
                    "reason": "no free destination name; skipped "
                              "rather than overwrite"})
                continue
        used.add(dest.lower())
        moves.append({
            "action": "move", "from": source, "to": dest,
            "category": category, "year": year,
            "size_mb": round(_num(f.get("size_mb")), 2),
            "reason": f"loose file in Documents root; "
                      f"filed under {category}/{year}",
            "reversible": True,
        })
    return {"moves": moves, "skipped": skipped,
            "count": len(moves),
            "total_mb": round(sum(m["size_mb"] for m in moves), 1),
            "safety": "Plan only: nothing moved. Apply journals "
                      "first and undo restores exactly; collisions "
                      "are suffixed, never overwritten; app-managed "
                      "folders are skipped."}


def format_documents_report(analysis: dict, plan: dict | None = None) -> str:
    lines = ["Documents inventory", "==================="]
    lines.append(f"{analysis.get('total_files', 0)} files, "
                 f"{analysis.get('total_gb', 0)} GB total; "
                 f"{analysis.get('loose_files', 0)} loose files in "
                 f"the root ({analysis.get('loose_mb', 0)} MB) are "
                 "what the organiser would tidy.")
    if analysis.get("by_category"):
        lines.append("\nLoose files by category:")
        lines.append(f"  {'Category':<16} {'Files':>6} {'Size':>10}")
        for cat, bucket in analysis["by_category"].items():
            lines.append(f"  {cat:<16} {bucket['files']:>6} "
                         f"{bucket['size_gb']:>8} GB")
    if analysis.get("largest_subfolders"):
        lines.append("\nLargest subfolders (left alone; only loose "
                     "root files are planned):")
        for folder in analysis["largest_subfolders"]:
            note = (f" [skipped: {folder['skip_reason']}]"
                    if folder.get("app_managed") else "")
            lines.append(f"  {folder['name']}: {folder['files']} "
                         f"files, {folder['size_mb']} MB{note}")
    if plan is not None:
        lines.append(f"\nPlan preview: {plan.get('count', 0)} moves, "
                     f"{plan.get('total_mb', 0)} MB. "
                     f"{plan.get('safety', '')}")
        for move in plan.get("moves", [])[:20]:
            lines.append(f"  {move['from']} -> {move['to']}")
        if plan.get("count", 0) > 20:
            lines.append(f"  ... and {plan['count'] - 20} more "
                         "(full plan in the exported file)")
        for skip in plan.get("skipped", []):
            lines.append(f"  skipped {skip['name']}: "
                         f"{skip['reason']}")
    lines.append(f"\nPrivacy: {analysis.get('privacy_note', '')}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Drive organiser (v1.3.0): loose ROOT files only. Subfolders --
# game libraries, installed apps, system folders -- are inventoried
# and skipped, never planned inside.
# ---------------------------------------------------------------------------

_DRIVE_MANAGED_NAMES = {
    "$recycle.bin", "system volume information", "recovery",
    "steamlibrary", "steam", "epic games", "epicgames",
    "program files", "program files (x86)", "windowsapps",
    "xboxgames", "gog games", "gog galaxy", "origin games",
    "ea games", "riot games", "battle.net", "ubisoft",
    "ubisoft game launcher", "rockstar games", "organised",
    "organized", ".git", "node_modules", "windows", "programdata",
    "users", "perflogs", "msocache", "found.000",
    "appdata", "application data", "system32", "syswow64",
    "winsxs", "steamapps", "boot", "efi",
}


def drive_folder_reason(folder: dict) -> str | None:
    """Why a top-level drive folder is left alone, or None."""
    name = str(folder.get("name", ""))
    if name.lower() in _DRIVE_MANAGED_NAMES:
        return f"system/app/game folder name ({name})"
    if re.search(r"steam|epic games|game launcher|games? library",
                 name, re.IGNORECASE):
        return "name matches app/game pattern"
    reason = app_managed_reason(folder)
    if reason:
        return reason
    contents = [str(c).lower()
                for c in folder.get("sample_contents") or []]
    sub_names = [str(x).lower()
                 for x in folder.get("subfolder_names") or []]
    if "steamapps" in sub_names:
        return "contains steamapps (Steam library)"
    if any(c.endswith(".exe") for c in contents) and any(
            d in sub_names for d in
            ("binaries", "content", "engine", "data", "assets",
             "common", "paks")):
        return "installed-app shape (launcher .exe + data subfolders)"
    return None


def analyse_drive(inventory: dict) -> dict:
    """Summarise a drive inventory (from Get-WTDriveInventory)."""
    inventory = inventory or {}
    loose = inventory.get("loose_files") or []
    by_category: dict[str, dict] = {}
    for f in loose:
        cat = sanitise_category(f.get("category")) \
            if f.get("category") else document_category(
                str(f.get("path") or f.get("name", "")))
        bucket = by_category.setdefault(cat, {"files": 0, "size_mb": 0.0})
        bucket["files"] += 1
        bucket["size_mb"] += _num(f.get("size_mb"))
    for bucket in by_category.values():
        bucket["size_mb"] = round(bucket["size_mb"], 1)
    folders = []
    for folder in inventory.get("folders") or []:
        reason = drive_folder_reason(folder)
        folders.append({
            "name": str(folder.get("name", "")),
            "files": int(_num(folder.get("files"))),
            "size_mb": round(_num(folder.get("size_mb")), 1),
            "app_managed": bool(reason),
            "skip_reason": reason,
        })
    folders.sort(key=lambda f: -f["size_mb"])
    return {
        "root": inventory.get("root"),
        "loose_files": len(loose),
        "loose_mb": round(sum(_num(f.get("size_mb")) for f in loose), 1),
        "by_category": dict(sorted(
            by_category.items(), key=lambda kv: -kv[1]["size_mb"])),
        "age_bands": inventory.get("age_bands") or {},
        "skipped_files": _skipped_loose_files(loose),
        "folders": folders,
        "privacy_note": "Inventory and plan contain file names "
                        "and paths. Review before sharing.",
    }


def drive_plan(inventory: dict,
               include_subfolder: str | None = None,
               today: date | None = None,
               categories: dict | None = None) -> dict:
    """Preview plan: loose ROOT files -> Organised/<Category>/<Year>/.

    Root-only rule enforced here too: a file whose parent is not the
    root (or the one opted-in plain subfolder) is skipped, and
    system/app/game folders are refused even when named.
    """
    inventory = inventory or {}
    today = today or date.today()
    root = str(inventory.get("root") or "D:\\").rstrip("\\/")
    if len(root) == 2 and root[1] == ":":  # drive root D: -> D:\
        root += "\\"
    organised = _join(root, "Organised")
    files = list(inventory.get("loose_files") or [])
    skipped = []
    allowed_parents = {root.lower()}
    if include_subfolder:
        folder = next(
            (f for f in inventory.get("folders") or []
             if str(f.get("name", "")).lower()
             == include_subfolder.lower()), None)
        if folder is None:
            skipped.append({"name": include_subfolder,
                            "reason": "subfolder not in inventory"})
        elif drive_folder_reason(folder):
            skipped.append({"name": include_subfolder,
                            "reason": drive_folder_reason(folder)})
        else:
            allowed_parents.add(
                _join(root, include_subfolder).lower())
            files.extend(
                (inventory.get("subfolder_files") or {})
                .get(include_subfolder) or [])
    moves = []
    used = _existing_destinations(inventory)
    for f in files:
        source = str(f.get("path", ""))
        name = PureWindowsPath(source).name if source else \
            str(f.get("name", ""))
        if not source:
            continue
        skip_reason = organiser_skip_reason(name)
        if skip_reason:
            skipped.append({"name": name, "reason": skip_reason})
            continue
        parent = str(PureWindowsPath(source).parent).lower()
        if parent not in allowed_parents:
            skipped.append({
                "name": name,
                "reason": "not a loose root file; subfolders are "
                          "never planned"})
            continue
        segments = [seg.lower() for seg in
                    PureWindowsPath(source).parts[:-1]]
        if any(seg in _DRIVE_MANAGED_NAMES for seg in segments):
            skipped.append({"name": name,
                            "reason": "inside system/app/game folder; "
                                      "refused"})
            continue
        category = sanitise_category(
            document_category(source, categories)
            if categories else
            f.get("category") or document_category(source))
        year = today.year
        if f.get("last_write_time"):
            try:
                year = date.fromisoformat(
                    str(f["last_write_time"])[:10]).year
            except ValueError:
                pass
        elif f.get("age_days") is not None:
            year = (today - timedelta(
                days=int(_num(f.get("age_days"))))).year
        dest = _join(organised, category, str(year), name)
        if dest.lower() in used or _dest_exists(dest):
            stem = PureWindowsPath(dest).stem
            suffix = PureWindowsPath(dest).suffix
            dest_parent = str(PureWindowsPath(dest).parent)
            dest = None
            for i in range(1, 10000):
                candidate = _join(dest_parent, f"{stem}-{i}{suffix}")
                if candidate.lower() not in used and \
                        not _dest_exists(candidate):
                    dest = candidate
                    break
            if dest is None:
                skipped.append({
                    "name": name,
                    "reason": "no free destination name; skipped "
                              "rather than overwrite"})
                continue
        used.add(dest.lower())
        moves.append({
            "action": "move", "from": source, "to": dest,
            "size_mb": f.get("size_mb"),
            "reason": f"loose file in drive root; filed under "
                      f"{category}/{year}",
        })
    return {"plan": moves, "skipped": skipped, "count": len(moves),
            "root": root, "organised_root": organised}


def format_drive_report(analysis: dict, plan: dict | None = None) -> str:
    lines = [
        "Drive organisation (dry-run -- nothing moved)",
        f"Root: {analysis.get('root')}",
        f"Loose root files: {analysis.get('loose_files')} "
        f"({analysis.get('loose_mb')} MB)",
        "",
        "Loose files by category:",
    ]
    for cat, bucket in (analysis.get("by_category") or {}).items():
        lines.append(f"  {cat}: {bucket['files']} files, "
                     f"{bucket['size_mb']} MB")
    lines += ["", "Top-level folders (left alone):"]
    for folder in analysis.get("folders") or []:
        note = (f" [skipped: {folder['skip_reason']}]"
                if folder.get("app_managed") else "")
        lines.append(f"  {folder['name']}: {folder['files']} files, "
                     f"{folder['size_mb']} MB{note}")
    if plan is not None:
        lines += ["", f"Plan: {plan.get('count')} move(s) into "
                      "Organised/<Category>/<Year>/"]
        for move in plan.get("plan") or []:
            lines.append(f"  {move['from']} -> {move['to']} "
                         f"({move.get('size_mb')} MB)")
        for skip in plan.get("skipped") or []:
            lines.append(f"  skipped {skip['name']}: {skip['reason']}")
    lines += ["", str(analysis.get("privacy_note", ""))]
    return "\n".join(lines)
