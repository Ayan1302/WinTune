"""Render the WinGet manifest templates for one published release.

    python packaging/winget/render_manifest.py \
        --version 1.22.0 --sha256 <hex> --out <dir>

The installer URL is derived from the version and must be the
published GitHub release asset (never a draft: WinGet's validation
downloads it anonymously). The SHA256 must be the hash of that exact
published WinTune.exe -- after code signing, if signed, because
signing changes the bytes. This script only writes files locally;
it submits nothing. See docs/winget.md for validate/install/submit.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATES = ("Ayan1302.WinTune.yaml",
             "Ayan1302.WinTune.installer.yaml",
             "Ayan1302.WinTune.locale.en-US.yaml")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def installer_url(version: str) -> str:
    return ("https://github.com/Ayan1302/WinTune/releases/"
            f"download/v{version}/WinTune.exe")


def render(version: str, sha256: str, out_dir: Path) -> list[Path]:
    if not _VERSION_RE.match(version or ""):
        raise ValueError(
            f"version must look like 1.22.0, got {version!r}")
    if not _SHA256_RE.match(sha256 or ""):
        raise ValueError(
            "sha256 must be the 64-hex-digit SHA256 of the "
            "published WinTune.exe (winget hash / Get-FileHash)")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in TEMPLATES:
        text = (HERE / name).read_text(encoding="utf-8")
        text = (text.replace("__VERSION__", version)
                    .replace("__INSTALLER_URL__",
                             installer_url(version))
                    .replace("__SHA256__", sha256.upper()))
        if "__" in text:
            raise ValueError(f"unrendered placeholder left in {name}")
        target = out_dir / name
        target.write_text(text, encoding="utf-8")
        written.append(target)
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True,
                        help="published release version, e.g. 1.22.0")
    parser.add_argument("--sha256", required=True,
                        help="SHA256 of the published WinTune.exe")
    parser.add_argument("--out", required=True,
                        help="directory to write the 3 manifests into")
    args = parser.parse_args(argv)
    try:
        written = render(args.version, args.sha256, Path(args.out))
    except ValueError as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2
    for path in written:
        print(f"Wrote {path}")
    print("Next (on Windows, docs/winget.md): "
          f"winget validate --manifest {args.out}  then test "
          "winget install --manifest in a sandbox/VM before any "
          "submission. Nothing was submitted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
