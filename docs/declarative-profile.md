# Declarative profile: `wintune.json` (v1.21.0)

Take your verified WinTune setup to a new laptop in one readable
file. Export on the old PC, import on the new one: preview the
difference, tick what you want, Apply, Undo if needed.

## What a profile is — and is not

A profile is a **settings recipe**, schema-versioned
(`"schema_version": 1`, `"kind": "wintune-profile"`) and
human-readable. It can carry:

- **Network:** chosen DNS servers, network profile
  (Private/Public), adapter power saving on/off.
- **Power / gaming preferences** that are safely declarative:
  power plan, Fast Startup, Game Mode, Game Bar capture.
- **Startup patterns:** app *names* to keep off / keep
  (wildcards allowed). Names only — never paths.
- **Organiser folder rules:** targets (Downloads/Documents),
  the `Organised/<Category>/<Year>` layout, and
  category → extensions. Shortcuts and system files are always
  skipped; a profile cannot weaken that.
- **WinTune thresholds:** memory-alert size, boot target,
  probe toggles, restore-point safety (always on).
- **Apps (optional section):** winget IDs only, e.g. `Git.Git`.
  Opt-in at export, unticked at import.

It deliberately does **not** carry files, passwords, licence
keys, browser data, Wi-Fi names (SSIDs) or passwords, usernames,
computer names, folder paths, or IP addresses other than your
chosen DNS servers. Private/router DNS is left out of exports by
default (it belongs to that network, not to you); tick
*include private DNS* only for a deliberate Pi-hole-style setup.
**A profile is not a clone of your PC** — back up files and
passwords separately, with a real backup tool.

## Example profile

```json
{
  "schema_version": 1,
  "kind": "wintune-profile",
  "name": "Example WinTune setup",
  "exported_by": "WinTune 1.21.0",
  "notes": "Settings only -- no files, passwords, Wi-Fi names, usernames or paths.",
  "settings": {
    "network": {
      "dns_servers": ["1.1.1.1", "9.9.9.9"],
      "network_profile": "Private",
      "nic_allow_turn_off": false
    },
    "power": { "plan": "balanced", "fast_startup": false },
    "gaming": { "game_mode": true, "disable_game_bar_capture": true },
    "startup": {
      "disable_patterns": ["*GameLauncher*"],
      "keep_patterns": ["OneDrive", "SecurityHealth*"]
    },
    "organiser": {
      "targets": ["downloads", "documents"],
      "layout": "Organised/<Category>/<Year>",
      "categories": {
        "PDFs": [".pdf"],
        "Images": [".jpg", ".png", ".webp"],
        "Archives": [".zip", ".7z"]
      },
      "skip_shortcuts": true,
      "skip_system_files": true
    },
    "preferences": {
      "memory_alert_app_mb": 2500,
      "boot_target_sec": 60,
      "create_restore_point": true
    }
  },
  "apps": { "winget_ids": ["Git.Git", "Microsoft.VisualStudioCode"] }
}
```

A complete exported example (full organiser categories) is
[`examples/profile-wintune.json`](../examples/profile-wintune.json).
Note the name difference: `examples/balanced.json` etc. are the
older *config* format; a legacy config `wintune.json` is still
understood on import (converted with a warning), but export
always writes the new profile format.

## Dashboard (beginners)

Open the **Profile** tab when WinTune.exe / WinTune.bat opened
the dashboard:

1. **Export** — optionally tick *include my app list* and/or
   *include private/router DNS*, then **Export wintune.json**.
   The file downloads; the tab lists what was included and what
   was deliberately left out, and why.
2. **Import** — choose the file, **Preview import**. WinTune
   validates it strictly and shows this PC → profile, grouped:
   *WinTune preferences*, *No administrator permission needed*,
   *Apps (optional, not undoable)*, *Needs administrator
   permission*. Items already matching say so.
3. Tick what you want and **Apply ticked items**. A journal is
   written first (`backups/profile/`), each system setting gets
   its own journal (`backups/profile-system/`) and is verified
   by read-back. **Undo profile import** restores settings and
   preferences from the journal.

Safety defaults in the preview: **Private network profile is
unticked** (Private is for a trusted home network; keep Public
on café/airport/hotel Wi-Fi), and **apps are unticked** behind
an "I understand app installs are NOT undoable by WinTune"
acknowledgement. If this session lacks administrator
permission, admin items are skipped calmly — never
half-applied — while the rest still land; reopen WinTune with
permission, preview again, and apply the skipped items there.
Partial failure is reported item by item: what landed stays
landed and undoable, what failed says why.

Opened as a plain file, the tab cannot read this PC's settings
or change anything; it shows the copy-commands below instead.

## Commands (developers)

```powershell
python -m wintune_next declarative-profile export --out wintune.json
python -m wintune_next declarative-profile export --out wintune.json --include-apps
python -m wintune_next declarative-profile validate --file wintune.json
python -m wintune_next declarative-profile plan --file wintune.json
python -m wintune_next declarative-profile apply --file wintune.json --defaults --confirm
python -m wintune_next declarative-profile apply --file wintune.json --select network.dns_servers,organiser.rules --confirm
python -m wintune_next declarative-profile undo --journal backups\profile\profile-....json --confirm
```

- `export` refuses to overwrite an existing file without
  `--force` (your old config deserves that much), reads the
  last audit's verified values plus live power plan, and warns
  when no audit exists yet instead of guessing.
- `plan` changes nothing and prints item IDs for `--select`.
  `--defaults` applies the preview's default-ticked items
  (never apps, never Private profile).
- Applying apps additionally needs `--acknowledge-apps`.
  Installs are per-app `winget install --id <Id> --exact`,
  never `--all`, never silent; installers and UAC prompts
  still appear, and declining one skips that app calmly.
- System settings apply through the same PowerShell layer as
  the dashboard buttons (`bridge-actions.ps1` profile
  apply-item, journal-first, verified). Off Windows, those
  items fail calmly and preferences still apply — nothing
  pretends.

## Strict validation

Unknown keys anywhere are **refused**, not warned about or
ignored: a typo in a file that changes settings on a new
laptop must fail loudly at preview, not silently do nothing.
Also refused: wrong `kind`/`schema_version`, protected startup
patterns (anything that could match Defender/firewall/Windows
Update), organiser rules that weaken shortcut/system-file
protection, secret-looking keys, paths/usernames/emails,
non-winget app IDs, and empty profiles. Private DNS and a
Private network profile produce warnings and cautious defaults
rather than refusals, because both can be deliberate.

## Where imported preferences live

Startup patterns, organiser rules and thresholds are saved to
`backups/profile/applied-preferences.json` in the WinTune
folder (gitignored, this PC only) for the startup/organiser/
threshold checks to use. Saving them does not by itself disable
apps or move files — those keep their own preview/apply/undo
cards. Re-exporting includes them, so a profile round-trips
old PC → new PC → next PC.

## Limits, honestly

- Settings only. No files, app data, sign-ins, or licences —
  a new laptop still needs your backup and your passwords.
- Startup patterns are preferences for WinTune's checks, not
  a promise that every named app exists on the new PC.
- App installs depend on winget having each ID; failures are
  listed per app and are **not undoable** by WinTune.
- DNS/profile/adapter/Fast Startup changes need administrator
  permission; the adapter may briefly disconnect when its
  power-saving setting changes.
