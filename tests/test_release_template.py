"""Guards for packaging/release-workflow-template.yml.

Regression: the v1.10.0 CD run failed in the version-check step with a
PowerShell ParserError. The step used inline ``python -c "... \\"...\\""``
nested quoting; PowerShell does not treat backslash as an escape inside
double-quoted strings, so the string terminated early. The check is now
pure PowerShell regex extraction -- keep it that way.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "packaging" / "release-workflow-template.yml"


class ReleaseTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = TEMPLATE.read_text(encoding="utf-8")

    def test_no_inline_python_c_in_powershell_step(self):
        self.assertNotIn('python -c "', self.text)

    def test_no_backslash_escaped_quotes(self):
        # \" inside a PowerShell double-quoted string is the exact bug.
        self.assertNotIn('\\"', self.text)

    def test_version_extracted_with_powershell_regex(self):
        self.assertIn("Get-Content -Raw -Path 'wintune_next/__init__.py'", self.text)
        self.assertIn(r"""'__version__\s*=\s*"([^"]+)"'""", self.text)
        self.assertIn("$code = $Matches[1]", self.text)

    def test_regex_matches_real_init_file(self):
        # Logic-equivalent simulation of the PowerShell -match.
        init = (ROOT / "wintune_next" / "__init__.py").read_text(encoding="utf-8")
        match = re.search(r'__version__\s*=\s*"([^"]+)"', init)
        self.assertIsNotNone(match)
        self.assertRegex(match.group(1), r"^\d+\.\d+\.\d+$")

    def test_release_notes_check_present(self):
        self.assertIn("Select-String -Path RELEASE_NOTES.md -SimpleMatch $tag", self.text)

    def test_exe_and_zip_assets_declared(self):
        for asset in ("WinTune.exe", "WinTune.exe.sha256", ".zip", ".zip.sha256"):
            self.assertIn(asset, self.text)


if __name__ == "__main__":
    unittest.main()
