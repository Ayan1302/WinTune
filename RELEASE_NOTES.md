# WinTune v1.27.0 — measure, decide, apply with undo

WinTune is declarative, reproducible Windows optimisation. It is NOT a
debloater, registry-hack pack, or "game booster". It measures first,
explains what it found, applies only reviewed changes with a journal,
and can undo its fixes (app updates are the labelled exception). Defender, firewall, Windows Update and
Windows services are never disabled. Nothing is auto-deleted or
auto-uninstalled.

## Modules

- **Network:** latency/jitter/loss, bufferbloat, DNS benchmark, gaming
  (CS2/Valorant) guidance, myths debunked, reversible fixes.
- **Memory:** pressure verdict, top consumers, startup RAM cost.
- **Storage:** drives, installers, duplicates (hash-verified, quarantine
  with undo — never delete), Documents/drive organisation, safe
  whole-folder relocation with shortcut + undo, merge several
  folders into one (renames conflicts, quarantines exact
  duplicates, undo restores originals), organise photos by date
  taken (EXIF/creation_time into YYYY/MM, missing dates labelled).
- **Processes:** census by category, safe autostart reduction.
- **Boot:** real boot-duration history, startup inventory, ranked trims.
- **Declarative engine:** plan/diff, journal-first apply, crash rollback,
  verified undo, drift detection. Portable `wintune.json` profile
  export/import for a new laptop. Performance budgets and redacted
  reports included.

## Quickstart

**Easiest: `WinTune.exe`** (attached to this release, with
`WinTune.exe.sha256`). Download it, double-click, and the read-only
checks run, then your results dashboard opens pre-loaded — no
Python install, no `.bat`, no admin rights. It is unsigned, so
SmartScreen will warn: only choose **More info → Run anyway** for a
file you downloaded from this repo, and verify the SHA256 first
(see `docs/exe-and-smartscreen.md` in the ZIP).

**ZIP path:** install Python 3.10+ from python.org (tick "Add
python.exe to PATH"), download `WinTune-v1.27.0.zip`, unzip, and
**double-click `WinTune.bat`** — same checks, same dashboard.
Nothing is changed or uploaded either way.

## What's new in v1.27.0

- **Live speed test:** **Test my speed** on the first screen --
  live download/upload, ping and wobble (jitter), Stop any
  time, plain verdict for gaming/streaming/calls. Empty test
  data only (about 35 MB), nothing personal sent, results
  saved on your PC and compared with your usual median.
  CLI: `.\wintune-cli.ps1 speed`. 693 Python tests.

## What's new in v1.26.1

- **Dashboard redesign:** the first screen is now a short PC
  health report -- verdict, overall grade, Fix what's safe, Undo
  last fix, More details. Navigation and secondary panels no
  longer compete with that decision.
- **Details are calmer too:** one report sheet, ruled rows instead
  of floating cards, restrained colour, smaller grade, plain-word
  labels (no emoji), and the same 14 tabs/features behind More.
- **No behaviour change:** fixes, preview/apply/undo, bridge
  safety, offline operation and dark/light support are unchanged.
  681 Python tests.

## What's new in v1.26.0

- **Simple first:** dashboard opens on one screen -- verdict,
  Fix what's safe, Undo last fix, More details. All 14 tabs are
  behind More; nothing removed, no new tabs.
- **One entry point:** `.\wintune-cli.ps1 help` (audit, measure,
  apply, undo -Last/-All, boot-culprits, drift, support-bundle),
  preview-first, journal-first, type UNDO to undo.
- **Proof + help:** measure medians before/after (3+ boots each
  side), one redacted support-bundle zip, boot culprits with
  frequency in Details, opt-in weekly read-only drift watch.
  680 Python tests.

## What's new in v1.25.1

- **Photo organiser fixes:** HEIC date reading now finds the
  Exif TIFF block inside real iPhone HEIC files (iloc/idat
  layout, no `Exif` prefix), and MOV `creationdate` reading no
  longer splits the file head into single bytes. Caught by CI
  Pester on v1.25.0.
- **Live progress:** dashboard applies/undos (organiser, merge,
  photos, relocate, duplicates) now show files done/total,
  current file, elapsed time and a progress bar while they run.
- **No dead catalogue cards:** Boot/Memory/Processes/Battery/
  Profile and every other card now has buttons or manual steps
  with a tab link. 664 Python tests.

## What's new in v1.25.0

- **Photo organiser by date taken:** `IMG_1234.HEIC` becomes
  `2026-12-22_143015_IMG_1234.heic` under `2026\12`, using the
  date inside the file (EXIF `DateTimeOriginal` / video
  `creation_time`), never the modified/copy date. Dashboard card
  (Preview -> Organise photos -> Undo), actions menu, and
  `Organise-WTPhotos` command. Live Photo pairs stay together,
  nothing is converted, files with no date inside are labelled
  and skipped unless you tick the modified-date fallback, exact
  duplicates are quarantined never deleted. Journal-first,
  verified, Undo restores original names/locations. 660 Python
  tests.

## What's new in v1.24.2

- **Protected-folder leaf check:** relocating/merging INTO a
  protected folder itself (e.g. destination parent
  `D:\node_modules`) is refused again -- a trailing "." dummy
  segment was being dropped by path normalisation, un-checking
  the leaf. Merge console counts now print instead of literal
  `{0}`/`{1}` placeholders. Duplicate-scan CI fixture isolation
  fixed. 647 Python tests.

## What's new in v1.24.1

- **CI test-fixture fix:** move round-trip tests no longer plant
  files under `AppData\Local\Temp` (Pester's TestDrive), which
  WinTune correctly refuses as a move location. No user-facing
  behaviour change; AppData stays protected. 645 Python tests.

## What's new in v1.24.0

- **Full audit hardening:** dashboard XSS fixes (crafted audit/history
  JSON can no longer inject script), no external webfonts (fully
  offline), visible version stamp in dashboard footer (bat vs exe
  parity check), stale results no longer embedded as current,
  bridge one-time launch token + cookie, unique bridge request
  files, journal containment, AppData/protected-path refusals,
  relocate-into-itself refusal, destination-collision seeding,
  storage journal-before-move, Maintain junction escape fix,
  GameMode PID-reuse guard, atomic journals, profile undo
  integrity, release-template signing/checksum validation.
  644 Python tests.

## What's new in v1.23.1

- **Merge folders fix:** empty source folders with equal-length
  paths (e.g. `Photos 2` and `Photos 3`) are now all removed
  after a verified merge -- a PowerShell `Sort-Object -Unique`
  by-length dedupe dropped one. Same fix in Undo cleanup.

## What's new in v1.23.0

- **Merge folders:** `Photos 2` ... `Photos 13` become one
  `Photos` folder. Dashboard catalogue card (one source per line
  -> Preview plan -> Merge -> Undo), actions menu, and
  `Merge-WTFolders` command. Same-name different files are kept
  both, renamed `name (2)`; exact duplicates (size + SHA256) are
  kept aside in `WinTune-Quarantine`, never deleted; shortcuts
  and open files stay where they are and are reported.
  Journal-first, verified, empty source folders removed only
  after verification, Undo restores the original folders.
  Cross-drive merges copy every byte behind the acknowledgement
  checkbox with a free-space check and progress.

## What's new in v1.22.3

- **CodeQL clean-up (tests only):** the last two High code-scanning
  findings were in the test suite itself -- a regex used to extract
  the dashboard welcome script, and the deliberately-inefficient
  old winget-id pattern kept as a reference. Both tests now use a
  real HTML parser / an explicit partition check. No user-facing
  behaviour change; includes the v1.22.2 bridge-disconnect fix and
  the v1.22.1 exe bundle fix.

## What's new in v1.22.2

- **Quiet bridge disconnects:** closing/refreshing the dashboard tab mid-response no longer prints a ConnectionAbortedError traceback in the WinTune window.

## What's new in v1.22.1

- **Exe bundle fix:** `lib/Hardening.ps1` (and `commands.ps1`) were missing from the packaged payload, so the memory/storage check printed a CommandNotFound error on real machines. Fixed, with a regression test asserting every lib/dot-sourced file is bundled.

## What's new in v1.22.0

- **Opt-in update check:** the dashboard gains a **Check for
  updates** button (and an automatic box you tick yourself).
  Nothing is checked until you ask. The check asks GitHub only
  for WinTune's latest release number -- nothing about your PC
  is sent, though GitHub sees your IP address like any website --
  caches the answer on your PC for 24 hours, and stays calm when
  offline. If a newer version exists you get a banner linking to
  the release page; WinTune **never downloads or installs
  updates itself**. Developers: `python -m wintune_next
  check-update`. See `docs/update-check.md` in the ZIP.
- **Code signing + WinGet, prepared honestly:** this release is
  still **unsigned** (SmartScreen guidance unchanged) and is
  **not on WinGet yet**. What shipped is the prep: researched
  signing options with costs/eligibility
  (`docs/code-signing.md` -- including why Azure Artifact Signing
  is not available to an individual developer in India today,
  and the Certum/SSL.com routes that are), signing steps in the
  release workflow template that stay disabled until secrets
  exist, and a portable-exe WinGet manifest template plus
  submission guide (`docs/winget.md`). 542 Python tests.

## What's new in v1.21.0

- **Declarative profile (`wintune.json`):** the dashboard gains a
  **Profile tab**. Export your verified settings -- DNS, network
  profile, adapter power saving, power/startup preferences,
  organiser folder rules, and optionally your app list as winget
  IDs -- to one readable, schema-versioned file. It is settings
  only, redacted: no files, passwords, Wi-Fi names, usernames or
  paths, and private/router DNS stays out unless you opt in. It
  is not a clone of your PC. On a new laptop, import previews
  the difference grouped by administrator permission; tick what
  you want (Private profile and apps stay unticked by default),
  Apply journals first and verifies, Undo restores settings and
  preferences. Unknown keys in a hand-edited file are refused,
  admin items are skipped calmly without permission rather than
  half-applied, and winget app installs are honestly **not
  undoable** behind an acknowledgement. Developers get
  `python -m wintune_next declarative-profile
  export|validate|plan|apply|undo`. See
  `docs/declarative-profile.md` in the ZIP. 515 Python tests.

## What's new in v1.20.0

- **Battery health + Wi-Fi placement:** the dashboard gains a
  **Battery tab** (part of the normal audit, read-only) showing
  wear honestly -- design vs full-charge capacity health/wear %,
  cycle count when Windows reports it, charge/status, and a rough
  drain estimate with its limits stated. Desktops get a calm
  "no battery" result; battery serial numbers are never
  collected. The new **Wi-Fi tab** is a walk-around mode: carry
  the laptop, watch live signal % / band / channel / link rate
  update every few seconds, mark spots (desk, doorway, router
  shelf) and compare them honestly -- differences under about
  5 points are noise, not a winner. Your network name is shown
  only on the page, never in the copied summary or history.
  Opened as a plain file, both tabs degrade to copy-commands
  plus a labelled demo. History now trends battery wear and
  Wi-Fi signal too. See `docs/battery-wifi.md` in the ZIP.
  479 Python tests.

## What's new in v1.19.0

- **App updates audit:** WinTune now asks winget which of your
  apps have a newer version (read-only check, part of the normal
  audit) and the dashboard's **App updates tab** lists them in
  plain language with counts. Tick the apps you want (or Update
  all safe), read the warnings, confirm -- each app updates one
  by one via winget, installers and Windows permission prompts
  shown, never silent, never bulk. Unknown-version and pinned
  apps are listed but excluded from one-click. Honest exception
  to the undo promise: **app updates are NOT undoable by
  WinTune** -- the tab says so before you confirm, suggests a
  restore point and closing the apps first, and keeps a note of
  what changed (a record, not an undo). See
  `docs/app-updates.md` in the ZIP. 435 Python tests.

## What's new in v1.18.0

- **Guided first run:** first time you open the dashboard, a calm
  3-screen welcome explains WinTune in plain words -- what it
  does, that nothing is deleted (measurement first), and that
  you approve every change (Preview -> Do it -> Undo). Skip it,
  tick "Don't show this again", or replay it any time from
  **Help / About**. It never blocks your results, and demo data
  is labelled as demo right inside the welcome. 417 Python tests.

## What's new in v1.17.0

- **History + drift watch:** every run now remembers your grades
  on your PC only (`backups\history\history.json` — no paths,
  usernames or IP addresses, nothing uploaded, demo data never
  recorded). The dashboard's new **History tab** shows grade over
  time, per-module trend, a monthly health summary, and calm
  drift warnings when something quietly changes back ("DNS
  changed back", startup creep, storage filling, grade slips).
  Export a redacted JSON or delete your history (one file,
  confirmation first) right from the tab. See `docs/history.md`
  in the ZIP. 407 Python tests.

## What's new in v1.16.0

- **Edge-case hardening:** second WinTune window, double-clicked
  Apply, files open in another app, OneDrive placeholders, very
  long paths, destination filling up, PC sleeping mid-copy, and
  Undo after a journal/target was moved are all handled calmly
  with a journal and a next step -- see `docs/edge-cases.md`.
  New PowerShell window? `. .\commands.ps1` loads all commands.

- **Cross-drive relocate from the dashboard:** moving a heavy
  folder to another drive (e.g. a 66 GB game folder C: -> D:) now
  previews size/file count and destination free space, refuses
  calmly if space is insufficient, and unlocks Apply only after
  ticking "I understand this copies every byte and can take a
  long time" plus a confirm restating size/destination. Progress
  is shown while copying; partial copies are journalled and
  never auto-deleted; Undo copies back with the same warning.
  384 Python tests.

## What's new in v1.14.1

- **Dashboard text stays inside its card:** long technical
  details, file paths and advanced commands now wrap instead of
  stretching the page sideways (found on real hardware: the
  cross-drive relocate refusal line). Same audit applied to
  results, the short summary, path inputs and file chips.
  370 Python tests.

## What's new in v1.14.0

- **New dashboard design:** calm editorial report-card look --
  light warm theme with dark mode following your system, giant
  grade letter, module rows, sticky tab views, collapsible fix
  catalogue, larger tap targets, print-friendly short summary.
  Every v1.13 feature is preserved: short summary + copy,
  Fix what's safe with before/after proof, Preview/Apply/Undo
  buttons when WinTune opens the page, advanced commands,
  demo/embedded/drag-drop. Fonts fall back to system fonts
  offline. 369 Python tests.

## What's new in v1.13.0

- **Fix what's safe, in one click:** the dashboard batches only
  measured, reversible fixes behind one preview + one confirmation
  -- DNS / home profile / adapter napping when flagged, plus filing
  loose files in Downloads/Documents when found. Each fix keeps its
  own undo journal (individual Undo + Undo-all), administrator
  fixes share one Windows permission prompt, and partial failures
  are reported calmly while the rest continue. Duplicates,
  relocating folders, startup trims and manual fixes are never
  batched -- those need your decision.
- **Before/after proof:** affected checks are re-measured after
  applying and shown plainly ("Web addresses: 68 ms -> 9 ms",
  "Loose files in Downloads: 2,316 -> 0"), honestly labelled when
  timings vary or do not improve.
- **Short summary:** a concise, copyable summary at the top of the
  dashboard -- grade, healthy checks, fixes done/available, proof
  -- with no paths, usernames or IP addresses, safe to share.
  363 Python tests.

## What's new in v1.12.2

- **Relocate refusals explain themselves:** previewing a move
  WinTune will not do (found on real hardware: `C:\games` to
  `D:\games\`) showed only a generic "stopped" message. Now the
  dashboard headline says the specific plain-language reason and
  what to do instead -- different drives (move games via
  Steam/Epic library settings, or pick a same-drive destination),
  game/app/system folder, destination already exists, whole
  drive, nested move, shortcut in the way -- with the raw reason
  only behind "Advanced: technical details". Nothing was moved.
  354 Python tests.

## What's new in v1.12.1

- **Calm administrator-permission flow for network fixes:**
  found on real hardware -- applying DNS/profile fixes from the
  dashboard without admin showed raw Windows error text. Now
  Preview warns calmly ("This one needs administrator
  permission. Nothing was changed.") and offers **Reopen WinTune
  with permission**: approve the Windows prompt and the same
  results dashboard reopens (no audit re-run), then preview and
  confirm again. Raw errors live only behind "Advanced:
  technical details". 351 Python tests.

## What's new in v1.12.0

- **Dashboard buttons, no PowerShell:** when WinTune.exe /
  WinTune.bat opens your dashboard, fix cards and the catalogue
  have Preview plan -> summary -> Apply -> Undo buttons
  (organise, duplicates, relocate, network fixes). Served only
  from your own PC (127.0.0.1 + one-time token) while the WinTune
  window stays open; a random website cannot trigger them. The
  advanced copy-command stays on every card, and opening the
  dashboard as a plain file is copy-command mode exactly as
  before. 343 Python tests.

## What's new in v1.11.0

- **Fix catalogue in the dashboard:** "What WinTune can fix" lists
  every fix -- network DNS/profile/NIC, file organiser, duplicate
  quarantine, folder relocation, storage quarantine, boot trims,
  plus manual Ethernet/5GHz and router SQM guidance -- with what it
  does, how, who does it, and risk + undo, even when your audit
  did not trigger it.
- **Organiser/duplicates/relocate in the exe:** after the audit,
  WinTune.exe and WinTune.bat offer optional actions (type `A`, or
  Enter to finish and change nothing). Each scans first, shows a
  plan summary, and only moves files after you type `APPLY` --
  journal-first, verified, undo printed, quarantine never
  deletes. 330 Python tests.

## What's new in v1.10.1

- **Dashboard footer now leads with `WinTune.exe`** (download from
  Releases, double-click, SmartScreen explained calmly) instead of
  the old ZIP + Python + `WinTune.bat` steps, and a literal
  unicode-escape rendering bug in that footer is fixed. ZIP/.bat
  remains the documented alternative. 322 Python tests.

## What's new in v1.10.0

- **WinTune.exe — no `.bat`, no Python install.** A one-file exe
  built by GitHub Actions on a Windows runner from this exact
  tagged source (PyInstaller; build logs are public). Double-click:
  it stages its bundled collectors into `WinTune-results` next to
  the exe, runs the read-only network / memory-storage-processes /
  boot checks continuing past any single failure, then opens your
  pre-loaded dashboard. No admin rights, installs nothing, deletes
  nothing, no telemetry. Unsigned for now, so SmartScreen warns —
  checksum verification and the signing roadmap are in
  `docs/exe-and-smartscreen.md`. The ZIP + `WinTune.bat` path is
  unchanged and still works.
- Includes Dashboard v2 calm issue cards (v1.9.0) and the
  real-hardware dashboard fixes (v1.8.1) unchanged. 315 Python tests.

Explainer videos (horizontal and vertical) are attached to the GitHub
release as assets; their scripts live in [`video/`](video/).

## Safety promises

Dry-run by default. Journal before any change. Verified undo (app updates are the honest exception: preview + confirm, NOT undoable by WinTune, warned up front). Protected
paths, game/app/system folders and shortcuts are refused. No placebo
tweaks.

## Honest limitations

Windows cannot match Linux in every way, and WinTune won't pretend
otherwise. Startup-impact figures are estimates. Some measurements need
an admin shell. PowerShell modules are tested in CI (Pester) and on real
hardware, but your machine may differ — review every plan before applying.

MIT licence. Copyright © 2026 Ayan Mishra.
