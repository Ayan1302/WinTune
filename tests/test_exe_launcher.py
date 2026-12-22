"""Guards for the WinTune.exe packaging (v1.10.0).

The exe itself is built on Windows (PyInstaller cannot cross-compile),
so these Linux-runnable tests pin everything that can be pinned here:
launcher path/command/dashboard logic, the Python shim the collectors
call back into, payload completeness, and the packaging files
(spec, workflow template, version metadata) staying in sync.
"""
import importlib.util
import io
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))

_spec = importlib.util.spec_from_file_location(
    "wintune_launcher", ROOT / "packaging" / "wintune_launcher.py")
launcher = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launcher)

from wintune_next import __version__  # noqa: E402


class PathResolutionTests(unittest.TestCase):
    def test_resource_root_from_source_is_repo(self):
        self.assertEqual(launcher.resource_root(), ROOT)

    def test_explicit_work_dir_wins(self):
        self.assertEqual(
            launcher.choose_work_dir("~/somewhere", frozen=True),
            Path("~/somewhere").expanduser())

    def test_frozen_work_dir_next_to_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(
                launcher.choose_work_dir(frozen=True, base=base),
                base / "WinTune-results")

    def test_frozen_unwritable_exe_dir_falls_back_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            missing = home / "no-such-folder"
            self.assertEqual(
                launcher.choose_work_dir(frozen=True, base=missing,
                                         home=home),
                home / "WinTune-results")

    def test_source_work_dir_is_repo_root(self):
        self.assertEqual(launcher.choose_work_dir(frozen=False), ROOT)


class PayloadTests(unittest.TestCase):
    def test_payload_complete_in_repo(self):
        self.assertEqual(launcher.missing_payload(ROOT), [])

    def test_payload_covers_collectors_lib_dashboard(self):
        for needed in ("collect-results.ps1",
                       "collect-memory-storage.ps1",
                       "collect-boot.ps1", "dashboard.html",
                       "lib/Network.ps1", "lib/Boot.ps1",
                       "examples/balanced.json"):
            self.assertIn(needed, launcher.PAYLOAD_FILES)

    def test_payload_covers_every_lib_and_dot_sourced_file(self):
        # Regression guard (v1.22.1): lib/Hardening.ps1 was added in
        # v1.16 but never added to PAYLOAD_FILES, so the exe staged a
        # lib/ without it and Storage.ps1 failed dot-sourcing it on a
        # real machine. Every lib/*.ps1 and every .ps1 referenced by
        # dot-sourcing in shipped scripts must be in the payload.
        payload = set(launcher.PAYLOAD_FILES)
        for lib in sorted((ROOT / "lib").glob("*.ps1")):
            self.assertIn(f"lib/{lib.name}", payload, lib.name)
        referenced = set()
        for script in list(ROOT.glob("*.ps1")) + list((ROOT / "lib").glob("*.ps1")):
            text = script.read_text(encoding="utf-8", errors="ignore")
            for name in re.findall(r"['\"]([A-Za-z0-9_-]+\.ps1)['\"]", text):
                referenced.add(name)
        staged_names = {Path(rel).name for rel in payload}
        for name in sorted(referenced):
            # Collectors/lib/actions/commands shipped in payload; test
            # files and the launcher itself are not dot-source targets.
            if name.endswith(".Tests.ps1"):
                continue
            self.assertIn(name, staged_names,
                          f"{name} dot-sourced/referenced but not in PAYLOAD_FILES")

    def test_stage_payload_copies_and_never_deletes(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            keep = work / "my-own-file.txt"
            keep.write_text("mine", encoding="utf-8")
            written = launcher.stage_payload(ROOT, work)
            self.assertEqual(len(written), len(launcher.PAYLOAD_FILES))
            for rel in launcher.PAYLOAD_FILES:
                self.assertTrue((work / rel).is_file(), rel)
            self.assertEqual(keep.read_text(encoding="utf-8"), "mine")

    def test_stage_payload_incomplete_bundle_is_loud(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                launcher.stage_payload(Path(tmp), Path(tmp) / "out")


class CollectorCommandTests(unittest.TestCase):
    def test_command_shape(self):
        cmd = launcher.collector_command(
            Path("C:/WinTune-results/collect-results.ps1"),
            ("-SkipTests",))
        self.assertTrue(cmd[0].lower().endswith(r"\powershell.exe"))
        self.assertEqual(cmd[1:5], ["-NoProfile",
                                   "-ExecutionPolicy", "Bypass", "-File"])
        self.assertIn("-SkipTests", cmd)
        self.assertNotIn("-SkipBufferbloat", cmd)

    def test_skip_bufferbloat_only_for_network_collector(self):
        net = launcher.collector_command(
            Path("x/collect-results.ps1"), skip_bufferbloat=True)
        boot = launcher.collector_command(
            Path("x/collect-boot.ps1"), skip_bufferbloat=True)
        self.assertIn("-SkipBufferbloat", net)
        self.assertNotIn("-SkipBufferbloat", boot)

    def test_no_admin_or_apply_anywhere(self):
        for _name, script, extra, _marker in launcher.COLLECTOR_STEPS:
            cmd = " ".join(launcher.collector_command(
                Path(script), extra, skip_bufferbloat=True))
            for banned in ("-Apply", "RunAs", "Verb", "netsh",
                           "Disable", "Remove"):
                self.assertNotIn(banned, cmd)

    def test_env_points_collectors_at_bundled_python(self):
        env = launcher.collector_env({"PATH": "x"},
                                     python_exe="C:/WinTune.exe")
        self.assertEqual(env["WINTUNE_PYTHON"], "C:/WinTune.exe")
        self.assertEqual(env["PATH"], "x")

    def test_collectors_prefer_wintune_python(self):
        for name in ("collect-results.ps1",
                     "collect-memory-storage.ps1", "lib/Next.ps1"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("$env:WINTUNE_PYTHON", text, name)


class ShimTests(unittest.TestCase):
    def test_version_shim(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = launcher.dispatch_python_shim(["-u", "--version"])
        self.assertEqual(code, 0)
        self.assertIn(__version__, out.getvalue())

    def test_module_shim_runs_cli(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = launcher.dispatch_python_shim(
                ["-u", "-m", "wintune_next", "--version"])
        self.assertEqual(code, 0)
        self.assertIn(__version__, out.getvalue())

    def test_other_modules_refused_loudly(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = launcher.dispatch_python_shim(["-m", "unittest"])
        self.assertEqual(code, 2)
        self.assertIn("only the wintune_next", out.getvalue())

    def test_plain_args_are_not_shim_calls(self):
        self.assertIsNone(launcher.dispatch_python_shim([]))
        self.assertIsNone(
            launcher.dispatch_python_shim(["--skip-bufferbloat"]))


class DashboardAndRunTests(unittest.TestCase):
    def test_build_dashboard_embeds_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            launcher.stage_payload(ROOT, work)
            (work / "results.txt").write_text(
                "Ranked fixes:\n1. Do the thing\n", encoding="utf-8")
            out = launcher.build_dashboard(work)
            self.assertIsNotNone(out)
            html = out.read_text(encoding="utf-8")
            self.assertIn("Do the thing", html)
            self.assertNotIn("/*__WINTUNE_EMBEDDED__*/null", html)

    def test_build_dashboard_none_without_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            launcher.stage_payload(ROOT, work)
            self.assertIsNone(launcher.build_dashboard(work))

    def test_top_ranked_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.txt"
            path.write_text("stuff\nRanked fixes:\n"
                            "1. Switch profile to Private\n2. Other\n",
                            encoding="utf-8")
            self.assertEqual(launcher.top_ranked_fix(path),
                             "Switch profile to Private")
            self.assertIsNone(launcher.top_ranked_fix(Path(tmp) / "nope"))

    def test_run_checks_continues_past_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            launcher.stage_payload(ROOT, work)
            calls = []

            def fake_runner(cmd, cwd=None, env=None):
                calls.append(cmd)
                self.assertEqual(env["WINTUNE_PYTHON"], sys.executable)
                if "collect-memory-storage" in cmd[-1]:
                    raise OSError("boom")
                # Produce the fresh-output markers for the others.
                (work / "results.txt").write_text("x", encoding="utf-8")
                (work / "data").mkdir(exist_ok=True)
                (work / "data" / "boot-results.txt").write_text(
                    "x", encoding="utf-8")
                (work / "data" / "app-updates.json").write_text(
                    "{}", encoding="utf-8")
                (work / "data" / "battery.json").write_text(
                    "{}", encoding="utf-8")

            failed = launcher.run_checks(work, runner=fake_runner)
            self.assertEqual(len(calls), 5)
            self.assertEqual(
                failed, ["Memory, storage and processes check"])

    def test_self_test_passes_on_repo(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(launcher.self_test(ROOT), 0)
        self.assertIn("self-test OK", out.getvalue())


class PackagingFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = (ROOT / "packaging" / "WinTune.spec").read_text(
            encoding="utf-8")
        cls.workflow = (ROOT / "packaging"
                        / "release-workflow-template.yml").read_text(
            encoding="utf-8")
        cls.build = (ROOT / "packaging" / "build-windows.ps1").read_text(
            encoding="utf-8")

    def test_spec_onefile_console_no_upx_no_admin(self):
        self.assertIn('name="WinTune"', self.spec)
        self.assertIn("console=True", self.spec)
        self.assertIn("upx=False", self.spec)
        self.assertIn("PAYLOAD_FILES", self.spec)
        self.assertIn("collect_submodules", self.spec)
        self.assertNotIn("uac_admin=True", self.spec)

    def test_version_info_matches_package_version(self):
        text = (ROOT / "packaging" / "version_info.txt").read_text(
            encoding="utf-8")
        self.assertIn(f"'FileVersion', '{__version__}'", text)
        self.assertIn(f"'ProductVersion', '{__version__}'", text)
        parts = ", ".join(__version__.split("."))
        self.assertIn(f"filevers=({parts}, 0)", text)

    def test_build_requirements_pinned(self):
        text = (ROOT / "packaging" / "requirements-build.txt").read_text(
            encoding="utf-8")
        self.assertRegex(text, r"pyinstaller==\d+\.\d+\.\d+")

    def test_build_script_smoke_tests_and_hashes(self):
        self.assertIn("--self-test", self.build)
        self.assertIn("-m wintune_next --version", self.build)
        self.assertIn("Get-FileHash", self.build)
        self.assertIn("SHA256", self.build)

    def test_workflow_template_shape(self):
        # Valid YAML, tag-triggered, least-privilege, builds the exe
        # on Windows, attaches exe+zip+checksums to a DRAFT release.
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not available")
        doc = yaml.safe_load(self.workflow)
        self.assertEqual(doc["permissions"], {"contents": "read"})
        triggers = doc.get(True) or doc.get("on")  # YAML 1.1 'on'
        self.assertIn("v*.*.*", triggers["push"]["tags"])
        jobs = doc["jobs"]
        self.assertEqual(jobs["build-exe"]["runs-on"], "windows-latest")
        self.assertEqual(jobs["release"]["permissions"],
                         {"contents": "write"})
        self.assertIn("draft: true", self.workflow)
        for asset in ("dist/WinTune.exe", "dist/WinTune.exe.sha256",
                      "WinTune-${{ github.ref_name }}.zip",
                      ".zip.sha256"):
            self.assertIn(asset, self.workflow)
        self.assertIn("build-windows.ps1", self.workflow)

    def test_launcher_safety_lines(self):
        text = (ROOT / "packaging" / "wintune_launcher.py").read_text(
            encoding="utf-8")
        for banned in ("-Apply", "Set-MpPreference", "Stop-Service",
                       "Remove-Item", "shutil.rmtree", "os.remove",
                       "urlopen", "requests."):
            self.assertNotIn(banned, text)
        self.assertIn("READ-ONLY", text)


if __name__ == "__main__":
    unittest.main()
