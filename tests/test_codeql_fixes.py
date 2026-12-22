"""Guards for the CodeQL findings fixed 2026-12-22.

#3 High: inefficient regular expression in wintune_next/bundle.py --
the winget-id regex put '.' in the character class AND used it as the
segment separator, so long non-matching ids backtracked
catastrophically. _is_winget_id is linear and preserves the old
regex's exact language.

#1/#2 Medium: workflow does not contain permissions in
.github/workflows/ci.yml -- packaging/ci-workflow-template.yml carries
top-level `permissions: contents: read` for the owner to paste over
ci.yml (workflow files cannot be edited via the GitHub App).
"""

import itertools
import time
import unittest
from pathlib import Path

from wintune_next.bundle import _is_winget_id

ROOT = Path(__file__).resolve().parent.parent


def _old_language(s):
    """Reference check for the old regex's language, without the regex.

    The old pattern (kept out of the code on purpose -- CodeQL flags
    it as an inefficient regular expression, which is the whole
    point) accepted: one or more word/dot/plus/hyphen characters,
    then one or more groups of a dot followed by one or more of the
    same. Equivalently: every character is in that set and some dot
    has a non-empty run on both sides. Stated as an explicit
    partition search so the test stays an independent spec.
    """
    def allowed(ch):
        return ch.isalnum() or ch in "_.+-"

    if not s or not all(allowed(ch) for ch in s):
        return False
    return any(ch == "." and 0 < i < len(s) - 1
               for i, ch in enumerate(s))


class WingetIdTests(unittest.TestCase):
    def test_matches_old_regex_language_exhaustively(self):
        # Every string up to length 6 over a representative alphabet:
        # new check must agree with the old regex on all of them.
        for n in range(7):
            for chars in itertools.product("a._+- ", repeat=n):
                s = "".join(chars)
                self.assertEqual(_old_language(s), _is_winget_id(s), s)

    def test_typical_ids(self):
        for good in ("Git.Git", "Microsoft.VisualStudioCode",
                     "7zip.7zip", "Notepad++.Notepad++"):
            self.assertTrue(_is_winget_id(good), good)
        for bad in ("not-a-winget-id", "", "Git", ".Git", "Git.",
                    "Git Git.Git", "Git/Git.Git"):
            self.assertFalse(_is_winget_id(bad), bad)

    def test_adversarial_input_is_fast(self):
        # Inputs that made the old regex backtrack exponentially.
        # ("." * 50000 is valid under the old language -- interior dot
        # -- so it is checked for speed, not rejection.)
        for evil, expected in (("a" * 50000 + "!", False),
                               ("a." * 25000 + "!", False),
                               ("." * 50000, True),
                               ("a" * 50000 + ".", False)):
            start = time.perf_counter()
            self.assertEqual(_is_winget_id(evil), expected)
            self.assertLess(time.perf_counter() - start, 1.0, evil[:20])


class WorkflowPermissionsTests(unittest.TestCase):
    def _template(self, name):
        return (ROOT / "packaging" / name).read_text(encoding="utf-8")

    def test_ci_template_least_privilege(self):
        text = self._template("ci-workflow-template.yml")
        # Top-level (unindented) permissions block, read-only.
        self.assertIn("\npermissions:\n  contents: read\n", text)
        self.assertNotIn("contents: write", text)
        # Both jobs from the live ci.yml are preserved.
        self.assertIn("python -m unittest discover -s tests", text)
        self.assertIn("Invoke-Pester", text)

    def test_release_and_codeql_templates_have_permissions(self):
        release = self._template("release-workflow-template.yml")
        self.assertIn("\npermissions:\n  contents: read\n", release)
        # Write is scoped to the release job only.
        self.assertEqual(release.count("contents: write"), 1)
        codeql = self._template("codeql-workflow-template.yml")
        self.assertIn("\npermissions:\n  contents: read\n", codeql)
        self.assertIn("security-events: write", codeql)


if __name__ == "__main__":
    unittest.main()
