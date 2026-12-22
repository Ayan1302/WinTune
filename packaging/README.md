# Packaging WinTune.exe (maintainer notes)

Goal: a beginner downloads `WinTune.exe` from Releases, double-clicks,
the read-only checks run, and the pre-loaded dashboard opens. No
`.bat`, no Python install, no PowerShell knowledge, no admin rights.

## How it works

- `wintune_launcher.py` is the exe entry point: a Python port of the
  `WinTune.bat`/`WinTune.ps1` flow. It copies the bundled collectors,
  `lib/`, `dashboard.html` and `examples/` into `WinTune-results`
  next to the exe, runs the collectors via
  `powershell.exe -NoProfile -ExecutionPolicy Bypass -File ...`
  (continuing past failures), builds `WinTune-Results.html` and opens
  it. Read-only; installs nothing; never deletes user files.
- The collectors call back into Python for analysis. The launcher
  sets `WINTUNE_PYTHON` to itself and answers those calls in-process
  (`-u --version`, `-u -m wintune_next ...`), so the bundled analytics
  core runs with no system Python. The collectors prefer
  `$env:WINTUNE_PYTHON` when set and behave exactly as before
  otherwise, so the ZIP + `.bat` path is unchanged.
- `WinTune.spec` builds a PyInstaller **one-file, console, no-UPX**
  exe (UPX off = fewer antivirus false positives; console on = the
  checks can show progress and ask the bufferbloat question).
  `version_info.txt` carries the Windows version resource and must
  match `wintune_next/__init__.py` (a test enforces this).
- `requirements-build.txt` pins PyInstaller. Build-time only; WinTune
  itself has zero runtime dependencies.
- `build-windows.ps1` builds on Windows, smoke-tests the exe
  (`--self-test`, both shim calls), and writes `WinTune.exe.sha256`.
- `release-workflow-template.yml` is the full CD workflow: tests →
  tag/version check → build + smoke-test the exe on a Windows runner
  → draft release with `WinTune.exe`, `WinTune.exe.sha256`,
  `WinTune-<tag>.zip` and its checksum. Nothing publishes itself.

## Why GitHub builds it (not a laptop, not Linux)

PyInstaller cannot cross-compile: a Windows `.exe` must be built on
Windows. GitHub's `windows-latest` runners do that from the exact
tagged source, in public, with logs anyone can read — better for
trust than a binary built on one person's laptop. Expect the exe to
be roughly 10–20 MB (it embeds Python) and to take a few seconds to
start (one-file extraction). It is **unsigned**, so SmartScreen will
warn; see [docs/exe-and-smartscreen.md](../docs/exe-and-smartscreen.md).

## Turning it on (one-time, repo owner)

The template does nothing sitting in `packaging/`. To activate:

1. On GitHub, open `.github/workflows/` in `Ayan1302/WinTune`.
   - If `release.yml` doesn't exist yet: **Add file → Create new
     file**, name it `release.yml`.
   - If the older ZIP-only `release.yml` is already there: open it,
     click the pencil (Edit), select all, delete.
2. Paste the **entire contents** of
   `packaging/release-workflow-template.yml` and commit. (This commit
   only triggers normal CI; releases happen on version tags.)
3. On your laptop: `git pull`, then tag the release version and push
   the tag, e.g. `git tag v1.10.0` and `git push origin v1.10.0`.
   Never re-tag a version that already has a published release.
4. Watch **Actions → Release**. When green, open **Releases**, check
   the draft has all four assets (exe, exe checksum, ZIP, ZIP
   checksum), download the exe yourself, run it once, then click
   **Publish release**.

Until step 4 is done for a version, that version has no exe download
and the README says so. Don't announce the exe before it's attached.

## Building locally on Windows (optional)

```powershell
cd C:\tools\WinTune2   # or wherever your clone is
git pull
.\packaging\build-windows.ps1
.\dist\WinTune.exe --self-test
```

Needs Python 3.12 on the build machine only. `dist/` and `build/`
are build output — never commit the exe binary to git; it belongs on
the Release page, built by the workflow from the tag.

## CodeQL (security scanning)

`codeql-workflow-template.yml` in this folder is a ready-to-paste
GitHub CodeQL workflow (Python + Actions analysis on push, pull
request, and weekly). Like the release template, it does nothing
sitting in `packaging/`; the repo owner activates it once:

1. On GitHub, open `.github/workflows/` in `Ayan1302/WinTune`.
2. **Add file → Create new file**, name it `codeql.yml`.
3. Paste the **entire contents** of
   `packaging/codeql-workflow-template.yml` and commit.
4. Watch **Actions → CodeQL**. After the first green run, findings
   (if any) live under **Security → Code scanning**, and the CodeQL
   badge line in the template's header comment can be added to
   `README.md` next to the CI badge. Don't add the badge before the
   first run — it would show as broken.

Dependabot is already configured in `.github/dependabot.yml`
(weekly GitHub Actions + build-time pip updates); no paste needed.

## CI workflow permissions

CodeQL flagged `.github/workflows/ci.yml` ("Workflow does not
contain permissions"): without an explicit block the workflow token
gets broader default permissions than CI needs. CI only checks out
code and runs tests, so least privilege is `contents: read`.

`ci-workflow-template.yml` in this folder is the current `ci.yml`
plus that top-level permissions block. Like the other templates it
does nothing sitting in `packaging/`; the repo owner activates it:

1. On GitHub, open `.github/workflows/ci.yml` in `Ayan1302/WinTune`.
2. Click the pencil (Edit), select all, delete.
3. Paste the **entire contents** of
   `packaging/ci-workflow-template.yml` and commit.
4. Watch **Actions → CI** go green; the two CodeQL
   workflow-permissions findings then close on the next CodeQL run.

The release and CodeQL templates already declare top-level
`permissions:` (read-only, with write scoped to the one job that
needs it), so only `ci.yml` needs this paste.

## Code signing + WinGet (v1.22.0 prep, nothing enabled/submitted)

`release-workflow-template.yml` now contains optional signing
steps that stay **disabled until secrets exist**: SSL.com eSigner
(`ES_USERNAME`, `ES_PASSWORD`, `ES_CREDENTIAL_ID`,
`ES_TOTP_SECRET`) or Azure Artifact Signing via OIDC
(`AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`,
`AZURE_SIGNING_ENDPOINT`, `AZURE_SIGNING_ACCOUNT`,
`AZURE_CERT_PROFILE`) -- pick one path, set only its secrets in
repo Settings -> Secrets and variables -> Actions. With no
secrets the release is unsigned exactly as before. If secrets are
set, the workflow verifies the Authenticode signature (failing a
half-signed release), re-runs the self-test, and regenerates the
SHA256 last. Research, costs, eligibility (Azure is not available
to an individual in India today) and the recommendation:
[docs/code-signing.md](../docs/code-signing.md).

`winget/` holds portable-exe WinGet manifest templates
(`Ayan1302.WinTune`, placeholders deliberate) plus
`render_manifest.py` to render them for a published release.
Nothing is submitted; the guide is
[docs/winget.md](../docs/winget.md).
