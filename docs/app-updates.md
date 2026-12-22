# App updates audit (winget)

Since v1.19.0, WinTune checks whether your apps have newer versions
waiting, using **winget** (the Windows Package Manager, part of
Microsoft's App Installer). The dashboard gains an **App updates**
tab; the check also runs as part of the normal WinTune.exe /
WinTune.bat audit.

## The honest headline first

**App updates are NOT undoable by WinTune.** Every other WinTune fix
is preview → journal → apply → verified undo. An app update cannot
work that way: the app maker controls the installer, and there is
no reliable "put the old version back" button. WinTune keeps a
*note* of what it updated (`backups\app-updates\` in the WinTune
folder) so you can see what changed and when — a note is a record,
not an undo, and the dashboard never shows an Undo button for app
updates. Before updating many apps at once, consider creating a
Windows restore point (search Windows for "Create a restore
point"); it is a safety net, not a guarantee.

That is also why app updates are **never** part of "Fix what's
safe": that batch is only for measured, reversible fixes.

## Checking is read-only

The audit runs `winget upgrade` with no package named, which only
*lists* what could be upgraded. It installs nothing, needs no
admin rights, and WinTune does not accept winget's source
agreement on your behalf in this step — if winget asks for it, the
tab says so calmly and tells you to run `winget upgrade` once in a
terminal and decide yourself.

WinTune also asks winget to include unknown-version and pinned
apps in the list, and cross-checks `winget pin list`, so those
apps are **shown and explained** instead of silently hidden:

- **Ready** — a normal update. Ticked by default in the preview.
- **Named directly only** — winget will only upgrade it when named
  on its own, never in a bulk run. Left out of "Update all safe";
  you can tick it individually.
- **Unknown version — excluded** — winget cannot determine the
  installed version, so it cannot prove this is really an upgrade.
  Excluded from one-click; update inside the app, or review its
  copy-command yourself.
- **Pinned — excluded** — you (or another tool) told winget to
  hold this app back. WinTune respects that. If the pin was not
  intentional, remove it yourself: `winget pin remove --id <Id>`.

If winget is missing entirely, the tab explains how to install or
update **App Installer** from the Microsoft Store. Nothing is
changed either way. Winget's table is parsed by its column layout,
not its English header words, so localised Windows wording still
reads correctly; if a future winget changes its output beyond
recognition, WinTune says it could not read the list rather than
guessing.

## Updating: preview, tick, confirm, one by one

When WinTune.exe / WinTune.bat opened the dashboard (the local
bridge), the tab works like this:

1. **Preview app updates** — re-checks winget read-only and lists
   every app with current → available versions and counts
   (ready / named-directly / unknown / pinned / excluded).
   Previewing changes nothing.
2. **Tick apps** (ready ones start ticked), or choose **Update
   all safe** (ready apps only — unknown, pinned and
   named-directly apps are never included).
3. **Read the warnings and tick the acknowledgement**: not
   undoable, consider a restore point, close the apps being
   updated and save your work, installers/UAC prompts may appear,
   and clicking Update tells winget you accept its source
   agreement and each selected app's package agreement. A confirm
   dialog restates the exact list before anything runs.
4. WinTune upgrades **each app individually** with
   `winget upgrade --id <Id> --exact` — never bulk `--all`, never
   `--silent`. The app's own installer may appear; Windows may ask
   for administrator permission. Declining either skips that app
   calmly and the rest continue. Progress and a per-app result
   (updated / already current / needs admin / app still open /
   declined / failed) are shown in the tab, and the note in
   `backups\app-updates\` is written before the first installer
   runs and updated after each app.

Only package IDs from that exact preview can be updated: the plan
lives server-side in the bridge (single-use, expires), and the
browser cannot invent an ID or sneak in an excluded one. If some
apps need administrator permission, the tab offers **Reopen
WinTune with permission** — approve the Windows prompt, then
preview and confirm again in the reopened dashboard.

## Without the bridge (plain file / demo)

Opened as a plain file, the page cannot update anything — by
design. Each app keeps an advanced **copy-command**
(`winget upgrade --id <Id> --exact --source winget`) to run in a
terminal yourself, and `winget upgrade` alone lists everything.
The demo tab is a labelled synthetic example with made-up apps;
its buttons are disabled and it never mixes with your real list.

## Advanced / manual

```powershell
.\collect-app-updates.ps1        # read-only list -> data\app-updates.json
python -m wintune_next app-updates --out data/app-updates.json
winget upgrade                   # winget's own raw list
winget pin list                  # what you have held back
```

`data\app-updates.json` lists your installed app names and
versions — review it before sharing, like the other results files.
The CLI is audit-only on purpose: updating exists only behind the
dashboard's preview + acknowledgement + confirmation.
