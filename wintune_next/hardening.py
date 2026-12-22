"""Edge-case hardening helpers (v1.16.0).

Pure, testable checks for the failures real users hit: a second
WinTune window, double-clicked Apply, files open in another app,
very long paths, OneDrive placeholders, a destination that filled
up, and Undo after the journal/target was moved or deleted.
Every message is mom-calm; raw detail stays in Advanced.
"""
from __future__ import annotations

import os
import secrets
import shutil
import sys
import time
from pathlib import Path

# Windows MAX_PATH; long-path-aware apps can exceed it, but many
# tools (and Explorer in places) still cannot, so WinTune warns /
# skips per file instead of failing the whole batch.
MAX_PATH = 260
# FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS / OFFLINE / REPARSE_POINT:
# OneDrive Files On-Demand placeholders carry these.
PLACEHOLDER_ATTRS = 0x00400000 | 0x00001000 | 0x00000400
WINDOWS_INVALID_CHARS = set('<>:"|?*') | {chr(c) for c in range(32)}

ALREADY_RUNNING_MESSAGE = (
    "WinTune is already working in another window or tab, so this "
    "one will not start a second change. Wait for the first window "
    "to finish, then preview again here. Nothing was changed by "
    "this window.")
APPLY_IN_PROGRESS_MESSAGE = (
    "WinTune is already applying a change. Please wait for it to "
    "finish -- clicking again will not apply it twice. Nothing "
    "extra was changed.")


# A lock file is created empty (O_EXCL) and filled a moment later.
# An empty / half-written lock younger than this is a live owner in
# the act of starting, never a stale lock to steal.
LOCK_WRITE_GRACE_SECONDS = 30.0


def _pid_alive(pid: int) -> bool | None:
    """True/False if ``pid`` is running, None if it cannot be told.

    Windows must NEVER use ``os.kill(pid, 0)``: on Windows Python
    maps os.kill to TerminateProcess, so a "liveness probe" would
    kill the other WinTune window. OpenProcess + exit-code query
    is the read-only Windows check; if even that is unavailable we
    answer None and the caller falls back to lock-file age only.
    """
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32",
                                     use_last_error=True)
            # PROCESS_QUERY_LIMITED_INFORMATION: query only, no
            # terminate / write access is ever requested.
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.OpenProcess.argtypes = [
                wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.GetExitCodeProcess.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                error = ctypes.get_last_error()
                if error == 87:      # ERROR_INVALID_PARAMETER: no pid
                    return False
                if error == 5:       # ERROR_ACCESS_DENIED: it exists
                    return True
                return None
            try:
                code = wintypes.DWORD()
                if kernel32.GetExitCodeProcess(
                        handle, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
                return None
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


class SingleInstanceLock:
    """One bridge/apply session per work folder.

    Lock file created with O_EXCL and stamped ``<pid> <owner-token>``;
    the random owner token means ``release()`` (and stale reclaim)
    can tell *our* lock from a successor's and never unlink theirs.
    A stale lock (dead pid, or an unreadable/empty file older than
    the write grace / max age) is reclaimed so a crashed window
    cannot lock the user out forever; a fresh empty file is a live
    owner still starting and is never stolen.
    """

    def __init__(self, work_dir: Path, name: str = ".wintune.lock",
                 max_age_seconds: float = 2 * 60 * 60):
        self.path = Path(work_dir) / name
        self.max_age = max_age_seconds
        self.acquired = False
        self._owner_token = secrets.token_urlsafe(18)

    def _contents(self) -> str:
        return f"{os.getpid()} {self._owner_token}\n"

    def acquire(self) -> bool:
        if self.acquired:
            return True
        for _attempt in range(5):
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(self.path,
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                snapshot = self._snapshot()
                if snapshot is None or not self._stale(snapshot):
                    return False
                # Reclaim only the exact file we judged stale: if
                # its contents changed under us, a new owner has
                # it now -- loop and judge that lock afresh rather
                # than unlinking a live successor's lock.
                if self._snapshot() != snapshot:
                    continue
                try:
                    self.path.unlink()
                except OSError:
                    return False
                continue
            except OSError:
                return False
            try:
                with os.fdopen(fd, "w") as fh:
                    fh.write(self._contents())
                    fh.flush()
                    os.fsync(fh.fileno())
            except OSError:
                # Our own half-written lock: remove it (owner check
                # is trivially us -- we just created it O_EXCL).
                try:
                    self.path.unlink()
                except OSError:
                    pass
                return False
            self.acquired = True
            return True
        return False

    def _snapshot(self) -> tuple[str, float] | None:
        """(contents, mtime) of the lock file, or None if unreadable."""
        try:
            return (self.path.read_text(encoding="utf-8",
                                        errors="replace"),
                    self.path.stat().st_mtime)
        except OSError:
            return None

    def _stale(self, snapshot: tuple[str, float] | None = None) -> bool:
        if snapshot is None:
            snapshot = self._snapshot()
            if snapshot is None:
                # Vanished between checks: caller retries O_EXCL.
                return True
        text, mtime = snapshot
        age = time.time() - mtime
        parts = text.split()
        pid = None
        if parts:
            try:
                pid = int(parts[0])
            except ValueError:
                pid = None
        if pid is None or pid <= 0 or pid > 0x7FFFFFFF:
            # Empty / garbled: a starting owner writes within the
            # grace window, so only an old unreadable file (crashed
            # mid-create, or junk) may be reclaimed.
            return age > min(LOCK_WRITE_GRACE_SECONDS, self.max_age) \
                if age <= self.max_age else True
        alive = _pid_alive(pid)
        if alive is True:
            # A live owner is never stale, however long its copy
            # job runs; pid-reuse after a crash is the accepted
            # trade (the user can close that window / delete the
            # lock), stealing a live lock is not.
            return False
        if alive is False:
            return True
        # Liveness unknowable (Windows API unavailable): age only.
        return age > self.max_age

    def release(self) -> None:
        if self.acquired:
            try:
                # Unlink only if the file is still *ours*: if a
                # successor reclaimed/replaced it, deleting it
                # would unlock their live session.
                snapshot = self._snapshot()
                if snapshot is not None and \
                        snapshot[0].split()[1:2] == [self._owner_token]:
                    self.path.unlink()
            except OSError:
                pass
            self.acquired = False

    def __enter__(self):
        if not self.acquire():
            raise RuntimeError(ALREADY_RUNNING_MESSAGE)
        return self

    def __exit__(self, *exc):
        self.release()


def path_issues(path: str) -> list[dict]:
    """Per-file path problems; emoji/unicode names are fine."""
    issues = []
    if len(path) > MAX_PATH:
        issues.append({
            "code": "long_path",
            "message": (
                "This file's full path is very long "
                f"({len(path)} characters), so some Windows apps "
                "cannot open it after a move. WinTune will skip "
                "this one file and continue with the rest. "
                "Shortening a folder name above it helps.")})
    name = path.replace("\\", "/").rstrip("/").split("/")[-1]
    bad = sorted(set(name) & WINDOWS_INVALID_CHARS)
    if bad:
        issues.append({
            "code": "invalid_chars",
            "message": (
                "This file name contains characters Windows does "
                "not allow in a new location, so WinTune will skip "
                "this one file and continue with the rest.")})
    if name != name.strip() or name.endswith("."):
        issues.append({
            "code": "trailing_space_or_dot",
            "message": (
                "This file name ends with a space or dot, which "
                "Windows handles unreliably. WinTune will skip "
                "this one file and continue with the rest.")})
    return issues


def is_cloud_placeholder(path: Path, attrs: int | None = None) -> bool:
    """OneDrive/Files-On-Demand placeholder: opening it would
    trigger a download, so organisers must skip, never read."""
    if attrs is None:
        try:
            attrs = getattr(path.stat(), "st_file_attributes", 0)
        except OSError:
            return False
    return bool(attrs & PLACEHOLDER_ATTRS)


PLACEHOLDER_MESSAGE = (
    "Some files are OneDrive placeholders -- they look present but "
    "the contents are still in the cloud. WinTune skipped them so "
    "it does not start a surprise download. In OneDrive, choose "
    "'Always keep on this device' for files you want WinTune to "
    "organise, then preview again.")


def file_is_locked(path: Path) -> bool:
    """Best-effort open-file check (Windows sharing / POSIX)."""
    try:
        fd = os.open(path, os.O_RDWR)
    except PermissionError:
        return True
    except OSError:
        return False
    os.close(fd)
    return False


def preflight_files(paths) -> dict:
    """Classify files before apply: locked / placeholder / path
    issues are skipped with calm reasons; the rest proceed."""
    ready, skipped = [], []
    for raw in paths:
        p = Path(raw)
        issues = path_issues(str(raw))
        if issues:
            skipped.append({"path": str(raw), "reason": issues[0]})
        elif is_cloud_placeholder(p):
            skipped.append({"path": str(raw), "reason": {
                "code": "cloud_placeholder",
                "message": PLACEHOLDER_MESSAGE}})
        elif p.is_file() and file_is_locked(p):
            skipped.append({"path": str(raw), "reason": {
                "code": "file_open",
                "message": (
                    "This file is open in another app, so Windows "
                    "will not let WinTune move it right now. Close "
                    "the app using it, then preview again. WinTune "
                    "skipped this file and continued with the "
                    "rest; nothing was forced.")}})
        else:
            ready.append(str(raw))
    return {"ready": ready, "skipped": skipped}


def free_space_ok(destination: Path, needed_bytes: int) -> dict:
    try:
        free = shutil.disk_usage(
            destination if destination.exists()
            else destination.parent).free
    except OSError:
        return {"ok": True, "free_bytes": None,
                "message": "Free space could not be checked."}
    if free < needed_bytes:
        return {"ok": False, "free_bytes": free, "message": (
            "Not enough free space on the destination drive, so "
            "WinTune will not start a copy it cannot finish. Free "
            "up space yourself or choose another drive, then "
            "preview again. Nothing was moved.")}
    return {"ok": True, "free_bytes": free, "message": ""}


def partial_copy_recovery(journal_path: str, source: str,
                          destination: str) -> str:
    return (
        "The copy did not finish, so there may be a partial copy "
        f"at {destination} while the original is still at "
        f"{source}. Nothing was auto-deleted. The journal at "
        f"{journal_path} records the state. Check both folders: "
        "if the original is complete, you can delete the partial "
        "copy yourself and preview again; if the destination is "
        "complete, use Undo from the journal to put things back.")


def undo_recovery_message(journal_path: str,
                          journal_exists: bool,
                          target_exists: bool = True,
                          target: str = "") -> str | None:
    """Calm specific Undo failure; None means Undo can proceed."""
    if not journal_exists:
        return (
            f"Journal not found: {journal_path} -- WinTune cannot "
            "undo automatically "
            "because its journal "
            f"({journal_path}) is missing -- it may have been "
            "deleted or the WinTune folder was moved. Nothing was "
            "changed. To recover by hand: look in the destination "
            "folder named in the original result, and move the "
            "files back yourself; quarantined files keep their "
            "original names. If you find the journal file, put it "
            "back under backups\\ and try Undo again.")
    if not target_exists:
        return (
            "WinTune cannot undo because "
            f"{target or 'the moved folder/files'} no longer exists "
            "where the journal expects -- it may have been renamed "
            "or deleted after WinTune moved it. Nothing was "
            "changed. Rename it back to the journal's destination "
            "name, or move the files back by hand, then try Undo "
            "again.")
    return None


def variance_message(before, after, label: str = "This result") -> str:
    """Grade/score moved the 'wrong' way after a fix."""
    return (
        f"{label} changed from {before} to {after} in this quick "
        "re-check. Single measurements vary -- Wi-Fi, background "
        "apps and Windows itself move numbers run to run -- so a "
        "small drop does not mean the fix made things worse. "
        "Re-run WinTune once more; if it stays worse across "
        "several runs, Undo is available from the journal.")
