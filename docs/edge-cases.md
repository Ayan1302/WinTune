# Edge cases WinTune handles calmly

Real failures from real use, and what WinTune does instead of a raw
error. Rule for all of them: detect before, explain calmly during,
recover gracefully after, never a half-state without a journal and
a next step.

| Edge case | What happens |
|---|---|
| Second WinTune window / tab | Single-instance lock per folder; the second window says WinTune is already working and changes nothing. A crashed window's stale lock is reclaimed. |
| Double-click Apply, refresh mid-apply | Plan IDs are single-use, the bridge allows one mutating apply at a time (409 calm message), and dashboard buttons disable while applying. |
| File open in another app | Preflight before organise/duplicates apply: that file is skipped with "close the app, preview again", the rest continue, journal records `skip_reason`. |
| Very long path (>260 chars), trailing space/dot | Skipped per file with a plain reason; emoji/unicode names are fine. |
| OneDrive placeholder files | Detected by file attributes and skipped — WinTune never triggers a surprise cloud download. "Always keep on this device" in OneDrive, then preview again. |
| Destination fills up | Free space is checked at preview and rechecked at apply; a copy that cannot finish is not started. Mid-copy failure shows partial-copy recovery: both locations + journal named, nothing auto-deleted, resume/undo guidance. |
| PC sleeps during a long copy | Sleep is prevented during apply/copy (`SetThreadExecutionState`) and restored afterwards, even on failure. |
| Journal deleted / target renamed before Undo | Specific calm message: what is missing, that nothing changed, and manual recovery steps (move files back by hand; names are preserved; or restore the journal under `backups\`). |
| New PowerShell window: "Move-WTFolder not recognized" | Normal — functions load per window. One line loads them all: `. .\commands.ps1` (after `Set-ExecutionPolicy -Scope Process Bypass`). Dashboard buttons need none of this. |
| Shortcut left after relocate | Intentional: a `.lnk` pointer at the old location so old habits keep working. Delete it any time. Launchers/project files with absolute paths may still need relinking in the app. |
| Grade drops after a fix | Before/after proof explains measurement variance and suggests re-running; Undo stays available. Small drops do not mean the fix made things worse. |
| Cross-drive move from dashboard | Preview shows size + destination free space; Apply unlocks only after ticking "I understand this copies every byte…". Progress, journal, shortcut, Undo. |
