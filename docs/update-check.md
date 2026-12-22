# Update check: opt-in, cached, banner-only

WinTune's privacy promise is "no telemetry, no cloud, no account".
The update check (v1.22.0) is the single exception-shaped feature,
so it is built to be boring and explicit:

- **Opt-in.** Nothing is checked on audit, on dashboard load, or on
  a timer. The check runs only when you click **Check for updates**
  in the dashboard, tick **Check automatically when this dashboard
  opens** (remembered in that browser only; untick any time), or run
  `python -m wintune_next check-update` yourself.
- **One question, no payload.** WinTune asks GitHub's public API for
  the latest published release of `Ayan1302/WinTune`
  (`GET /repos/Ayan1302/WinTune/releases/latest`). No token, no
  account, nothing about your PC in the request; the User-Agent
  carries only the WinTune version. GitHub necessarily sees your IP
  address, like any website -- the dashboard says so next to the
  button, before you click.
- **Cached 24 hours on this PC** (`backups/update-check/cache.json`:
  latest version, release URL, when checked). Repeat clicks reuse
  the cache and make no network call, which also keeps well inside
  GitHub's unauthenticated API limit (60 requests/hour per IP).
  `check-update --force` is the developer override.
- **Offline is calm.** No connection, rate limit, or a garbled
  answer produces "couldn't check, nothing was changed", plus the
  last cached answer labelled stale when one exists. The check can
  never block or break an audit or a fix.
- **Banner only, never an install.** If a newer release exists, the
  dashboard shows "New version available" linking to the release
  page. Downloading, verifying the SHA256, and replacing the exe
  stay manual, reviewed steps -- there is no silent download, no
  background updater, and no code path that fetches an executable.
  Release URLs from the API are accepted only if they point at this
  repo's own release pages.
- **Plain-file dashboard:** opened as a file (demo/drag-drop), the
  button explains that checks run when WinTune.exe/.bat opened the
  page, and links to the releases page. The page itself fetches
  nothing.

Version comparison is numeric per component (`1.10` > `1.9`), a
release outranks its own pre-releases (`1.22.0` > `1.22.0-rc.1`),
drafts/pre-releases from the API are ignored, and an unparseable
version is never claimed as an update. If your copy is ahead of the
latest published release (normal for an untagged build), it says
exactly that instead of pretending you are behind.

Delete `backups/update-check/` to forget the cached answer; untick
the automatic box (or clear the browser's site data) to stop
automatic checks. Nothing else about WinTune changes either way.
