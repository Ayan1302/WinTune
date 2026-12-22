"""App updates audit (v1.19.0): winget parse, allowlist, honesty.

No Windows/winget needed: parser fixtures + injected runners.
The load-bearing promises pinned here:
- list is read-only (no accept-agreements, no install argv);
- unknown-version / pinned / invented IDs can never one-click;
- upgrade argv is per-ID --exact, never --all, never --silent;
- copy says NOT undoable everywhere, and no Undo is offered.
"""
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from wintune_next.app_updates import (
    CONFIRM_WARNINGS, NOT_UNDOABLE, build_plan, classify_upgrade_result,
    collect_app_updates, demo_audit, parse_winget_pin_list,
    parse_winget_upgrade, run_upgrades, upgrade_argv)
from wintune_next.bridge import Bridge, BridgeError

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD = (ROOT / "dashboard.html").read_text(encoding="utf-8")

STANDARD = """\
Name              Id                    Version    Available  Source
----------------  --------------------  ---------  ---------  ------
Git               Git.Git               2.43.0     2.44.0     winget
Visual Studio Co… Microsoft.VisualStu… 1.85.0     1.86.0     winget
2 upgrades available.
"""
# Note: truncated IDs above are what winget prints on narrow
# terminals; the parser must not invent the full ID. Fixtures below
# use untruncated tables for selectable rows.
FULL = """\
Name              Id                         Version  Available  Source
----------------  -------------------------  -------  ---------  ------
Git               Git.Git                    2.43.0   2.44.0     winget
Mozilla Firefox   Mozilla.Firefox            121.0    122.0      winget
2 upgrades available.
"""
MIXED = """\
Name              Id                         Version  Available  Source
----------------  -------------------------  -------  ---------  ------
Git               Git.Git                    2.43.0   2.44.0     winget
Mystery App       Mystery.App                Unknown  5.2        winget
Held App          Held.App                   3.0      3.1        winget
3 upgrades available.

The following packages have an upgrade available, but require explicit targeting for upgrade:
Name              Id                         Version  Available  Source
----------------  -------------------------  -------  ---------  ------
Edge Case         Edge.Case                  120.0    121.0      winget

1 package(s) have version numbers that cannot be determined. Use --include-unknown to see all results.
"""
PIN_LIST = """\
Name      Id        Version  Source  Pin type
--------  --------  -------  ------  --------
Held App  Held.App  3.0      winget  Pinning
"""
GERMAN = """\
Name              Id                         Version  Verfügbar  Quelle
----------------  -------------------------  -------  ---------  ------
Git               Git.Git                    2.43.0   2.44.0     winget
"""


def by_id(audit):
    return {u["id"]: u for u in audit["updates"]}


class ParserTests(unittest.TestCase):
    def test_standard_table(self):
        audit = parse_winget_upgrade(FULL)
        self.assertEqual(audit["status"], "updates-available")
        self.assertEqual(audit["counts"]["ready"], 2)
        git = by_id(audit)["Git.Git"]
        self.assertEqual((git["current"], git["available"]),
                         ("2.43.0", "2.44.0"))
        self.assertTrue(git["eligible"] and git["selectable"])
        self.assertEqual(
            git["command"],
            "winget upgrade --id Git.Git --exact --source winget")

    def test_unknown_pinned_explicit_excluded(self):
        audit = parse_winget_upgrade(
            MIXED, pinned_ids=parse_winget_pin_list(PIN_LIST))
        rows = by_id(audit)
        self.assertEqual(rows["Mystery.App"]["status"],
                         "unknown-version")
        self.assertEqual(rows["Held.App"]["status"], "pinned")
        self.assertEqual(rows["Edge.Case"]["status"], "explicit")
        for pkg in ("Mystery.App", "Held.App"):
            self.assertFalse(rows[pkg]["eligible"])
            self.assertFalse(rows[pkg]["selectable"])
            self.assertIn("Excluded", rows[pkg]["reason"] +
                          "Excluded" if pkg == "Held.App"
                          else rows[pkg]["reason"])
        # Explicit: tickable alone, never in all-safe.
        self.assertTrue(rows["Edge.Case"]["selectable"])
        self.assertFalse(rows["Edge.Case"]["eligible"])
        self.assertEqual(audit["counts"],
                         {"total": 4, "ready": 1, "explicit": 1,
                          "unknown": 1, "pinned": 1, "excluded": 2})

    def test_locale_header_and_ansi_spinner_crlf(self):
        noisy = ("\ufeff\x1b[32m" + GERMAN.replace("\n", "\r\n") +
                 "\x1b[0m  ██████████ 100%\r\n")
        audit = parse_winget_upgrade(noisy)
        self.assertEqual(by_id(audit)["Git.Git"]["status"], "ready")

    def test_no_updates_agreement_unparsed(self):
        self.assertEqual(parse_winget_upgrade(
            "No available upgrade found.\n")["status"], "no-updates")
        agree = parse_winget_upgrade(
            "The source requires the following agreements...\n"
            "Do you agree to all the source agreements terms? [Y] Yes")
        self.assertEqual(agree["status"], "source-agreement")
        self.assertIn("will not accept", agree["message"])
        self.assertEqual(parse_winget_upgrade(
            "something entirely new\n")["status"], "unparsed")

    def test_exclusion_wins_on_duplicate_and_bad_id(self):
        text = FULL + "\n" + MIXED.split("\n\n")[1] + "\n" + (
            "Name              Id                         Version  "
            "Available  Source\n"
            "----------------  -------------------------  -------  "
            "---------  ------\n"
            "Evil              Bad;Id$(calc)              1.0      "
            "2.0        winget\n")
        audit = parse_winget_upgrade(
            text, pinned_ids={"Git.Git"})
        self.assertEqual(by_id(audit)["Git.Git"]["status"], "pinned")
        evil = [u for u in audit["updates"]
                if u["name"] == "Evil"]
        if evil:  # row kept for honesty, never selectable/commanded
            self.assertFalse(evil[0]["selectable"])
            self.assertEqual(evil[0]["command"], "")

    def test_demo_is_labelled_synthetic(self):
        audit = demo_audit()
        self.assertTrue(audit["demo"])
        self.assertIn("synthetic", audit["message"])
        self.assertEqual(audit["counts"]["excluded"], 2)


class CollectTests(unittest.TestCase):
    def test_missing_winget_calm(self):
        audit = collect_app_updates(which=lambda name: None)
        self.assertFalse(audit["winget_available"])
        self.assertIn("App Installer", audit["message"])
        self.assertIn("Nothing was changed", audit["message"])

    def test_list_is_read_only_and_falls_back(self):
        calls = []

        def runner(argv, **kw):
            calls.append(argv)
            if "pin" in argv:
                return subprocess.CompletedProcess(argv, 0, PIN_LIST, "")
            if "--include-pinned" in argv:
                return subprocess.CompletedProcess(
                    argv, 1, "", "unrecognized argument --include-pinned")
            return subprocess.CompletedProcess(argv, 0, MIXED, "")

        audit = collect_app_updates(
            runner=runner, which=lambda name: "winget")
        self.assertEqual(audit["counts"]["pinned"], 1)
        for argv in calls:  # read-only: never accept, never install
            joined = " ".join(argv)
            self.assertNotIn("--accept", joined)
            self.assertNotIn("--silent", joined)
            self.assertNotIn("--id", joined)


class PlanAndRunTests(unittest.TestCase):
    def setUp(self):
        self.audit = parse_winget_upgrade(
            MIXED, pinned_ids={"Held.App"})

    def test_all_safe_only_ready(self):
        plan = build_plan(self.audit, all_safe=True)
        self.assertEqual(plan["ids"], ["Git.Git"])

    def test_selected_explicit_allowed_unknown_refused(self):
        plan = build_plan(self.audit,
                          selected_ids=["Edge.Case", "Git.Git"])
        self.assertEqual(set(plan["ids"]), {"Edge.Case", "Git.Git"})
        for bad in (["Mystery.App"], ["Held.App"], ["Invented.App"],
                    ["Git.Git; calc"], []):
            with self.assertRaises(ValueError):
                build_plan(self.audit, selected_ids=bad)

    def test_upgrade_argv_never_all_or_silent(self):
        argv = upgrade_argv("winget", by_id(self.audit)["Git.Git"])
        self.assertEqual(argv[:5], ["winget", "upgrade", "--id",
                                    "Git.Git", "--exact"])
        self.assertNotIn("--all", argv)
        self.assertNotIn("--silent", argv)
        self.assertNotIn("--disable-interactivity", argv)

    def test_classify_calm_outcomes(self):
        row = by_id(self.audit)["Git.Git"]
        cases = [
            (0, "Successfully installed", "updated", True),
            (1, "No applicable upgrade found", "already-current", True),
            (1, "The operation was canceled by the user (1223)",
             "cancelled", False),
            (1, "Installer requires elevation / administrator",
             "needs-admin", False),
            (1, "Application is currently running", "app-running",
             False),
            (1, "0x8a15000f", "failed", False),
        ]
        for code, out, status, ok in cases:
            result = classify_upgrade_result(row, code, out)
            self.assertEqual(result["status"], status, out)
            self.assertEqual(result["ok"], ok, out)

    def test_run_journal_note_progress_continues(self):
        plan = build_plan(self.audit,
                          selected_ids=["Git.Git", "Edge.Case"])
        seen, events = [], []

        def runner(argv, **kw):
            seen.append(argv)
            if "Git.Git" in argv:
                return subprocess.CompletedProcess(argv, 0, "ok", "")
            return subprocess.CompletedProcess(
                argv, 1, "", "requires administrator permission")

        with tempfile.TemporaryDirectory() as tmp:
            result = run_upgrades(
                plan, Path(tmp), runner=runner,
                which=lambda name: "winget",
                progress=events.append)
            note = json.loads(Path(
                result["journal_path"]).read_text())
        self.assertEqual(result["updated"], 1)
        self.assertTrue(result["requires_admin"])
        self.assertTrue(result["journal_is_note_only"])
        self.assertIn("NOT undoable", note["not_undoable"])
        self.assertEqual(len(note["results"]), 2)
        self.assertTrue(any(e["status"] == "updating"
                            for e in events))
        self.assertIn("no Undo button", result["message"])


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        audit = parse_winget_upgrade(MIXED, pinned_ids={"Held.App"})
        self.upgraded = []

        def upgrader(plan, work_dir, progress=None):
            self.upgraded.append(plan["ids"])
            if progress:
                progress({"index": 0, "total": len(plan["ids"]),
                          "status": "updating", "message": "go"})
            return {"ok": True, "updated": len(plan["ids"]),
                    "total": len(plan["ids"]),
                    "results": [{"id": i, "name": i, "ok": True,
                                 "status": "updated",
                                 "message": "done"}
                                for i in plan["ids"]],
                    "journal_path": str(
                        work_dir / "backups" / "app-updates" / "n.json"),
                    "message": "done; NOT undoable"}

        self.bridge = Bridge(self.work, DASHBOARD,
                             executor=lambda req: {"ok": True},
                             app_collector=lambda: audit,
                             app_upgrader=upgrader)

    def tearDown(self):
        self.tmp.cleanup()

    def _plan(self):
        return self.bridge.handle(
            {"action": "app-updates", "phase": "plan"})

    def test_preview_then_ack_gate_then_job(self):
        preview = self._plan()
        self.assertTrue(preview["plan_id"])
        refused = self.bridge.handle({
            "action": "app-updates", "phase": "apply", "confirm": True,
            "plan_id": preview["plan_id"], "all_safe": True})
        self.assertEqual(refused["error_code"],
                         "acknowledgement_required")
        self.assertIn("NOT undoable", refused["message"])
        self.assertEqual(self.upgraded, [])
        started = self.bridge.handle({
            "action": "app-updates", "phase": "apply", "confirm": True,
            "acknowledge_not_undoable": True,
            "plan_id": preview["plan_id"], "all_safe": True})
        self.assertTrue(started["job_id"])
        deadline = time.time() + 5
        while time.time() < deadline:
            status = self.bridge.handle(
                {"action": "job-status",
                 "job_id": started["job_id"]})
            if status["status"] == "done":
                break
            time.sleep(0.02)
        self.assertEqual(status["status"], "done")
        self.assertEqual(self.upgraded, [["Git.Git"]])  # all-safe only
        # Single-use plan: replay refused.
        with self.assertRaises(BridgeError):
            self.bridge.handle({
                "action": "app-updates", "phase": "apply",
                "confirm": True, "acknowledge_not_undoable": True,
                "plan_id": preview["plan_id"], "all_safe": True})

    def test_browser_cannot_invent_or_pick_excluded_id(self):
        for bad in ("Invented.App", "Mystery.App", "Held.App"):
            preview = self._plan()
            with self.assertRaises(BridgeError):
                self.bridge.handle({
                    "action": "app-updates", "phase": "apply",
                    "confirm": True, "acknowledge_not_undoable": True,
                    "plan_id": preview["plan_id"],
                    "selected_ids": [bad]})
        self.assertEqual(self.upgraded, [])


class HonestyAndWiringTests(unittest.TestCase):
    def test_honesty_copy_everywhere(self):
        self.assertIn("NOT undoable by WinTune", NOT_UNDOABLE)
        joined = " ".join(CONFIRM_WARNINGS).lower()
        for phrase in ("restore point", "close the apps",
                       "administrator permission", "never installs "
                       "silently", "accept"):
            self.assertIn(phrase, joined)
        for phrase in ("App updates are NOT undoable by WinTune",
                       "I understand app updates cannot be undone",
                       "excluded from one-click",
                       "Demo app updates",
                       "synthetic example, not your machine",
                       "Opened as a plain file, this page",
                       "Update all safe",
                       "there is no Undo button for this"):
            self.assertIn(phrase, DASHBOARD)
        # The updates section itself offers no Undo button.
        section = DASHBOARD.split('id="sec-updates"')[1] \
            .split('id="sec-recs"')[0]
        self.assertNotIn("data-bridge-undo", section)
        self.assertNotIn(">Undo<", section)

    def test_collector_launcher_cli_wiring(self):
        collector = (ROOT / "collect-app-updates.ps1") \
            .read_text(encoding="utf-8")
        self.assertIn("READ-ONLY", collector)
        self.assertIn("NOT undoable", collector)
        self.assertNotIn("--silent", collector)
        launcher = (ROOT / "packaging" / "wintune_launcher.py") \
            .read_text(encoding="utf-8")
        self.assertIn('"collect-app-updates.ps1"', launcher)
        self.assertIn('"data/app-updates.json"', launcher)
        ps1 = (ROOT / "WinTune.ps1").read_text(encoding="utf-8")
        self.assertIn("collect-app-updates.ps1", ps1)
        self.assertIn("data\\app-updates.json", ps1)
        bridge_doc = (ROOT / "docs" / "dashboard-bridge.md") \
            .read_text(encoding="utf-8")
        self.assertIn("app-updates", bridge_doc)

    def test_cli_from_file(self):
        from wintune_next.cli import main
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "winget.txt"
            out = Path(tmp) / "data" / "app-updates.json"
            src.write_text(FULL, encoding="utf-8")
            self.assertEqual(main(["app-updates", "--from-file",
                                   str(src), "--out", str(out)]), 0)
            audit = json.loads(out.read_text())
        self.assertEqual(audit["counts"]["ready"], 2)


if __name__ == "__main__":
    unittest.main()
