# Storage guide

How to get disk space back and keep folders organised — without the
"PC cleaner" theatre. Same rules as everywhere in WinTune: **scan
first → plan → dry-run → apply with a journal → undo if needed.**
Nothing is deleted automatically, ever. Permanent deletion is a
separate, manual step you take yourself, described at the end.

**Privacy first:** a storage scan necessarily lists file names and
folder paths. The results stay on your machine; read
`memory-storage-results.txt` (and `data\storage-scan.json`) before
sharing them with anyone.

## Scan first

Update, then run the one-script check (read-only — it applies, moves
and deletes nothing; the scan can take a few minutes on a full drive):

```powershell
git pull
Set-ExecutionPolicy -Scope Process Bypass
.\collect-memory-storage.ps1
```

(No git? Download the ZIP from GitHub — green **Code** button →
**Download ZIP** — unzip, and run the same two commands inside.)

It writes `memory-storage-results.txt`, `data\memory-audit.json` and
`data\storage-scan.json`. Review the results file, then send it back
for assessment.

Or run the pieces by hand:

```powershell
. .\lib\Storage.ps1
Invoke-WTStorage       # read-only scan: where the space actually is
```

```powershell
python -m wintune_next storage-analyze --scan data\storage-scan.json
python -m wintune_next storage-plan    --scan data\storage-scan.json
```

`storage-analyze` summarises the scan; `storage-plan` turns it into a
proposed organisation/cleanup plan you can read before anything moves.

## What the scan looks for

- **Old installers** — setup `.exe`/`.msi` files in Downloads that have
  long since done their job. Usually the easiest gigabytes on the disk.
- **Duplicates** — the same file saved two or three times (Downloads,
  Desktop, a "copy" folder). The plan keeps one and quarantines the
  rest; it never guesses which copy you love.
- **Caches** — browser/app/game caches that regrow on their own. Safe
  to clear, but expect them back; treat this as breathing room, not a
  permanent fix.
- **Recycle Bin** — often quietly holding gigabytes. Emptying it is
  permanent, so it's listed for you to do by hand (see below), never
  automated.
- **Large files** — old videos, disk images, game captures, forgotten
  archives. The scan ranks them so *you* decide what still matters.
- **Apps** — installed programs by size, including ones you haven't
  opened in a year. Uninstalling is your call, with commands provided
  for review (below).

## Organisation plan + quarantine flow

The plan proposes a tidy structure (installers together, archives
together, duplicates set aside) and — crucially — **quarantine, not
deletion**: files are *moved* to a quarantine folder with a journal
recording exactly where each one came from. Live with the result for a
week or two. Anything you miss comes back with one undo command;
anything you never miss is safe to delete yourself.

```powershell
. .\lib\Storage.ps1

Get-WTStoragePlan          # read the proposed plan first -- changes nothing
Invoke-WTStoragePlan       # dry-run: shows exactly what would move, moves nothing
Invoke-WTStoragePlan -Apply   # quarantine moves, journal written before the first move
```

The apply step prints the journal path — keep it. To put everything
back exactly where it was:

```powershell
Undo-WTStoragePlan -JournalPath <journal path printed by the apply step>
```

Rules that never bend:

- Dry-run is the default. `-Apply` is always an explicit choice.
- The journal is written *before* the first file moves, so even a
  crash mid-apply is undoable.
- Quarantine is a move, not a delete. WinTune never permanently
  deletes your files.

### Permanent deletion: manual, on purpose

Once quarantine has sat untouched long enough that you're confident,
deleting it is a deliberate human step — documented here, not
automated anywhere:

1. Open the quarantine folder and skim it one last time.
2. Delete the folder yourself (or send it to the Recycle Bin first if
   you want one more safety net).
3. Empty the Recycle Bin yourself when you're ready — right-click →
   **Empty Recycle Bin**. That space only comes back at this step.

If you have to think about whether to delete something, don't yet.
Disk space is cheap; the one file you needed is not.

## Uninstalling apps (your call, commands provided)

For apps the scan flags as large and unused, WinTune generates the
uninstall commands but does not run them:

```powershell
Get-WTUninstallCommands    # prints commands for human review -- runs nothing
```

Read each command, check it's really the app you mean, and run the
ones you agree with yourself. (Settings → Apps → Installed apps does
the same job with buttons, if you prefer.) Nothing here is automated,
because uninstalling the wrong thing is the one storage mistake that's
genuinely annoying to reverse.

## Organise Documents (loose files only)

Documents tends to accumulate thousands of files across app-managed
subfolders (game saves, app data) plus a layer of loose files dumped
in the root. The organiser tidies **only the loose root files** into
`Documents\Organised\<Category>\<Year>\` (PDFs, Documents,
Spreadsheets, Presentations, Images, Videos, Audio, Archives, Code,
Installers, Other). Subfolders are inventoried and left alone;
app-managed ones (My Games, save/config contents, and friends) are
explicitly skipped and listed. Shortcut files (`.lnk`, `.url`) and
system files such as `desktop.ini` are never planned either —
listed as skipped and left in place, because the folder being
organised may be your actual Desktop and moving a shortcut breaks
its icon. Collisions get `-1`/`-2` suffixes — nothing is ever
overwritten.

The workflow is review-first:

```powershell
git pull
Set-ExecutionPolicy -Scope Process Bypass
.\collect-documents.ps1        # inventory + plan, moves NOTHING
```

That writes `data\documents-plan.txt` / `.csv` and
`data\documents-inventory.json`. **Privacy:** they contain your
file names and paths — read them before sharing. Send the plan for
review, then apply only when happy:

```powershell
. .\lib\Storage.ps1
$inventory = Get-WTDocumentsInventory
$planResult = Get-WTDocumentsPlan -Inventory $inventory
Invoke-WTStoragePlan -Plan $planResult.plan          # dry-run
Invoke-WTStoragePlan -Plan $planResult.plan -Apply   # journal + move
Undo-WTStoragePlan -JournalPath '<path printed by apply>'
```

Undo restores every file to its exact original place. Optionally,
one named plain subfolder can be included with
`Get-WTDocumentsPlan -Inventory $inventory -IncludeSubfolder Projects`
— app-managed folders are refused even when named.

## Organise a whole drive (e.g. D:\\)

Same review-first workflow, generalised to a drive root. **Loose
files in the root only** — subfolders are measured and listed, never
entered by the plan. Shortcuts (`.lnk`, `.url`) and system files
such as `desktop.ini` in the root are likewise never planned —
listed as skipped, left in place. Game libraries (SteamLibrary, Epic), installed
apps (launcher `.exe` + data folders) and system folders
(`$RECYCLE.BIN`, System Volume Information, Recovery) are flagged
and refused, even if you name them explicitly.

```powershell
git pull
Set-ExecutionPolicy -Scope Process Bypass
.\collect-drive.ps1            # defaults to D:\\
.\collect-drive.ps1 -Root 'E:\\'   # another drive/folder
```

It moves nothing. It writes `data\drive-plan.txt` (plus CSV/JSON) —
read it, send it for review, and only then apply. The script prints
the exact apply command, which names the drive root explicitly:

```powershell
$inventory = Get-WTDriveInventory -Root 'D:\\'
$planResult = Get-WTDrivePlan -Inventory $inventory
Invoke-WTStoragePlan -Plan $planResult.plan -AllowedSourceRoots 'D:\\' -AllowedDestinationRoots 'D:\\Organised'          # dry-run
Invoke-WTStoragePlan -Plan $planResult.plan -AllowedSourceRoots 'D:\\' -AllowedDestinationRoots 'D:\\Organised' -Apply   # journal + move
Undo-WTStoragePlan -JournalPath '<path printed by apply>'
```

Files land in `D:\\Organised\<Category>\<Year>\`. Collisions get
`-1`/`-2` suffixes, never overwrites. One named plain subfolder can
opt in with `Get-WTDrivePlan -Inventory $inventory
-IncludeSubfolder Photos`; app/game/system folders are refused even
when named.

## Find duplicates, reclaim space (quarantine, never delete)

After organising, the next honest win is verified duplicates: the
same file downloaded twice (`Photos.zip`, `Photos (1).zip`,
`Photos (6).zip`), lecture PDFs saved in duplicate, installers kept
in triplicate. Name and size are only a hint — WinTune calls a file
a duplicate only when size **and SHA256** match.

```powershell
git pull
Set-ExecutionPolicy -Scope Process Bypass
.\collect-duplicates.ps1
.\collect-duplicates.ps1 -Roots 'D:\Downloads','D:\Desktop'
.\collect-duplicates.ps1 -MinSizeMB 10
```

Defaults scan `D:\Downloads\Organised` and `D:\Downloads`
recursively, skipping files under 1 MB and never entering
app/game/system folders. To stay fast on tens of gigabytes, files
are grouped by size first and only same-size candidates are hashed;
large files get a sample hash (head + middle + tail) and a full
SHA256 only when samples match. A slow HDD with many same-size
large files can still take a while — progress is printed, and
locked/unreadable files are reported and skipped, never planned.

It moves nothing. It writes `data\duplicates-plan.txt` (plus
CSV/JSON) showing, per group, which copy is **kept** and why (no
`(1)`/`- Copy` suffix first, then shortest path, then oldest), which
extras would be quarantined, and the total reclaimable gigabytes.
Read it, send it for review, and only then apply:

```powershell
. .\lib\Duplicates.ps1
$scan = Get-WTDuplicateScan
$planResult = Get-WTDuplicatePlan -Scan $scan
Invoke-WTStoragePlan -Plan $planResult.plan -AllowedSourceRoots 'D:\Downloads' -AllowedDestinationRoots 'D:\WinTune-Quarantine' -AllowOrganisedSources          # dry-run
Invoke-WTStoragePlan -Plan $planResult.plan -AllowedSourceRoots 'D:\Downloads' -AllowedDestinationRoots 'D:\WinTune-Quarantine' -AllowOrganisedSources -Apply   # journal + move
Undo-WTStoragePlan -JournalPath '<path printed by apply>'
```

Extra copies move to `D:\WinTune-Quarantine\<date>\` on the same
drive (instant move; `-AllowOrganisedSources` is the explicit opt-in
that lets the plan move files out of the Organised tree, which the
drive organiser itself refuses to re-enter). Quarantine is not
deletion: live without the copies for a few weeks, then delete the
quarantine folder yourself if nothing missed them. Duplicate-finder
apps that auto-delete on sight are exactly what this replaces — see
`python -m wintune_next duplicates-myths`.

## Relocate a heavy folder (e.g. off the Desktop)

A 100+ GB archive folder sitting on the Desktop slows desktop
loading and bloats every backup/sync of that folder. Moving it to
an archive location on the **same drive** is an instant metadata
change — seconds, no bytes copied — but it should still be
journalled and verified, not a raw drag-and-drop:

```powershell
.\collect-relocate.ps1            # dry-run plan, moves nothing
. .\lib\Relocate.ps1
Move-WTFolder -Source 'D:\Desktop\2025\archive' `
    -DestinationParent 'D:\Archive\2025' -LeaveShortcut -Apply
# Undo afterwards with the journal path it prints:
Undo-WTFolderMove -JournalPath '<printed path>'
```

Safety rules: dry-run by default; journal written before anything
moves; destination verified (file count/size) after; existing
destinations, nested moves, drive roots and system/app/game
folders refused; **cross-drive moves copy every byte**, so the
command path still refuses them unless you explicitly add
`-AllowCrossDrive`, and the dashboard (v1.15.0) shows the plan
with size/file count and destination free space first, refuses
calmly when space is insufficient, and unlocks Apply only after
you tick "I understand this copies every byte and can take a long
time" and confirm the size/destination again. Progress (copied
GB, percent, elapsed) is polled while it runs; closing the tab
does not cancel, closing the WinTune window interrupts and may
leave a partial copy -- journalled, never auto-deleted. Undo
copies every byte back with the same warning. `-LeaveShortcut` drops a `.lnk` at the
original location pointing at the new home; undo removes it and
moves the folder back. Nothing is auto-deleted on failure — the
journal records the state and the error guidance says what to
check (usually: a file inside is open in another app; close it and
re-run).

One honest caveat: project files that reference media by absolute
path (After Effects footage links are the classic case) will point
at the old location after the move and may need relinking in the
app. The shortcut helps humans, not project files. Plan validation
is mirrored in Python: `python -m wintune_next relocate-plan
--input relocate.json`.

## Troubleshooting: "Access to the path is denied"

If applying a plan fails on the first move with *Access to the path
is denied* (journal safe, 0 moves landed), the usual cause is
**Controlled Folder Access** — Defender's ransomware protection. It
guards Documents/Desktop/Pictures and blocks apps it does not trust,
including PowerShell, from modifying files there. That is the
protection doing its job: **do not turn Controlled Folder Access or
Defender off.**

Instead, allow PowerShell through it:

1. Open **Windows Security**
2. **Virus & threat protection**
3. **Ransomware protection** (under Virus & threat protection
   settings / Manage settings)
4. **Allow an app through Controlled folder access**
5. **Add an allowed app → Browse**, and choose
   `C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe`

Then regenerate the plan and apply again — files that already moved
are excluded from a fresh plan, so resuming never double-moves
anything. WinTune preflights this: dry-run warns, and `-Apply` stops
before the journal with these steps if CFA would block it.

Other causes of the same error: the file is open/locked in another
app (close it), or the file/folder is read-only (preflight lists
read-only sources). Undo from the printed journal path always
restores whatever did land.

## Organise photos by date taken (v1.25.0)

iPhone imports arrive as `IMG_1234.HEIC` / `IMG_1234.MOV` with a
modified date that says when they were copied. The photo organiser
renames them `YYYY-MM-DD_HHmmss_IMG_1234.heic` and files them
under `YYYY\MM` using the date **inside** each file: EXIF
`DateTimeOriginal` for HEIC/JPEG, QuickTime `creationdate` (else
`mvhd` creation_time, UTC converted to local) for MOV/MP4.

Easiest: dashboard **All fixes -> Organise photos by date taken**
-- photo folder, destination (the same folder organises in place),
**Preview plan**, then **Organise photos**. Or actions menu
(type `A`, then `5`), or commands:

```powershell
.\collect-photos.ps1 -Source 'D:\iPhone' `
    -Destination 'D:\Photos'          # dry-run plan, moves nothing
. .\lib\PhotoOrganiser.ps1
Organise-WTPhotos -Source 'D:\iPhone' `
    -Destination 'D:\Photos' -Apply   # journal + organise
Undo-WTPhotoOrganise -JournalPath '<path printed by apply>'
# Read-only preview from Python:
python -m wintune_next photos-plan --source 'D:\iPhone' `
    --destination 'D:\Photos'
```

Rules, in points:

- **Never the modified date** -- unless you explicitly tick the
  labelled fallback for files with no date inside; those entries
  are marked `modified-fallback` in preview and journal, because
  that date may be the copy date. Default: labelled and skipped.
- **Nothing converted:** HEIC stays HEIC, byte for byte. Metadata
  is read with a small built-in parser; no exiftool download.
- Live Photo pairs (same stem photo + video) and `.aae`/`.xmp`
  sidecars move together under the photo's date.
- Exact duplicates (size + SHA256) are kept aside in
  `WinTune-Quarantine\photos\`, never deleted; same target name
  with different content is kept both, renamed `name (2)`.
- Already-organised files (right folder, right name) are reported
  and left alone, so re-running is a no-op.
- Journal-first (`backups\photos\`), verified size/hash, Undo
  restores original names/locations and removes only
  WinTune-created empty folders. Cross-drive copies every byte
  behind the acknowledgement checkbox (`-AllowCrossDrive`).
- Not in "Fix what's safe": which folders matter is your decision.

## Merge folders into one (v1.23.0)

`Photos 2`, `Photos 3`, ... `Photos 13` should be one `Photos`
folder. Merge does that with the usual contract: preview first,
journal before anything moves, verified after, undo restores the
original folders.

Easiest: dashboard **All fixes -> Merge folders into one** -- one
source folder per line, destination, **Preview plan**, read the
counts (moves / renames / duplicates kept aside / skips), then
**Merge**. Or the actions menu (type `A`, then `4`), or commands:

```powershell
.\collect-merge.ps1 -Sources 'D:\Photos 2','D:\Photos 3' `
    -Destination 'D:\Photos'          # dry-run plan, moves nothing
. .\lib\MergeFolders.ps1
Merge-WTFolders -Sources 'D:\Photos 2','D:\Photos 3' `
    -Destination 'D:\Photos' -Apply   # journal + merge
Undo-WTMergeFolders -JournalPath '<path printed by apply>'
# Read-only preview from Python:
python -m wintune_next merge-plan --source 'D:\Photos 2' `
    --source 'D:\Photos 3' --destination 'D:\Photos'
```

Rules, in points:

- Relative paths are preserved (`Photos 3\2024\img.jpg` ->
  `Photos\2024\img.jpg`); the destination may already exist.
- Same name, different file: **keep both**, incoming renamed
  `name (2).ext`. Nothing is ever overwritten.
- Exact duplicates (same size **and** SHA256; only same-size
  candidates are hashed) are not merged twice. The extra copy
  moves to `WinTune-Quarantine\merge-<date>\` on its own drive --
  a move, never a delete. Space is reclaimed only when you later
  delete the quarantine folder yourself.
- Shortcuts, system files, links/junctions, locked files,
  OneDrive placeholders and very long paths are skipped, stay
  exactly where they are, and are listed in the preview. A
  source folder with skipped files left in it is not removed.
- Empty source folders are removed only after every move
  verifies; the journal (`backups\merge\`) records them and Undo
  recreates them, including empty subfolders.
- Overlapping sources, a destination inside a source (or vice
  versa), drive roots and system/app/game folders are refused
  with a calm reason and what to do instead.
- Cross-drive merges copy every byte: dashboard acknowledgement
  checkbox (commands: `-AllowCrossDrive`), destination
  free-space check first, progress while copying, and Undo
  copies back. Interruptions leave partial copies journalled,
  never auto-deleted.
- Merge is deliberately **not** in "Fix what's safe": which
  folders belong together is your decision.

## Myths, debunked

- **"Registry cleaners / PC cleaner suites."** The registry is not why
  your disk is full, and "10,000 errors found!" is marketing, not
  measurement. These tools range from useless to actively harmful
  (broken uninstallers, deleted shared files, upsell scareware).
  Windows' own Storage settings (Settings → System → Storage) plus
  this scan cover the honest ground.
- **"Delete WinSxS to reclaim gigabytes."** `C:\Windows\WinSxS` is the
  component store Windows Update and repair depend on; much of its
  apparent size is hard links counted multiple times. Deleting from it
  by hand breaks updates and servicing. The supported route is
  **Settings → System → Storage → Temporary files → Windows Update
  Cleanup**, or `DISM /Online /Cleanup-Image /StartComponentCleanup`
  in an admin terminal — and even then, expect modest, honest numbers.
- **"Defragment your SSD."** SSDs have no seek time to optimise;
  defragmenting one just burns write cycles. Windows already runs the
  correct maintenance (TRIM) on a schedule. Leave it alone.
- **"Disable hibernation / shrink the pagefile for space."** Real
  gigabytes, real trade-offs: no hibernation means no Fast Startup and
  no hibernate; a crippled pagefile means crashes under memory
  pressure (see [memory.md](memory.md)). Only consider these if the
  scan shows you truly have no other room — and know what you're
  giving up.
- **"A duplicate finder should auto-delete copies."** Identical
  hashes can be intentional (backups, project copies, app data).
  Review keep-one candidates, quarantine extras with a journal, and
  delete later only when nothing missed them.
- **"A cleaner found 40 GB of junk."** Always ask *which* 40 GB.
  Thumbnails, caches and logs regrow; downloads and duplicates don't.
  The scan categories above exist so every gigabyte has a name before
  anything moves.

## Prove it

Re-run the scan after quarantining/deleting and compare free space and
the category totals. If a category refills within weeks (caches,
Downloads), that's a habit to change, not a bigger cleaner to install.
