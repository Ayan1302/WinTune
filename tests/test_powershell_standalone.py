"""Static guard: every WT-* function called in lib/*.ps1 must be defined
somewhere in lib/.

Regression test for the v1.0.0 standalone bug: the PowerShell modules
called Get-WTMedian / Get-WTPath / Get-WTOpt / Get-WTConfig / Write-WTLog
/ Get-WTStartupEntries, which lived in the original WinTune's Common.ps1
and were never shipped -- so the first real-hardware run failed with
"not recognized". PowerShell cannot run in cross-platform CI, but this
scan can, and it makes that whole class of bug unshippable.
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


if __name__ == "__main__":
    unittest.main()
