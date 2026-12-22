"""Declarative profile wintune.json (v1.21.0).

Schema strictness, export redaction, import preview diff,
journal-first apply with calm partial failure, undo, bridge
grouping, CLI, and dashboard degrade -- all without Windows.
"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from wintune_next.bridge import Bridge, BridgeError
from wintune_next.cli import main as cli_main
from wintune_next.declarative_profile import (
    ProfileError, apply_import, build_profile,
    collect_current_state, convert_legacy_config, example_profile,
    install_apps, load_profile_text, parse_powercfg_active,
    parse_winget_list, plan_import, profile_to_text, undo_import,
    validate_profile)
from wintune_next.storage import documents_plan

ROOT = Path(__file__).resolve().parent.parent


def profile(**settings):
    base = {"schema_version": 1, "kind": "wintune-profile",
            "name": "Test setup", "settings": settings}
    return base


def current(**settings):
    return {"settings": settings, "apps": [], "warnings": [],
            "sources": []}


class SchemaTests(unittest.TestCase):
    def test_example_profile_is_valid(self):
        check = validate_profile(example_profile())
        self.assertTrue(check["valid"], check["problems"])

    def test_unknown_keys_refused_everywhere(self):
        bad = profile(network={"dns_servers": ["1.1.1.1"],
                               "dns_serverz": ["9.9.9.9"]},
                      netwrok={})
        bad["surprise"] = True
        check = validate_profile(bad)
        self.assertFalse(check["valid"])
        joined = " ".join(check["problems"])
        self.assertIn("unknown top-level key 'surprise'", joined)
        self.assertIn("unknown settings section 'netwrok'", joined)
        self.assertIn("settings.network.dns_serverz", joined)
        self.assertIn("refused, not ignored", joined)

    def test_wrong_kind_and_version_refused(self):
        bad = profile(power={"plan": "balanced"})
        bad["kind"] = "something-else"
        bad["schema_version"] = 99
        problems = validate_profile(bad)["problems"]
        self.assertTrue(any("kind must be" in p for p in problems))
        self.assertTrue(any("schema_version must be 1" in p
                            for p in problems))

    def test_empty_profile_refused(self):
        self.assertFalse(validate_profile(profile())["valid"])

    def test_secrets_ssid_paths_and_email_refused(self):
        for settings in (
                {"network": {"ssid": "HomeWifi"}},
                {"startup": {"keep_patterns": [r"C:\Users\ayan\app"]}},
                {"preferences": {"boot_target_sec": 60}},
        ):
            bad = profile(**settings)
            if "preferences" in settings:
                bad["name"] = "ayan@example.com"
            self.assertFalse(validate_profile(bad)["valid"], bad)

    def test_protected_startup_disable_refused(self):
        for pat in ("SecurityHealth*", "*Defender*", "MsMpEng",
                    "*Windows Update*"):
            bad = profile(startup={"disable_patterns": [pat]})
            self.assertFalse(validate_profile(bad)["valid"], pat)

    def test_startup_overlap_refused(self):
        bad = profile(startup={"disable_patterns": ["ChatApp"],
                               "keep_patterns": ["ChatApp"]})
        self.assertFalse(validate_profile(bad)["valid"])

    def test_organiser_cannot_weaken_protection(self):
        bad = profile(organiser={
            "targets": ["downloads"], "layout": "Organised/<Category>/<Year>",
            "categories": {"PDFs": [".pdf"]},
            "skip_shortcuts": False, "skip_system_files": True})
        self.assertFalse(validate_profile(bad)["valid"])
        bad2 = profile(organiser={"targets": [r"D:\Downloads"]})
        self.assertFalse(validate_profile(bad2)["valid"])

    def test_organiser_duplicate_extension_refused(self):
        bad = profile(organiser={"categories": {
            "PDFs": [".pdf"], "Docs": [".pdf"]}})
        problems = validate_profile(bad)["problems"]
        self.assertTrue(any("one home per extension" in p
                            for p in problems))

    def test_dns_validation_and_private_warning(self):
        self.assertFalse(validate_profile(profile(
            network={"dns_servers": ["not-an-ip"]}))["valid"])
        self.assertFalse(validate_profile(profile(
            network={"dns_servers": ["127.0.0.1"]}))["valid"])
        check = validate_profile(profile(
            network={"dns_servers": ["192.168.1.53"]}))
        self.assertTrue(check["valid"])
        self.assertTrue(any("private/local" in w
                            for w in check["warnings"]))
        self.assertTrue(validate_profile(profile(
            network={"dns_servers": "automatic"}))["valid"])

    def test_winget_ids_validated(self):
        bad = profile(power={"plan": "balanced"})
        bad["apps"] = {"winget_ids": ["Git", "Git.Git", "Git.Git"]}
        self.assertFalse(validate_profile(bad)["valid"])

    def test_restore_point_cannot_be_removed(self):
        bad = profile(preferences={"create_restore_point": False})
        self.assertFalse(validate_profile(bad)["valid"])

    def test_load_rejects_bad_json_and_oversize(self):
        with self.assertRaises(ProfileError):
            load_profile_text("{nope")
        with self.assertRaises(ProfileError):
            load_profile_text("x" * (300 * 1024))
        with self.assertRaises(ProfileError):
            load_profile_text("")

    def test_legacy_config_converts_with_warning(self):
        legacy = {"power": {"plan": "gaming-ish"},
                  "startup": {"disable": ["*Updater*"],
                              "keep": ["OneDrive"]},
                  "apps": {"install": ["Git.Git"]},
                  "network": {"endpoints": ["game=1.2.3.4"]}}
        converted = convert_legacy_config(legacy)
        # Invalid plan + endpoints (IPs) never carry over.
        self.assertNotIn("power", converted["settings"])
        self.assertNotIn("1.2.3.4", json.dumps(converted))
        loaded, warnings = load_profile_text(json.dumps(legacy))
        self.assertEqual(loaded["kind"], "wintune-profile")
        self.assertTrue(any("legacy" in w for w in warnings))


class ExportTests(unittest.TestCase):
    def state(self):
        return {"settings": {
            "network": {"dns_servers": ["192.168.1.1", "1.1.1.1"],
                        "network_profile": "Private",
                        "nic_allow_turn_off": False,
                        "ssid": "SecretHomeWifi",
                        "gateway": "192.168.1.254",
                        "interface": "Wi-Fi"},
            "power": {"plan": "balanced", "fast_startup": False},
            "startup": {
                "disable_patterns": ["ChatApp", "SecurityHealth*",
                                     r"C:\Users\ayan\evil"],
                "keep_patterns": ["OneDrive"]},
        }, "apps": ["Git.Git"], "warnings": [], "sources": ["test"],
            "username": "ayan", "computer": "AYAN-LAPTOP"}

    def test_export_redacts_by_construction(self):
        out = build_profile(self.state())
        text = profile_to_text(out["profile"])
        for leaked in ("SecretHomeWifi", "192.168.1.1",
                       "192.168.1.254", "ayan", "AYAN-LAPTOP",
                       "SecurityHealth", "C:\\\\Users"):
            self.assertNotIn(leaked, text)
        self.assertIn("1.1.1.1", text)
        self.assertNotIn("apps", out["profile"])
        self.assertTrue(any("Private/router DNS" in n
                            for n in out["omitted"]))
        # Round-trips through strict import validation.
        loaded, _ = load_profile_text(text)
        self.assertEqual(loaded["settings"]["network"]
                         ["dns_servers"], ["1.1.1.1"])

    def test_export_opt_ins(self):
        out = build_profile(self.state(), include_apps=True,
                            include_private_dns=True)
        self.assertEqual(out["profile"]["apps"]["winget_ids"],
                         ["Git.Git"])
        self.assertIn("192.168.1.1", out["profile"]["settings"]
                      ["network"]["dns_servers"])

    def test_collect_current_state_from_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "wintune.json").write_text(json.dumps({
                "power": {"plan": "power-saver"},
                "startup": {"disable": ["*Updater*"], "keep": []},
                "apps": {"install": ["Git.Git"]}}))
            (work / "data").mkdir()
            (work / "data" / "network-audit.json").write_text(
                json.dumps({
                    "dns": {"servers": ["9.9.9.9"]},
                    "network_profile": "Public",
                    "nic": {"allow_turn_off": True},
                    "game_mode": True, "gateway": "10.0.0.1",
                    "wifi": {"ssid": "Nope"}}))
            (work / "data" / "boot-audit.json").write_text(
                json.dumps({"fast_startup": True,
                            "startup_entries": [
                                {"name": "ChatApp", "enabled": False,
                                 "verdict": "disable-candidate"},
                                {"name": "OneDrive", "enabled": False,
                                 "verdict": "caution"}]}))
            state = collect_current_state(work, which=lambda _: None)
            s = state["settings"]
            self.assertEqual(s["network"]["dns_servers"], ["9.9.9.9"])
            self.assertEqual(s["power"]["plan"], "power-saver")
            self.assertTrue(s["power"]["fast_startup"])
            self.assertIn("ChatApp",
                          s["startup"]["disable_patterns"])
            self.assertNotIn("OneDrive",
                             s["startup"]["disable_patterns"])
            self.assertNotIn("Nope", json.dumps(state))

    def test_collect_missing_audit_degrades_with_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = collect_current_state(tmp, which=lambda _: None)
            self.assertTrue(any("No network audit" in w
                                for w in state["warnings"]))
            self.assertIn("organiser", state["settings"])

    def test_parsers(self):
        self.assertEqual(parse_powercfg_active(
            "Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e "
            "(Balanced)"), "balanced")
        self.assertIsNone(parse_powercfg_active("no guid"))
        ids = parse_winget_list(
            "Git Git.Git 2.4 winget\n"
            "Runtime Microsoft.VCLibs.140 1.0 winget\n"
            "Code Microsoft.VisualStudioCode 1.9 winget\n")
        self.assertEqual(ids, ["Git.Git",
                               "Microsoft.VisualStudioCode"])


class PlanTests(unittest.TestCase):
    def test_plan_groups_admin_and_defaults(self):
        plan = plan_import(example_profile(), current(
            network={"dns_servers": ["192.168.1.1"],
                     "network_profile": "Public",
                     "nic_allow_turn_off": True},
            power={"plan": "balanced"}))
        self.assertTrue(plan["valid"])
        groups = {g["group"] for g in plan["groups"]}
        self.assertEqual(groups, {"admin", "system", "preferences",
                                  "apps"})
        by_id = {i["id"]: i for i in plan["items"]}
        self.assertTrue(by_id["network.dns_servers"]["needs_admin"])
        self.assertTrue(by_id["network.dns_servers"]
                        ["default_selected"])
        # Private + apps: present but unticked by default.
        self.assertFalse(by_id["network.network_profile"]
                         ["default_selected"])
        self.assertFalse(by_id["apps.winget_ids"]
                         ["default_selected"])
        self.assertFalse(by_id["apps.winget_ids"]["undoable"])
        self.assertEqual(by_id["power.plan"]["status"], "already")
        self.assertTrue(plan["requires_admin"])

    def test_plan_converged(self):
        prof = profile(power={"plan": "balanced"})
        plan = plan_import(prof, current(power={"plan": "balanced"}))
        self.assertEqual(plan["change_count"], 0)
        self.assertIn("already matches", plan["message"])

    def test_plan_invalid_profile_refused(self):
        plan = plan_import({"kind": "nope"}, current())
        self.assertFalse(plan["valid"])
        self.assertEqual(plan["items"], [])


class ApplyUndoTests(unittest.TestCase):
    def prof(self):
        return profile(
            network={"dns_servers": ["1.1.1.1"]},
            organiser={"targets": ["downloads"],
                       "layout": "Organised/<Category>/<Year>",
                       "categories": {"PDFs": [".pdf"]},
                       "skip_shortcuts": True,
                       "skip_system_files": True})

    def test_apply_journal_first_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            seen = {}

            def executor(item):
                journals = list((Path(tmp) / "backups" / "profile")
                                .glob("profile-*.json"))
                seen["journal_existed_first"] = bool(journals)
                return {"ok": True, "message": "dns done",
                        "journal_path": "sys.json"}
            out = apply_import(
                self.prof(), current(network={
                    "dns_servers": ["9.9.9.9"]}),
                ["organiser.rules", "network.dns_servers"], tmp,
                system_executor=executor)
            self.assertTrue(seen["journal_existed_first"])
            self.assertTrue(all(r["ok"] for r in out["results"]))
            prefs = Path(tmp) / "backups" / "profile" / \
                "applied-preferences.json"
            self.assertTrue(prefs.is_file())
            undone = []

            def system_undo(entry):
                undone.append(entry["id"])
                return {"ok": True, "message": "restored"}
            back = undo_import(out["journal_path"], tmp,
                               system_undo=system_undo)
            self.assertEqual(undone, ["network.dns_servers"])
            self.assertTrue(all(r["ok"] for r in back["results"]))
            self.assertFalse(prefs.exists())
            again = undo_import(out["journal_path"], tmp,
                                system_undo=system_undo)
            self.assertIn("already undone", again["message"])

    def test_partial_failure_is_calm(self):
        with tempfile.TemporaryDirectory() as tmp:
            def executor(item):
                raise RuntimeError("adapter vanished")
            out = apply_import(
                self.prof(), current(), 
                ["organiser.rules", "network.dns_servers"], tmp,
                system_executor=executor)
            by_id = {r["id"]: r for r in out["results"]}
            self.assertTrue(by_id["organiser.rules"]["ok"])
            self.assertFalse(by_id["network.dns_servers"]["ok"])
            self.assertIn("not affected",
                          by_id["network.dns_servers"]["message"])
            self.assertIn("1 of 2", out["message"])

    def test_apps_need_acknowledgement_and_not_undone(self):
        prof = profile(power={"plan": "balanced"})
        prof["apps"] = {"winget_ids": ["Git.Git"]}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ProfileError):
                apply_import(prof, current(), ["apps.winget_ids"],
                             tmp)
            out = apply_import(
                prof, current(), ["apps.winget_ids"], tmp,
                acknowledge_apps=True,
                app_installer=lambda ids: [
                    {"id": i, "ok": True, "status": "installed",
                     "message": f"{i} installed."} for i in ids])
            self.assertTrue(out["results"][0]["ok"])
            back = undo_import(out["journal_path"], tmp)
            self.assertFalse(back["results"][0]["ok"])
            self.assertIn("not uninstalled",
                          back["results"][0]["message"])

    def test_unknown_selection_and_already_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ProfileError):
                apply_import(self.prof(), current(), ["nope"], tmp)
            out = apply_import(
                profile(power={"plan": "balanced"}),
                current(power={"plan": "balanced"}),
                ["power.plan"], tmp)
            self.assertIsNone(out["journal_path"])
            self.assertIn("already match", out["message"])

    def test_undo_outside_journal_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / "evil.json"
            outside.write_text(json.dumps(
                {"kind": "profile-import", "entries": []}))
            with self.assertRaises(ProfileError):
                undo_import(outside, tmp)

    def test_install_apps_argv_never_silent(self):
        calls = []

        class Proc:
            returncode = 0
            stdout = "installed"
            stderr = ""

        def runner(argv, **kw):
            calls.append(argv)
            return Proc()
        results = install_apps(["Git.Git"], runner=runner,
                               which=lambda _: "winget")
        self.assertTrue(results[0]["ok"])
        self.assertEqual(calls[0][1:5],
                         ["install", "--id", "Git.Git", "--exact"])
        self.assertNotIn("--silent", calls[0])
        self.assertNotIn("--all", calls[0])
        missing = install_apps(["Git.Git"], which=lambda _: None)
        self.assertFalse(missing[0]["ok"])

    def test_organiser_categories_drive_plan(self):
        plan = documents_plan(
            {"root": r"C:\Users\x\Documents", "loose_files": [
                {"path": r"C:\Users\x\Documents\a.pdf"},
                {"path": r"C:\Users\x\Documents\b.xyz"}]},
            categories={"Reading": [".pdf"]})
        cats = {m["category"] for m in plan["moves"]}
        self.assertEqual(cats, {"Reading", "Other"})


class BridgeTests(unittest.TestCase):
    def make_bridge(self, tmp, elevated=False):
        calls = []

        def executor(request):
            calls.append(request)
            if request["action"] == "profile" and \
                    request["phase"] == "state":
                return {"ok": True, "state": {"settings": {
                    "network": {"dns_servers": ["9.9.9.9"],
                                "network_profile": "Public",
                                "nic_allow_turn_off": True}},
                    "sources": ["live"]}}
            if request["phase"] == "apply-item":
                return {"ok": True, "message": "applied",
                        "journal_path": str(
                            Path(tmp) / "backups" / "profile-system"
                            / "x.json")}
            if request["phase"] == "undo-item":
                return {"ok": True, "message": "restored"}
            return {"ok": False, "message": "unknown"}
        bridge = Bridge(Path(tmp), "/*__WINTUNE_BRIDGE__*/null",
                        executor=executor, elevated=elevated,
                        relaunch_elevated=lambda: None)
        return bridge, calls

    def test_bridge_export_redacted_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge, _ = self.make_bridge(tmp)
            out = bridge.handle({"action": "profile",
                                 "phase": "export", "params": {}})
            self.assertEqual(out["filename"], "wintune.json")
            self.assertIn("9.9.9.9", out["profile_text"])
            self.assertNotIn("apps", out["profile"])
            with self.assertRaises(BridgeError):
                bridge.handle({"action": "profile",
                               "phase": "export",
                               "params": {"surprise": True}})

    def test_bridge_plan_apply_admin_grouping_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge, calls = self.make_bridge(tmp, elevated=False)
            plan = bridge.handle({
                "action": "profile", "phase": "plan",
                "profile_text": profile_to_text(example_profile())})
            self.assertTrue(plan["plan_id"])
            self.assertTrue(plan["admin_blocked"])
            # Admin-only apply: refused, preview NOT consumed.
            refusal = bridge.handle({
                "action": "profile", "phase": "apply",
                "confirm": True, "plan_id": plan["plan_id"],
                "selected_ids": ["network.dns_servers"]})
            self.assertFalse(refusal["ok"])
            self.assertTrue(refusal["requires_admin"])
            # Mixed apply: preferences land, admin skipped calmly.
            out = bridge.handle({
                "action": "profile", "phase": "apply",
                "confirm": True, "plan_id": plan["plan_id"],
                "selected_ids": ["preferences.thresholds",
                                 "network.dns_servers"]})
            by_id = {r["id"]: r for r in out["results"]}
            self.assertTrue(by_id["preferences.thresholds"]["ok"])
            self.assertEqual(by_id["network.dns_servers"]["status"],
                             "needs-admin")
            self.assertTrue(out["journal_path"])
            # Undo restores preferences.
            back = bridge.handle({
                "action": "profile", "phase": "undo",
                "confirm": True,
                "journal_path": out["journal_path"]})
            self.assertTrue(any(r["ok"] for r in back["results"]))

    def test_bridge_invalid_profile_and_tamper_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge, _ = self.make_bridge(tmp, elevated=True)
            with self.assertRaises(BridgeError):
                bridge.handle({"action": "profile", "phase": "plan",
                               "profile_text": '{"kind":"x"}'})
            plan = bridge.handle({
                "action": "profile", "phase": "plan",
                "profile_text": profile_to_text(example_profile())})
            with self.assertRaises(BridgeError):
                bridge.handle({
                    "action": "profile", "phase": "apply",
                    "confirm": True, "plan_id": plan["plan_id"],
                    "selected_ids": ["evil.item"]})


class CliAndDashboardTests(unittest.TestCase):
    def test_cli_export_validate_plan_apply_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            prof = profile(organiser={
                "targets": ["downloads"],
                "layout": "Organised/<Category>/<Year>",
                "categories": {"PDFs": [".pdf"]},
                "skip_shortcuts": True, "skip_system_files": True})
            src = work / "wintune.json"
            src.write_text(profile_to_text(prof))
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(cli_main([
                    "declarative-profile", "validate",
                    "--work-dir", tmp, "--file", str(src)]), 0)
                self.assertEqual(cli_main([
                    "declarative-profile", "plan",
                    "--work-dir", tmp, "--file", str(src)]), 0)
                # Apply without --confirm refuses.
                self.assertEqual(cli_main([
                    "declarative-profile", "apply",
                    "--work-dir", tmp, "--file", str(src),
                    "--defaults"]), 1)
                self.assertEqual(cli_main([
                    "declarative-profile", "apply",
                    "--work-dir", tmp, "--file", str(src),
                    "--defaults", "--confirm"]), 0)
            self.assertIn("Profile OK", buf.getvalue())
            journals = list((work / "backups" / "profile")
                            .glob("profile-*.json"))
            self.assertEqual(len(journals), 1)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli_main([
                    "declarative-profile", "undo",
                    "--work-dir", tmp, "--confirm",
                    "--journal", str(journals[0])]), 0)
                # Export refuses overwrite without --force.
                self.assertEqual(cli_main([
                    "declarative-profile", "export",
                    "--work-dir", tmp, "--out", str(src)]), 1)
                self.assertEqual(cli_main([
                    "declarative-profile", "export",
                    "--work-dir", tmp, "--out",
                    str(work / "exported.json")]), 0)

    def test_dashboard_profile_tab_and_degrade(self):
        html = (ROOT / "dashboard.html").read_text(encoding="utf-8")
        for needle in ('id="sec-profile"', 'href="#profile"',
                       "data-profile-export", "data-profile-file",
                       "data-profile-preview", "data-profile-apply",
                       "data-profile-undo", "renderProfile()",
                       "declarative-profile export",
                       "not undoable by WinTune",
                       "Opened as a plain file"):
            self.assertIn(needle, html)

    def test_powershell_profile_surface_allowlisted(self):
        ps = (ROOT / "bridge-actions.ps1").read_text(
            encoding="utf-8")
        for needle in ("Invoke-WTBridgeProfile",
                       "backups\\profile-system",
                       "'network.dns_servers'",
                       "Get-WTBridgeProfileState"):
            self.assertIn(needle, ps)
        # State export must not read SSID/gateway into the result.
        state_fn = ps.split("function Get-WTBridgeProfileState")[1] \
            .split("function Invoke-WTBridgeProfileApplyItem")[0]
        self.assertNotIn("ssid", state_fn.lower())
        self.assertNotIn("gateway", state_fn.lower())

    def test_docs_example_profile_valid(self):
        doc = (ROOT / "docs" / "declarative-profile.md").read_text(
            encoding="utf-8")
        block = doc.split("```json")[1].split("```")[0]
        loaded, _ = load_profile_text(block)
        self.assertEqual(loaded["kind"], "wintune-profile")
        example = json.loads((ROOT / "examples" /
                              "profile-wintune.json").read_text(
                                  encoding="utf-8"))
        self.assertTrue(validate_profile(example)["valid"])


if __name__ == "__main__":
    unittest.main()
