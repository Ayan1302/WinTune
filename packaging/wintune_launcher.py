"""WinTune.exe entry point -- double-click, checks run, dashboard opens.

This is the Python port of the WinTune.bat / WinTune.ps1 flow, packaged
with PyInstaller (see packaging/WinTune.spec) so a beginner needs no
.bat, no Python install and no PowerShell knowledge:

  1. The bundled read-only collectors + lib/ modules + dashboard.html
     are copied next to the .exe into a ``WinTune-results`` folder
     (only WinTune's own known files are written; nothing is deleted).
  2. The collectors run via ``powershell.exe -ExecutionPolicy Bypass``
     in order -- network, memory/storage/processes, boot/startup --
     continuing past any single failure, exactly like WinTune.ps1.
  3. ``WinTune-Results.html`` (dashboard with your data pre-loaded) is
     built and opened in your browser.

The collectors call back into Python for analysis
(``python -u -m wintune_next ...``). Inside the .exe there is no system
Python, so the launcher sets ``WINTUNE_PYTHON`` to itself and answers
those calls itself (see ``dispatch_python_shim``): the bundled
analytics core runs, nothing is downloaded or installed.

Each run also appends one small entry (grades + key metrics, no
paths, usernames or IP addresses) to ``backups/history/history.json``
in the results folder, so the dashboard can show trends and drift
over time. Local only, nothing uploaded; the dashboard's Delete
history button (or deleting that one file) erases it. Demo data is
never recorded.
The audit is READ-ONLY: it measures and writes result files only,
installs nothing, needs no admin rights, and never touches
Defender, the firewall, Windows Update or services. Afterwards it
offers OPTIONAL actions (organise / duplicates / relocate / merge via the
bundled actions.ps1); pressing Enter skips them and changes
nothing. Each action scans first, shows a plan summary, and only
moves files after the user types APPLY -- journal-first, verified,
undo command printed, quarantine never deletes.
No telemetry, no cloud, no account: everything stays on this PC.
The results files describe your machine -- review before sharing.

Dashboard buttons: the results page is served from 127.0.0.1 with a
one-time token so fix cards can Preview/Apply/Undo without
PowerShell (docs/dashboard-bridge.md). --no-bridge opens the plain
file instead (copy-command mode).
Advanced use:  WinTune.exe --skip-bufferbloat --no-open --actions
               (--actions jumps straight to the actions menu)
Maintainer check (no collectors run):  WinTune.exe --self-test
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

# Files copied out of the bundle so the PowerShell collectors (which
# expect lib\ next to them) and the dashboard work exactly as they do
# in the ZIP. Relative paths, forward slashes; converted per-OS.
PAYLOAD_FILES = (
    "actions.ps1",
    "bridge-actions.ps1",
    "commands.ps1",
    "collect-results.ps1",
    "collect-memory-storage.ps1",
    "collect-boot.ps1",
    "collect-app-updates.ps1",
    "collect-battery.ps1",
    "collect-documents.ps1",
    "collect-drive.ps1",
    "collect-duplicates.ps1",
    "collect-relocate.ps1",
    "collect-merge.ps1",
    "dashboard.html",
    "LICENSE",
    "lib/ApplyGate.ps1",
    "lib/Boot.ps1",
    "lib/Bootstrap.ps1",
    "lib/Common.ps1",
    "lib/Declarative.ps1",
    "lib/Duplicates.ps1",
    "lib/GameMode.ps1",
    "lib/Hardening.ps1",
    "lib/Journal.ps1",
    "lib/Maintain.ps1",
    "lib/MergeFolders.ps1",
    "lib/Memory.ps1",
    "lib/Network.ps1",
    "lib/Next.ps1",
    "lib/Processes.ps1",
    "lib/Relocate.ps1",
    "lib/Storage.ps1",
    "examples/balanced.json",
    "examples/battery.json",
    "examples/gaming.json",
)

# (display name, collector script, extra args, fresh-output marker)
# Mirrors the step list in WinTune.ps1.
COLLECTOR_STEPS = (
    ("Network check (latency, jitter, bufferbloat)",
     "collect-results.ps1", ("-SkipTests",), "results.txt"),
    ("Memory, storage and processes check",
     "collect-memory-storage.ps1", (), "memory-storage-results.txt"),
    ("Boot and startup check",
     "collect-boot.ps1", (), "data/boot-results.txt"),
    ("App updates check (winget, read-only list)",
     "collect-app-updates.ps1", (), "data/app-updates.json"),
    ("Battery health check (read-only; desktops: no battery)",
     "collect-battery.ps1", (), "data/battery.json"),
)

# Result files embedded into the pre-loaded dashboard (same list as
# WinTune.ps1). Missing ones are skipped.
RESULT_FILES = (
    "results.txt",
    "memory-storage-results.txt",
    "data/boot-results.txt",
    "data/network-analysis.txt",
    "data/network-audit.json",
    "data/boot-audit.json",
    "data/memory-audit.json",
    "data/storage-scan.json",
    "data/process-census.json",
    "data/network-probes.csv",
    "data/app-updates.json",
    "data/battery.json",
)

RESULTS_DIR_NAME = "WinTune-results"


def is_frozen() -> bool:
    """True when running as the PyInstaller-built WinTune.exe."""
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """Where the bundled payload lives.

    Frozen: PyInstaller's extraction dir (``sys._MEIPASS``).
    From source: the repo root (parent of ``packaging/``).
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def exe_dir() -> Path:
    """Folder containing WinTune.exe (or this script, from source)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return resource_root()


def _writable(folder: Path) -> bool:
    return folder.is_dir() and os.access(folder, os.W_OK)


def choose_work_dir(explicit: str | None = None,
                    frozen: bool | None = None,
                    base: Path | None = None,
                    home: Path | None = None) -> Path:
    """Where collectors, results and the dashboard will live.

    Explicit ``--work-dir`` wins. Frozen: ``WinTune-results`` next to
    the .exe, falling back to the user's home folder when the .exe
    sits somewhere unwritable (e.g. Program Files) -- the checks must
    never need admin rights just to write their own results.
    From source: the repo root itself, like WinTune.bat.
    """
    if explicit:
        return Path(explicit).expanduser()
    if frozen is None:
        frozen = is_frozen()
    if not frozen:
        return resource_root()
    base = base if base is not None else exe_dir()
    if _writable(base):
        return base / RESULTS_DIR_NAME
    home = home if home is not None else Path.home()
    return home / RESULTS_DIR_NAME


def missing_payload(root: Path) -> list[str]:
    return [rel for rel in PAYLOAD_FILES if not (root / rel).is_file()]


def stage_payload(root: Path, work: Path) -> list[Path]:
    """Copy the bundled collectors/lib/dashboard into ``work``.

    Only WinTune's own known filenames are written (refreshed to the
    bundled version, so an old folder can't mix versions); nothing
    else in ``work`` is touched and nothing is ever deleted.
    Returns the paths written.
    """
    missing = missing_payload(root)
    if missing:
        raise FileNotFoundError(
            "WinTune bundle is incomplete; missing: " + ", ".join(missing))
    written: list[Path] = []
    for rel in PAYLOAD_FILES:
        src = root / rel
        dst = work / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and src.resolve() == dst.resolve():
            continue  # running from source in the repo root
        shutil.copy2(src, dst)
        written.append(dst)
    return written


def collector_command(script: Path, extra_args: tuple[str, ...] = (),
                      skip_bufferbloat: bool = False) -> list[str]:
    """The exact powershell.exe invocation for one collector.

    ``-ExecutionPolicy Bypass`` applies to this one process only; it
    does not change the machine's policy. No admin elevation for collectors, ever.
    """
    cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-File", str(script)]
    cmd.extend(extra_args)
    if skip_bufferbloat and script.name == "collect-results.ps1":
        cmd.append("-SkipBufferbloat")
    return cmd


def collector_env(base_env: dict | None = None,
                  python_exe: str | None = None) -> dict:
    """Environment for collectors: point their Python calls at us.

    The collectors prefer ``$env:WINTUNE_PYTHON`` over a system
    Python (see collect-results.ps1). Frozen, that is WinTune.exe
    itself, answered by ``dispatch_python_shim``; from source it is
    the interpreter running this launcher. Either way the analysis
    runs the exact bundled code -- no install, no download.
    """
    env = dict(os.environ if base_env is None else base_env)
    env["WINTUNE_PYTHON"] = python_exe or sys.executable
    return env


def dispatch_python_shim(argv: list[str]) -> int | None:
    """Answer ``python``-style calls the collectors make to the .exe.

    Returns an exit code if ``argv`` is a shim call, else ``None``
    (meaning: run the launcher proper). Handled calls:
      ``-u --version``            -> bundled Python/WinTune version
      ``-u -m wintune_next ...``  -> the analytics CLI, in-process
    Anything else (e.g. ``-m unittest``) is refused loudly rather
    than silently pretending to be a general Python interpreter.
    """
    args = [a for a in argv if a != "-u"]
    if not args:
        return None
    if args == ["--version"]:
        from wintune_next import __version__
        print(f"Python {platform.python_version()} "
              f"(bundled in WinTune {__version__}; no separate "
              f"Python install needed)")
        return 0
    if args[:2] == ["-m", "wintune_next"]:
        from wintune_next.cli import main as cli_main
        try:
            return int(cli_main(args[2:]) or 0)
        except SystemExit as exc:  # argparse --version / --help
            return int(exc.code or 0)
    if args[0] == "-m":
        print(f"WinTune.exe bundles only the wintune_next analytics "
              f"core; it cannot run 'python -m {args[1] if len(args) > 1 else ''}'. "
              f"Install Python from python.org for general use.")
        return 2
    return None


def top_ranked_fix(results_txt: Path) -> str | None:
    """First entry under 'Ranked fixes:' in results.txt, if present."""
    try:
        lines = results_txt.read_text(encoding="utf-8-sig",
                                      errors="replace").splitlines()
    except OSError:
        return None
    in_fixes = False
    for line in lines:
        if "Ranked fixes:" in line:
            in_fixes = True
            continue
        if in_fixes:
            stripped = line.strip()
            if stripped.startswith("1."):
                return stripped[2:].strip() or None
    return None


def build_dashboard(work: Path) -> Path | None:
    """Build WinTune-Results.html in ``work``; None if nothing to embed."""
    from wintune_next.results_dashboard import (build_results_dashboard,
                                                collect_embedded_files)
    files = collect_embedded_files([work / rel for rel in RESULT_FILES])
    if not files:
        return None
    from wintune_next.history import embedded_history
    html = build_results_dashboard(
        (work / "dashboard.html").read_text(encoding="utf-8"), files,
        history=embedded_history(work))
    out = work / "WinTune-Results.html"
    out.write_text(html, encoding="utf-8")
    return out


def actions_command(work: Path) -> list[str]:
    """PowerShell invocation for the optional actions menu."""
    return ["powershell.exe", "-NoProfile", "-ExecutionPolicy",
            "Bypass", "-File", str(work / "actions.ps1")]


def run_actions(work: Path, runner=subprocess.run) -> None:
    """Run the interactive actions menu; failures never crash us."""
    try:
        runner(actions_command(work), cwd=str(work),
               env=collector_env())
    except OSError as exc:
        print(f"The actions menu could not start: {exc}")
        print("Nothing was changed.")


def self_test(root: Path | None = None) -> int:
    """Verify the bundle is complete without running any collector.

    Used by the release workflow right after building WinTune.exe,
    and safe for anyone to run: it only reads bundled files.
    """
    from wintune_next import __version__
    root = root or resource_root()
    missing = missing_payload(root)
    if missing:
        print("WinTune self-test FAILED; bundle is missing:")
        for rel in missing:
            print(f"  {rel}")
        return 1
    print(f"WinTune {__version__} self-test OK: "
          f"{len(PAYLOAD_FILES)} bundled files present "
          f"(collectors, lib, dashboard), analytics core importable.")
    return 0


def run_checks(work: Path, skip_bufferbloat: bool = False,
               runner=subprocess.run) -> list[str]:
    """Run the collectors in order; return names that produced nothing.

    One failing collector never stops the rest (same contract as
    WinTune.ps1). ``runner`` is injectable for tests.
    """
    failed: list[str] = []
    started = time.time()
    for index, (name, script, extra, marker) in enumerate(
            COLLECTOR_STEPS, start=1):
        print(f"\n===== Step {index} of {len(COLLECTOR_STEPS)}: "
              f"{name} =====")
        cmd = collector_command(work / script, extra,
                                skip_bufferbloat=skip_bufferbloat)
        try:
            runner(cmd, cwd=str(work), env=collector_env())
        except OSError as exc:
            print(f"This check could not start: {exc}")
        out = work / marker
        fresh = out.is_file() and out.stat().st_mtime >= started - 5
        if not fresh:
            failed.append(name)
            print(f"Note: {name} did not produce fresh results.")
            print("Continuing with the other checks anyway.")
    return failed


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # From source, make the repo's wintune_next importable; frozen,
    # PyInstaller already bundles it.
    root = resource_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    shim = dispatch_python_shim(argv)
    if shim is not None:
        return shim

    parser = argparse.ArgumentParser(
        prog="WinTune",
        description="WinTune one-click checks: read-only measurement, "
                    "then your results dashboard opens pre-loaded. "
                    "Nothing is changed, deleted, installed or uploaded.")
    parser.add_argument("--skip-bufferbloat", action="store_true",
                        help="skip the bufferbloat upload test")
    parser.add_argument("--no-open", action="store_true",
                        help="build the dashboard but don't open a browser")
    parser.add_argument("--no-pause", action="store_true",
                        help="don't wait for Enter before closing")
    parser.add_argument("--work-dir",
                        help="folder for collectors/results "
                             "(default: WinTune-results next to the .exe)")
    parser.add_argument("--no-bridge", action="store_true",
                        help="open the dashboard as a plain file "
                             "(copy-command mode, no action buttons)")
    parser.add_argument("--bridge-only", action="store_true",
                        help="skip the audit; serve an existing "
                             "WinTune-Results.html dashboard with "
                             "action buttons (used when WinTune "
                             "reopens itself with administrator "
                             "permission for a network fix)")
    parser.add_argument("--dashboard",
                        help="results dashboard for --bridge-only "
                             "(default: WinTune-Results.html in "
                             "the work folder)")
    parser.add_argument("--actions", action="store_true",
                        help="skip the audit; open the optional "
                             "actions menu (organise / duplicates "
                             "/ relocate / merge, plan + APPLY)")
    parser.add_argument("--self-test", action="store_true",
                        help="verify the bundle and exit (runs no checks)")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test(root)

    from wintune_next import __version__
    print(f"\n  WinTune {__version__} -- measure first, change only "
          f"what the numbers justify")
    print("  Read-only checks. Nothing will be changed, deleted, "
          "installed or uploaded.")
    if not args.bridge_only:
        print("  No admin rights needed for the checks. This takes "
              "a few minutes; you can keep using your PC.\n")

    if sys.platform != "win32":
        print("WinTune checks measure a Windows PC and need "
              "powershell.exe, so they only run on Windows.")
        print("On this machine you can still run the analytics core: "
              "python -m wintune_next demo")
        return 1

    work = choose_work_dir(args.work_dir)
    try:
        work.mkdir(parents=True, exist_ok=True)
        stage_payload(root, work)
    except OSError as exc:
        print(f"Could not prepare {work}: {exc}")
        print("Try moving WinTune.exe to a folder you own "
              "(e.g. Downloads or Desktop) and run it again.")
        return _finish(1, args.no_pause)
    print(f"Results will be written to: {work}")

    def bridge_relaunch_argv(dashboard_path: Path) -> list[str]:
        # Fixed argv for "Reopen WinTune with permission": same exe,
        # bridge-only, same work folder + results dashboard, so the
        # audit is not re-run and results are preserved. The user
        # previews/confirms again in the elevated session.
        if is_frozen():
            return [sys.executable, "--bridge-only",
                    "--work-dir", str(work),
                    "--dashboard", str(dashboard_path),
                    "--no-pause"]
        return [sys.executable, "-m", "wintune_next", "bridge",
                "--work-dir", str(work),
                "--dashboard", str(dashboard_path)]

    if args.bridge_only:
        dashboard = Path(args.dashboard) if args.dashboard \
            else work / "WinTune-Results.html"
        if not dashboard.is_file():
            print(f"Dashboard not found: {dashboard}")
            print("Run WinTune normally first to create it.")
            return _finish(1, args.no_pause)
        print("\nReopening your results dashboard with action "
              "buttons. Nothing has changed yet -- preview a fix "
              "and confirm again to apply it.")
        try:
            from wintune_next.bridge import serve_bridge
            serve_bridge(work, dashboard.read_text(encoding="utf-8"),
                         open_browser=None if args.no_open
                         else webbrowser.open,
                         relaunch_argv=bridge_relaunch_argv(dashboard))
            print("\nDashboard session ended. Nothing else changed.")
            return _finish(0, args.no_pause)
        except OSError as exc:
            print(f"Action buttons could not start ({exc}); opening "
                  "the plain dashboard file instead (copy-command "
                  "mode).")
            webbrowser.open(dashboard.as_uri())
            return _finish(0, args.no_pause)

    if args.actions:
        run_actions(work)
        return _finish(0, args.no_pause)

    failed = run_checks(work, skip_bufferbloat=args.skip_bufferbloat)

    # Record this audit into local history (grades + key metrics
    # only) so the dashboard can show trend/drift. Bookkeeping must
    # never break the audit the user just ran.
    try:
        from wintune_next.history import HistoryError, record_audit
        print(record_audit(work)["message"])
    except Exception as exc:  # HistoryError or unexpected: calm note
        print(f"History was not updated ({exc}). Your results below "
              "are unaffected; nothing was uploaded.")

    print("\n===== Building your results dashboard =====")
    dashboard = None
    try:
        dashboard = build_dashboard(work)
    except (OSError, ValueError) as exc:
        print(f"The dashboard could not be built: {exc}")

    print("\n===== Your headline result =====")
    fix = top_ranked_fix(work / "results.txt")
    if fix:
        print(f"Fix this first: {fix}")
    else:
        print("Open the dashboard for your grades and ranked fixes.")
    print('Ignore: process-count scare numbers and registry/TCP '
          '"optimiser" tweaks -- WinTune filters those placebos out '
          "on purpose.")
    if failed:
        print(f"Checks that did not finish: {'; '.join(failed)}")
        print("The dashboard still shows everything that did measure.")
    print("\nNothing was changed on your PC by the audit. Applying "
          "any fix is a separate, reviewed step with a preview, a "
          "journal and an undo command.")
    print("Privacy: WinTune-Results.html and the results files "
          "describe this machine -- read them before sharing.")

    if dashboard is None:
        print("\nNo result files were produced, so there is no "
              "dashboard to open. The messages above say why; help: "
              "https://github.com/Ayan1302/WinTune/issues")
        return _finish(1, args.no_pause)
    if args.no_open:
        print(f"\nYour dashboard is ready: {dashboard}")
    elif not args.no_bridge:
        # Serve the dashboard from 127.0.0.1 with a one-time token
        # so fix cards get Preview/Apply/Undo buttons (no PowerShell
        # for beginners). The file on disk never contains the token.
        # Blocks until the user finishes / idle timeout / window
        # closed; then the optional menu offer below still applies.
        print("\nOpening your dashboard with action buttons...")
        print("Preview a fix in the page, read the plan, click Apply "
              "-- or copy the advanced command instead.")
        try:
            from wintune_next.bridge import serve_bridge
            serve_bridge(work, dashboard.read_text(encoding="utf-8"),
                         open_browser=webbrowser.open,
                         relaunch_argv=bridge_relaunch_argv(dashboard))
            print("\nDashboard session ended. Nothing else changed.")
            return _finish(0, args.no_pause)
        except OSError as exc:
            print(f"Action buttons could not start ({exc}); opening "
                  "the plain dashboard file instead (copy-command "
                  "mode).")
            webbrowser.open(dashboard.as_uri())
    else:
        print("\nOpening your dashboard in your browser...")
        if not webbrowser.open(dashboard.as_uri()):
            print(f"Could not open it automatically. Double-click:\n"
                  f"  {dashboard}")
    # Optional actions: Enter = finish, change nothing. Only when
    # interactive, so scripted/CI runs never block on a prompt.
    if not args.no_open and sys.stdin.isatty():
        print("\nOptional: organise loose files, find duplicates, "
              "relocate a heavy folder, or merge folders into one "
              "-- each shows a plan "
              "first and only moves anything after you type APPLY.")
        try:
            offer = input("Type A for actions, or press Enter to "
                          "finish: ").strip()
        except EOFError:
            offer = ""
        if offer.lower() == "a":
            run_actions(work)
            return _finish(0, True)
    return _finish(0, args.no_pause)


def _finish(code: int, no_pause: bool) -> int:
    """Keep a double-clicked console open long enough to read."""
    if is_frozen() and not no_pause and sys.stdin.isatty():
        try:
            input("\nPress Enter to close...")
        except EOFError:
            pass
    return code


if __name__ == "__main__":
    raise SystemExit(main())
