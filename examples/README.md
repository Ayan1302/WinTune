# Example configs

> Looking for the portable **profile** instead? 
> [`profile-wintune.json`](profile-wintune.json) is an exported
> declarative profile (schema-versioned, settings only) for a new
> laptop -- see [docs/declarative-profile.md](../docs/declarative-profile.md).
> The three files below are the older *config* format; a legacy
> config is still understood on profile import, with a warning.

Three complete, schema-valid `wintune.json` starting points. Copy one,
edit the patterns/app names to match your machine, validate, then preview
before applying anything:

```bash
python -m wintune_next validate --config examples/balanced.json
python -m wintune_next profile  --config examples/balanced.json --name gaming
```

| File | For | Key choices |
|---|---|---|
| [`balanced.json`](balanced.json) | Everyday default | Balanced power plan, Fast Startup off, 60 s boot target, network probes on (100/endpoint) |
| [`gaming.json`](gaming.json) | CS2/Valorant-style sessions | High-performance plan (also in Game Mode), chat/music apps closed by Game Mode, tighter boot target (55 s), 200 probes/endpoint, bufferbloat test on |
| [`battery.json`](battery.json) | Laptop away from the plug | Power-saver plan, Fast Startup on, relaxed 90 s boot target, network probing off to save power, lower memory-alert threshold |

Notes:

- **These are full configs, not profile overlays.** WinTune also has named
  profiles (`balanced` / `gaming` / `battery` in `wintune_next/config.py`)
  that deep-merge small deltas over your base config with a diff preview —
  `profile --name gaming` shows exactly what would change. Use whichever
  style suits you; don't mix them up.
- `startup.disable` / `startup.keep` are wildcard patterns; **keep always
  wins**, and putting the same pattern in both lists is a validation error.
  `SecurityHealth*` (Defender's tray) stays in `keep` in every example —
  that's deliberate and non-negotiable.
- `ChatApp` / `MusicApp` / `*GameLauncher*` are placeholders. Replace them
  with your real startup entries and process names; check
  `Export-WTStartupJson` output (see [getting started](../docs/getting-started.md))
  rather than guessing.
- `network.endpoints` is intentionally empty. Add your own game endpoints
  as `"name=<address>"` (from the in-game net graph / Resource Monitor);
  server addresses rotate and are never hardcoded. See
  [NETWORK.md](../NETWORK.md).
- `apps.install` (winget IDs for the reproducibility bundle) is empty —
  fill it with the apps your fresh-install bootstrap should restore.
- Unknown keys are validation **errors**, not warnings: a typo'd key in a
  safety-first tool is a real failure mode. If validation complains, the
  message lists the known keys for that section.
- Nothing here disables Defender, the firewall, Windows Update or any
  service, and no example can be edited into doing so — those aren't
  config options. See [docs/safety.md](../docs/safety.md).
