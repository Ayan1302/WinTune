"""v1.22.0: opt-in update check, signing prep, Winget prep.

Network is always mocked: no test may reach GitHub. The dashboard
and template checks pin the honesty rules (opt-in copy, no silent
download, signing disabled until secrets, placeholders in the
Winget templates) so a future edit cannot quietly break them.
"""
import importlib.util
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from wintune_next import __version__
from wintune_next.bridge import Bridge, BridgeError
from wintune_next.update_check import (
    CACHE_TTL_SECONDS, check_for_update, compare_versions,
    fetch_latest_release, format_result, is_newer, parse_version,
    parse_release_payload)

ROOT = Path(__file__).resolve().parent.parent

RELEASE = {
    "tag_name": "v9.9.9",
    "html_url": "https://github.com/Ayan1302/WinTune/releases/"
                "tag/v9.9.9",
    "published_at": "2027-01-01T00:00:00Z",
    "draft": False, "prerelease": False,
}


class VersionCompareTests(unittest.TestCase):
    def test_numeric_not_lexicographic(self):
        self.assertEqual(compare_versions("1.10.0", "1.9.0"), 1)
        self.assertEqual(compare_versions("v1.22.0", "1.22.0"), 0)
        self.assertEqual(compare_versions("1.22", "1.22.0.0"), 0)

    def test_prerelease_sorts_before_release(self):
        self.assertEqual(
            compare_versions("1.22.0-rc.1", "1.22.0"), -1)
        self.assertEqual(
            compare_versions("1.22.0-rc.2", "1.22.0-rc.10"), -1)
        self.assertFalse(is_newer("1.22.0-rc.1", "1.22.0"))

    def test_build_metadata_ignored(self):
        self.assertEqual(
            compare_versions("1.22.0+build5", "1.22.0"), 0)

    def test_invalid_never_newer(self):
        for bad in ("", "latest", "v1.x", None, 1.22, "1..2"):
            self.assertIsNone(parse_version(bad), bad)
            self.assertFalse(is_newer(bad, "1.0.0"), bad)
            self.assertIsNone(compare_versions(bad, "1.0.0"), bad)


class ReleasePayloadTests(unittest.TestCase):
    def test_good_payload(self):
        out = parse_release_payload(RELEASE)
        self.assertEqual(out["version"], "9.9.9")
        self.assertTrue(out["url"].endswith("/tag/v9.9.9"))

    def test_draft_and_prerelease_refused(self):
        for key in ("draft", "prerelease"):
            self.assertIsNone(parse_release_payload(
                {**RELEASE, key: True}))

    def test_foreign_url_replaced_with_releases_page(self):
        out = parse_release_payload(
            {**RELEASE, "html_url": "https://evil.example/x"})
        self.assertEqual(
            out["url"],
            "https://github.com/Ayan1302/WinTune/releases")

    def test_garbage_refused(self):
        self.assertIsNone(parse_release_payload(None))
        self.assertIsNone(parse_release_payload({"tag_name": "x"}))


class _FakeResponse:
    def __init__(self, body):
        self._body = body

    def read(self, _n=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FetchTests(unittest.TestCase):
    def test_fixed_url_and_headers_no_token(self):
        seen = {}

        def opener(request, timeout=None):
            seen["url"] = request.full_url
            seen["headers"] = dict(request.header_items())
            seen["timeout"] = timeout
            return _FakeResponse(json.dumps(RELEASE).encode())

        payload = fetch_latest_release(opener=opener)
        self.assertEqual(payload["tag_name"], "v9.9.9")
        self.assertEqual(
            seen["url"],
            "https://api.github.com/repos/Ayan1302/WinTune/"
            "releases/latest")
        self.assertNotIn("Authorization", seen["headers"])
        self.assertIn("WinTune/", seen["headers"]["User-agent"])


class CheckForUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_update_available_banner_data(self):
        out = check_for_update(current="1.22.0", work_dir=self.work,
                               fetcher=lambda: RELEASE,
                               now_epoch=1_000_000)
        self.assertEqual(out["status"], "update-available")
        self.assertTrue(out["update_available"])
        self.assertIn("never downloads", out["message"])
        self.assertIn("9.9.9", format_result(out))

    def test_up_to_date_and_ahead_are_calm(self):
        same = {**RELEASE, "tag_name": "v1.22.0"}
        out = check_for_update(current="1.22.0", work_dir=self.work,
                               fetcher=lambda: same, force=True)
        self.assertEqual(out["status"], "up-to-date")
        self.assertFalse(out["update_available"])
        older = {**RELEASE, "tag_name": "v1.10.0"}
        out = check_for_update(current="1.22.0", work_dir=self.work,
                               fetcher=lambda: older, force=True)
        self.assertEqual(out["status"], "ahead")
        self.assertIn("ahead", out["message"])

    def test_cache_reused_within_ttl_no_second_fetch(self):
        calls = []

        def fetcher():
            calls.append(1)
            return RELEASE

        check_for_update(current="1.22.0", work_dir=self.work,
                         fetcher=fetcher, now_epoch=1_000_000)
        out = check_for_update(
            current="1.22.0", work_dir=self.work, fetcher=fetcher,
            now_epoch=1_000_000 + CACHE_TTL_SECONDS - 1)
        self.assertEqual(len(calls), 1)
        self.assertTrue(out["cached"])
        self.assertFalse(out["stale"])
        # Past the TTL it asks again.
        check_for_update(
            current="1.22.0", work_dir=self.work, fetcher=fetcher,
            now_epoch=1_000_000 + CACHE_TTL_SECONDS + 1)
        self.assertEqual(len(calls), 2)

    def test_offline_without_cache_is_calm(self):
        def boom():
            raise urllib.error.URLError("no route")

        out = check_for_update(current="1.22.0", work_dir=self.work,
                               fetcher=boom)
        self.assertEqual(out["status"], "offline")
        self.assertFalse(out["update_available"])
        self.assertIn("Nothing was changed", out["message"])

    def test_offline_with_stale_cache_is_labelled(self):
        check_for_update(current="1.22.0", work_dir=self.work,
                         fetcher=lambda: RELEASE,
                         now_epoch=1_000_000)

        def boom():
            raise TimeoutError("slow")

        out = check_for_update(
            current="1.22.0", work_dir=self.work, fetcher=boom,
            now_epoch=1_000_000 + CACHE_TTL_SECONDS + 60)
        self.assertTrue(out["cached"])
        self.assertTrue(out["stale"])
        self.assertTrue(out["update_available"])
        self.assertIn("last answer", out["message"])

    def test_garbled_payload_is_offline_not_crash(self):
        out = check_for_update(current="1.22.0", work_dir=self.work,
                               fetcher=lambda: {"nope": 1})
        self.assertEqual(out["status"], "offline")


class BridgeUpdateCheckTests(unittest.TestCase):
    def _bridge(self, checker):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Bridge(Path(tmp.name), "<html></html>",
                      executor=lambda req: {"ok": True},
                      update_checker=checker)

    def test_bridge_action_returns_banner_data(self):
        bridge = self._bridge(lambda: {
            "status": "update-available", "update_available": True,
            "latest_version": "9.9.9", "current_version": __version__,
            "message": "New version available"})
        out = bridge.handle({"action": "update-check",
                             "phase": "check"})
        self.assertTrue(out["ok"])
        self.assertTrue(out["update_available"])

    def test_bridge_refuses_params_and_wrong_phase(self):
        bridge = self._bridge(lambda: {})
        with self.assertRaises(BridgeError):
            bridge.handle({"action": "update-check",
                           "phase": "check",
                           "params": {"url": "https://evil.example"}})
        with self.assertRaises(BridgeError):
            bridge.handle({"action": "update-check",
                           "phase": "apply"})

    def test_bridge_checker_failure_is_calm(self):
        def boom():
            raise RuntimeError("network exploded")

        out = self._bridge(boom).handle(
            {"action": "update-check", "phase": "check"})
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"], "offline")
        self.assertFalse(out["update_available"])


class DashboardUpdateUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "dashboard.html").read_text(
            encoding="utf-8")

    def test_opt_in_copy_and_banner_present(self):
        for needle in ("Check for updates",
                       "Check automatically when this dashboard opens",
                       "Opt-in only",
                       "nothing about your PC is sent",
                       "New version available",
                       "never downloads or installs updates itself",
                       'action: "update-check"'):
            self.assertIn(needle, self.html)

    def test_page_itself_never_fetches_github_api(self):
        self.assertNotIn("api.github.com", self.html)

    def test_auto_check_only_when_previously_ticked(self):
        self.assertIn(
            "if(window.WINTUNE_BRIDGE && readAuto()) check();",
            self.html)


class SigningPrepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = (ROOT / "packaging"
                        / "release-workflow-template.yml").read_text(
                            encoding="utf-8")
        cls.doc = (ROOT / "docs" / "code-signing.md").read_text(
            encoding="utf-8")

    def test_signing_disabled_until_secrets(self):
        self.assertIn("secrets.ES_USERNAME != ''", self.template)
        self.assertIn("secrets.AZURE_CLIENT_ID != ''", self.template)
        self.assertIn("UNSIGNED", self.template)
        # No secret values, only placeholders/references.
        self.assertNotIn("ES_PASSWORD: ", self.template.replace(
            "password: ${{ secrets.ES_PASSWORD }}", ""))

    def test_verify_and_final_checksum_after_signing(self):
        sign_at = self.template.index("Sign WinTune.exe")
        verify_at = self.template.index("Get-AuthenticodeSignature")
        self.assertLess(sign_at, verify_at)
        self.assertIn("half-signed", self.template)

    def test_doc_recommendation_and_dates(self):
        for needle in ("2026-12-22", "India", "EV no longer",
                       "Certum", "eSigner", "Artifact Signing",
                       "still unsigned"):
            self.assertIn(needle, self.doc)


class WingetPrepTests(unittest.TestCase):
    def _renderer(self):
        spec = importlib.util.spec_from_file_location(
            "render_manifest",
            ROOT / "packaging" / "winget" / "render_manifest.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_templates_are_portable_with_placeholders(self):
        installer = (ROOT / "packaging" / "winget"
                     / "Ayan1302.WinTune.installer.yaml").read_text(
                         encoding="utf-8")
        self.assertIn("InstallerType: portable", installer)
        self.assertIn("__SHA256__", installer)
        self.assertIn("PackageIdentifier: Ayan1302.WinTune",
                      installer)

    def test_render_substitutes_and_validates(self):
        module = self._renderer()
        with tempfile.TemporaryDirectory() as tmp:
            written = module.render("1.22.0", "a" * 64, Path(tmp))
            self.assertEqual(len(written), 3)
            text = (Path(tmp)
                    / "Ayan1302.WinTune.installer.yaml").read_text(
                        encoding="utf-8")
            self.assertIn("PackageVersion: 1.22.0", text)
            self.assertIn("/download/v1.22.0/WinTune.exe", text)
            self.assertIn("A" * 64, text)
            self.assertNotIn("__", text)
        with self.assertRaises(ValueError):
            module.render("1.22", "a" * 64, Path(tmp))
        with self.assertRaises(ValueError):
            module.render("1.22.0", "not-a-hash", Path(tmp))

    def test_doc_says_not_submitted(self):
        doc = (ROOT / "docs" / "winget.md").read_text(
            encoding="utf-8")
        self.assertIn("not submitted", doc)
        self.assertIn("winget validate", doc)
        self.assertIn("InstallerType: portable", doc)


if __name__ == "__main__":
    unittest.main()
