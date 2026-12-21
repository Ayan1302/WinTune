# PyInstaller spec for WinTune.exe -- build on Windows only:
#   pyinstaller packaging/WinTune.spec --noconfirm
# (or packaging/build-windows.ps1, which also smoke-tests the result)
#
# One-file, console window (the checks print progress and the
# bufferbloat step asks a question, so a visible console is a feature,
# not a bug). UPX is OFF on purpose: UPX-packed binaries trip
# antivirus heuristics far more often, and a few MB is not worth
# scaring beginners. No admin manifest: the checks must run without
# elevation. The exe is unsigned for now -- see
# docs/exe-and-smartscreen.md for what that means and the plan.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))

from wintune_launcher import PAYLOAD_FILES  # noqa: E402

# Bundle the collectors, lib/ modules, dashboard and examples exactly
# as they exist in the repo, at the same relative paths, so the
# extracted WinTune-results folder looks like the ZIP layout.
datas = [(str(ROOT / rel), str(Path(rel).parent)) for rel in PAYLOAD_FILES]

a = Analysis(
    [str(ROOT / "packaging" / "wintune_launcher.py")],
    pathex=[str(ROOT), str(ROOT / "packaging")],
    binaries=[],
    datas=datas,
    # The launcher imports the analytics core lazily (shim dispatch),
    # so collect every submodule explicitly.
    hiddenimports=collect_submodules("wintune_next"),
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "test", "unittest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="WinTune",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=str(ROOT / "packaging" / "version_info.txt"),
)
