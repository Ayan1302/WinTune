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
   internet. Nothing is uploaded, ever.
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
  accepts an allowlist: organise, duplicates, relocate, the three
  network fixes (DNS / profile / NIC), and undo-by-journal.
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
- **DNS/NIC fixes need admin.** If Apply is refused, the card says
  so and the advanced command in an admin PowerShell is the path.
- **Buttons say "could not reach WinTune":** the WinTune window was
  closed or the session idled out. Re-run WinTune; nothing was
  changed by the failed click.
