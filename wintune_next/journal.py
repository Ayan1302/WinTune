"""Journal-first apply primitives: the safety core of WinTune.

IDEAS.md critique #1/#3: the original apply wrote its backup *after*
making changes, and undo never verified. This module is the contract
every mutating path (declarative apply, Game Mode, maintenance, network)
is supposed to go through instead:

1. **Measure first** -- the prior state of every touched key is read
   before anything changes (never trusted from the caller).
2. **Journal first** -- intended change + prior state + explicit undo
   action are written to disk (atomically, fsynced) *before* the first
   mutation, and re-persisted after every entry lands.
3. **Verified apply** -- after each mutation the post-state is read back
   and compared with the intent; a mismatch rolls everything back.
4. **Verified undo** -- undo restores the journal's before-state in
   reverse order and verifies each key actually matches afterwards.
5. **Crash recovery** -- a journal left in ``applying``/``undoing`` (the
   process died mid-flight) is detectable and can be rolled back from
   the journal alone. Corrupt journals are reported, never guessed at.
6. **Dry-run by default** at the call sites; here ``dry_run=True``
   returns the exact plan/journal and touches neither state nor disk.
7. **Protected paths are refused** before any mutation -- Defender,
   firewall, Windows Update, service start modes and placebo registry
   hacks cannot be expressed as journal changes at all.

The engine is storage-agnostic: by default it mutates a nested dict
(dotted paths, like ``declarative.py``), but callers can inject
``setter(path, value, exists)`` / ``getter(path) -> (exists, value)``
(or a bare value, treated as existing) to drive real Windows state
from PowerShell-mirrored logic. ``lib/Journal.ps1`` is the Windows
mirror of this file; the journal JSON schema (v1) is shared, and the
``path/kind/before/after/landed`` fields stay compatible with the
journals ``lib/Declarative.ps1`` already writes.

Stdlib only.
"""
from __future__ import annotations

import copy
import fnmatch
import json
import os
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

from .declarative import PROTECTED_PATHS, _is_protected, strict_equal

SCHEMA_VERSION = 1

# Journal lifecycle. Terminal states need no recovery; anything else
# found on disk means a previous run did not finish cleanly.
JOURNAL_STATUSES = (
    "planned", "applying", "applied", "rolled-back",
    "undoing", "undone", "undo-failed",
)
TERMINAL_STATUSES = frozenset({"applied", "rolled-back", "undone"})
INCOMPLETE_STATUSES = frozenset(
    {"planned", "applying", "undoing", "undo-failed"})

# Entry lifecycle. Transitions are validated so a bug cannot quietly
# mark something verified that never landed, or undone twice, etc.
ENTRY_STATES = (
    "pending", "landed", "verified", "skipped-noop",
    "refused-protected", "failed", "undone",
)
_ENTRY_TRANSITIONS = {
    "pending": {"landed", "skipped-noop", "refused-protected", "failed"},
    "landed": {"verified", "failed", "undone"},
    "verified": {"undone", "failed"},
    "skipped-noop": set(),
    "refused-protected": set(),
    "failed": {"undone"},
    "undone": set(),
}


class JournalError(Exception):
    """Base class for journal refusals and failures."""


class ProtectedPathError(JournalError):
    """A change targeted a protected path; refused before mutation."""


class VerificationError(JournalError):
    """Post-state did not match intent (apply or undo)."""


class CorruptJournalError(JournalError):
    """A journal file could not be parsed/validated; never guess."""


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------

def is_protected_path(path: str) -> bool:
    """True if *path* matches a WinTune safety-line pattern.

    Uses the declarative normaliser so separator spellings
    (windows_update, fire-wall, start_mode) cannot bypass it.
    """
    return _is_protected(str(path))


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def make_entry(path, before, after, before_exists=True, kind=None) -> dict:
    """Build one journal entry (pure).

    ``kind`` is derived when omitted: create (did not exist),
    delete (``after_exists=False``), else update. The explicit ``undo`` action is what undo and
    crash recovery execute; it is recorded up front, not reconstructed
    later from memory.
    """
    if kind is None:
        kind = "update" if before_exists else "create"
    return {
        "path": path,
        "kind": kind,
        "before": copy.deepcopy(before) if before_exists else None,
        "before_exists": bool(before_exists),
        "after": copy.deepcopy(after),
        "after_exists": True,
        "undo": {
            "path": path,
            "value": copy.deepcopy(before) if before_exists else None,
            "exists": bool(before_exists),
        },
        "state": "pending",
        "landed": False,
        "verified": False,
        "error": None,
    }


def validate_changes(changes) -> list[str]:
    """Return problems with a change list ([] = safe to journal).

    Changes are dicts with at least ``path`` and ``after``. Protected
    paths, empty paths and duplicate paths (ambiguous undo order) are
    all refused here, before any state is read or written.
    """
    problems: list[str] = []
    seen: set[str] = set()
    for i, change in enumerate(changes):
        if not isinstance(change, dict) or not change.get("path"):
            problems.append(f"change[{i}]: missing 'path'")
            continue
        path = change["path"]
        if not isinstance(path, str) or path != path.strip() or \
                any(not part.strip() for part in path.split(".")):
            problems.append(
                f"change[{i}]: path {path!r} is not a clean "
                "dotted path")
            continue
        if is_protected_path(path):
            problems.append(
                f"{path}: protected by WinTune safety rules; refused")
        if path.lower() in seen:
            problems.append(
                f"{path}: duplicate change path; undo order ambiguous")
        seen.add(path.lower())
        if change.get("kind") not in (None, "create", "update",
                                      "delete"):
            problems.append(
                f"{path}: unknown change kind "
                f"{change.get('kind')!r}")
        for flag in ("before_exists", "after_exists"):
            if flag in change and not isinstance(change[flag], bool):
                problems.append(f"{path}: {flag} must be true/false")
        if "after" not in change and change.get("after_exists", True):
            problems.append(f"{path}: missing 'after' value")
    return problems


def new_journal(changes, kind="apply", journal_id=None) -> dict:
    """Build a journal dict from intended changes (pure, no I/O).

    Raises ProtectedPathError/JournalError on any validation problem:
    an invalid journal must never reach disk looking authoritative.
    Prior state in the entries is whatever the caller supplied; the
    apply path overwrites it with freshly-read state before writing.
    """
    changes = list(changes)
    problems = validate_changes(changes)
    if problems:
        protected = [p for p in problems if "protected" in p]
        exc = ProtectedPathError if protected else JournalError
        raise exc("; ".join(problems))
    entries = []
    for change in changes:
        entry = make_entry(
            change["path"], change.get("before"), change.get("after"),
            before_exists=change.get("before_exists", True),
            kind=change.get("kind"))
        if change.get("after_exists", True) is False:
            entry["after"] = None
            entry["after_exists"] = False
            if entry["kind"] == "update":
                entry["kind"] = "delete"
        entries.append(entry)
    stamp = _now()
    return {
        "schema": SCHEMA_VERSION,
        "id": journal_id or uuid.uuid4().hex[:12],
        "kind": kind,
        "status": "planned",
        "created": stamp,
        "updated": stamp,
        "entries": entries,
    }


def set_entry_state(journal: dict, index: int, state: str,
                    error: str | None = None) -> dict:
    """Transition one entry, validating the lifecycle (pure-ish)."""
    entry = journal["entries"][index]
    current = entry.get("state", "pending")
    if state not in ENTRY_STATES or current not in ENTRY_STATES:
        raise JournalError(
            f"entry {entry.get('path')!r}: unknown state "
            f"{current!r} -> {state!r}")
    if state != current and state not in _ENTRY_TRANSITIONS.get(current, set()):
        raise JournalError(
            f"entry {entry.get('path')!r}: illegal transition "
            f"{current} -> {state}")
    entry["state"] = state
    entry["landed"] = state in ("landed", "verified")
    entry["verified"] = state == "verified"
    if error is not None:
        entry["error"] = error
    journal["updated"] = _now()
    return entry


def incomplete_entries(journal: dict) -> list[dict]:
    """Entries that landed but were never resolved by undo/rollback."""
    return [e for e in journal.get("entries", [])
            if e.get("state") in ("landed", "verified")
            or (e.get("landed") and e.get("state") not in ("undone",))]


def is_incomplete(journal: dict) -> bool:
    """True if this journal needs crash recovery attention."""
    if journal.get("status") in INCOMPLETE_STATUSES:
        return True
    # Belt and braces: a terminal-looking status with landed entries
    # that were never undone is fine for "applied", but "rolled-back"
    # or "undone" with landed entries means the rollback itself died.
    if journal.get("status") in ("rolled-back", "undone"):
        return bool(incomplete_entries(journal))
    return False


def journal_summary(journal: dict) -> dict:
    counts: dict[str, int] = {}
    for entry in journal.get("entries", []):
        state = entry.get("state", "pending")
        counts[state] = counts.get(state, 0) + 1
    return {
        "id": journal.get("id"),
        "kind": journal.get("kind"),
        "status": journal.get("status"),
        "entries": len(journal.get("entries", [])),
        "by_state": counts,
        "incomplete": is_incomplete(journal),
    }


# --------------------------------------------------------------------------
# Journal file I/O (atomic: temp file + fsync + replace)
# --------------------------------------------------------------------------

def new_journal_path(directory, kind="apply") -> Path:
    """Unique journal filename (millisecond + random suffix).

    The one-second-resolution backup names in the original apply could
    overwrite each other; these cannot collide in practice.
    """
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    return Path(directory) / f"journal-{kind}-{stamp}-{uuid.uuid4().hex[:8]}.json"


def write_journal(journal: dict, path) -> Path:
    """Persist *journal* atomically. The journal-first guarantee is
    only real if a crash cannot leave a torn half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    journal["updated"] = _now()
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(journal, handle, indent=2, sort_keys=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
        # Fsync the directory too: without it a crash can lose
        # the rename itself even though the file was fsynced.
        try:
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass  # Windows cannot fsync directories this way
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def read_journal(path) -> dict:
    """Load and validate a journal file; raise CorruptJournalError
    rather than guessing at damaged recovery data."""
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8-sig")
        journal = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise CorruptJournalError(f"{path}: unreadable journal ({exc})") from exc
    if not isinstance(journal, dict) or not isinstance(
            journal.get("entries"), list):
        raise CorruptJournalError(f"{path}: journal has no entries list")
    if journal.get("status") not in JOURNAL_STATUSES:
        raise CorruptJournalError(
            f"{path}: unknown journal status {journal.get('status')!r}")
    if journal.get("schema", SCHEMA_VERSION) != SCHEMA_VERSION:
        raise CorruptJournalError(
            f"{path}: unsupported journal schema "
            f"{journal.get('schema')!r}")
    seen_paths: set[str] = set()
    for i, entry in enumerate(journal["entries"]):
        if not isinstance(entry, dict) or not entry.get("path") \
                or not isinstance(entry.get("path"), str):
            raise CorruptJournalError(f"{path}: entry[{i}] has no path")
        if entry["path"].lower() in seen_paths:
            raise CorruptJournalError(
                f"{path}: duplicate entry path {entry['path']!r}")
        seen_paths.add(entry["path"].lower())
        if is_protected_path(entry["path"]):
            raise CorruptJournalError(
                f"{path}: entry[{i}] targets protected path "
                f"{entry['path']!r}; refusing to act on it")
        if entry.get("kind") not in (None, "create", "update",
                                     "delete"):
            raise CorruptJournalError(
                f"{path}: entry[{i}] unknown kind "
                f"{entry.get('kind')!r}")
        for flag in ("before_exists", "after_exists", "landed",
                     "verified"):
            if flag in entry and not isinstance(entry[flag], bool):
                raise CorruptJournalError(
                    f"{path}: entry[{i}] {flag} must be true/false")
        if "state" in entry and entry["state"] not in ENTRY_STATES:
            raise CorruptJournalError(
                f"{path}: entry[{i}] unknown state "
                f"{entry['state']!r}")
        undo = entry.get("undo")
        if undo is not None and (
                not isinstance(undo, dict)
                or undo.get("path") != entry["path"]
                or not isinstance(undo.get("exists"), bool)):
            raise CorruptJournalError(
                f"{path}: entry[{i}] undo action does not match "
                "its path")
        # Normalise journals written by older/other WinTune code
        # (Declarative.ps1: path/kind/before/after/landed only).
        entry.setdefault("before_exists", entry.get("kind") != "create")
        entry.setdefault("after_exists", True)
        entry.setdefault("undo", {
            "path": entry["path"], "value": entry.get("before"),
            "exists": entry["before_exists"]})
        entry.setdefault("state",
                         "landed" if entry.get("landed") else "pending")
        entry.setdefault("verified", False)
        entry.setdefault("error", None)
        # State/flag consistency: a journal claiming verified
        # without landed (or landed in a terminal-skip state) is
        # corrupt, not something recovery should guess at.
        state = entry["state"]
        if entry["verified"] and state != "verified":
            raise CorruptJournalError(
                f"{path}: entry[{i}] verified flag contradicts "
                f"state {state!r}")
        if state in ("skipped-noop", "refused-protected",
                     "pending", "undone") and entry.get("landed"):
            raise CorruptJournalError(
                f"{path}: entry[{i}] landed flag contradicts "
                f"state {state!r}")
        if state in ("landed", "verified") and \
                not entry.get("landed"):
            # Older journals may omit landed; state is authority.
            entry["landed"] = True
        if state == "verified":
            entry["verified"] = True
    journal.setdefault("schema", SCHEMA_VERSION)
    journal.setdefault("kind", "apply")
    return journal


def find_incomplete_journals(directory) -> list[dict]:
    """Scan a journal directory for runs that did not finish cleanly.

    Returns [{path, journal|None, error|None, summary|None}]. Corrupt
    files are reported with their error, never silently skipped --
    a torn journal is exactly what recovery needs to know about.
    """
    directory = Path(directory)
    found = []
    if not directory.is_dir():
        return found
    for path in sorted(directory.glob("*.json")):
        try:
            journal = read_journal(path)
        except CorruptJournalError as exc:
            found.append({"path": str(path), "journal": None,
                          "error": str(exc), "summary": None})
            continue
        if is_incomplete(journal):
            found.append({"path": str(path), "journal": journal,
                          "error": None,
                          "summary": journal_summary(journal)})
    return found


# --------------------------------------------------------------------------
# Dict-state access (default getter/setter) + callback normalisation
# --------------------------------------------------------------------------

def _dict_get(state: dict, path: str):
    node = state
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return (False, None)
        node = node[part]
    return (True, copy.deepcopy(node))


def _dict_set(state: dict, path: str, value, exists: bool) -> None:
    parts = path.split(".")
    node = state
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            node[part] = nxt
        node = nxt
    if exists:
        node[parts[-1]] = copy.deepcopy(value)
    else:
        node.pop(parts[-1], None)


def _normalise_getter(getter, state):
    if getter is None:
        return lambda path: _dict_get(state, path)

    def _get(path):
        result = getter(path)
        if isinstance(result, tuple) and len(result) == 2:
            return (bool(result[0]), copy.deepcopy(result[1]))
        return (True, copy.deepcopy(result))
    return _get


def _normalise_setter(setter, state):
    if setter is None:
        return lambda path, value, exists: _dict_set(state, path, value, exists)
    return setter


def _matches(get, path, value, exists) -> bool:
    have_exists, have = get(path)
    if have_exists != bool(exists):
        return False
    return (not exists) or strict_equal(have, value)


def verify_entries(journal: dict, getter=None, state=None,
                   expect="after") -> list[str]:
    """Check live state against the journal's after- (or before-)
    state for entries that landed. [] means verified."""
    get = _normalise_getter(getter, state if state is not None else {})
    problems = []
    for entry in journal.get("entries", []):
        if entry.get("state") in ("skipped-noop", "refused-protected"):
            continue
        if expect == "after" and not entry.get("landed"):
            continue
        if expect == "after":
            want, want_exists = entry.get("after"), entry.get("after_exists", True)
        else:
            want = entry.get("before")
            want_exists = entry.get("before_exists", True)
        if not _matches(get, entry["path"], want, want_exists):
            have_exists, have = get(entry["path"])
            problems.append(
                f"{entry['path']}: is {have!r} (exists={have_exists}), "
                f"want {want!r} (exists={want_exists})")
    return problems


# --------------------------------------------------------------------------
# Apply / undo / recovery
# --------------------------------------------------------------------------

def _persist(journal, journal_path):
    if journal_path is not None:
        write_journal(journal, journal_path)


def _rollback(journal, journal_path, get, set_value,
              include_pending=False) -> list[str]:
    """Restore before-state for landed entries, reverse order.
    Returns verification problems ([] = clean rollback).

    ``include_pending`` (crash recovery): a crash *during* a setter
    leaves the entry pending on disk although the mutation may have
    landed, so pending entries whose live state differs from their
    before-state are restored too. Pending entries still at their
    before-state are left strictly alone.
    """
    problems = []
    for index in range(len(journal["entries"]) - 1, -1, -1):
        entry = journal["entries"][index]
        if entry.get("state") == "pending" and include_pending:
            if _matches(get, entry["path"], entry.get("before"),
                        entry.get("before_exists", True)):
                continue
        elif entry.get("state") not in ("landed", "verified", "failed"):
            continue
        undo = entry["undo"]
        # Already at before-state (setter raised before landing, or a
        # previous recovery got this far): nothing to do, and calling
        # a possibly-broken setter again would only add noise.
        if not _matches(get, entry["path"], entry.get("before"),
                        entry.get("before_exists", True)):
            try:
                set_value(undo["path"], copy.deepcopy(undo["value"]),
                          bool(undo["exists"]))
            except Exception as exc:  # keep rolling back the rest
                # A setter can land the value and *then* raise; only
                # report failure if the state really is not restored.
                if not _matches(get, entry["path"], entry.get("before"),
                                entry.get("before_exists", True)):
                    problems.append(
                        f"{entry['path']}: rollback failed ({exc})")
                    continue
        if _matches(get, entry["path"], entry.get("before"),
                    entry.get("before_exists", True)):
            if entry.get("state") != "undone":
                # failed -> undone and landed/verified -> undone are
                # the legal paths; force the fields to match reality.
                entry["state"] = "undone"
                entry["landed"] = False
                entry["verified"] = False
        else:
            problems.append(
                f"{entry['path']}: rollback did not restore before-state")
        _persist(journal, journal_path)
    return problems


def apply_changes(state, changes, journal_path=None, setter=None,
                  getter=None, dry_run=False, kind="apply") -> dict:
    """Journal-first apply of *changes* to *state* (mutated in place
    when using the default dict setter).

    Returns the journal dict. With ``dry_run=True`` nothing is mutated
    and no journal file is written; the returned journal is the exact
    plan, including which entries are already converged (noop), which
    is what makes re-apply idempotent.

    Raises ProtectedPathError before reading or writing anything if a
    change targets a protected path. On a setter/verification failure
    mid-apply, landed entries are rolled back from the journal, the
    journal is marked ``rolled-back`` and the error re-raised. A hard
    crash (BaseException / power loss) deliberately bypasses rollback:
    the on-disk journal stays ``applying`` for ``recover_journal``.
    """
    changes = list(changes)
    journal = new_journal(changes, kind=kind)  # refuses protected first
    get = _normalise_getter(getter, state)
    set_value = _normalise_setter(setter, state)

    # Measure first: prior state is read now, for every entry, before
    # any mutation -- and noop detection is based on live state.
    for entry in journal["entries"]:
        exists, value = get(entry["path"])
        entry["before"] = value if exists else None
        entry["before_exists"] = exists
        entry["undo"] = {"path": entry["path"], "value": copy.deepcopy(value),
                         "exists": exists}
        if entry["kind"] not in ("delete",):
            entry["kind"] = "update" if exists else "create"
        if exists == entry["after_exists"] and (
                not exists or strict_equal(value, entry["after"])):
            entry["state"] = "skipped-noop"

    if dry_run:
        journal["status"] = "planned"
        return journal

    journal["status"] = "applying"
    # Journal FIRST. This write is the whole point (IDEAS.md #1): if
    # the machine dies after this line, recovery has everything.
    _persist(journal, journal_path)

    try:
        for index, entry in enumerate(journal["entries"]):
            if entry["state"] == "skipped-noop":
                continue
            try:
                set_value(entry["path"], copy.deepcopy(entry["after"]),
                          bool(entry["after_exists"]))
            except Exception as exc:
                # The setter may have partially landed before raising;
                # marking failed puts it in rollback's scope.
                set_entry_state(journal, index, "failed", error=str(exc))
                _persist(journal, journal_path)
                raise
            set_entry_state(journal, index, "landed")
            _persist(journal, journal_path)
            if not _matches(get, entry["path"], entry["after"],
                            entry["after_exists"]):
                set_entry_state(journal, index, "failed",
                                error="post-apply verification failed")
                _persist(journal, journal_path)
                raise VerificationError(
                    f"{entry['path']}: post-apply state does not match "
                    f"intended {entry['after']!r}")
            set_entry_state(journal, index, "verified")
            _persist(journal, journal_path)
    except Exception:
        problems = _rollback(journal, journal_path, get, set_value)
        # Never claim rolled-back unless rollback verified: an
        # incomplete rollback stays recoverable (undo-failed).
        journal["status"] = "undo-failed" if problems else "rolled-back"
        _persist(journal, journal_path)
        if problems:
            raise JournalError(
                "apply failed and rollback was incomplete: "
                + "; ".join(problems))
        raise

    journal["status"] = "applied"
    _persist(journal, journal_path)
    return journal


def undo_journal(state, journal_or_path, setter=None, getter=None,
                 dry_run=False) -> dict:
    """Restore the journal's before-state, verified, reverse order.

    Idempotent: undoing an already-undone (or fully noop) journal is
    a verified no-op. ``dry_run=True`` reports without mutating.
    Raises VerificationError if the restored state does not match the
    journal -- undo that cannot prove itself has not happened.
    """
    if isinstance(journal_or_path, (str, os.PathLike)):
        journal_path = Path(journal_or_path)
        journal = read_journal(journal_path)
    else:
        journal_path = None
        journal = journal_or_path
    get = _normalise_getter(getter, state)
    set_value = _normalise_setter(setter, state)

    if dry_run:
        return journal
    if journal.get("status") == "undone":
        problems = verify_entries(journal, getter=getter, state=state,
                                  expect="before")
        if problems:
            raise VerificationError(
                "journal says undone but state disagrees: "
                + "; ".join(problems))
        return journal

    journal["status"] = "undoing"
    _persist(journal, journal_path)
    problems = _rollback(journal, journal_path, get, set_value)
    # Entries that never landed need no undo; verify the whole
    # before-state for everything that did.
    problems.extend(p for p in verify_entries(
        journal, getter=getter, state=state, expect="before")
        if p not in problems)
    if problems:
        journal["status"] = "undo-failed"
        _persist(journal, journal_path)
        raise VerificationError(
            "undo did not restore before-state: " + "; ".join(problems))
    journal["status"] = "undone"
    _persist(journal, journal_path)
    return journal


def recover_journal(state, journal_path, setter=None, getter=None,
                    dry_run=False) -> dict:
    """Crash recovery for one journal file.

    ``applying``/``planned``/``undoing`` journals are rolled back to
    their before-state (only landed entries are touched) and marked
    ``rolled-back`` after verification. Terminal journals are left
    alone. Returns {path, action, journal, problems} where action is
    ``rolled-back`` | ``already-terminal`` | ``would-roll-back``.
    """
    journal = read_journal(journal_path)
    if not is_incomplete(journal):
        return {"path": str(journal_path), "action": "already-terminal",
                "journal": journal, "problems": []}
    if dry_run:
        return {"path": str(journal_path), "action": "would-roll-back",
                "journal": journal, "problems": []}
    get = _normalise_getter(getter, state)
    set_value = _normalise_setter(setter, state)
    problems = _rollback(journal, journal_path, get, set_value,
                         include_pending=True)
    if problems:
        journal["status"] = "undo-failed"
        _persist(journal, journal_path)
        raise VerificationError(
            f"recovery of {journal_path} incomplete: "
            + "; ".join(problems))
    journal["status"] = "rolled-back"
    _persist(journal, journal_path)
    return {"path": str(journal_path), "action": "rolled-back",
            "journal": journal, "problems": []}
