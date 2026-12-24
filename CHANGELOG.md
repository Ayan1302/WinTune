# Changelog

All notable changes to WinTune are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).
The version's single source of truth is `wintune_next/__init__.py`.

## [Unreleased]

## [1.27.0] - 2026-12-24

### Added

- **Live speed test.** One **Test my speed** button on the
  Simple screen (detail + recent tests under More details ->
  Wi-Fi): live download/upload progress, ping and wobble
  (jitter), Stop any time, and a plain-words verdict for
  gaming, streaming and video calls. Empty test data only
  (about 35 MB, said up front), default Cloudflare endpoint,
  configurable by env var on the PC only (the dashboard can
  never choose a server), results saved locally and compared
  with the median of past tests. CLI: `.\wintune-cli.ps1
  speed` / `speed -History`. See `docs/speed-test.md`.
  693 Python tests pass.

## [1.26.1] - 2026-12-24

### Changed

- **Dashboard redesign, no new features.** Simple mode is a short
  PC health report: verdict, overall grade, Fix what's safe, Undo
  last fix and More details, with navigation and secondary panels
  hidden until requested. Details use one report sheet with ruled
  rows, restrained type/colour, a smaller grade and plain-word
  labels instead of emoji. All 14 tabs and existing behaviour are
  preserved; offline, dark/light, mobile and print layouts remain.
  681 Python tests pass.

## [1.26.0] - 2026-12-24

### Changed

- **Simple mode is the default dashboard.** One screen: plain
  verdict, Fix what's safe, Undo last fix, More details. The
  14 existing tabs, module rows, drop zone, short summary and
  update bar are hidden behind **More details** (choice
  remembered); nothing was removed and no new tabs were added.
  Nav in plain words: Home / What to do / Check again.

### Added (only where they simplify)

- **One entry point** `wintune-cli.ps1` (+ `wintune` function
  after `. .\commands.ps1`): audit, measure, apply
  dns|profile|nic, undo, boot-culprits, drift, support-bundle.
  Preview by default; apply is journal-first; undo requires
  typing UNDO. (Named `-cli` because Windows filenames are
  case-insensitive and `WinTune.ps1` is the launcher.)
- **Undo without journal hunting:** `undo -Last` / `undo -All`
  discovers journals under `backups\`, newest first, dispatches
  only to known verified `Undo-WT*` functions, skips
  already-undone/unknown with reasons.
- **Measure proof:** `measure` records boot time, available RAM
  and process count per boot (read-only, numbers only, same boot
  de-duplicated); `measure compare` shows median before vs after
  and refuses a verdict under 3 boots per side.
- **Support bundle:** one redacted zip (errors, Windows/hardware
  basics, counts) with a README of what is NOT included. Local
  only; sending is the user's call.
- **Boot culprits with frequency** inside Details: repeat
  offenders first, "5 of 14 boots, typically +2.0s, worst +4.1s".
- **Optional drift watch** inside Details: opt-in weekly
  read-only scheduled check writing `backups\drift\last-drift.txt`;
  dry-run preview before install, one-command uninstall, never
  applies fixes. 680 Python tests pass.

## [1.25.1] - 2026-12-22

### Fixed

- **Photo organiser Pester failures (CI #92, 3 fails):** HEIC
  `Get-WTPhotoDate` only scanned for an `Exif\0\0` prefix, but
  real HEIC Exif items (iloc/idat) carry a 4-byte offset then the
  TIFF header -- now falls back to TIFF-signature scan (Python
  scan fallback mirrors it). MOV `creationdate` scan built
  `$chunks = @($head)`, and `@()` enumerates a `byte[]` into
  single bytes, so no chunk ever contained the text -- chunks
  are an ArrayList now. Apply/undo failure was downstream of
  the HEIC date miss.
- **Live apply progress:** every file-moving dashboard apply/undo
  (organiser, duplicates, relocate, merge, photos) is now a
  polled job showing files done/total, current file, elapsed
  time and a progress bar; PowerShell streams per-file
  `WINTUNE-PROGRESS` lines. Same-drive applies no longer block
  on a static "Applying journal-first" line.
- **No dead catalogue cards:** every All-fixes card now has
  Preview/Apply/Undo bridge buttons, or a button to the tab
  that does it plus honest manual steps and why there is no
  one-click button (Boot/Storage no longer claim one). Test
  asserts every card has an action. 664 Python tests pass.

## [1.25.0] - 2026-12-22

### Added

- **Photo organiser by date taken:** iPhone HEIC/JPG/MOV imports
  are renamed `YYYY-MM-DD_HHmmss_IMG_1234.heic` and filed under
  `YYYY\MM` using the date inside each file -- EXIF
  `DateTimeOriginal` (HEIC via ISO-BMFF meta/iloc, JPEG APP1) and
  QuickTime `creationdate` / `mvhd` creation_time -- never the
  modified/copy date. Dashboard catalogue card (Preview ->
  Organise photos -> Undo), actions menu option 5,
  `collect-photos.ps1`, `Organise-WTPhotos` /
  `Undo-WTPhotoOrganise`, and read-only CLI preview
  (`python -m wintune_next photos-plan`). Live Photo pairs and
  `.aae`/`.xmp` sidecars move together under the photo's date;
  nothing is converted or re-encoded. Files with no date inside
  are labelled and skipped unless the modified-date fallback is
  explicitly ticked (then marked `modified-fallback` in plan and
  journal). Exact duplicates (size + SHA256) kept aside in
  `WinTune-Quarantine`, never deleted; same-name different files
  kept both renamed `name (2)`; already-organised files left
  alone (re-run is a no-op); destination may be the source itself
  (in-place). Journal-first (`backups\photos\`), verified,
  cross-drive behind the acknowledgement checkbox. Excluded from
  Fix what's safe. 660 Python tests pass.

## [1.24.2] - 2026-12-22

### Fixed

- **Protected leaf folder allowed as destination parent:**
  `Get-WTRelocatePlan` (and merge) appended a trailing `\.` dummy
  so the folder-segment check included the leaf, but the v1.24.0
  path normaliser drops `.` segments -- so a destination parent
  that IS a protected folder (`D:\node_modules`) passed. Dummy is
  now a named placeholder segment; Python parity + static guards
  added. CI evidence: Pester 165 passed / 2 failed on dc92ecc.
- **Merge console literal `{0}`/`{1}`:** `"a {0}" + "b {1}" -f x, y`
  formats only the second string in PowerShell; concatenation is
  now parenthesised at all three merge Write-Host sites.
- **Duplicate-scan fixture isolation:** the v1.4.1 regression
  Describe reused the shared TestRoot `Downloads` tree planted by
  the earlier Describe (TestDrive used to reset per Describe),
  merging scans into a 5-file group. It now uses `Downloads2`.
  647 Python tests pass.

## [1.24.1] - 2026-12-22

### Fixed

- **CI Pester fixtures vs AppData protection:** Pester's
  `$TestDrive` lives under `AppData\Local\Temp`, which v1.24.0
  correctly refuses as a move source/destination, so 10 relocate /
  merge / duplicate round-trip tests failed in CI. Fixtures now
  plant files in a repo-local test root (`tests/TestRoot.ps1`,
  gitignored, Public-profile fallback); the AppData protection is
  unchanged and regression-tested in Python and Pester.
  645 Python tests pass.

## [1.24.0] - 2026-12-22

### Fixed / Security

- Full-project audit: dashboard XSS, offline fonts, version stamp,
  stale-result embedding, bridge launch-token cookie + request race,
  lock signal-0, journal path containment, protected AppData paths,
  relocate self-move, collision seeding, PowerShell journal-first /
  junction / PID-reuse / atomic-journal fixes, profile/history
  integrity, workflow template signing + checksum verification.
  644 Python tests pass.

## [1.23.1] - 2026-12-22

### Fixed

- **Merge folders empty-folder removal (CI Pester failure):**
  `Sort-Object { $_.Length } -Unique` dedupes *by length*, so
  equal-length source paths (`Photos 2` / `Photos 3`) collapsed
  to one entry and an empty source folder survived apply; the
  same pattern in Undo cleanup could leave a created folder
  behind. Both now dedupe by path value (`Select-Object
  -Unique`) before sorting deepest-first. Regression guard in
  `tests/test_merge_folders.py`.

## [1.23.0] - 2026-12-22

### Added

- **Merge folders:** merge several folders (e.g. `Photos 2` ...
  `Photos 13`) into one destination from the dashboard catalogue
  (one source per line -> Preview plan -> Merge -> Undo), the
  actions menu, `collect-merge.ps1`, `Merge-WTFolders` /
  `Undo-WTMergeFolders`, and a read-only CLI preview
  (`python -m wintune_next merge-plan`). Relative paths preserved;
  same-name different files kept both renamed `name (2)`; exact
  duplicates (size + SHA256, same-size candidates only hashed)
  kept aside in `WinTune-Quarantine`, never deleted; shortcuts,
  system files, links and locked/placeholder/long-path files
  skipped and reported. Journal-first (`backups\merge\`),
  verified size/hash, empty source folders removed only after
  verification, Undo restores original folders including empty
  ones. Overlapping/protected/drive-root refusals with calm copy;
  cross-drive merges behind the acknowledgement checkbox with
  free-space check and progress job. Excluded from Fix what's
  safe (which folders matter is a human decision).

## [1.22.3] - 2026-12-22

### Fixed

- Last two CodeQL High findings, both in tests: `test_welcome.py` now extracts the dashboard welcome script with `html.parser` instead of a regex ("Bad HTML filtering regexp"), and `test_codeql_fixes.py` states the old winget-id language as an explicit partition check instead of compiling the inefficient pattern it guards against. Test-only; no behaviour change.

## [1.22.2] - 2026-12-22

### Fixed

- Dashboard bridge no longer prints a ConnectionAbortedError traceback when the browser tab is closed or refreshed mid-response; disconnects are handled quietly.

## [1.22.1] - 2026-12-22

### Fixed

- Exe payload now includes `lib/Hardening.ps1` and `commands.ps1`; regression guard covers every lib/dot-sourced .ps1 file.

## [1.22.0] - 2026-12-22

### Added

- **Opt-in update check:** dashboard **Check for updates** button
  plus an automatic box the user ticks themselves (browser-local
  preference), and CLI `python -m wintune_next check-update`.
  This is WinTune's only outbound network call: one unauthenticated
  GET to GitHub's latest-release endpoint for `Ayan1302/WinTune`,
  nothing about the PC sent (privacy copy shown before clicking;
  GitHub sees the IP, like any website), answer cached on-PC for
  24 hours (`backups/update-check/cache.json`), offline/rate-limit
  calm with stale cache labelled, drafts/pre-releases and foreign
  release URLs refused, numeric semver-ish comparison (release >
  its pre-releases, unparseable never newer, ahead-of-published
  stated honestly). A newer release shows a dashboard banner
  linking to the release page -- **no silent download, no install,
  ever**. Plain-file dashboard explains and links instead of
  fetching. See `docs/update-check.md`.
- **Code-signing prep (not enabled, nothing purchased):**
  `docs/code-signing.md` researches current options with sources
  and check dates -- Azure Artifact Signing (~$9.99/month but
  individuals US/Canada only and India absent from the
  organisation list, so not eligible for the maintainer today),
  Certum Open Source cloud (~EUR 49/year, non-commercial public
  OSS, manual SimplySign signing), Certum Standard OV, SSL.com
  IV + eSigner (~$309/year all-in, CI-automatable), other OV CAs,
  and EV (no SmartScreen advantage since 2024; do not buy for
  that). Recommendation and sequencing included. The release
  workflow **template** in `packaging/` gains signing steps
  disabled until secrets exist (SSL.com eSigner `ES_*` or Azure
  OIDC `AZURE_*`, pick one), signature verification that fails a
  half-signed release, and final checksum regeneration after
  signing. `.github/workflows/` untouched; exe still unsigned.
- **WinGet prep (not submitted):** portable-exe manifest templates
  in `packaging/winget/` (`Ayan1302.WinTune`, `InstallerType:
  portable`, x64, user scope, command alias, deliberate
  placeholders), a local renderer
  (`packaging/winget/render_manifest.py`) that refuses bad
  versions/hashes, and `docs/winget.md` submission guide
  (validate, sandbox install test, one version per PR, sign
  first). WinTune is not on WinGet yet and does not claim to be.
  542 Python tests (27 new; network always mocked).

## [1.21.0] - 2026-12-22

### Added

- **Declarative profile `wintune.json`:** export current verified
  settings to one schema-versioned, human-readable profile
  (DNS / network profile / NIC power saving, power + gaming
  preferences, startup disable/keep name patterns, organiser
  folder rules, WinTune thresholds, optional winget app list)
  and import it on a new laptop. Export is redacted by
  construction: no files, passwords, SSIDs, usernames, paths,
  or IPs beyond chosen DNS (private/router DNS and the app
  list are explicit opt-ins); a profile is a settings recipe,
  not a PC clone. Import validates strictly (unknown keys
  refused, protected startup patterns refused, organiser
  protection cannot be weakened; legacy config `wintune.json`
  converts with a warning), previews the diff vs this PC
  grouped by administrator permission (Private profile and
  apps unticked by default), applies only ticked items
  journal-first (`backups/profile/` + per-setting
  `backups/profile-system/`, verified read-back) with calm
  partial failure and Undo; admin items are skipped, never
  half-applied, when the session is not elevated. Winget app
  installs are opt-in behind a not-undoable acknowledgement,
  per-app `--exact`, never `--all`/`--silent`. Dashboard
  **Profile tab** (export download, import file picker ->
  preview -> apply -> undo; plain-file copy-command degrade,
  labelled demo) plus CLI `declarative-profile
  export|validate|plan|apply|undo`. Imported startup/
  organiser/threshold preferences live in
  `backups/profile/applied-preferences.json`; organiser
  categories now drive the Python organiser plan. Example in
  `examples/profile-wintune.json`; see
  `docs/declarative-profile.md`. 515 Python tests.

## [1.20.0] - 2026-12-22

### Added

- **Battery health + Wi-Fi placement:** new read-only battery
  collector (`collect-battery.ps1`, part of the normal exe/.bat
  audit, `data/battery.json`; CLI `python -m wintune_next
  battery`) and dashboard **Battery tab**: design vs full-charge
  capacity wear % (CIM `root\wmi` classes, `powercfg
  /batteryreport` XML fallback), cycle count when the firmware
  reports it (missing/zero shown as "not reported", never
  invented), current charge/status, and a rough drain estimate
  that always carries its limits. Plain verdict bands (healthy /
  normal wear / worn / heavily worn, swollen-battery safety note);
  desktop/no-battery is a calm state, not an error. Battery serial
  numbers are never collected (CIM query does not request them;
  the powercfg parser drops them unread). Bridge refresh is one
  allowlisted read-only check with no parameters.
- **Wi-Fi walk-around mode:** dashboard **Wi-Fi tab** polls one
  allowlisted read-only bridge sample (`wifi`/`sample`, fixed
  `netsh wlan show interfaces` argv server-side, 1.5 s rate-limit
  cache) every ~3 seconds: live signal %, band, channel, radio
  and link rate (labelled a negotiated ceiling, not internet
  speed). Mark spots (label + average of last readings), compare
  with the noise limit stated (under ~5 points is a tie), 2.4 vs
  5/6 GHz guidance, Stop button (also stops after 15 minutes or
  on leaving the tab). Privacy: the SSID is shown locally only
  and never enters the copied summary, history or exports; spot
  labels stay in the page; the BSSID is never collected.
  Plain-file mode degrades to the netsh copy-command plus a
  labelled synthetic demo walk-around; no-adapter/disconnected
  are calm states.
- **History + summary:** entries now trend battery health/wear %
  and cycle count plus Wi-Fi channel/link rate (numbers only);
  drift watch flags a >=5-point health drop, +100 cycles, or a
  >=20-point signal drop. The copyable short summary gains a
  battery line and a redacted Wi-Fi walk-around line. See
  `docs/battery-wifi.md`. 479 Python tests (count
  reconciled: includes the 5 CodeQL regression tests
  that landed before v1.17.0 and were under-counted
  in the v1.17-v1.19 notes).

## [1.19.0] - 2026-12-22

### Added

- **App updates audit:** new read-only winget collector
  (`collect-app-updates.ps1`, part of the normal exe/.bat audit,
  `data/app-updates.json`; CLI `python -m wintune_next
  app-updates`) and dashboard **App updates tab** listing outdated
  apps in plain language with counts (ready / named-directly /
  unknown-version / pinned / excluded). The winget table is parsed
  by column layout, not English headers (locale-safe; ANSI,
  spinner, CRLF/BOM handled; winget-missing and source-agreement
  states explained calmly, agreements never accepted in the
  read-only check). Unknown-version and pinned apps are shown but
  excluded from one-click. Safe update via the bridge: Preview
  list -> tick apps or Update all safe (ready only) -> warnings +
  "I understand app updates cannot be undone by WinTune"
  acknowledgement -> confirm restating the list -> per-app
  `winget upgrade --id <Id> --exact` (never `--all`, never
  `--silent`; installer/UAC prompts shown, declining skips that
  app calmly), progress + per-app results, and a note in
  `backups/app-updates/` written before the first installer runs.
  Honesty, pinned by tests: **app updates are NOT undoable by
  WinTune** -- restore point suggested, close-the-app warning,
  no Undo button, never batched into Fix what's safe. Only IDs
  from the server-side preview plan can be upgraded; the browser
  cannot invent or sneak in an excluded ID. Plain-file mode
  degrades to per-app copy-commands; demo list is labelled
  synthetic. See `docs/app-updates.md`. 435 Python tests.

## [1.18.0] - 2026-12-22

### Added

- **Guided first run:** the dashboard now opens with a calm
  3-screen welcome on first visit -- (1) what WinTune does, in
  plain words; (2) nothing is deleted, measurement first;
  (3) you approve every change, Preview -> Do it -> Undo.
  Skip / Back / Next, clickable progress dots, and a pre-ticked
  "Don't show this again" (untick to see it next visit).
  It is an inline panel, not a modal: results render first and
  stay usable below it, and focus is never stolen on auto-show.
  Demo data and real results get their own honest wording
  ("Explore the demo" vs "See my results"). Replay any time
  from **Help / About** (top bar and footer). Bridge-independent:
  no bridge action or token -- the preference is stored in
  localStorage plus a cookie, because the bridge's random port
  is a new browser origin every run while cookies ignore ports,
  so "don't show again" actually sticks across WinTune.exe /
  WinTune.bat runs, plain-file opens and the demo page alike.
  Keyboard (Tab, arrows, Esc), screen-reader announcements,
  reduced-motion, small-screen and print handling included.
  417 Python tests.

## [1.17.0] - 2026-12-22

### Added

- **History + drift watch:** every WinTune.exe / WinTune.bat run
  appends one small entry (timestamp, overall + per-module grades,
  key metrics, fixes applied since the previous check) to
  `backups/history/history.json` in the WinTune folder -- the same
  machine-local, git-ignored `backups/` tree as the undo journals.
  Local only, no telemetry/upload; allowlisted metrics only, so no
  file paths, usernames, SSIDs, startup names or IP addresses are
  stored (DNS/startup are fingerprints + kind/count, stripped from
  exports and the embedded dashboard copy). Demo data never records;
  the dashboard demo history is a separate labelled synthetic
  series. New dashboard **History tab**: grade-over-time chart,
  per-module trend, monthly (last-30-days) health summary, recent
  checks, and calm plain-language drift versus the previous check
  and a ~30-day baseline ("DNS changed back", startup creep,
  storage filling, grade change, profile/NIC quietly reverting,
  boot/bufferbloat/memory/process changes). **Export history**
  (redacted JSON, re-droppable onto the dashboard) and **Delete
  history** (confirmation; bridge token-gated; deletes exactly the
  one history file; plain-file page degrades to instructions).
  Bridge allowlist gains only `history export|delete`; applied/
  undone fixes are recorded as friendly-name events. CLI:
  `python -m wintune_next history show|drift|export|record|delete`.
  See `docs/history.md`. 407 Python tests.

## [1.16.0] - 2026-12-22

### Added

- **Edge-case hardening pass:** single-instance lock for the
  dashboard bridge (second window calmly refused, stale lock
  reclaimed); one mutating apply at a time server-side plus
  dashboard buttons disabling while applying (double-click /
  refresh cannot double-apply); open-file, OneDrive-placeholder
  and long-path preflight skips per file in organise/duplicates
  apply (rest continue, journal records the reason, placeholders
  never trigger a download); destination free-space recheck and
  partial-copy recovery guidance; sleep prevention during long
  copies/applies; calm specific Undo recovery when the journal
  or target is missing/renamed; `commands.ps1` one-line entry so
  a new PowerShell window loads all commands; grade-drop-after-fix
  variance explanation in before/after proof. See
  `docs/edge-cases.md`. 384 Python tests.

## [1.15.0] - 2026-12-22

### Added

- **Cross-drive relocate in the dashboard, with strong warnings:**
  previewing a move to another drive now shows the real plan
  (file count, size, destination, destination free space) instead
  of a refusal dead-end, and refuses calmly when free space is
  insufficient. Apply stays locked until "I understand this
  copies every byte and can take a long time" is ticked, then a
  confirm dialog restates size/destination; the acknowledgement
  is also required server-side in the single-use plan flow.
  Copying runs as a polled job with progress (copied GB, percent,
  elapsed, measured from the destination); closing the tab does
  not cancel, closing the WinTune window interrupts and may leave
  a partial copy -- journalled, never auto-deleted, state
  explained calmly. Games folders get a launcher-relink warning.
  Undo copies every byte back behind the same warning. Same-drive
  flow and the command path (`-AllowCrossDrive`) unchanged.
  374 Python tests.

## [1.14.1] - 2026-12-22

### Fixed

- **Dashboard long-text overflow (real-hardware screenshot find):**
  a long mono line under "Advanced: technical details" (the
  cross-drive relocate refusal with full paths) did not wrap and
  stretched outside its card, breaking the layout. `pre`/`code`/
  details content now uses `white-space: pre-wrap` +
  `overflow-wrap: anywhere` with `max-width: 100%`, and the other
  long-text areas were audited the same way -- bridge results,
  short summary, advanced commands, path inputs, file chips,
  card text and stat/bar labels all wrap, and flex/grid children
  can shrink below content width (`min-width: 0` /
  `minmax(0, 1fr)`). Guard-tested. 370 Python tests.

## [1.14.0] - 2026-12-22

### Changed

- **Dashboard design adoption:** Ayan's editorial design (light
  warm report-card theme, Bricolage Grotesque + IBM Plex with
  system-font offline fallback, giant grade letter, module rows,
  sticky tab views, collapsible catalogue) merged onto the
  v1.13 dashboard with zero feature loss -- short summary + copy,
  Fix what's safe, bridge Preview/Apply/Undo, catalogue, calm
  cards, demo/embedded/drag-drop and no-bridge degrade all
  preserved and guard-tested. Refinements: summary -> fix-safe
  -> cards hierarchy with emphasis panels, 44px tap targets,
  contrast-checked palettes in both themes (dark keeps a subtle
  blue-black tint), responsive mobile, print-friendly summary.
  369 Python tests.

## [1.13.0] - 2026-12-22

### Added

- **"Fix what's safe" one-button + before/after proof + short
  summary (dashboard):** one combined Preview -> one confirmation
  batches only measured, journalled, undoable fixes: DNS / home
  profile / NIC power saving when the audit flagged them, plus
  organising loose files in Downloads/Documents only when the
  read-only preview scan finds some (known folders only, no custom
  paths). Duplicates quarantine, relocate, boot/startup trims,
  storage quarantine and manual fixes (Ethernet/5 GHz, router SQM)
  are deliberately excluded with the reason shown -- they need a
  human decision. Apply runs sequentially (organise first, NIC
  last), per-fix journal, partial failures reported calmly while
  the rest continue, individual Undo + Undo-all. Administrator
  fixes are grouped behind one "Reopen WinTune with permission"
  prompt; unelevated apply is refused before anything runs.
  Before metrics are captured at preview and affected checks are
  re-measured after apply (`measure` bridge action: DNS timing,
  profile, NIC state, gateway jitter/loss, loose-file recount),
  shown as plain before -> after lines that are honest about
  measurement variance / no improvement. A concise **short
  summary** panel (overall grade, healthy checks, top fixes
  done/available, proof highlights) is copyable as redacted text
  -- no paths, usernames or IP addresses. Without the bridge the
  panel explains and copy-command stays; demo data says there is
  nothing to fix. 363 Python tests.

## [1.12.2] - 2026-12-22

### Fixed

- **Relocate refusal message specificity (real-hardware find):**
  previewing `C:\games` -> `D:\games\` was correctly refused but
  the dashboard showed only the generic "WinTune stopped before
  finishing that step..." with "Relocation refused (see above)"
  under Advanced -- the actual reasons were only printed to the
  console and lost. Now every relocate refusal carries a stable
  code, raw reason, calm plain-language headline and what to do
  instead (cross-drive: move games via Steam/Epic library
  settings or pick a same-drive destination / Advanced
  `-AllowCrossDrive`; game/app/system folder; destination
  already exists; whole drive; missing source; nested/self move;
  shortcut collision), structured in `lib/Relocate.ps1`
  (`refusal_details`, mirrored in `wintune_next/relocate.py`),
  propagated through bridge-actions JSON (`error_code:
  relocate_refused`, `refusals[]`) to the dashboard calm headline,
  raw text only under "Advanced: technical details".
  `bridge.py` maps raw relocate errors the same way as defence in
  depth, and `Move-WTFolder` now throws the specific reasons.
  Refusal behaviour itself unchanged -- nothing moves. 354 Python
  tests.

## [1.12.1] - 2026-12-22

### Fixed

- **Bridge network apply admin failure UX (real-hardware find):**
  applying DNS/profile fixes from the dashboard without admin
  showed raw CIM / Set-NetConnectionProfile elevation errors.
  Now the bridge detects elevation up front: network Preview
  still works and warns calmly, Apply is never sent to a doomed
  unelevated PowerShell call, and the card offers **Reopen
  WinTune with permission** -- a UAC (`RunAs`) relaunch in
  bridge-only mode with the same results dashboard (audit not
  re-run, results preserved, preview + confirm again before
  anything changes; declining changes nothing). Fallback copy
  gives right-click > Run as administrator steps. Known errors
  (CIM access, elevation, access denied, Controlled Folder
  Access) map to plain-language messages in both bridge.py and
  bridge-actions.ps1; raw text only behind "Advanced: technical
  details". Catalogue HOW text updated buttons-first (advanced
  command second). 351 Python tests.

## [1.12.0] - 2026-12-22

### Added

- **Dashboard action buttons via local bridge:** WinTune.exe /
  WinTune.bat now serve the results dashboard from 127.0.0.1 on a
  random port with a one-time random token, so calm cards and the
  fix catalogue get Preview plan -> summary -> Apply -> Undo
  buttons (organise, duplicates quarantine, relocate, DNS/profile/
  NIC network fixes) -- no PowerShell for non-technical users. The
  advanced copy-preview command stays on every card; opened as a
  plain file (demo/drag-drop/GitHub Pages) there are no buttons and
  copy-command is exactly as before. Security: localhost-only bind,
  token required on every request, Origin/Host checks, no CORS,
  allowlisted actions only, server-side single-use plans (apply
  needs the previewed plan ID + explicit confirm), path validation
  in Python and again in lib/, journal-first apply, undo by
  journal, idle timeout / window-close ends the session, nothing
  uploaded. Threat model in `docs/dashboard-bridge.md`.
  `--no-bridge` / `-NoBridge` forces plain-file mode; the typed
  `APPLY` actions menu remains. 343 Python tests.

## [1.11.0] - 2026-12-22

### Added

- **Fix catalogue + organiser/duplicates in dashboard and exe:**
  dashboard gains a "What WinTune can fix" section -- all 12 fixes
  (DNS, profile, NIC, organiser, duplicates quarantine, relocate,
  storage quarantine, boot trims, Ethernet/5GHz, router SQM, memory
  and process-count honesty) with what/how/who (WinTune/manual/
  normal)/risk/undo and area filters, shown even when not
  triggered. New `actions.ps1` menu, offered after the audit in
  both WinTune.exe and WinTune.bat (Enter = finish, change
  nothing; `--actions` / `-Actions` jumps straight there):
  organise loose files, find duplicates, relocate a heavy folder.
  Each reuses the lib/ plan machinery: scan, plan summary, typed
  `APPLY` confirmation, journal-first verified moves, undo command
  printed, quarantine never deletes, Controlled Folder Access
  blocks explained calmly. 330 Python tests.

## [1.10.1] - 2026-12-22

### Fixed

- **Dashboard footer outdated + unicode escapes:** the "Get your
  own audit" steps in `dashboard.html` still led with ZIP + Python
  + `WinTune.bat` and showed literal `\u201c`/`\u201d` escapes.
  Now leads with `WinTune.exe` from Releases (SmartScreen
  More info -> Run anyway, unsigned explained calmly), ZIP/.bat
  kept as the alternative; README and getting-started aligned.
  Regression guard added. 322 Python tests.

## [1.10.0] - 2026-12-22

### Added

- **WinTune.exe packaging** (`packaging/`): a one-file Windows exe
  (PyInstaller, console, no UPX, no admin manifest) so beginners
  need no `.bat`, no Python install and no PowerShell knowledge —
  download, double-click, read-only checks run, pre-loaded dashboard
  opens. `packaging/wintune_launcher.py` ports the WinTune.ps1 flow:
  stages the bundled collectors/`lib/`/`dashboard.html` into
  `WinTune-results` next to the exe (only WinTune's own files,
  nothing deleted), runs the collectors via
  `powershell.exe -ExecutionPolicy Bypass` continuing past failures,
  builds and opens `WinTune-Results.html`. Collectors now prefer
  `$env:WINTUNE_PYTHON` (the launcher points it at itself and answers
  `-m wintune_next` calls in-process), so the ZIP + `.bat` path is
  unchanged. The exe is built by GitHub Actions on a Windows runner
  from the tagged source (`packaging/release-workflow-template.yml`,
  ready to paste into `.github/workflows/release.yml`): tests →
  tag/version check → build + `--self-test` smoke test → draft
  release with exe, ZIP and SHA256 checksums. Unsigned for now:
  SmartScreen warning, checksum verification and the code-signing
  roadmap are documented honestly in `docs/exe-and-smartscreen.md`.
  The exe is downloadable from the first release published with it
  attached; until then ZIP + `WinTune.bat` remains the path.
  315 Python tests.

## [1.9.0] - 2026-12-22

### Added

- **Dashboard v2 — calm issue cards:** every finding/recommendation
  in `dashboard.html` (and the one-click `WinTune-Results.html`) is
  now a plain-English card: what's wrong / why it matters / how to
  fix / who fixes it (🟢 WinTune can do safely / 🟡 you do manually,
  steps given / 🔵 no fix needed, normal) / risk + undo stated
  plainly. Severity is in words (Fix first / Worth doing / Ignore),
  with a reassuring progress summary ("3 of 5 checks healthy",
  "your PC is healthy" when true) and no alarm-red for non-urgent
  items. Covers 2.4 GHz Wi-Fi, Public network profile, slow DNS,
  NIC power saving, bufferbloat, tight storage (% free), memory
  pressure, normal-process reassurance, boot admin-needed and
  startup trims, plus any ranked fixes not already covered.
  WinTune-can-fix cards show a clearly labelled button that copies
  the exact preview (dry-run) command and explains the next steps —
  no direct execution from the browser, no `-Apply` in any copied
  command; applying stays preview -> journal -> verified undo.
  Demo data shows cards too; drag-drop and embedded pre-load
  unchanged (BOM/CSV/boot-median fixes from 1.8.1 intact).
  286 Python tests.

## [1.8.1] - 2026-12-22

### Fixed

- **Dashboard red "could not parse" chips on real hardware:**
  PowerShell 5.1 writes UTF-8 BOMs (`Set-Content -Encoding UTF8`)
  and `JSON.parse` rejects a leading BOM, so every embedded audit
  JSON failed. BOM is now stripped when embedding and when parsing
  (embedded and drag-drop). `network-probes.csv` (`Export-Csv`
  quotes every field) now parses properly, grouped by endpoint
  with idle/loaded medians and loss. Boot median/latest now show
  (history is newest-first; latest was read from the wrong end),
  and when boot history needs admin the card says so instead of
  "?". Storage headline now shows % free and calls <15% tight
  (grade rubric unchanged). Found by Ayan testing `WinTune.bat`
  on his laptop; regression tests use real-format fixtures.

## [1.8.0] - 2026-12-22

### Added

- **One-click seamless launcher** (`WinTune.bat` + `WinTune.ps1`):
  download ZIP, unzip, double-click. It checks Python (clear install
  guidance, never silent installs), runs the read-only network,
  memory/storage/processes and boot collectors in sequence —
  continuing past individual failures and reporting them — then
  builds `WinTune-Results.html` (dashboard with your data embedded,
  safely escaped) and opens it in your browser with a plain-English
  headline: overall verdict, fix-this-first, what to ignore. No
  PowerShell, execution-policy step, or manual file upload. No
  apply buttons: applying stays a separate reviewed preview ->
  journal -> undo step. Manual collectors + drag-drop dashboard
  still work. `collect-results.ps1` gained `-SkipBufferbloat` /
  `-SkipTests` switches; new `make-results` CLI embeds results.

## [1.7.0] - 2026-12-22

### Added

- **WinTune Dashboard** (`dashboard.html` at repo root): the missing
  "results generated — now what?" step. Double-click it, drop in
  `results.txt`, `memory-storage-results.txt` and `data\` audit
  files (network/boot/process JSON, CSVs), and get an overall grade,
  per-module A-F cards, latency/memory/storage/process/boot charts
  and ranked fixes. Parsed entirely client-side in the browser,
  offline, nothing uploaded; opens on labelled synthetic demo data.
  Processes parser reads both the PowerShell census block and the
  Python category lines (de-duplicated), a total-only file no longer
  wipes categories, and `Ranked fixes:` items with `Do:` lines are
  surfaced as recommendations.

### Changed

- Docs polish after launch: remaining "WinTune Next" user-facing
  wording renamed to WinTune (README, collectors, module headers,
  demo output), and stale test counts updated.

## [1.6.1] - 2026-12-19

### Fixed

- `collect-boot.ps1` FormatError in `Format-WTBootAudit`: the
  boot-duration line used `(("..." + "...") -f a, b, c)` inside
  `$lines.Add(...)`, where the commas split method arguments and
  `-f` only received the first value. The whole format expression
  is now parenthesised; every concatenation + `-f` instance in
  `lib/*.ps1` / `collect-*.ps1` was audited and normalised, with a
  static guard test so the pattern cannot return.

### Changed

- Public-launch prep: genericised personal-flavoured defaults and
  demo/test fixtures, README now describes the public repo with CI
  and licence badges, and `RELEASE_NOTES.md` carries the v1.6.1
  release notes for GitHub.
- Repository renamed from `WinTune2` to `WinTune` for launch; the
  original prototype was renamed `WinTune-legacy` and archived.
  All links, badges and clone URLs updated accordingly.

## [1.6.0] - 2026-12-19

### Added

- **Boot + startup measurement** (`lib/Boot.ps1`): the last
  unmeasured pillar. `Get-WTBootAudit` is read-only: last boot /
  uptime, boot-duration history and named degradation culprits
  from `Microsoft-Windows-Diagnostics-Performance/Operational`
  (events 100-110; empty/unreadable log reported honestly with
  the admin-shell hint instead of an invented number), Fast
  Startup state reported with trade-offs and never flipped, and
  a startup inventory (Run keys, Startup folders, non-Microsoft
  logon scheduled tasks) classified by the shared categoriser
  plus a boot verdict -- protected / caution (sync clients,
  vendor hardware panels, password managers, VPNs: recommend-
  only, never auto-planned) / disable-candidate (launchers,
  chat, music, clip tools) / delay-candidate (updaters,
  helpers) / leave / investigate. Recommendations rank by
  resident RAM with explicit estimate honesty (logon contention,
  not a serial sum). Applying reuses the journal-first Run-value
  machinery (`Invoke-WTProcessReductionPlan`): dry-run default,
  verified removal, exact undo; Startup-folder/task entries are
  guidance only. No service-changing code path exists (static
  test). Beginner collector `collect-boot.ps1` writes
  `data\boot-results.txt` + `data\boot-audit.json`, Python
  mirror `wintune_next/boot.py` + `boot-audit` / `boot-myths`
  CLI, docs in `docs/boot.md`.

## [1.5.0] - 2026-12-19

### Added

- **Safe whole-folder relocation** (`lib/Relocate.ps1`): move a
  heavy archive folder off the Desktop (or any synced/backed-up
  location) with the usual WinTune guarantees instead of a raw
  `Move-Item`. `Move-WTFolder -Source ... -DestinationParent ...`
  is dry-run by default (validates, measures file count/size with
  an honest counting cap, moves nothing); `-Apply` journals first
  under `backups\relocate\`, moves the folder whole, and verifies
  destination count/size against the pre-move measurement.
  Same-drive moves are instant metadata changes; **cross-drive
  moves are refused unless `-AllowCrossDrive` is explicit** (they
  copy every byte). Existing destinations, nested/self moves,
  drive roots and system/app/game folders on either side are
  refused. `-LeaveShortcut` leaves a `.lnk` at the original
  location; `Undo-WTFolderMove` removes that shortcut (the single
  guarded deletion in the module, exact journalled `.lnk` path
  only) and moves the folder back, verified. Failures journal the
  state with recovery guidance; partial copies are never
  auto-deleted. Docs note the After Effects absolute-path relink
  caveat. Beginner collector `collect-relocate.ps1` (dry-run,
  prints apply/undo commands), Python mirror
  `wintune_next/relocate.py` + `relocate-plan` CLI, Pester
  dry-run/apply/undo round-trip tests.

## [1.4.3] - 2026-12-19

### Fixed

- **Organisers no longer plan shortcuts**: a drive inventory of a
  real Desktop folder proposed moving `.lnk`/`.url` game-launcher
  shortcuts into `Organised\Other`, which would have broken the
  desktop icons. The drive and documents organisers now exclude
  shortcut files (`.lnk`, `.url`) from plans entirely, listed in
  the inventory and plan as skipped ("shortcut -- left in
  place"); system files such as `desktop.ini` get the same
  treatment. Python mirror applies the same rule. Regression
  tests plant shortcuts beside a normal file in both organisers
  and assert only the normal file is planned.

## [1.4.2] - 2026-12-19

### Fixed

- **Duplicate phantom groups from overlapping roots**: the default
  roots (`D:\Downloads\Organised` and `D:\Downloads`) overlap, so
  organised files could be collected twice and form duplicate
  groups with themselves -- the v1.4.1 laptop run reported 74
  groups but only 4 real extra copies, with keep-only plan lines
  reclaiming 0 MB. The scan now dedupes by canonical path during
  collection across roots (per-root stats report unique files and
  overlap counts), groups require at least two distinct paths,
  reclaim is size x (distinct copies - 1), and plan/export can
  never emit a keep-only group. Regression tests: overlapping
  roots with a real pair (1 group, 1 extra), a single file under
  overlapping roots (0 groups), and a phantom same-path-twice
  group dropped by the plan.

## [1.4.1] - 2026-12-19

### Fixed

- **Duplicate scan found almost nothing on its first laptop run**
  (1 group, despite many same-size `(1)` pairs in the organised
  tree). The managed-folder check judged every segment of the
  whole path, so ancestor segments could refuse the very tree
  the scan was pointed at. `Test-WTDuplicateManagedPath` now
  takes `-Root` and judges only segments below the named scan
  root; a game/system folder below the root, or a root that is
  itself one, still refuses. The scan also reports per-root
  seen/candidate/managed-skip counts (console + plan header) and
  the plan now lists skipped managed folders, so a refusal can
  never again hide silently.
- **Plan header shipped literal `{0}`/`{1}`/`{2}`**: in
  PowerShell `("a {0}" + "b {1}" -f x, y)` formats only the
  second literal. Concatenations are now parenthesised before
  `-f` (header and two console messages). Regression tests in
  Pester (planted pair inside `Organised\PDFs\2023` with
  overlapping roots, header substitution, game-folder refusal)
  plus Python static guards.

## [1.4.0] - 2026-12-19

### Added

- **Duplicate finder + quarantine**: `Get-WTDuplicateScan` /
  `Get-WTDuplicatePlan` / `Export-WTDuplicatePlan`
  (`lib/Duplicates.ps1`) find *verified* duplicates (same size +
  SHA256; same-size candidates only, sample-then-full hashing for
  large files) across `D:\Downloads\Organised` + `D:\Downloads`
  by default. Keep-one choice prefers no `(1)`/`- Copy` suffix,
  then shortest path, then oldest, with reasoning per group.
  Extra copies are planned into same-drive
  `D:\WinTune-Quarantine\<date>\` and moved only through the
  journal-first `Invoke-WTStoragePlan` (verified undo) after plan
  review -- never deleted. Files under 1 MB (configurable) and
  app/game/system folders are skipped; locked files are reported.
  `Invoke-WTStoragePlan` gained explicit `-AllowOrganisedSources`
  so quarantine can move extras out of the Organised tree while
  the drive organiser still refuses to re-enter it.
- `collect-duplicates.ps1` beginner script: read-only scan + plan
  (`data\duplicates-plan.txt`), privacy warnings, hashing
  progress, moves nothing.
- Python mirror `wintune_next/duplicates.py` +
  `duplicates-analyze` / `duplicates-plan` / `duplicates-myths`
  CLI (auto-delete duplicate-finder myths debunked). Also wired
  the previously unreachable `drive-analyze` / `drive-plan` CLI
  dispatch.

## [1.3.1] - 2026-12-19

### Fixed

- **Profile paths refused by the drive organiser's safety check**
  (CI: Pester 114/115, dry-run test). v1.3.0 blocklisted `users` as
  a top-level system/app folder name, then applied that check to
  every path segment -- so `C:\Users\<name>\Downloads\setup.exe`
  was refused for containing the standard profile container.
  `Test-WTPathInSystemOrAppFolder` now strips the profile prefix
  first (and recognises the `<drive>:\Users\<name>\...` shape when
  no profile root is known), while game/system folders inside the
  profile and a bare `D:\Users\` folder remain refused. Regression
  tests in Pester + a Python static guard.

## [1.3.0] - 2026-12-19

### Added

- **Drive organiser**: `Get-WTDriveInventory -Root 'D:\'` +
  `Get-WTDrivePlan` generalise the Documents organiser to any
  drive/folder root. Loose ROOT files only, into
  `<Root>\Organised\<Category>\<Year>\`. Safety-critical on a
  data drive: subfolders are inventoried (size/count/app-managed
  flags) and skipped -- never planned inside installed app/game
  folders (SteamLibrary, Epic, launcher-shaped folders), system
  folders ($RECYCLE.BIN, System Volume Information, Recovery) or
  any subfolder by default. One named plain subfolder may opt in;
  app/game/system folders are refused even when named.
  `Invoke-WTStoragePlan` gained explicit `-AllowedSourceRoots`
  (system/game refusal still wins), journal-first apply and
  verified undo are reused, CFA preflight applies where relevant.
- `collect-drive.ps1` beginner script (defaults to `D:\`):
  read-only inventory + exported review plan
  (`data\drive-plan.txt`), privacy warnings, moves nothing.
- Python mirror: `analyse_drive` / `drive_plan` /
  `format_drive_report` + `drive-analyze` / `drive-plan` CLI,
  with the same root-only and game/system refusal rules.

## [1.2.1] - 2026-12-19

### Fixed

- **Controlled Folder Access handling**: first real Documents apply
  was blocked with "Access to the path is denied" (journal safe,
  0 moves landed -- failure handling worked). `Invoke-WTStoragePlan`
  now preflights Defender Controlled Folder Access
  (`Get-MpPreference`, read-only) when a plan touches protected
  folders (Documents/Desktop/Pictures): dry-run warns, `-Apply`
  stops before journal/moves with beginner steps to allow
  `powershell.exe` through CFA. Never suggests turning CFA or
  Defender off. Read-only source files are reported in preflight,
  and mid-plan access-denied failures explain likely causes
  (CFA / locked / read-only) plus safe resume (regenerate plan;
  already-moved files excluded) and undo. `collect-documents.ps1`
  warns up front while staying read-only.

## [1.2.0] - 2026-12-19

### Added

- **Documents organiser**: `Get-WTDocumentsInventory` (recursive
  counts/size by category, extension and age band, loose root
  files vs subfolders, largest subfolders, duplicates within
  Documents) and `Get-WTDocumentsPlan` -- loose Documents-root
  files only, into `Documents\Organised\<Category>\<Year>\`
  (PDFs/Documents/Spreadsheets/Presentations/Images/Videos/Audio/
  Archives/Code/Installers/Other). App-managed subfolders (game
  saves, save/config contents, app data patterns) are detected,
  skipped and listed; one named plain subfolder may opt in.
  Collisions suffix `-1`/`-2`, never overwrite. Apply reuses
  `Invoke-WTStoragePlan` journal-first moves with verified undo.
- `collect-documents.ps1` beginner script: inventory + exported
  review plan (`data\documents-plan.txt`/`.csv`, inventory JSON)
  with privacy warnings; moves nothing. Workflow is send-plan-
  for-review before applying.
- Python mirror: `analyse_documents` / `documents_plan` /
  `format_documents_report` + `documents-analyze` /
  `documents-plan` CLI.

## [1.1.3] - 2026-12-19

Analyser polish from the first real memory/storage/process laptop
run (clean, no errors -- the noise was in the reporting), plus
README images.

### Fixed

- **One shared process categoriser** (`wintune_next/categories.py`)
  for memory/idle/process analysers. Brave, NVIDIA Overlay,
  PowerShell and RuntimeBroker no longer read as "unknown" in one
  report and correctly categorised in another; Brave can never get
  an "identify heavy unknown process" recommendation again.
- **Startup footprint honesty**: apps that are not currently
  running now say so instead of a fake "0 MB"; matching improved
  (entry name, command exe, Electron `--processStart` target, all
  running processes not just the top-N table).
- **Storage candidates de-noised**: Visual C++/.NET/DirectX/
  WebView2 runtime families are whitelisted as keep/never-flag
  (many versions side by side is correct); huge-but-current apps
  (games) move to a separate "largest apps" context list instead
  of review candidates; candidate list capped.
- **Zero-impact recommendations suppressed** (e.g. recycle bin at
  0.0 GB); cache evidence now names the actual largest caches
  with sizes instead of the first entries in scan order.
- **Process target wording**: when nothing is safely reducible it
  reads "already at the realistic target; nothing safe to trim"
  instead of a "244-244" range.

### Added

- README images as hand-crafted SVGs in `docs/assets/` (banner,
  loop diagram, example grades chart, debloater comparison,
  architecture) -- text files, self-contained, dark-theme so they
  read in GitHub light and dark mode. Real PNG screenshots can be
  added later via the GitHub web UI / release assets.

## [1.1.2] - 2026-12-19

### Changed

- README overhauled for strangers: 30-second pitch, what-it-is-not
  table, beginner quickstart, worked examples with real analyser
  output (network grades, memory pressure, storage reclaim,
  process census), module map with honest status, safety promises
  and limitations. New `docs/releases-and-packages.md` explaining
  GitHub Releases vs Packages in beginner terms.

## [1.1.1] - 2026-12-19

Process census and safe reduction, answering "230-270 processes --
can't we keep only the necessary ones?" honestly: that count is
normal on modern Windows (svchost splits per service, browsers and
Electron apps are multi-process by design). Process count is not
the metric; idle CPU/RAM and specific offenders are.

### Added

- **Process census** (`lib/Processes.ps1`, `process-audit` CLI):
  total count, groups by name with instance counts and memory,
  categorisation (essential / driver-hardware / user-chosen /
  background-helper / bloat-candidate / unknown), svchost and
  browser multi-process callouts, autostart linkage, and a realistic
  target range computed from the categorisation -- never a fantasy
  "50 processes" number.
- **Safe reduction plan**: disable/delay specific autostart entries
  (journal-first Run-key backup, verified undo), per-app settings
  guidance (browser background mode, Discord/Spotify/Steam
  autostart, updaters), Game Mode close-list. Protected processes
  (~55-name list incl. Defender, svchost, dwm, explorer) are refused
  in code even in hand-made plans; Windows services are never
  disabled and nothing is ever killed -- no Stop-Process anywhere.
- Myths debunked in code/docs: 50-process debloaters,
  service-disabling lists, process killers, "svchost is bloat".
- `collect-memory-storage.ps1` now also collects the process census
  and analysis. Docs: `docs/processes.md`.
- Tests: 16 new Python tests (181 total) incl. planted 256-process
  census and adversarial forbidden-suggestion filters, plus Pester
  pure-function suites.

## [1.1.0] - 2026-12-19

Memory optimisation and storage organisation, built the WinTune way:
measure first, dry-run by default, journal-first, verified undo.
Nothing is ever auto-deleted; cleanup is quarantine with a journal,
and permanent deletion stays a separate manual step.

### Added

- **Memory audit** (`lib/Memory.ps1`, `memory-audit` CLI): total /
  available / commit charge, pagefile and memory-compression status,
  top processes grouped with essential / user-chosen /
  bloat-candidate / unknown categorisation, startup memory cost,
  optional per-process growth sampling. Ranked, safety-filtered
  recommendations with evidence; myths debunked in code and docs
  (RAM cleaners, standby-list purging, disabling the pagefile,
  registry "memory tweaks", killing services). Honest 16 GB -> 32 GB
  guidance only when measured pressure says so.
- **Storage scan** (`lib/Storage.ps1`, `storage-analyze` CLI): drive
  free space, profile folder sizes, old installers, duplicate files
  (size + SHA-256, report only), temp/browser cache sizes (reported,
  never touched), Recycle Bin, large files, installed-apps inventory
  flagged for human decision (huge / old / duplicate versions;
  last-used honestly unknown). Reclaimable GB per category.
- **Organisation + quarantine planner** (`Get-WTStoragePlan`,
  `Invoke-WTStoragePlan`, `Undo-WTStoragePlan`, `storage-plan` CLI):
  tidy-by-category/year moves and installer quarantine as a dry-run
  plan; `-Apply` journals first, moves (never deletes), verifies each
  file, and undo restores every move. System paths are refused.
  `Get-WTUninstallCommands` generates winget commands for human
  review; nothing auto-uninstalls.
- **`collect-memory-storage.ps1`**: one read-only beginner script
  (memory audit + storage scan + Python analysis ->
  `memory-storage-results.txt`), with a prominent privacy note:
  results contain file names/paths, review before sharing.
- Docs: `docs/memory.md`, `docs/storage.md`. Tests: 30 new Python
  tests (165 total) plus Pester pure-function suites and static
  guards (no `Remove-Item` in the new modules, no forbidden tweaks).

## [1.0.6] - 2026-12-19

CI is live. First run: Python job green; PowerShell job passed
PSScriptAnalyzer and 63 of 64 Pester tests. The one failure was a
real parser bug, found the first time the PowerShell test suite
executed anywhere except the author's laptop.

### Fixed

- **Ping parser returned 0 ms for every reply.**
  `ConvertFrom-WTPingText` chained two `-match` operators with
  `-and`; the second `-match` overwrites `$Matches`, so the RTT
  captured by the first was lost before it was read. The parser
  now captures with `[regex]::Match` (operator and value as
  separate groups), so `time=14ms` parses as 14 and `time<1ms`
  as 0.5, as the test always expected -- the test was right,
  the parser was wrong. Added Pester coverage for Linux
  `bytes from ... time=0.045 ms` replies and
  `Destination host unreachable` as loss. The Python mirror
  (`parse_ping_text`) was already correct and covered.

## [1.0.5] - 2026-12-19

NIC power-saving fix verified on real hardware: applied, re-read and
confirmed False. The audit run seconds later found Wi-Fi still
disconnected -- changing NIC power management resets the adapter --
and misleadingly called that "good for gaming". This release handles
and documents that behaviour.

### Fixed

- **Adapter-reset warning and reconnect check.** The
  `NicPowerSavingOff` dry-run plan and apply output now warn that the
  adapter may briefly disconnect/reset and Wi-Fi may need a moment or
  a manual reconnect. After apply (and undo), WinTune polls up to 15s
  for the adapter to be Up with a default gateway, reports
  reconnected, or gives clear manual-reconnect instructions. The
  setting change and connectivity are verified separately; success
  is never claimed for a connection that is not there.
- **Audit connection messaging.** Ethernet up with Wi-Fi down is
  reported as wired/good for gaming; nothing up is now a clear
  "No active connection -- check Wi-Fi/Ethernet" warning instead of
  the old misleading line. The DNS benchmark is skipped with an
  explicit note when there is no default gateway, rather than
  printing a table of failures that implies a DNS problem.

## [1.0.4] - 2026-12-19

First real applies on real hardware: network profile Public -> Private
and DNS to Quad9/Cloudflare both applied journal-first and verified in
the audit. The third fix found the bug below.

### Fixed

- **NIC power saving apply failed with a cast error.**
  `AllowComputerToTurnOffDevice` is a
  `NetAdapterPowerManagement.Setting` enum (Enabled/Disabled) on
  PowerShell 5.1, not a Boolean, so assigning `$false` threw. The
  journal was written first and the failure was handled gracefully --
  the philosophy worked -- but the change never landed. Apply and
  undo now set the enum value (true->Enabled, false->Disabled) via
  `Set-WTNicAllowTurnOff`, which re-reads the adapter and verifies
  the state actually changed. The audit read path normalises
  enum/string/bool forms instead of casting.
- **Undo printed "Restored" for a journal that did not exist.**
  `Undo-WTNetworkApply` now validates the journal path, parse, change
  name, and interface before touching anything, and only prints
  "Restored" after a successful restore. A journal with
  `applied=false` (apply failed before landing) is a safe no-op with
  a clear message.

## [1.0.3] - 2026-12-19

First full successful real-hardware run: 121/121 tests, audit + probe
+ bufferbloat completed end to end, 880 probe samples, bufferbloat
grade A on the gateway/anycast endpoints. The remaining issues were
noise, not failures -- this release cleans the output up.

### Fixed

- **"No wintune.json found" TerminatingErrors.** The network audit
  and probe treated config as optional by catching a throw, but
  PowerShell transcripts record even caught throws, so a successful
  run looked broken. `Get-WTConfig -Optional` now returns built-in
  defaults with one friendly note per session, and
  `collect-results.ps1` creates `wintune.json` from
  `examples\balanced.json` on first run (gitignored, so `git pull`
  never conflicts with it; `results.txt` is gitignored too).
- **Delivery Optimisation registry error.** A missing
  `DeliveryOptimization\Config` key is the Windows default, not a
  fault. It is now guarded with `Test-Path` and reported as
  "default (key absent)" instead of a TerminatingError. Same
  treatment for the Game Mode / HAGS registry reads.
- **Blank analysis section in results.txt.** The Python
  network-analyze output never reached the transcript.
  `collect-results.ps1` now runs Python unbuffered (`-u`), captures
  the analysis output explicitly, echoes it line by line, saves
  `data\network-analysis.txt`, and reports a non-zero exit code
  instead of silence.
- **DNS benchmark now printed.** `-BenchmarkDns` computed the table
  and saved it to the audit JSON but never showed it;
  `Invoke-WTNetwork` prints it (labelled menus/logins speed, not
  in-game ping). Bufferbloat deltas also format negative values
  correctly instead of "+-10.1 ms".

## [1.0.2] - 2026-12-19

Second real-hardware run, second real bug found — the process works.

### Fixed

- **`collect-results.ps1` scope bug.** The script dot-sourced
  `lib\Next.ps1` and `lib\Network.ps1` inside an `Invoke-Step`
  scriptblock, so the functions were defined in that child scope and
  vanished when the step returned: "Modules loaded OK", immediately
  followed by `Invoke-WTNetwork` / `Invoke-WTNetworkProbe` /
  `Invoke-WTBufferbloatTest` "not recognized", and no
  `data\network-probes.csv` was ever created. The modules now load at
  the script's top level, and the script verifies with `Get-Command`
  that the functions it needs exist — stopping with a clear message
  (and a `results.txt` showing what happened) if they don't. The
  `lib/*.ps1` auto-load headers were audited for the same trap: they
  dot-source inside a top-level `if` guard, which creates no scope in
  PowerShell, so helpers correctly land in the caller's scope.

### Added

- **Scope regression guard**: static tests assert
  `collect-results.ps1` dot-sources lib modules at top level (brace
  depth 0) with `Get-Command` verification, and that no `lib/*.ps1`
  auto-load is nested inside a function/scriptblock scope.

## [1.0.1] - 2026-12-19

First real-hardware run found a real bug — exactly what it's for.

### Fixed

- **PowerShell modules now work standalone.** v1.0.0's `lib/*.ps1`
  modules called helper functions (`Get-WTMedian`, `Get-WTPath`,
  `Get-WTOpt`, `Get-WTConfig`, `Write-WTLog`, `Get-WTStartupEntries`)
  that lived in the original WinTune's `Common.ps1` and were never
  shipped, so dot-sourcing `lib\Network.ps1` on a clean machine failed
  with "Get-WTMedian is not recognized". New `lib/Common.ps1` provides
  the helpers (median, repo-relative paths, config discovery in
  `wintune.json` / `config\wintune.json`, logging, read-only startup
  inventory from Run keys + Startup folders), and every module
  auto-loads its dependencies when they are not already present — so
  `. .\lib\Network.ps1` alone just works. Inside the original WinTune,
  its own helpers still win.

### Added

- **`collect-results.ps1`** at the repo root: the beginner one-command
  laptop check (no git assumed). Download ZIP -> unzip -> run it ->
  send `results.txt`. Runs the Python tests, the read-only network
  audit, an idle latency probe, the bufferbloat test (skippable), and
  the Python analysis of the real probes. Read-only; applies nothing.
- **Standalone regression guard**: a Python static test scans
  `lib/*.ps1` and asserts every called `WT-*` function is defined in
  `lib/`, so this class of bug cannot ship again; plus
  `tests/Common.Tests.ps1` Pester coverage for the helpers.

## [1.0.0] - 2026-12-19

First full release. Phases 1–5 of the roadmap in [IDEAS.md](IDEAS.md) are
implemented: safety/correctness, measurement/analytics, declarative engine,
reproducibility/bootstrap, and release polish. Vision: declarative,
reproducible Windows — measure first, journal-first apply, verified undo,
drift watch, performance budgets, no placebo tweaks, Defender/firewall/
Windows Update never touched.

### Added

- **Measurement & analytics (Python core, stdlib-only)**
  - Boot analytics: median/MAD robust z-scores, change-point detection,
    evidence-ranked culprit scoring (`stats.py`).
  - Per-app memory trends as MB/day (Theil–Sen over real time) (`memory.py`).
  - Idle footprint audit: essential / user-chosen / bloat-candidate /
    unknown, safety-filtered (`idle.py`).
  - Explainable recommendations joining boot culprits × startup entries ×
    memory trends, with keep-list and protected-item filtering before
    scoring (`recommend.py`).
  - Structured JSON report export with privacy redaction — usernames,
    paths, machine names, emails, SIDs (`redact.py`).
  - Dashboard v2: verdict-first offline HTML, baseline band, regression
    markers, change-point, memory chart, responsive, light/dark
    (`dashboard.py`).
- **Network / gaming**
  - Latency/jitter/loss grades, bufferbloat (idle vs loaded), evening
    degradation detection, explainable fixes, placebo-myth filter, A/B
    experiment verdicts (`network.py`).
  - `lib/Network.ps1`: read-only network audit (adapter/Wi-Fi/DNS/MTU/
    profile/NIC/Delivery Optimisation), interleaved probes, bufferbloat
    test, dry-run suggestions, journal-first apply/undo for three safe
    changes (DNS servers, home profile, NIC power saving).
  - `NETWORK.md`: SQM/CAKE guidance, wired-vs-Wi-Fi, CGNAT reality, DNS
    trade-offs, ISP evidence pack, A/B protocol, myths debunked.
- **Declarative engine & budgets**
  - Desired-state engine: plan/diff, journal-first apply, crash rollback,
    verified undo, idempotency, drift severity (`declarative.py`,
    `lib/Declarative.ps1`).
  - Performance budgets/SLOs — boot, idle, startup, jitter, bufferbloat,
    DPC — with compliance, breaches and culprit attribution (`budgets.py`).
  - Before/after benchmark verdicts with noise handling (`benchmark.py`).
  - Config schema validation (typos are loud errors) + named profiles
    (`balanced`/`gaming`/`battery`) with diff preview (`config.py`,
    `lib/Next.ps1`).
- **Reproducibility**
  - Bundle export/import: config + winget apps + settings, with
    validate/diff/import-plan (`bundle.py`); fresh-install bootstrap,
    dry-run by default (`lib/Bootstrap.ps1`).
- **PowerShell surface**
  - `lib/Next.ps1`: pure-PowerShell robust boot verdicts + config
    validation (no Python needed), startup-JSON export, wrapper to the
    Python core. Windows PowerShell 5.1 and PowerShell 7 compatible.
- **Demos & data**
  - Synthetic sample data with a planted boot regression, memory leak and
    bufferbloat story; generated demo report/dashboards under `demo/`.
  - CLI: `demo`, `analyze`, `recommend`, `validate`, `profile`, `report`,
    `dashboard`, `network-demo`, `network-analyze`, `network-ab`,
    `network-myths`, `vision-demo`, `plan`, `budgets`, `bundle`,
    `benchmark`, `idle-audit`.
- **Release polish (Phase 5)**
  - Version 1.0.0 as single source of truth in `wintune_next/__init__.py`.
  - README rewritten as project front page; docs under `docs/`
    (getting-started, architecture, network-guide, faq, safety).
  - `examples/` sample configs (`balanced.json`, `gaming.json`,
    `battery.json`), validated against the config schema.
  - `CONTRIBUTING.md` with the safety lines as hard contribution rules,
    MIT `LICENSE`, completed `.gitignore` (video binaries excluded,
    scripts tracked).
  - Video explainer scripts/build scripts in `video/`; renders are
    published as GitHub release assets, not committed.
- **Tests & CI**
  - Python unit-test suite; Pester suites for the PowerShell modules.
  - CI workflow (Python tests on Linux; PSScriptAnalyzer + Pester on
    Windows) provided at `.github/workflows/ci.yml` — it must be added to
    GitHub manually because the pushing GitHub App lacks the `workflows`
    permission (instructions in README, "Honest limitations").

### Known limitations

- PowerShell modules have Pester suites but still need a first full run on
  real Windows hardware; dry-run every apply path before `-Apply`.
- ICMP probes proxy UDP game traffic; comparisons are trustworthy,
  absolute values approximate.
- Culprit seconds overlap; scores rank culprits, they are not promised
  savings.

## [0.1.0] - 2026-12-19

Initial prototype, built separately from the original
[WinTune](https://github.com/Ayan1302/WinTune) repo so nothing there
changed. Read-only analytics: boot regression statistics, memory trends,
explainable recommendations, config validation + profiles, redacted
reports, dashboard v2, network analytics with placebo-myth filter, and
the vision layer (declarative engine, budgets, bundle, benchmark, idle
audit) proven on synthetic data. Established the safety lines that still
govern the project: measure first, journal-first, verified undo, never
disable Defender/firewall/Windows Update, no placebo tweaks, dry-run
defaults.
