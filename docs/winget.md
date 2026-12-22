# WinGet prep: manifest template and submission guide

Status as of v1.22.0: **prepared, not submitted.** WinTune is not in
the Windows Package Manager community repository yet, and nothing in
this repo claims otherwise. This guide is the maintainer's checklist
for the day a published release is worth submitting. Sources checked
2026-12-22 (bottom).

## Why portable, and what users would get

`WinTune.exe` is a single portable file: no installer, no admin
rights, installs nothing. The manifest therefore uses
`InstallerType: portable` with the release exe as the asset -- not
`exe` (that implies an installer with silent switches) and not `zip`
with a nested installer (the asset is the exe itself, not an archive
containing one). WinGet downloads it, verifies `InstallerSha256`,
places it under its portable packages folder
(`%LOCALAPPDATA%\Microsoft\WinGet\Packages\...` for user scope),
and creates a `WinTune` command alias. Upgrades replace the file;
uninstall removes it. There are deliberately no installer switches:
there is no installer to silence.

Honest caveats before submitting:

- **Submit a signed exe if at all possible** (see
  [code-signing.md](code-signing.md)). WinGet's validation pipeline
  downloads and installs the package in a clean VM; an unsigned exe
  can draw SmartScreen/antivirus friction there and for every user
  afterwards. Signing first also means the manifest hash is the
  signed bytes' hash, once.
- The submitted version must be a **published** release (not a
  draft): validation fetches the installer URL anonymously.
- One package version per pull request, and every later version is
  another PR (automatable after the first merge, below).

## The templates

`packaging/winget/` holds the three multi-file manifests with
deliberate placeholders (`__VERSION__`, `__INSTALLER_URL__`,
`__SHA256__`) so they can never be submitted as-is:

- `Ayan1302.WinTune.yaml` -- version manifest
  (`PackageIdentifier: Ayan1302.WinTune`, `DefaultLocale: en-US`)
- `Ayan1302.WinTune.installer.yaml` -- `portable`, `x64`, user
  scope, `WinTune` command alias, installer URL + SHA256
- `Ayan1302.WinTune.locale.en-US.yaml` -- publisher, MIT licence,
  descriptions, tags, release-notes URL

Render a real set for a published release (local files only,
submits nothing):

```powershell
python packaging\winget\render_manifest.py --version 1.22.0 `
  --sha256 <SHA256 of the published WinTune.exe> --out .\winget-out
```

Get the hash from the release's `WinTune.exe.sha256`, or compute it
from the downloaded asset (`winget hash --file .\WinTune.exe` /
`Get-FileHash`). It must be the hash of the exact bytes at the
installer URL -- after signing, if signed.

Alternative: let Microsoft's tool generate the manifests instead --
`winget install wingetcreate`, then
`wingetcreate new https://github.com/Ayan1302/WinTune/releases/download/vX.Y.Z/WinTune.exe`
and answer the prompts (identifier `Ayan1302.WinTune`, portable).
Compare its output with the templates; prefer whichever validates.

## Validate and test (Windows, before any submission)

```powershell
winget validate --manifest .\winget-out
winget install --manifest .\winget-out
WinTune            # the alias should launch the audit + dashboard
winget uninstall Ayan1302.WinTune
```

Do the install test in Windows Sandbox or a VM, not only on the
dev laptop: that is what the community repo's validation pipeline
does, and it catches SmartScreen, missing-runtime and alias
problems. Validation notes from preparing this template:

- `winget validate` checks schema/format only; it does not prove
  the download URL or hash are right -- the sandbox install does.
- Manifest YAML is restricted (no anchors/complex keys), fields are
  PascalCase, and `ManifestVersion` here is `1.10.0`; if WinGet
  tooling has moved on by submission day, regenerate with
  `wingetcreate` and diff rather than hand-bumping blindly.
- The exe's Windows version resource already carries FileVersion /
  ProductVersion matching the release (enforced by tests), which is
  what WinGet shows for portable packages.
- These templates could not be validated in the prep environment
  (Linux, and no published v1.22.0 exe/hash exists yet) -- that is
  exactly why they ship as placeholders plus this checklist, not as
  a claim of a validated manifest.

## Submit (maintainer, one version per PR)

1. Fork `microsoft/winget-pkgs`.
2. Add the rendered manifests at
   `manifests/a/Ayan1302/WinTune/<version>/` (first letter of the
   identifier, lower-case).
3. Open a pull request; respond to the validation bot / moderator
   comments. (`wingetcreate submit` automates the fork+PR if you
   prefer; it needs a GitHub token with public-repo scope.)
4. After merge, verify from a clean machine:
   `winget show Ayan1302.WinTune` and
   `winget install Ayan1302.WinTune`.
5. Only then mention WinGet in the README/release notes, with the
   exact command. Until merge, the honest wording is "WinGet
   submission prepared", never "available on WinGet".

Later versions: `wingetcreate update Ayan1302.WinTune --version
X.Y.Z --urls <exe url>` (or re-render from the templates), validate,
test, PR. Automating that with a release workflow is a follow-up
decision for the maintainer -- it needs a token secret and is
deliberately not wired up here.

## Sources (accessed 2026-12-22)

- Microsoft Learn, create/submit a package manifest (wingetcreate,
  YAML rules, community repository flow):
  <https://learn.microsoft.com/en-us/windows/package-manager/package/manifest>
- Microsoft Learn, `winget validate` and `winget hash` commands:
  <https://learn.microsoft.com/en-us/windows/package-manager/winget/validate>,
  <https://learn.microsoft.com/en-us/windows/package-manager/winget/hash>
- Microsoft Learn, supported installer formats including PORTABLE
  and ZIP, and portable package locations:
  <https://learn.microsoft.com/en-my/windows/package-manager/winget/settings>
