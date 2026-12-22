# Dashboard action buttons (the local bridge)

Since v1.12.0, when **WinTune.exe** or **WinTune.bat** opens your
results dashboard, the fix cards and the "What WinTune can fix"
catalogue have real buttons:

**Preview plan → read the summary → Apply → Undo**

No PowerShell, no copying commands, no typing `APPLY`. The advanced
command is still shown under every card ("Advanced: command instead
of buttons") for people who prefer it, and the actions menu
(type `A`) still exists.

## How it works, plainly

A web page by itself cannot move files or change settings — browsers
block that for safety, and rightly so. So WinTune does the work
itself and lets the page ask politely:

1. After the read-only audit, WinTune starts a tiny server **on your
   own PC only** (`127.0.0.1`, a random port) and opens the
   dashboard from it. The address looks like
   `http://127.0.0.1:54321/` — that is your own machine, not the
   internet. Nothing about your PC is uploaded, ever. (The one
   outbound call in WinTune is the opt-in update check below,
   which asks GitHub for a version number and sends no PC data.)
2. The page WinTune serves contains a **one-time random token**
   (like a wristband for this one session). Every button click
   presents that token; the server refuses anything without it.
3. Clicking **Preview plan** runs a read-only scan and shows the
   exact plan summary in the card: how many files, how big, where
   they would go. Nothing has moved.
4. Clicking **Apply** asks you to confirm, then WinTune writes an
   undo journal first, applies, verifies, and shows an **Undo**
   button. Quarantine is a move, never a delete.
5. The server stops when you finish, after 30 idle minutes, or when
   you close the WinTune window. Keep that window open while using
   the buttons.

## Cross-drive relocate (v1.15.0)

Relocating to a different drive copies every byte, so it gets
stronger guardrails than a same-drive (instant) move. Preview
shows file count, size, destination and destination free space,
and refuses calmly when space is insufficient. Apply stays locked
until you tick **"I understand this copies every byte and can
take a long time"**, then a confirm dialog restates size and
destination. The acknowledgement is also required server-side in
the single-use plan flow -- the browser cannot invent a
cross-drive plan. While copying, the dashboard polls progress
(copied GB / percent / elapsed, measured from the destination
folder); closing the tab does not cancel, closing the WinTune
window interrupts and may leave a partial copy, which is
journalled and never auto-deleted. Games folders get a launcher
relink warning. Undo copies every byte back behind the same
warning + confirmation. The command path is unchanged:
`-AllowCrossDrive` is still required there.

## Fix what's safe + before/after proof + short summary (v1.13.0)

The dashboard top has a **short summary** (grade, healthy checks,
top fixes, proof) with a copy button; the copied text is redacted
-- no paths, usernames or IP addresses.

**Fix what's safe** batches only measured, journalled, undoable
fixes behind one combined preview + one confirmation: DNS / home
profile / NIC power saving when the audit flagged them, and filing
loose files in Downloads/Documents only when the read-only preview
scan finds some. The server-side allowlist is exactly those five;
duplicates quarantine, relocate, merge folders, boot/startup
trims, storage
quarantine and manual fixes (Ethernet/5 GHz, SQM) are excluded
with the reason shown, because they need a human decision. Apply
is sequential (organise first, NIC last), each fix keeps its own
journal, partial failures are reported per fix while the rest
continue, and there are individual Undo buttons plus Undo-all.
Administrator fixes share one "Reopen WinTune with permission"
prompt; without elevation nothing in the batch applies. Before
metrics are captured at preview; after applying, affected checks
are re-measured read-only (DNS timing, profile, NIC state, gateway
jitter/loss, loose-file recount) and shown as plain before ->
after lines, honestly labelled when timings vary or do not
improve. The combined plan is server-side, single-use and expires
like every other plan.

## App updates (v1.19.0)

The **App updates** tab adds exactly one bridge action,
`app-updates`, with two phases. `plan` is a read-only winget audit
(`winget upgrade` with no package named; unknown/pinned apps
included in the list and cross-checked against `winget pin list`,
agreements never accepted in this step). The audit is stored
server-side as a single-use plan; `apply` requires explicit
confirmation plus the acknowledgement *"I understand app updates
cannot be undone by WinTune"*, and only package IDs that were
selectable rows of that preview can be upgraded -- unknown-version,
pinned and invented IDs are refused, and "Update all safe" expands
server-side to ready apps only. Each app runs individually as
`winget upgrade --id <Id> --exact` (never `--all`, never
`--silent`) as a progress job; installer/UAC prompts are shown,
declining skips that app calmly, and a note (explicitly not an
undo journal) is written to `backups/app-updates/` before the
first installer runs. **App updates are NOT undoable by WinTune**
and no Undo is offered; they are also excluded from Fix what's
safe. Details: [app-updates.md](app-updates.md).

## Battery + Wi-Fi (v1.20.0)

Two read-only bridge actions, neither accepting parameters (any
`params` payload is refused): `battery`/`check` runs the battery
health audit (CIM classes, `powercfg /batteryreport` fallback;
serial numbers never collected), and `wifi`/`sample` runs exactly
one fixed command server-side -- `netsh wlan show interfaces` --
for the Wi-Fi walk-around tab, which polls it every ~3 seconds.
Samples are rate-limited server-side (1.5 s floor, cached) so a
second tab cannot spawn netsh in a tight loop. The SSID in a
sample is returned for local display only; it is never stored,
and the copied summary/history carry numbers only. Neither action
can change anything: no power-plan edits, no Wi-Fi
connect/disconnect, no profile changes. Details:
[battery-wifi.md](battery-wifi.md).

## Declarative profile (v1.21.0)

One bridge action, four phases: `profile`/`export` (read-only;
returns the redacted `wintune.json` text for download, with
included/left-out lists; app list and private DNS are explicit
opt-ins), `profile`/`plan` (strict schema validation, diff vs
this PC grouped by administrator permission, plan stored
server-side single-use -- the browser cannot tamper with items
between preview and apply), `profile`/`apply` (ticked items
only; journal in `backups/profile/` written first, each system
setting journalled in `backups/profile-system/` and verified;
admin items are skipped calmly when the session is not
elevated, never half-applied; winget app installs need the
not-undoable acknowledgement), and `profile`/`undo` (journal
must live under `backups/profile/`). The PowerShell side
re-validates setting IDs/values and its live-state read returns
settings values only -- no SSID, gateway, interface name,
username or path. Request bodies are capped at 256 KB (the
profile file limit). Details:
[declarative-profile.md](declarative-profile.md).

## Update check (v1.22.0)

One bridge action: `update-check`/`check`, no parameters accepted
(the browser cannot supply a URL, repo or version). It runs only
on the user's click or their ticked automatic preference, asks
GitHub for the latest published release, caches the answer on-PC
for 24 hours, and returns banner data -- it cannot download or
install anything, and offline is a calm result, not an error.
Details: [update-check.md](update-check.md).

Open `dashboard.html` / `WinTune-Results.html` as a plain file
instead (demo data, drag-drop, GitHub Pages) and there are **no
buttons** — the page can change nothing, and cards offer the
copy-preview-command path exactly as before. The results file on
disk never contains the token, so sharing the file cannot share
button access. `--no-bridge` (exe) / `-NoBridge` (.bat) forces this
plain-file mode.

## Threat model: can a random website click my buttons?

No. Four independent reasons, any one of which is enough:

- **It doesn't know the token.** The token is generated fresh each
  session and embedded only in the page WinTune serves from
  `127.0.0.1`. Browsers' same-origin policy stops other sites from
  reading that page, so they cannot learn the token. Requests
  without it (or with a wrong one) are refused.
- **Cross-origin calls are refused.** The server sends no CORS
  headers and rejects preflight requests, checks the `Origin`
  header is exactly its own, and checks the `Host` header is
  `127.0.0.1:<port>` (which also blocks DNS-rebinding tricks).
  A malicious page in another tab cannot call the API.
- **There is no "run a command" button to abuse.** The API only
  accepts an allowlist: organise, duplicates, relocate, merge
folders, photo organiser, the three
  network fixes (DNS / profile / NIC), undo-by-journal, the
  read-only `measure` proof check, `fix-safe`/`undo-all`
  (whose fix list is itself allowlisted to the five safe fixes),
  `app-updates` (read-only winget preview; apply only for
  selectable IDs from that server-side preview, per-app
  `--id --exact`, never `--all`/`--silent`),
  and `history` with exactly two phases: `export` (returns the
  redacted local history) and `delete` (explicit confirmation,
  removes only `backups/history/history.json` -- the browser
  cannot name any other file). Applied/undone fixes are recorded
  into history as friendly names only, never paths.
  Parameters are validated server-side (DNS must be real IPs,
  drive roots and system/app/game folders refused), then validated
  again by the same PowerShell `lib/` safety checks the menu uses.
- **Apply needs a preview you saw.** Applying requires a
  server-side plan ID issued by the preview step plus your explicit
  confirmation click. The file list lives on the server, so it
  cannot be tampered with between preview and apply; plans expire
  after 15 minutes and work once.

What the bridge does **not** protect against, honestly: malware
already running as you on your PC (it could read the token from the
browser or just move files itself — no local tool can fix that;
that's what Defender is for, and WinTune never disables it), and
someone sitting at your unlocked PC during the session. Close the
WinTune window when you're done and the buttons stop existing.

## Calm failure modes

- **SmartScreen** warns about the unsigned exe: More info → Run
  anyway, only for the file from the official repo (see
  `docs/exe-and-smartscreen.md`).
- **Controlled Folder Access** blocks organising Documents: the
  card explains how to allow WinTune through Windows Security —
  never turn Defender or Controlled Folder Access off.
- **Network fixes (DNS/profile/NIC) need admin to apply or undo.**
  Preview is read-only and works without it; the card warns calmly
  up front ("This one needs administrator permission. Nothing was
  changed.") and offers **Reopen WinTune with permission**. That
  click asks Windows for elevation (UAC `RunAs`) and reopens
  WinTune in bridge-only mode with the *same* results dashboard --
  the audit is not re-run, results are preserved, and nothing
  changes until you preview and confirm again in the elevated
  session. Declining the Windows prompt changes nothing. If
  relaunch is unavailable, the card gives the exact fallback:
  right-click `WinTune.exe` (or `WinTune.bat`) > **Run as
  administrator**, then use the buttons; the advanced command is
  also there. The relaunch command is a fixed argv built by
  WinTune itself (exe/python + bridge args) -- the browser can
  only ask for it with the session token + explicit confirmation,
  never supply a command. Note the elevated session's buttons all
  run with administrator rights, so close that WinTune window when
  done, as usual.
- **Raw Windows errors never headline a card.** CIM/elevation/
  access-denied/Controlled-Folder-Access failures are mapped to
  plain-language messages ("needs administrator permission",
  "nothing was changed", exact next step); the raw PowerShell text
  is available only behind "Advanced: technical details".
- **Buttons say "could not reach WinTune":** the WinTune window was
  closed or the session idled out. Re-run WinTune; nothing was
  changed by the failed click.

## Merge folders (v1.23.0)

The catalogue **Merge folders into one** card sends one source
folder per line plus a destination. The bridge validates every
path server-side (count capped at 50, duplicates refused,
protected locations refused) and PowerShell re-validates overlap,
protected folders and free space before planning. The full plan
(entries, renames, duplicate-quarantine targets, skips) is stored
server-side behind the single-use plan id; the browser only sees
the summary and preview. Apply re-checks that the stored plan
matches the previewed sources/destination and that no target
appeared since preview -- WinTune never overwrites. Cross-drive
merges reuse the relocate acknowledgement + progress-job flow;
Undo is journal-based (`backups\merge\`) with the same warned
copy-back when cross-drive.

## Photo organiser (v1.25.0)

The catalogue **Organise photos by date taken** card sends a source
folder, a destination and the labelled modified-date fallback
choice (boolean, validated server-side). PowerShell re-validates
protected folders and free space, reads EXIF/creation_time dates
inside each file, and stores the full plan server-side behind the
single-use plan id; Apply re-checks the stored plan matches the
previewed source/destination/fallback. Cross-drive organising
reuses the acknowledgement + progress-job flow; Undo is
journal-based (`backups\photos\`) with the same warned copy-back.
