# WinTune.exe, SmartScreen, and verifying your download

WinTune.exe is the no-friction way to run WinTune: download one file,
double-click it, the read-only checks run, and your results dashboard
opens in your browser with your data already loaded. No `.bat` file,
no Python install, no PowerShell knowledge, no admin rights.

> **Honest status:** the `.exe` is built automatically by GitHub from
> this repo's source when a version tag is pushed. It was first
> published in **v1.10.0** and tested on the author's laptop. The
> code in this repo may be newer than the latest published exe
> (check the Latest-release badge / Releases page); newest features
> reach the exe when that version is tagged and published, and are
> available meanwhile via the ZIP + `WinTune.bat` path in the
> [README](../README.md). If you don't see `WinTune.exe` under a
> release's Assets, it isn't out for that version, and any site
> offering one is not us.

## What happens when you double-click it

1. Windows may show a SmartScreen warning (explained below).
2. A console window opens and explains itself: read-only checks,
   nothing changed, deleted, installed or uploaded.
3. It creates a `WinTune-results` folder next to the `.exe` (or in
   your home folder if that spot isn't writable) and copies its
   bundled collector scripts there — only WinTune's own files, and it
   never deletes anything of yours.
4. The checks run in order: network, memory/storage/processes,
   boot/startup. One failing doesn't stop the rest. The bufferbloat
   step asks before its upload test, and you can skip it.
5. Your results dashboard opens in your browser: short summary,
   grades, calm fix cards and the fix catalogue, already loaded.
   Nothing was applied — applying any fix is a separate, reviewed
   step with a preview, a journal and an undo button/command.

The `.exe` contains the same open-source code as this repo: the
Python analytics core, the PowerShell collectors in `lib/`, and
`dashboard.html`. It installs nothing, phones home to nobody, and
never touches Defender, the firewall, Windows Update or services.

## Why SmartScreen warns ("Windows protected your PC")

SmartScreen warns about programs that are **not code-signed** with a
paid certificate and haven't built up a download reputation yet.
WinTune.exe is currently unsigned — code signing certificates cost
real money every year, and this is a free, open-source project, so
signing is a future step, not a done one. The warning therefore says
"unknown publisher". That is expected for WinTune today; it is not,
by itself, proof a file is safe or unsafe.

**Only** click **More info → Run anyway** if **all** of these hold:

- You downloaded `WinTune.exe` yourself from the official repo:
  <https://github.com/Ayan1302/WinTune/releases>
- The SHA256 checksum matches (next section) — this is the strong
  check, and it takes a minute.
- Nobody sent you the file over chat/email/a file-sharing site. If
  they did, delete it and download from the repo instead.

Some antivirus products also occasionally flag brand-new unsigned
PyInstaller-built programs as suspicious (a known false-positive
pattern for one-file Python apps). If yours does, verify the checksum
first; if it matches the release page, the file is exactly what
GitHub built from this source, and you can report the false positive
to your antivirus vendor. If the checksum does **not** match, do not
run it — delete it and re-download.

## Verify the SHA256 checksum (recommended, 1 minute)

Every release attaches `WinTune.exe.sha256` next to `WinTune.exe`.
In PowerShell, in the folder where you downloaded both:

```powershell
Get-FileHash .\WinTune.exe -Algorithm SHA256
Get-Content .\WinTune.exe.sha256
```

The two long hex strings must match exactly (letter case doesn't
matter). The same works for the ZIP with `WinTune-vX.Y.Z.zip.sha256`.
A match proves the file is byte-for-byte the one GitHub built and
published; a mismatch means the download is corrupted or tampered
with — delete it.

## Code signing: the honest roadmap

- **Today:** unsigned, SmartScreen warns, checksum verification is
  the trust anchor, and the full source is public so anyone can
  rebuild the `.exe` themselves (`packaging/build-windows.ps1`) and
  compare behaviour.
- **Future:** an Authenticode code-signing certificate (paid, yearly,
  identity-verified) would show a named publisher and, over time,
  build the reputation that stops the warning. The options, costs
  and eligibility are now researched in
  [code-signing.md](code-signing.md) (v1.22.0) and the release
  template has signing steps ready but disabled until secrets
  exist -- until a certificate is actually bought and a signed
  release published, we won't pretend the warning away. Signing
  also is not instant trust: reputation builds over weeks of
  clean installs, and EV certificates no longer bypass
  SmartScreen (Microsoft, 2024).

## Privacy, as always

`WinTune-results` describes your machine — file names, folder paths,
app and process names, Wi-Fi network name. It never leaves your PC
unless you send it. Read it before sharing, same as the ZIP path.
