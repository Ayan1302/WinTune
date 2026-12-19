"""Boot/startup analysis tests + static safety guards."""
import pathlib
import re
import unittest

from wintune_next.boot import (BOOT_MYTHS, analyse_boot,
                               classify_startup, format_boot_report)

ROOT = pathlib.Path(__file__).resolve().parent.parent


def entry(name, target=None, **kw):
    e = {"name": name, "target": target or name,
         "command": kw.pop("command", f'"{name}.exe"'),
         "source": kw.pop("source", "Registry (user)"),
         "enabled": kw.pop("enabled", True)}
    e.update(kw)
    return e


class ClassificationTests(unittest.TestCase):
    def test_launchers_are_disable_candidates(self):
        for name in ("Steam", "Discord", "Spotify", "RiotClient",
                     "Medal", "WallpaperEngine"):
            self.assertEqual(
                classify_startup(entry(name))["verdict"],
                "disable-candidate", name)

    def test_onedrive_and_vantage_are_caution_never_planned(self):
        for name in ("OneDrive", "LenovoVantage"):
            result = analyse_boot({"startup_entries": [entry(name)]})
            self.assertEqual(result["recommendations"], [], name)
            self.assertIn(name, result["protected_or_caution"])

    def test_protected_security_never_recommended(self):
        result = analyse_boot({"startup_entries": [
            entry("SecurityHealthSystray"),
            entry("MsMpEng")]})
        self.assertEqual(result["recommendations"], [])
        verdicts = {e["verdict"]
                    for e in result["startup_entries"]}
        self.assertEqual(verdicts, {"protected"})

    def test_updater_is_delay_candidate(self):
        self.assertEqual(
            classify_startup(entry("FooUpdater"))["verdict"],
            "delay-candidate")

    def test_unknown_is_investigate_not_bloat(self):
        self.assertEqual(
            classify_startup(entry("ZqxwThing"))["verdict"],
            "investigate")

    def test_disabled_entries_not_recommended(self):
        result = analyse_boot({"startup_entries": [
            entry("Steam", enabled=False)]})
        self.assertEqual(result["recommendations"], [])
        self.assertEqual(result["enabled_count"], 0)

    def test_recommendations_ranked_by_ram_with_estimate_honesty(self):
        result = analyse_boot({"startup_entries": [
            entry("Spotify", running=True, ram_mb=180),
            entry("Discord", running=True, ram_mb=420),
            entry("Steam", running=False, ram_mb=0)]})
        targets = [r["target"] for r in result["recommendations"]]
        self.assertEqual(targets, ["Discord", "Spotify", "Steam"])
        for r in result["recommendations"]:
            self.assertIn("estimate", r["evidence"])
            self.assertIn("journal undo", r["reversibility"])

    def test_boot_history_summary_and_fast_startup(self):
        result = analyse_boot({
            "last_boot": "2026-12-19T08:00:00",
            "uptime_hours": 14.0, "fast_startup": True,
            "boot_history": [{"boot_time_ms": 21000},
                             {"boot_time_ms": 19000},
                             {"boot_time_ms": 45000}],
            "startup_entries": []})
        self.assertEqual(result["boot_seconds_latest"], 21.0)
        self.assertEqual(result["boot_seconds_median"], 21.0)
        report = format_boot_report(result)
        self.assertIn("Fast Startup: on", report)
        self.assertIn("not flipped", report)

    def test_event_log_note_surfaced_honestly(self):
        result = analyse_boot({
            "event_log_note": "log unreadable; run as admin",
            "startup_entries": []})
        self.assertIn("run as admin", format_boot_report(result))

    def test_myths_cover_required_topics(self):
        text = " ".join(m["myth"] + m["truth"]
                        for m in BOOT_MYTHS).lower()
        for topic in ("registry cleaner", "services",
                      "boot booster", "fast startup", "msconfig"):
            self.assertIn(topic, text)


class StaticGuardTests(unittest.TestCase):
    def test_boot_ps1_has_no_service_or_kill_cmdlets(self):
        src = (ROOT / "lib" / "Boot.ps1").read_text(encoding="utf-8")
        for forbidden in ("Set-Service", "Stop-Service",
                          "Start-Service", "Stop-Process",
                          "sc.exe", "Remove-Item"):
            self.assertNotIn(forbidden, src, forbidden)

    def test_boot_ps1_reuses_journal_machinery_and_protected(self):
        src = (ROOT / "lib" / "Boot.ps1").read_text(encoding="utf-8")
        self.assertIn("Invoke-WTProcessReductionPlan", src)
        self.assertIn("Test-WTProcessProtected", src)
        self.assertIn("Diagnostics-Performance", src)
        self.assertIn("HiberbootEnabled", src)

    def test_no_unparenthesised_concat_format_in_powershell(self):
        # PowerShell gotcha (hit on real hardware in Boot.ps1 and
        # Duplicates.ps1): in  ("a {0}" + "b {1}") -f x, y  inside a
        # method call like $lines.Add((...) -f x, y), the commas split
        # method arguments, so -f only receives x and {1} throws a
        # FormatError. Concatenation + -f must be wrapped as a whole:
        # (("a {0}" + "b {1}") -f x, y). Guard every lib/collect file.
        concat_format = re.compile(
            r"""(["'])(?:(?!\1).)*?\1\s*\+\s*"""
            r"""(["'])(?:(?!\2).)*?\2"""
            r"""(?:\s*\+\s*(["'])(?:(?!\3).)*?\3)*"""
            r"""\s*\)\s*-f\b""", re.S)
        files = sorted((ROOT / "lib").glob("*.ps1")) + \
            sorted(ROOT.glob("collect-*.ps1"))
        self.assertTrue(files)
        for path in files:
            src = path.read_text(encoding="utf-8")
            for match in concat_format.finditer(src):
                before = src[:match.start()].rstrip()
                line = src[:match.start()].count("\n") + 1
                self.assertTrue(
                    before.endswith("((")
                    and not before.endswith(".Add(("),
                    f"{path.name}:{line}: concatenation + -f must be "
                    "wrapped as ((...) -f args); inside .Add(...) the "
                    "commas would split method arguments")

    def test_collector_is_read_only_and_warns_privacy(self):
        src = (ROOT / "collect-boot.ps1").read_text(encoding="utf-8")
        self.assertIn("PRIVACY", src)
        self.assertIn("boot-results.txt", src)
        self.assertNotIn("-Apply   # journal", src.split(
            "Applying (only after review)")[0])


if __name__ == "__main__":
    unittest.main()
