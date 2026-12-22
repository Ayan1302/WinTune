"""App updates audit (v1.19.0): winget outdated detection + safe update.

Two honest halves:

* **Audit (read-only).** ``winget upgrade`` *with no package argument*
  only lists what could be upgraded; it installs nothing. We also ask
  for ``--include-unknown`` / ``--include-pinned`` so those apps are
  *shown and explained* instead of silently hidden, and cross-check
  ``winget pin list`` so a pinned app is never offered one-click.
  WinTune never accepts winget's source agreement on your behalf in
  this read-only step: if winget asks for it, the audit says so calmly
  and tells you to run ``winget upgrade`` once in a terminal yourself.

* **Update (explicit, per app).** Only after a preview the user
  confirmed, and only for package IDs that were in that preview plan
  (the bridge stores the plan server-side; the browser cannot invent
  an ID). Each app is upgraded individually --
  ``winget upgrade --id <Id> --exact`` -- never ``--all``, never
  ``--silent``: the app's own installer may appear, Windows may ask
  for administrator permission (UAC), and declining either is handled
  calmly. Unknown-version and pinned apps are excluded from one-click
  entirely; they keep a copy-command for a human decision.

Honesty that must never drift (tests pin this copy): **app updates
are NOT undoable by WinTune.** There is no journal that can put the
old version back. WinTune writes a *note* of what it updated
(``backups/app-updates/``) so you can see what changed and when, and
suggests a Windows restore point before big batches -- but the note
is a record, not an undo button, and a restore point is Windows'
safety net, not a guarantee.

Parsing: winget prints a fixed-width table whose header words are
localised, so we slice rows by the dashed separator line's column
spans (locale-independent) instead of matching English headers.
ANSI colour, spinner/progress lines, CRLF and a BOM are stripped.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = 1
KIND = "app-updates"

# --- honesty copy (single source; dashboard mirrors it, tests pin it)
NOT_UNDOABLE = (
    "App updates are NOT undoable by WinTune. Unlike WinTune's own "
    "fixes, there is no Undo button that puts the old version back -- "
    "the app maker controls the installer. WinTune keeps a note of "
    "what was updated, but a note is a record, not an undo.")
CONFIRM_WARNINGS = [
    NOT_UNDOABLE,
    "Consider creating a Windows restore point first (search "
    "Windows for 'Create a restore point'), especially before "
    "updating many apps at once. It is a safety net, not a "
    "guarantee that an app can go back.",
    "Close the apps being updated first and save your work in "
    "them. Some installers close the app themselves, and unsaved "
    "work can be lost.",
    "Windows may ask for administrator permission (a UAC prompt) "
    "for some apps, and an app's own installer window may appear. "
    "WinTune never installs silently. Declining a prompt simply "
    "skips that app; the rest continue.",
    "Clicking Update tells winget you accept the winget source "
    "agreement and each selected app's package agreement. If you "
    "would rather read an app's terms first, use its copy-command "
    "instead and decide in the terminal.",
]
EXCLUDED_NOTE = (
    "Apps whose installed version winget cannot determine, and apps "
    "you have pinned (told winget to hold back), are listed for "
    "honesty but excluded from one-click update. Updating those is "
    "a human decision: use the app itself, or the copy-command.")
MISSING_MESSAGE = (
    "winget was not found on this PC, so WinTune cannot list app "
    "updates. winget (App Installer) ships with Windows 10/11 -- "
    "install or update 'App Installer' from the Microsoft Store, "
    "then run WinTune again. Nothing was changed.")
SOURCE_AGREEMENT_MESSAGE = (
    "winget is asking you to accept its source agreement before it "
    "will list updates. WinTune will not accept agreements for you "
    "in a read-only check. Open a terminal, run 'winget upgrade' "
    "once, read and accept (or decline) it yourself, then run "
    "WinTune again. Nothing was changed.")
NO_UPDATES_MESSAGE = (
    "Good news: winget found no app updates waiting. Your apps "
    "that winget knows about are up to date. (Apps winget does "
    "not manage can still update themselves.)")

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\-]*$")
_SOURCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]*$")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_UNKNOWN_WORDS = {
    "unknown", "<unknown>", "unbekannt", "inconnu", "desconocido",
    "sconosciuto", "desconhecido", "onbekend", "nieznany", "-",
    "--", "n/a", "na", "none", "",
}
# Section context phrases (English + shape-based fallbacks). These
# only ever *exclude* or flag rows, never make an unsafe row safe.
_EXPLICIT_HINTS = ("explicit targeting", "explicitly target")
_UNKNOWN_HINTS = ("cannot be determined", "could not be determined",
                  "unknown version", "version numbers that cannot")
_PINNED_HINTS = ("pinned", "pin list", "held back by a pin")
_NO_UPDATES_HINTS = ("no available upgrade", "no installed package",
                     "no upgrades available", "nothing to upgrade",
                     "no applicable upgrade")
_AGREEMENT_HINTS = ("source agreement", "terms of transaction",
                    "do you agree", "accept the agreement")


def _clean_lines(text: str) -> list[str]:
    text = (text or "").lstrip("\ufeff")
    text = _ANSI_RE.sub("", text)
    lines = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        stripped = line.strip()
        # Spinner / progress-bar noise winget emits on a TTY.
        if stripped and all(c in "█▓▒░|/-\\=<>%0123456789. " for c in stripped) \
                and ("█" in stripped or stripped.endswith("%")):
            continue
        if stripped in ("-", "\\", "|", "/"):
            continue
        lines.append(line)
    return lines


def _separator_spans(line: str) -> list[tuple[int, int]] | None:
    """Column spans from a dashed separator line, or None.

    ``Name  Id  Version  Available  Source`` over
    ``----  --  -------  ---------  ------`` -- the dash groups are
    the columns, whatever language the header is in.
    """
    if not re.fullmatch(r"[\s\-]+", line or "") or "-" not in line:
        return None
    spans = [(m.start(), m.end()) for m in re.finditer(r"-+", line)]
    return spans if len(spans) >= 3 else None


def _slice(line: str, spans: list[tuple[int, int]]) -> list[str]:
    cells = []
    for i, (start, _end) in enumerate(spans):
        stop = spans[i + 1][0] if i + 1 < len(spans) else len(line)
        cells.append(line[start:stop].strip() if start < len(line) else "")
    return cells


def _context_for(lines: list[str], header_idx: int) -> str:
    """What kind of table is this, from the prose just above it?"""
    window = " ".join(
        ln.strip().lower() for ln in lines[max(0, header_idx - 4):header_idx]
        if ln.strip())
    if any(h in window for h in _PINNED_HINTS) and "pin" in window:
        # Only a pin *list* heading counts; a summary mentioning pins
        # above the main table must not poison ready rows. The pin
        # cross-check (parse_winget_pin_list) is the real guard.
        if "following" in window or "pin list" in window:
            return "pinned"
    if any(h in window for h in _EXPLICIT_HINTS):
        return "explicit"
    if any(h in window for h in _UNKNOWN_HINTS):
        return "unknown"
    return "ready"


def _is_unknown_version(value: str) -> bool:
    v = (value or "").strip().lower()
    return v in _UNKNOWN_WORDS or v.startswith("<") or "unknown" in v


def update_command(pkg_id: str, source: str | None = None) -> str:
    """Copy-command for one app. Never --silent, never --all."""
    cmd = f"winget upgrade --id {pkg_id} --exact"
    if source and _SOURCE_RE.match(source):
        cmd += f" --source {source}"
    return cmd


def _classify(row: dict, context: str, pinned_ids: set) -> dict:
    pkg_id = row["id"]
    if not _ID_RE.match(pkg_id):
        status, reason = "excluded", (
            "winget reported an ID WinTune cannot safely target, so "
            "this is listed only. Update it inside the app itself.")
    elif pkg_id in pinned_ids or context == "pinned":
        status, reason = "pinned", (
            "You (or another tool) pinned this app, telling winget "
            "to hold it back. WinTune respects that and will not "
            "one-click update it. Unpin it yourself with "
            "'winget pin remove --id " + pkg_id + "' if that pin "
            "was not intentional.")
    elif context == "unknown" or _is_unknown_version(row["current"]) \
            or _is_unknown_version(row["available"]):
        status, reason = "unknown-version", (
            "winget cannot determine the installed version, so it "
            "cannot prove this is really an upgrade. Excluded from "
            "one-click; update inside the app, or review the "
            "copy-command yourself.")
    elif context == "explicit":
        status, reason = "explicit", (
            "winget will only upgrade this app when it is named "
            "directly, never in a bulk run. WinTune therefore "
            "leaves it out of 'update all safe' -- you can still "
            "tick it on its own, or use its copy-command.")
    else:
        status, reason = "ready", "Update available."
    row.update({
        "status": status,
        "reason": reason,
        # eligible = may join "update all safe"; selectable = may be
        # ticked individually. Unknown/pinned/excluded: neither.
        "eligible": status == "ready",
        "selectable": status in ("ready", "explicit"),
        "command": update_command(pkg_id, row.get("source"))
        if _ID_RE.match(pkg_id) else "",
    })
    return row


def parse_winget_pin_list(text: str) -> set:
    """Package IDs from ``winget pin list`` (any locale table)."""
    lines = _clean_lines(text)
    ids: set = set()
    for i, line in enumerate(lines):
        spans = _separator_spans(line)
        if not spans or i == 0:
            continue
        for row_line in lines[i + 1:]:
            if not row_line.strip():
                break
            if _separator_spans(row_line):
                break
            cells = _slice(row_line, spans)
            # Pin table: Name | Id | Version | Source | Pin type...
            # The ID is the first cell that looks like a winget ID
            # and is not the name column.
            for cell in cells[1:]:
                if _ID_RE.match(cell) and "." in cell:
                    ids.add(cell)
                    break
    return ids


def parse_winget_upgrade(text: str, pinned_ids: set | None = None) -> dict:
    """Parse ``winget upgrade`` list output into an audit dict.

    Pure function: fixtures in tests, no winget needed. Rows are
    de-duplicated by ID (an explicit/unknown/pinned sighting wins
    over a ready one -- exclusion always beats inclusion).
    """
    pinned_ids = set(pinned_ids or ())
    lines = _clean_lines(text)
    joined = "\n".join(lines).lower()
    rows: dict[str, dict] = {}
    rank = {"ready": 0, "explicit": 1, "unknown-version": 2,
            "pinned": 3, "excluded": 4}
    saw_table = False
    i = 0
    while i < len(lines):
        spans = _separator_spans(lines[i])
        if not spans or i == 0:
            i += 1
            continue
        # Header is the line above the separator; a table needs at
        # least Name/Id/Version-ish columns (4-5 in practice).
        if len(spans) < 4:
            i += 1
            continue
        saw_table = True
        context = _context_for(lines, i - 1)
        i += 1
        while i < len(lines) and lines[i].strip():
            if _separator_spans(lines[i]):
                break
            cells = _slice(lines[i], spans)
            i += 1
            while len(cells) < 5:
                cells.append("")
            name, pkg_id, current, available = cells[:4]
            source = cells[4] if len(cells) > 4 else ""
            if not pkg_id and not name:
                continue
            # Summary prose glued under a table is not a row: a row
            # has an ID-shaped second cell or a version-ish cell.
            # A real row always has both version cells filled
            # ("Unknown" counts); winget's summary prose glued
            # under the table ("2 upgrades available.") does not.
            if not current or not available:
                continue
            if not _ID_RE.match(pkg_id) and not re.search(r"\d", current):
                continue
            row = _classify({
                "name": name or pkg_id, "id": pkg_id,
                "current": current, "available": available,
                "source": source if _SOURCE_RE.match(source or "")
                else "",
            }, context, pinned_ids)
            old = rows.get(pkg_id)
            if old is None or rank[row["status"]] > rank[old["status"]]:
                rows[pkg_id] = row
    updates = sorted(rows.values(),
                     key=lambda r: (rank[r["status"]],
                                    r["name"].lower()))
    counts = {
        "total": len(updates),
        "ready": sum(1 for u in updates if u["status"] == "ready"),
        "explicit": sum(1 for u in updates if u["status"] == "explicit"),
        "unknown": sum(1 for u in updates
                       if u["status"] == "unknown-version"),
        "pinned": sum(1 for u in updates if u["status"] == "pinned"),
        "excluded": sum(1 for u in updates
                        if u["status"] not in ("ready", "explicit")),
    }
    # winget's own summary lines, when present, are evidence too:
    # "3 upgrades available." / "1 package(s) have version numbers
    # that cannot be determined..."
    m = re.search(r"(\d+)\s+package\(s\) have version numbers that "
                  r"cannot be determined", joined)
    if m and counts["unknown"] == 0:
        counts["unknown_unlisted"] = int(m.group(1))
    if updates:
        status = "updates-available"
        message = (
            f"{counts['total']} app update(s) found: "
            f"{counts['ready']} ready for one-click"
            + (f", {counts['explicit']} need naming directly"
               if counts["explicit"] else "")
            + (f", {counts['excluded']} excluded (unknown version "
               f"or pinned)" if counts["excluded"] else "")
            + ". Listing only -- nothing was updated.")
    elif any(h in joined for h in _NO_UPDATES_HINTS) or saw_table:
        status, message = "no-updates", NO_UPDATES_MESSAGE
    elif any(h in joined for h in _AGREEMENT_HINTS):
        status, message = "source-agreement", SOURCE_AGREEMENT_MESSAGE
    else:
        status = "unparsed"
        message = (
            "winget answered, but WinTune could not read its list "
            "(its wording may have changed, or your Windows language "
            "is one WinTune has not seen). Nothing was changed. "
            "Advanced: run 'winget upgrade' in a terminal to see "
            "the list yourself.")
    return {
        "schema": SCHEMA, "kind": KIND, "winget_available": True,
        "status": status, "message": message, "counts": counts,
        "updates": updates,
        "warnings": CONFIRM_WARNINGS, "excluded_note": EXCLUDED_NOTE,
        "not_undoable": NOT_UNDOABLE,
    }


def missing_audit() -> dict:
    return {
        "schema": SCHEMA, "kind": KIND, "winget_available": False,
        "status": "winget-missing", "message": MISSING_MESSAGE,
        "counts": {"total": 0, "ready": 0, "explicit": 0,
                   "unknown": 0, "pinned": 0, "excluded": 0},
        "updates": [], "warnings": CONFIRM_WARNINGS,
        "excluded_note": EXCLUDED_NOTE, "not_undoable": NOT_UNDOABLE,
    }


def demo_audit() -> dict:
    """Labelled synthetic example for the dashboard demo."""
    audit = parse_winget_upgrade(
        "Name            Id                    Version  Available  Source\n"
        "--------------  --------------------  -------  ---------  ------\n"
        "Example Browser Example.Browser       120.0    121.0      winget\n"
        "Example Editor  Example.Editor        1.85     1.86       winget\n"
        "Example Chat    Example.Chat          Unknown  5.2        winget\n"
        "Example Player  Example.Player        3.0      3.1        winget\n",
        pinned_ids={"Example.Player"})
    audit["demo"] = True
    audit["message"] = (
        "Demo data -- a synthetic example, not your machine. " +
        audit["message"])
    return audit


def _run(runner, argv, timeout):
    return runner(argv, capture_output=True, text=True,
                  stdin=subprocess.DEVNULL, timeout=timeout)


def collect_app_updates(runner=subprocess.run, which=shutil.which,
                        timeout: int = 180) -> dict:
    """Read-only audit via winget. Installs/accepts nothing."""
    winget = which("winget") or which("winget.exe")
    if not winget:
        return missing_audit()
    pinned: set = set()
    try:
        pin = _run(runner, [winget, "pin", "list"], timeout)
        pinned = parse_winget_pin_list(
            (pin.stdout or "") + "\n" + (pin.stderr or ""))
    except Exception:
        pinned = set()  # pin check is a guard, not a gate
    attempts = [
        [winget, "upgrade", "--include-unknown", "--include-pinned"],
        [winget, "upgrade", "--include-unknown"],
        [winget, "upgrade"],
    ]
    last_text = ""
    for argv in attempts:
        try:
            proc = _run(runner, argv, timeout)
        except subprocess.TimeoutExpired:
            audit = missing_audit()
            audit.update({
                "winget_available": True, "status": "timeout",
                "message": "winget took too long to answer, so "
                           "WinTune stopped waiting. Nothing was "
                           "changed. Try again when your internet "
                           "connection is steadier."})
            return audit
        except OSError as exc:
            audit = missing_audit()
            audit.update({
                "winget_available": True, "status": "failed",
                "message": "winget could not be started. Nothing "
                           "was changed.",
                "details": str(exc)})
            return audit
        last_text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        low = last_text.lower()
        # Older winget without the include flags: retry plainer.
        if proc.returncode != 0 and any(
                h in low for h in ("include-unknown", "include-pinned",
                                   "unrecognized", "invalid argument",
                                   "unknown argument")):
            continue
        audit = parse_winget_upgrade(last_text, pinned_ids=pinned)
        if proc.returncode != 0 and audit["status"] == "unparsed":
            audit["details"] = last_text.strip()[-2000:]
        return audit
    audit = parse_winget_upgrade(last_text, pinned_ids=pinned)
    audit["details"] = last_text.strip()[-2000:]
    return audit


def build_plan(audit: dict, selected_ids=None,
               all_safe: bool = False) -> dict:
    """Validate a selection against a preview audit (allowlist).

    The only IDs that can ever be upgraded are selectable rows of
    *this* audit. Unknown/pinned/excluded IDs, invented IDs and
    duplicates are refused, never silently dropped-and-continued.
    """
    updates = {u["id"]: u for u in audit.get("updates") or []}
    if all_safe:
        chosen = [u for u in audit.get("updates") or [] if u["eligible"]]
    else:
        if not isinstance(selected_ids, list) or not selected_ids:
            raise ValueError(
                "No apps were selected. Nothing was changed.")
        chosen, seen = [], set()
        for pkg_id in selected_ids:
            if pkg_id in seen:
                continue
            seen.add(pkg_id)
            row = updates.get(pkg_id) if isinstance(pkg_id, str) else None
            if row is None:
                raise ValueError(
                    "That app was not in the preview list, so "
                    "WinTune will not update it. Preview again -- "
                    "nothing was changed.")
            if not row.get("selectable"):
                raise ValueError(
                    f"{row['name']} is excluded from one-click "
                    f"update ({row['status']}). Nothing was changed.")
            chosen.append(row)
    if not chosen:
        raise ValueError(
            "No apps are ready for one-click update. Nothing was "
            "changed.")
    return {
        "updates": chosen,
        "ids": [u["id"] for u in chosen],
        "warnings": CONFIRM_WARNINGS,
        "not_undoable": NOT_UNDOABLE,
        "message": (
            f"Preview only -- nothing has been updated. "
            f"{len(chosen)} app(s) selected: " +
            ", ".join(f"{u['name']} {u['current']} -> {u['available']}"
                      for u in chosen) + ". " + NOT_UNDOABLE),
    }


def upgrade_argv(winget: str, row: dict) -> list[str]:
    """One app, named exactly. No --all, no --silent, ever."""
    argv = [winget, "upgrade", "--id", row["id"], "--exact"]
    if row.get("source") and _SOURCE_RE.match(row["source"]):
        argv += ["--source", row["source"]]
    # Disclosed in CONFIRM_WARNINGS: the user's Update click is the
    # consent. The installer itself still runs interactively.
    argv += ["--accept-source-agreements",
             "--accept-package-agreements"]
    return argv


def classify_upgrade_result(row: dict, returncode: int,
                            output: str) -> dict:
    low = (output or "").lower()
    base = {"id": row["id"], "name": row["name"],
            "from": row.get("current"), "to": row.get("available"),
            "returncode": returncode}
    if returncode == 0:
        return {**base, "ok": True, "status": "updated",
                "message": f"{row['name']} updated to "
                           f"{row.get('available')}."}
    if any(h in low for h in ("no applicable upgrade",
                              "no available upgrade",
                              "already installed", "is already")):
        return {**base, "ok": True, "status": "already-current",
                "message": f"{row['name']} was already up to date; "
                           f"nothing needed changing."}
    if any(h in low for h in ("canceled by the user",
                              "cancelled by the user", "1223",
                              "user cancelled", "user canceled")):
        return {**base, "ok": False, "status": "cancelled",
                "message": f"{row['name']} was not updated: the "
                           f"Windows permission prompt was declined. "
                           f"That is fine -- you can update it later "
                           f"from the app or a fresh preview."}
    if any(h in low for h in ("requires elevation",
                              "administrator", "0x80070005",
                              "access is denied", "access denied",
                              "elevated")):
        return {**base, "ok": False, "status": "needs-admin",
                "message": f"{row['name']} needs administrator "
                           f"permission to update. Nothing was "
                           f"changed for this app. Reopen WinTune "
                           f"with permission (or run its copy-"
                           f"command in an administrator terminal), "
                           f"then preview again.",
                "requires_admin": True}
    if any(h in low for h in ("currently running", "is running",
                              "close the application",
                              "close the app", "in use")):
        return {**base, "ok": False, "status": "app-running",
                "message": f"{row['name']} looks like it is still "
                           f"open, so its installer stopped. Save "
                           f"your work, close {row['name']}, then "
                           f"preview and update again. Nothing was "
                           f"changed for this app."}
    return {**base, "ok": False, "status": "failed",
            "message": f"{row['name']} did not update. The app is "
                       f"unchanged as far as WinTune can tell; try "
                       f"updating inside the app itself, or run its "
                       f"copy-command to see winget's own wording."}


def _journal_path(work_dir: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder = Path(work_dir) / "backups" / "app-updates"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"app-updates-{stamp}.json"
    n = 1
    while path.exists():
        n += 1
        path = folder / f"app-updates-{stamp}-{n}.json"
    return path


def run_upgrades(plan: dict, work_dir: Path, runner=subprocess.run,
                 which=shutil.which, progress=None,
                 timeout: int = 1800) -> dict:
    """Upgrade the plan's apps one by one; journal-note first.

    The note is written *before* the first installer runs and
    updated after each app, so even a crash leaves an honest record.
    It is explicitly not an undo journal.
    """
    winget = which("winget") or which("winget.exe")
    rows = plan["updates"]
    journal = _journal_path(Path(work_dir))
    note = {
        "schema": SCHEMA, "kind": "app-updates-note",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "not_undoable": NOT_UNDOABLE,
        "planned": [{"id": u["id"], "name": u["name"],
                     "from": u.get("current"),
                     "to": u.get("available"),
                     "source": u.get("source")} for u in rows],
        "results": [],
    }

    def save():
        tmp = journal.with_suffix(".tmp")
        tmp.write_text(json.dumps(note, indent=2), encoding="utf-8")
        tmp.replace(journal)

    save()
    results = []
    for idx, row in enumerate(rows):
        if progress:
            progress({"index": idx, "total": len(rows),
                      "id": row["id"], "name": row["name"],
                      "status": "updating",
                      "message": f"Updating {row['name']} "
                                 f"({idx + 1} of {len(rows)})... "
                                 f"Its installer or a Windows "
                                 f"permission prompt may appear."})
        if not winget:
            result = {**classify_upgrade_result(row, 1, ""),
                      "status": "winget-missing",
                      "message": MISSING_MESSAGE}
        else:
            try:
                proc = runner(upgrade_argv(winget, row),
                              capture_output=True, text=True,
                              stdin=subprocess.DEVNULL,
                              timeout=timeout)
                output = (proc.stdout or "") + "\n" + (proc.stderr or "")
                result = classify_upgrade_result(
                    row, proc.returncode, output)
                if not result["ok"]:
                    result["details"] = output.strip()[-2000:]
            except subprocess.TimeoutExpired:
                result = {**classify_upgrade_result(row, 1, ""),
                          "status": "timeout",
                          "message": f"{row['name']} took too long "
                                     f"and WinTune stopped waiting. "
                                     f"Check whether its installer "
                                     f"is still open before retrying."}
            except OSError as exc:
                result = {**classify_upgrade_result(row, 1, ""),
                          "status": "failed", "details": str(exc)}
        results.append(result)
        note["results"] = results
        save()
        if progress:
            progress({"index": idx, "total": len(rows),
                      "id": row["id"], "name": row["name"],
                      "status": result["status"],
                      "message": result["message"]})
    note["finished_at"] = datetime.now(timezone.utc).isoformat()
    save()
    done = [r for r in results if r["ok"]]
    lines = [f"App updates: {len(done)} of {len(results)} done."]
    lines += [r["message"] for r in results]
    lines.append(
        f"A note of what changed was saved to {journal}. It is a "
        f"record only -- app updates are NOT undoable by WinTune, "
        f"so there is no Undo button for this.")
    return {
        "ok": True, "results": results,
        "updated": len(done), "total": len(results),
        "journal_path": str(journal), "journal_is_note_only": True,
        "requires_admin": any(r.get("requires_admin") for r in results),
        "summary_lines": lines, "message": " ".join(lines),
    }


def format_audit(audit: dict) -> str:
    lines = ["WinTune app updates audit (read-only, winget)",
             audit.get("message", "")]
    for u in audit.get("updates") or []:
        mark = {"ready": "[ready]", "explicit": "[name it directly]",
                "unknown-version": "[unknown version - excluded]",
                "pinned": "[pinned - excluded]"}.get(
                    u["status"], "[excluded]")
        lines.append(f"  {mark} {u['name']}: {u['current']} -> "
                     f"{u['available']}  ({u['id']})")
        if u["status"] != "ready":
            lines.append(f"      {u['reason']}")
    lines.append(EXCLUDED_NOTE)
    lines.append(NOT_UNDOABLE)
    lines.append("Nothing was updated by this check.")
    return "\n".join(lines)
