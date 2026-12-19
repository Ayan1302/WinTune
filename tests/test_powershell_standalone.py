"""Static guard: every WT-* function called in lib/*.ps1 must be defined
somewhere in lib/, and modules must be dot-sourced in a scope where
their functions survive.

Regression tests for two real-hardware finds:
- v1.0.0 standalone bug: the PowerShell modules called Get-WTMedian /
  Get-WTPath / Get-WTOpt / Get-WTConfig / Write-WTLog /
  Get-WTStartupEntries, which lived in the original WinTune's
  Common.ps1 and were never shipped -- so the first real-hardware run
  failed with "not recognized".
- v1.0.1 scope bug: collect-results.ps1 dot-sourced lib/Next.ps1 and
  lib/Network.ps1 inside an Invoke-Step scriptblock, so the functions
  were defined in that child scope and vanished when the step
  returned ("Modules loaded OK", then Invoke-WTNetwork "not
  recognized"). Dot-sourcing must happen at script top level (an
  `if` guard at top level is fine -- `if` creates no scope in
  PowerShell; functions and scriptblocks do).

PowerShell cannot run in cross-platform CI, but this scan can, and it
makes both classes of bug unshippable.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "lib"

FUNC_DEF = re.compile(r"(?im)^\s*function\s+([A-Za-z][\w-]*)")
WT_CALL = re.compile(r"\b([A-Z][A-Za-z]+-WT[A-Za-z]+)\b")


def strip_comments_and_strings(text: str) -> str:
    """Remove <# #> blocks, # line comments and quoted strings so that
    mentions in prose (e.g. a changelog note naming an old function) do
    not count as calls."""
    text = re.sub(r"<#.*?#>", "", text, flags=re.S)
    lines = []
    for line in text.splitlines():
        # Drop full-line comments; trailing comments are kept simple by
        # also cutting at ' #' when it is not inside a string we kept.
        if line.lstrip().startswith("#"):
            continue
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"'(?:[^']|'')*'", "''", text)
    text = re.sub(r'"(?:[^"`]|`.)*"', '""', text)
    return text


class TestPowerShellStandalone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = {p.name: p.read_text(encoding="utf-8", errors="replace")
                       for p in sorted(LIB.glob("*.ps1"))}
        cls.defined = {}
        for name, text in cls.sources.items():
            for match in FUNC_DEF.finditer(text):
                cls.defined.setdefault(match.group(1), []).append(name)

    def test_common_module_exists(self):
        self.assertIn("Common.ps1", self.sources)
        for helper in ("Get-WTMedian", "Get-WTPath", "Get-WTOpt",
                       "Get-WTConfig", "Write-WTLog", "Get-WTStartupEntries"):
            self.assertIn(helper, self.defined,
                          f"{helper} must be defined in lib/ (Common.ps1)")

    def test_every_called_wt_function_is_defined(self):
        missing = {}
        for name, text in self.sources.items():
            code = strip_comments_and_strings(text)
            for match in WT_CALL.finditer(code):
                fn = match.group(1)
                if fn not in self.defined:
                    missing.setdefault(fn, []).append(name)
        self.assertEqual(
            missing, {},
            "WT-* functions called but not defined in lib/ "
            f"(standalone breakage): {missing}")

    def test_modules_autoload_dependencies(self):
        # Each module that depends on helpers/siblings must dot-source
        # them when missing, so `. .\lib\Network.ps1` alone just works.
        expectations = {
            "Next.ps1": ["Common.ps1"],
            "Network.ps1": ["Common.ps1"],
            "ApplyGate.ps1": ["Common.ps1"],
            "Journal.ps1": ["Common.ps1", "ApplyGate.ps1"],
            "Declarative.ps1": ["Common.ps1", "ApplyGate.ps1"],
            "Bootstrap.ps1": ["Common.ps1", "Declarative.ps1"],
            "GameMode.ps1": ["Common.ps1", "ApplyGate.ps1", "Journal.ps1"],
            "Maintain.ps1": ["ApplyGate.ps1", "Journal.ps1"],
        }
        for module, deps in expectations.items():
            text = self.sources[module]
            for dep in deps:
                self.assertIn(dep, text,
                              f"{module} must auto-load {dep}")
                self.assertIn("Get-Command", text,
                              f"{module} must guard the {dep} load")

    def test_collect_results_script_present(self):
        script = ROOT / "collect-results.ps1"
        self.assertTrue(script.exists(),
                        "collect-results.ps1 must ship at repo root")
        text = script.read_text(encoding="utf-8", errors="replace")
        self.assertIn("results.txt", text)
        self.assertNotIn("-Apply", text,
                         "collect-results must stay read-only")

    @staticmethod
    def _clean_ps_lines(text):
        """Strip comments and string contents line by line.

        A small state machine (single/double quotes, '' and backtick
        escapes, # comments outside strings) -- regex stripping breaks
        on strings containing quotes or $(...) subexpressions.
        """
        cleaned = []
        for raw in text.splitlines():
            out = []
            i = 0
            quote = None
            while i < len(raw):
                ch = raw[i]
                if quote == "'":
                    if ch == "'" and raw[i + 1:i + 2] == "'":
                        i += 2
                        continue
                    if ch == "'":
                        quote = None
                        out.append("'")
                    i += 1
                    continue
                if quote == '"':
                    if ch == "`":
                        i += 2
                        continue
                    if ch == '"':
                        quote = None
                        out.append('"')
                    i += 1
                    continue
                if ch == "#":
                    break
                if ch in "'\"":
                    quote = ch
                    out.append(ch)
                    i += 1
                    continue
                out.append(ch)
                i += 1
            cleaned.append("".join(out))
        return cleaned

    @classmethod
    def dot_source_depths(cls, text):
        """(line, brace_depth) for each dot-source statement.

        Depth is the {} nesting at the start of the line, computed on
        comment/string-stripped code. Top level = 0; inside a top-level
        `if` guard = 1; inside a function/scriptblock = >= 1 with a
        function/scriptblock ancestor (collect-results must be 0).
        """
        results = []
        depth = 0
        for line in cls._clean_ps_lines(text):
            if re.match(r"\s*\.\s+\(?\s*Join-Path\b", line) or \
                    re.match(r"\s*\.\s+['\"].*\.ps1", line):
                results.append((line.strip(), depth))
            depth += line.count("{") - line.count("}")
        return results

    def test_collect_results_dot_sources_at_top_level(self):
        # v1.0.1 scope bug: dot-sourcing inside Invoke-Step's
        # scriptblock defined the functions in a child scope that
        # vanished on return. They must load at script top level.
        text = (ROOT / "collect-results.ps1").read_text(
            encoding="utf-8", errors="replace")
        loads = self.dot_source_depths(text)
        self.assertTrue(loads, "collect-results must dot-source lib modules")
        for line, depth in loads:
            self.assertEqual(
                depth, 0,
                f"collect-results dot-source must be at top level, "
                f"not nested (depth {depth}): {line}")
        for module in ("Next.ps1", "Network.ps1"):
            self.assertIn(module, text,
                          f"collect-results must load lib/{module}")

    def test_collect_results_verifies_loaded_functions(self):
        text = (ROOT / "collect-results.ps1").read_text(
            encoding="utf-8", errors="replace")
        self.assertIn("Get-Command", text,
                      "collect-results must verify modules loaded")
        for fn in ("Invoke-WTNetwork", "Invoke-WTNetworkProbe",
                   "Invoke-WTBufferbloatTest", "Export-WTNetworkAudit"):
            self.assertIn(fn, text,
                          f"collect-results must check for {fn}")

    def test_lib_autoload_dot_sources_not_in_functions(self):
        # Auto-load headers sit in a top-level `if` guard (depth 1),
        # which creates no scope, so helpers land in the caller's
        # scope. Anything deeper risks a function/scriptblock scope
        # where the definitions would vanish.
        for name, text in self.sources.items():
            for line, depth in self.dot_source_depths(text):
                self.assertLessEqual(
                    depth, 1,
                    f"{name}: auto-load dot-source nested too deep "
                    f"(depth {depth}): {line}")


class TestCleanRealHardwareOutput(unittest.TestCase):
    """v1.0.3 guards: the first full successful laptop run was buried
    in error noise -- caught throws and -ErrorAction Stop registry
    reads are recorded as TerminatingErrors in PowerShell
    transcripts, and the Python analysis output never arrived."""

    @classmethod
    def setUpClass(cls):
        cls.common = (LIB / "Common.ps1").read_text(
            encoding="utf-8", errors="replace")
        cls.network = (LIB / "Network.ps1").read_text(
            encoding="utf-8", errors="replace")
        cls.collect = (ROOT / "collect-results.ps1").read_text(
            encoding="utf-8", errors="replace")

    def test_config_optional_fallback_no_throw(self):
        self.assertIn("function Get-WTDefaultConfig", self.common)
        self.assertIn("[switch]$Optional", self.common)
        # Read-only paths must use the fallback, not catch a throw.
        self.assertIn("Get-WTConfig -Optional", self.network)
        self.assertNotIn("try { $Config = Get-WTConfig }", self.network)

    def test_delivery_optimisation_key_guarded(self):
        self.assertIn("Test-Path $doKey", self.network)
        self.assertIn("default (key absent)", self.network)
        self.assertNotIn("DODownloadMode `\n                     -ErrorAction Stop",
                         self.network)

    def test_dns_benchmark_is_printed(self):
        self.assertIn("DNS benchmark", self.network)
        self.assertIn("NOT in-game ping", self.network)

    def test_collect_results_creates_config_and_captures_analysis(self):
        self.assertIn("examples\\balanced.json", self.collect)
        self.assertIn("gitignored", self.collect)
        # Analysis output captured + echoed + saved + exit checked.
        self.assertIn("network-analysis.txt", self.collect)
        self.assertIn("$LASTEXITCODE", self.collect)
        self.assertIn("'-u'", self.collect)

    def test_personal_config_and_results_gitignored(self):
        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("\nwintune.json\n", gitignore)
        self.assertIn("\nresults.txt\n", gitignore)


class TestNicEnumAndUndoValidation(unittest.TestCase):
    """v1.0.4 guards: AllowComputerToTurnOffDevice is an
    Enabled/Disabled enum on PS 5.1, not a Boolean -- assigning $false
    threw a cast error on real hardware. Undo also printed "Restored"
    for a nonexistent journal path."""

    @classmethod
    def setUpClass(cls):
        cls.network = (LIB / "Network.ps1").read_text(
            encoding="utf-8", errors="replace")

    def test_no_bare_boolean_assignment_to_nic_property(self):
        self.assertNotRegex(
            self.network,
            r"AllowComputerToTurnOffDevice\s*=\s*\$(true|false)\b")
        self.assertNotRegex(
            self.network,
            r"AllowComputerToTurnOffDevice\s*=\s*`?\s*\[bool\]")

    def test_enum_handling_present(self):
        self.assertIn("function ConvertTo-WTNicAllowTurnOff", self.network)
        self.assertIn("function Set-WTNicAllowTurnOff", self.network)
        self.assertIn("NetAdapterPowerManagement.Setting", self.network)
        self.assertIn("[Enum]::Parse($enumType, $wanted)", self.network)
        # Apply + undo both go through the verified helper.
        self.assertIn("Set-WTNicAllowTurnOff -Name $active.Name -Allow $false",
                      self.network)
        self.assertIn("Set-WTNicAllowTurnOff -Name $iface -Allow $allow",
                      self.network)
        # Audit read normalises instead of casting the enum to bool.
        self.assertIn(
            "ConvertTo-WTNicAllowTurnOff $pm.AllowComputerToTurnOffDevice",
            self.network)
        self.assertNotIn("[bool]$pm.AllowComputerToTurnOffDevice",
                         self.network)

    def test_undo_validates_journal_before_restoring(self):
        undo = self.network[self.network.index(
            "function Undo-WTNetworkApply"):]
        self.assertIn("Test-Path -LiteralPath $JournalPath", undo)
        self.assertIn("Journal not found", undo)
        self.assertIn("unknown change", undo)
        self.assertIn("applied -eq $false", undo)
        self.assertIn("nothing to undo", undo)
        # "Restored" is printed only after the restore switch, i.e.
        # after validation -- never on the error paths above it.
        self.assertLess(undo.index("Journal not found"),
                        undo.index('Write-Host "Restored'))



class TestNicAdapterResetAndAuditMessaging(unittest.TestCase):
    """v1.0.5 guards: NIC power change resets the adapter (Wi-Fi
    dropped on real hardware); audit called no-connection
    "good for gaming" and printed DNS failures with no gateway."""

    @classmethod
    def setUpClass(cls):
        cls.network = (LIB / "Network.ps1").read_text(
            encoding="utf-8", errors="replace")

    def test_nic_plan_warns_about_adapter_reset(self):
        self.assertIn("briefly disconnect/reset the adapter",
                      self.network)
        self.assertIn("manual reconnect", self.network)

    def test_reconnect_poll_after_nic_apply_and_undo(self):
        self.assertIn("function Wait-WTAdapterReconnect", self.network)
        self.assertIn("TimeoutSeconds = 15", self.network)
        self.assertIn("IPv4DefaultGateway", self.network)
        self.assertIn(
            "Wait-WTAdapterReconnect -Name $active.Name", self.network)
        self.assertIn(
            "Wait-WTAdapterReconnect -Name $iface", self.network)
        self.assertIn("has not reconnected yet", self.network)
        self.assertIn("Reconnect Wi-Fi manually", self.network)

    def test_audit_distinguishes_wired_from_no_connection(self):
        self.assertIn("Ethernet is up (wired) -- good for gaming",
                      self.network)
        self.assertIn("No active connection -- check Wi-Fi/Ethernet",
                      self.network)
        self.assertNotIn(
            "not connected (wired or no adapter) -- good for gaming",
            self.network)

    def test_dns_benchmark_skipped_without_gateway(self):
        self.assertIn("skipped (no active connection", self.network)
        self.assertIn("benchmark_note", self.network)


class PingParserMatchesClobberTests(unittest.TestCase):
    """v1.0.6: first CI run, Pester 63/64. ConvertFrom-WTPingText
    chained two -match operators with -and; the second overwrote
    $Matches and every reply parsed as 0 ms."""

    def test_no_chained_match_operators_in_lib(self):
        import re
        for ps1 in sorted(LIB.glob("*.ps1")):
            text = ps1.read_text(encoding="utf-8", errors="replace")
            # Strip comments so explanatory notes don't false-positive.
            code = "\n".join(
                line for line in text.splitlines()
                if not line.lstrip().startswith("#"))
            self.assertIsNone(
                re.search(r"-match\b[^)\n]*-and\b[^\n]*-match\b", code),
                f"{ps1.name}: chained -match clobbers $Matches")

    def test_ping_parser_captures_via_regex_match(self):
        network = (LIB / "Network.ps1").read_text(
            encoding="utf-8", errors="replace")
        self.assertIn("[regex]::Match($line, 'time([=<])", network)


class ControlledFolderAccessTests(unittest.TestCase):
    """v1.2.1: first real Documents apply blocked by Defender
    Controlled Folder Access (access denied, journal safe)."""

    @classmethod
    def setUpClass(cls):
        cls.storage = (LIB / "Storage.ps1").read_text(
            encoding="utf-8", errors="replace")
        cls.collect = (LIB.parent / "collect-documents.ps1").read_text(
            encoding="utf-8", errors="replace")
        cls.docs = (LIB.parent / "docs" / "storage.md").read_text(
            encoding="utf-8", errors="replace")

    def test_cfa_preflight_present(self):
        self.assertIn("function Get-WTControlledFolderAccessStatus",
                      self.storage)
        self.assertIn("Get-MpPreference -ErrorAction SilentlyContinue",
                      self.storage)
        self.assertIn("EnableControlledFolderAccess", self.storage)
        self.assertIn(
            "ControlledFolderAccessAllowedApplications", self.storage)
        self.assertIn("function Get-WTStoragePlanPreflight",
                      self.storage)
        self.assertIn("STOPPED before journal/moves", self.storage)

    def test_guidance_allows_app_never_disables_protection(self):
        for text in (self.storage, self.docs):
            self.assertIn("Allow an app through Controlled folder access",
                          text)
        for text in (self.storage, self.collect, self.docs):
            self.assertIn("powershell.exe", text)
        self.assertIn("Allow an app", self.collect)
        self.assertIn("through Controlled folder access", self.collect)
        self.assertIn("do NOT turn it or Defender off", self.storage)
        self.assertIn("do not turn Controlled Folder Access or",
                      self.docs)
        # No instruction to disable CFA/Defender anywhere in the fix.
        for bad in ("DisableControlledFolderAccess",
                    "Set-MpPreference -EnableControlledFolderAccess 0",
                    "DisableRealtimeMonitoring"):
            self.assertNotIn(bad, self.storage)
            self.assertNotIn(bad, self.collect)

    def test_readonly_and_access_denied_guidance(self):
        self.assertIn("read_only_files", self.storage)
        self.assertIn("IsReadOnly", self.storage)
        self.assertIn("UnauthorizedAccessException", self.storage)
        self.assertIn("already moved", self.storage)


if __name__ == "__main__":
    unittest.main()
