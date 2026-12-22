"""String guards for the PowerShell audit fixes.

No PowerShell runs in this environment, so these tests pin the
safety-critical shapes in the .ps1 sources: journal-before-move
ordering, identity re-checks, allowlists, and encoding. They are
regression guards, not a substitute for the Pester suites on
Windows.
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def ps_files():
    files = sorted((ROOT / "lib").glob("*.ps1"))
    files += sorted(ROOT.glob("collect-*.ps1"))
    files += [ROOT / name for name in
              ("actions.ps1", "bridge-actions.ps1", "commands.ps1",
               "WinTune.ps1")]
    return files


class TestCommonHelpers(unittest.TestCase):
    def test_atomic_json_and_unique_journal_and_quoting(self):
        common = read("lib/Common.ps1")
        self.assertIn("function Write-WTAtomicJson", common)
        self.assertIn("Move-Item -LiteralPath $tmp", common)
        self.assertIn("[guid]::NewGuid()", common)
        self.assertIn("function Get-WTUniqueJournalPath", common)
        self.assertIn("function ConvertTo-WTQuotedArgument", common)
        self.assertIn("""-replace "'", "''\"""", common)

    def test_ip_tryparse_strict(self):
        common = read("lib/Common.ps1")
        self.assertIn("[System.Net.IPAddress]::TryParse", common)
        self.assertIn("$parts.Count -ne 4", common)

    def test_all_get_content_utf8(self):
        for path in ps_files():
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"Get-Content\b", text):
                window = text[match.start():match.start() + 220]
                self.assertIn("-Encoding UTF8", window,
                              f"{path.name}: {window!r}")

    def test_journal_filenames_have_guid_suffix(self):
        for path in ps_files():
            text = path.read_text(encoding="utf-8")
            if path.name in ("Common.ps1", "Journal.ps1"):
                continue
            self.assertNotIn("yyyyMMdd-HHmmss-fff", text, path.name)

    def test_printed_undo_commands_are_quoted(self):
        for path in ps_files():
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(
                text, r"-JournalPath '\$",
                f"{path.name} prints an unescaped journal path")

    def test_ps_files_ascii(self):
        for path in ps_files():
            data = path.read_bytes()
            self.assertTrue(all(b < 128 for b in data), path.name)


class TestStorage(unittest.TestCase):
    def test_final_destination_journalled_before_move(self):
        text = read("lib/Storage.ps1")
        apply = text[text.index("function Invoke-WTStoragePlan"):]
        final = apply.index("$entry.to = $destination")
        journal = apply.index("Write-WTStorageJournal", final)
        move = apply.index("Move-Item -LiteralPath $entry.from", final)
        self.assertLess(final, journal)
        self.assertLess(journal, move)
        self.assertIn("$entry.size_bytes = [long]$sourceItem.Length",
                      apply)

    def test_undo_pending_landed_and_size_identity(self):
        text = read("lib/Storage.ps1")
        undo = text[text.index("function Undo-WTStoragePlan"):]
        self.assertIn("size differs from journal", undo)
        self.assertIn("NOT marked undone", undo)
        self.assertIn("$landed", undo)
        # applied=false must not short-circuit a landed pending entry
        self.assertNotIn("Journal was never applied", undo)

    def test_protected_user_paths(self):
        text = read("lib/Storage.ps1")
        self.assertIn("function Test-WTProtectedUserPath", text)
        self.assertIn("'appdata', '.ssh'", text)
        self.assertIn("Get-WTKnownFolderRoots", text)
        self.assertIn("Test-WTProtectedUserPath $normal", text)

    def test_canonical_dotdot(self):
        text = read("lib/Storage.ps1")
        self.assertIn("resolved", text)
        self.assertIn("$segment -eq '..'", text)


class TestMergeRelocate(unittest.TestCase):
    def test_merge_dest_dirs_and_junctions_taken(self):
        text = read("lib/MergeFolders.ps1")
        self.assertIn("destination-directory", text)
        self.assertIn("foreach ($dirRel in @($destWalk.dirs))", text)
        self.assertIn("$taken[$dirRel.ToLowerInvariant()] = $true", text)

    def test_merge_pre_move_leaf_check(self):
        text = read("lib/MergeFolders.ps1")
        self.assertIn("Pre-move leaf check", text)
        self.assertIn("Merge target appeared since preview", text)
        self.assertIn("changed size since preview", text)

    def test_merge_undo_only_created_dirs(self):
        text = read("lib/MergeFolders.ps1")
        self.assertIn("created_destination_directories", text)
        undo = text[text.index("function Undo-WTMergeFolders"):]
        self.assertNotIn("Join-Path ([string]$journal.destination)",
                         undo)

    def test_merge_protected(self):
        text = read("lib/MergeFolders.ps1")
        self.assertGreaterEqual(
            text.count("Test-WTProtectedUserPath"), 2)

    def test_relocate_dest_recheck_and_move_to_destination(self):
        text = read("lib/Relocate.ps1")
        self.assertIn("Destination appeared since preview", text)
        self.assertIn("-Destination $plan.destination", text)
        self.assertNotIn("-Destination $plan.destination_parent", text)
        self.assertIn("-Destination $journal.source", text)
        self.assertGreaterEqual(
            text.count("Test-WTProtectedUserPath"), 2)


class TestMaintainGameMode(unittest.TestCase):
    def test_maintain_junction_walk_and_canonical(self):
        text = read("lib/Maintain.ps1")
        self.assertNotIn("Get-ChildItem -LiteralPath $target -Recurse",
                         text)
        self.assertIn("Manual walk", text)
        self.assertIn("$segment -eq '..'", text)
        self.assertIn("WTMaintainProtectedPattern", text)
        self.assertIn("no longer a plain file at delete time", text)
        self.assertIn("changed since the plan was made", text)

    def test_gamemode_identity_and_guards(self):
        text = read("lib/GameMode.ps1")
        self.assertIn("function Test-WTGameModeProcessIdentity", text)
        self.assertIn("startTime", text)
        self.assertIn("identity-mismatch", text)
        self.assertIn("Game Mode is already active", text)
        self.assertIn("will not switch plans", text)
        self.assertIn("not active/closing", text)
        # identity re-checked at kill time, not only at close time
        self.assertGreaterEqual(
            text.count("Test-WTGameModeProcessIdentity $target"), 2)


class TestNetworkBridge(unittest.TestCase):
    def test_network_same_adapter_and_dhcp(self):
        text = read("lib/Network.ps1")
        apply = text[text.index("function Invoke-WTNetworkApply"):
                     text.index("function Undo-WTNetworkApply")]
        self.assertIn("Get-DnsClientServerAddress `\n                -InterfaceAlias $active.Name",
                      apply)
        self.assertIn("dhcp = $isDhcp", apply)
        self.assertIn("ResetServerAddresses", apply)
        self.assertNotIn("$audit.dns.servers", apply)
        self.assertIn("Test-WTIPAddressText", apply)

    def test_tracert_validation(self):
        text = read("lib/Network.ps1")
        self.assertIn("function Test-WTTracerouteTarget", text)
        self.assertIn("Refusing traceroute target", text)

    def test_bridge_phase_allowlist(self):
        text = read("bridge-actions.ps1")
        self.assertIn("function Test-WTBridgePhaseAllowed", text)
        self.assertIn("'undo'       = @('apply')", text)
        self.assertIn("Unknown action/phase", text)

    def test_bridge_ip_and_profile_journal_separator(self):
        text = read("bridge-actions.ps1")
        self.assertIn("Test-WTIPAddressText", text)
        self.assertNotIn("[0-9a-fA-F:.]+", text)
        self.assertIn("$allowedPrefix = $allowedDir.TrimEnd('\\') + '\\'",
                      text)


class TestLauncherCollectors(unittest.TestCase):
    def test_wintune_python_probe_and_fresh_embed(self):
        text = read("WinTune.ps1")
        self.assertIn("$env:WINTUNE_PYTHON", text)
        self.assertIn("'-m', 'wintune_next', '--version'", text)
        self.assertIn("WinTune version:", text)
        self.assertIn("$requiredFiles", text)
        self.assertIn("lib\\MergeFolders.ps1", text)
        self.assertIn("Fresh files only", text)
        self.assertIn("$stepExit", text)

    def test_commands_reports_missing(self):
        text = read("commands.ps1")
        self.assertIn("$missingLibs", text)
        self.assertIn("INCOMPLETE", text)

    def test_collectors_exit_stale_transcript(self):
        for name in ("collect-results.ps1",
                     "collect-memory-storage.ps1"):
            text = read(name)
            self.assertIn("TranscriptStarted", text, name)
            self.assertIn("only stop a transcript WE started", text,
                          name)
            self.assertIn("stale", text.lower(), name)
            self.assertIn(".stale", text, name)
            self.assertIn("$global:LASTEXITCODE", text, name)
        for name in ("collect-app-updates.ps1", "collect-battery.ps1",
                     "collect-boot.ps1", "collect-documents.ps1",
                     "collect-drive.ps1", "collect-duplicates.ps1",
                     "collect-merge.ps1", "collect-relocate.ps1"):
            text = read(name)
            self.assertIn("$global:LASTEXITCODE = 1", text, name)
            self.assertIn("$global:LASTEXITCODE = 0", text, name)

    def test_boot_verdict_name_collision(self):
        self.assertIn("function Get-WTBootVerdict",
                      read("lib/Boot.ps1"))
        nxt = read("lib/Next.ps1")
        self.assertIn("function Get-WTBootDurationVerdict", nxt)
        self.assertNotIn("function Get-WTBootVerdict", nxt)
        self.assertIn("Get-WTBootDurationVerdict",
                      read("tests/Next.Tests.ps1"))


class TestBootstrapAtomicJournals(unittest.TestCase):
    def test_bootstrap(self):
        text = read("lib/Bootstrap.ps1")
        self.assertIn("^[A-Za-z0-9][A-Za-z0-9_+-]*", text)
        self.assertIn("--source winget", text)
        self.assertIn("apps-partial-failed", text)
        self.assertIn("Bootstrap app installs failed", text)
        self.assertIn("Get-WTUniqueJournalPath", text)

    def test_atomic_journal_writers(self):
        for rel in ("lib/Storage.ps1", "lib/MergeFolders.ps1",
                    "lib/Relocate.ps1", "lib/Network.ps1",
                    "lib/Processes.ps1", "lib/Declarative.ps1",
                    "lib/Bootstrap.ps1", "bridge-actions.ps1"):
            self.assertIn("Write-WTAtomicJson", read(rel), rel)


if __name__ == "__main__":
    unittest.main()
